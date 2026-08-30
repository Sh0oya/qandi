"""La file de travail : generations, veille, pre-evaluations.

Elle etait melee a la boucle de routes de l'ancien serveur. Ici c'est un module
a part, que l'interface interroge et ne connait que par son instantane.

Trois garanties portees par ce fichier, chacune payee par un incident :

1. Le worker ne meurt jamais. S'il levait, le serveur continuerait d'accepter
   des jobs et n'en traiterait plus aucun, en silence.
2. `dire()` n'echoue jamais a l'encodage. Un titre d'offre contient regulierement
   un emoji ou un caractere hors cp1252 ; sur une console Windows, un print brut
   leve UnicodeEncodeError et tue le thread.
3. Une pre-evaluation ne demarre pas pendant qu'un CV s'ecrit. Les deux appellent
   le meme moteur : les lancer ensemble les ralentit tous les deux.
"""
from __future__ import annotations

import queue
import sys
import threading
import time
from datetime import datetime

from cvgen.app import prescore
from cvgen.app import watch as veille
from cvgen.app.generate import generate


def dire(*morceaux: object) -> None:
    """Ecrit sur la console sans jamais lever."""
    texte = " ".join(str(m) for m in morceaux)
    flux = sys.stdout
    encodage = getattr(flux, "encoding", None) or "utf-8"
    try:
        flux.write(texte + "\n")
    except UnicodeEncodeError:
        flux.write(texte.encode(encodage, errors="replace").decode(encodage) + "\n")
    flux.flush()


class File:
    def __init__(self) -> None:
        self.jobs: "queue.Queue[dict]" = queue.Queue()
        self.verrou = threading.Lock()
        self.compteur = 0
        self.actif: dict | None = None
        self.attente: list[dict] = []
        self.historique: list[dict] = []
        self.veille = {"tourne": False, "ligne": "", "trouvees": 0}

    # ------------------------------------------------------------- la file

    def ajouter(self, charge: dict) -> int:
        with self.verrou:
            self.compteur += 1
            ident = self.compteur
            self.attente.append({
                "id": ident,
                "libelle": (charge.get("titre") or charge.get("url") or "offre")[:110],
            })
        self.jobs.put({"id": ident, **charge})
        return ident

    def _demarrer(self, job: dict) -> None:
        with self.verrou:
            self.attente = [a for a in self.attente if a["id"] != job["id"]]
            self.actif = {
                "id": job["id"],
                "libelle": (job.get("titre") or job.get("url") or "offre")[:110],
                "etape": "démarrage",
                "depuis": time.time(),
                "tentative": 1,
            }

    def _etape(self, message: str) -> None:
        with self.verrou:
            if self.actif:
                self.actif["etape"] = message
                # « tentative 2 sur 3 » : le garde-fou a refuse, on recommence.
                if "tentative" in message.lower():
                    for n in ("2", "3"):
                        if n in message:
                            self.actif["tentative"] = int(n)

    def _finir(self) -> None:
        with self.verrou:
            self.actif = None

    def _noter(self, entree: dict) -> None:
        with self.verrou:
            entree["quand"] = datetime.now().strftime("%H:%M")
            self.historique.append(entree)
            del self.historique[:-30]

    def instantane(self) -> dict:
        """Ce que l'interface affiche. Aucune duree estimee : la generation va de
        cinquante secondes a six minutes, une jauge chiffree mentirait."""
        with self.verrou:
            actif = dict(self.actif) if self.actif else None
            if actif:
                ecoule = int(time.time() - actif.pop("depuis"))
                actif["ecoule"] = f"{ecoule // 60}:{ecoule % 60:02d}"
            return {
                "en_file": self.jobs.qsize(),
                "actif": actif,
                "attente": list(self.attente),
                "recents": self.historique[-8:][::-1],
                "veille": dict(self.veille),
            }

    # ------------------------------------------------------------ le worker

    def travailler(self, config) -> None:
        while True:
            job = self.jobs.get()
            try:
                self._executer(job, config)
            except Exception as exc:  # noqa: BLE001 — le worker ne doit jamais mourir
                dire(f"  job {job.get('id', '?')} | ECHEC inattendu : "
                     f"{type(exc).__name__} {exc}")
            finally:
                self.jobs.task_done()

    def _executer(self, job: dict, config) -> None:
        libelle = job.get("titre") or job.get("url") or "offre"
        dire(f"\n[{datetime.now():%H:%M:%S}] job {job['id']} : {libelle[:90]}")
        self._demarrer(job)

        def trace(message: str) -> None:
            dire(f"  job {job['id']} | {message}")
            self._etape(message)

        # UN TRAVAIL DIT CE QU'IL EST. Sans ce test, generate() etait appele sur tout
        # ce qui sortait de la file, et un travail d'un autre type echouait en
        # silence — range dans l'historique comme une generation ratee.
        if job.get("type") == "depot":
            self._deposer(job, config, trace)
            return

        try:
            issue = generate(job.get("texte", ""), job.get("url", ""), config, trace)
            r = issue["result"]
            dire(f"  job {job['id']} | OK {r.get('company')} — {r.get('match_score')}/100")
            self._noter({
                "id": job["id"], "ok": True,
                "entreprise": r.get("company"), "intitule": r.get("job_title"),
                "note": r.get("match_score"), "courriel": issue.get("mail"),
            })
        except Exception as exc:  # noqa: BLE001 — on remonte le message, pas la charge
            # La premiere ligne porte le motif : c'est elle qui s'affiche.
            premiere = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
            dire(f"  job {job['id']} | ECHEC : {premiere}")
            self._noter({"id": job["id"], "ok": False, "erreur": premiere,
                         "libelle": libelle[:70]})
        finally:
            self._finir()

    # -------------------------------------------------------------- le depot

    def _deposer(self, job: dict, config, trace) -> None:
        """Lit un CV televerse et en propose un profil. N'ecrit jamais le profil."""
        from cvgen.app import depot as lecture

        nom = job.get("titre") or "cv"
        try:
            trace("lecture du CV")
            propose = lecture.analyser(job.get("texte", ""), config)
            chemin = lecture.enregistrer(propose, nom)

            experiences = len(propose.get("experiences") or [])
            questions = len(propose.get("a_confirmer") or [])
            douteux = len(propose.get("non_etaye") or [])
            dire(f"  job {job['id']} | OK {experiences} experience(s), "
                 f"{questions} question(s), {douteux} non etaye(s)")
            self._noter({
                "id": job["id"], "ok": True, "type": "depot",
                # `resume` existe parce que l'accueil lisait entreprise/intitule/note
                # sur TOUTE entree reussie : un depot s'y serait affiche
                # « None — None · None/100 ».
                "resume": f"CV lu — {experiences} expérience(s), {questions} question(s)",
                "detail": f"{douteux} élément(s) sans citation vérifiable" if douteux else "",
                "chemin": str(chemin),
            })
        except Exception as exc:  # noqa: BLE001 — le worker ne meurt jamais
            premiere = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
            dire(f"  job {job['id']} | ECHEC : {premiere}")
            self._noter({"id": job["id"], "ok": False, "type": "depot",
                         "erreur": premiere, "libelle": nom[:70]})
        finally:
            self._finir()

    def deposer(self, texte: str, nom: str) -> tuple[bool, str]:
        """Met un CV en file, sauf si une generation tourne.

        Le meme refus que la pre-evaluation, et pour la meme raison : les deux
        appellent le meme moteur, les lancer ensemble les ralentit tous les deux.
        """
        with self.verrou:
            if self.actif or self.jobs.qsize():
                return False, "un CV est en cours d\u2019\u00e9criture, redépose juste après"
        ident = self.ajouter({"type": "depot", "texte": texte, "titre": nom, "url": ""})
        return True, f"CV en file (n\u00b0 {ident})"

    # ------------------------------------------------------------ la veille

    def lancer_veille(self) -> bool:
        with self.verrou:
            if self.veille["tourne"]:
                return False
            self.veille = {"tourne": True, "ligne": "démarrage", "trouvees": 0}

        def fond() -> None:
            def trace(message: str) -> None:
                dire(f"  veille | {message}")
                with self.verrou:
                    self.veille["ligne"] = str(message)[:120]
            try:
                offres = veille.run(log=trace)
                veille.save(offres)
                with self.verrou:
                    self.veille = {"tourne": False, "trouvees": len(offres),
                                   "ligne": f"{len(offres)} offres retenues"}
            except Exception as exc:  # noqa: BLE001 — la veille ne tue pas le serveur
                premiere = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
                dire(f"  veille | ECHEC : {premiere}")
                with self.verrou:
                    self.veille = {"tourne": False, "trouvees": 0,
                                   "ligne": f"échec : {premiere}"}

        threading.Thread(target=fond, daemon=True).start()
        return True

    def evaluer(self, config) -> tuple[bool, str]:
        """Note les offres pas encore evaluees, par ordre de pertinence."""
        with self.verrou:
            if self.veille["tourne"]:
                return False, "une passe tourne déjà"
            if self.actif or self.jobs.qsize():
                message = "un CV est en cours, relance l’évaluation après"
                self.veille = {"tourne": False, "trouvees": 0, "ligne": message}
                return False, message
            self.veille = {"tourne": True, "ligne": "pré-évaluation", "trouvees": 0}

        def fond() -> None:
            reste = veille.pending_prescore()
            reste.sort(key=lambda o: -int(o.get("score") or 0))
            faites = 0
            try:
                for i, donnees in enumerate(reste, start=1):
                    etiquette = f"{donnees.get('company', '?')} — {donnees.get('title', '')}"[:70]
                    with self.verrou:
                        self.veille["ligne"] = f"{i}/{len(reste)} : {etiquette}"
                    dire(f"  évaluation | {i}/{len(reste)} {etiquette}")
                    try:
                        connus = set(veille.Offer.__dataclass_fields__)
                        offre = veille.Offer(**{k: v for k, v in donnees.items() if k in connus})
                        texte = veille.fetch_description(offre)
                        if len(texte.strip()) < 200:
                            veille.update(offre.id, {"verdict": "description trop courte"})
                            continue
                        note = prescore.evaluate(texte, config)
                        veille.update(offre.id, {
                            "match_estimate": note["match_estimate"],
                            "trajectory_estimate": note["trajectory_estimate"],
                            "verdict": note["verdict"],
                            "apports": note["apports"],
                            "impasses": note["impasses"],
                        })
                        faites += 1
                    except Exception as exc:  # noqa: BLE001 — une offre ratee n'arrete pas la passe
                        premiere = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
                        dire(f"  évaluation | échec sur {etiquette} : {premiere}")
            finally:
                with self.verrou:
                    self.veille = {"tourne": False, "trouvees": faites,
                                   "ligne": f"{faites} offre(s) évaluée(s)"}

        threading.Thread(target=fond, daemon=True).start()
        return True, "évaluation lancée"


file = File()


def demarrer_le_worker(config) -> None:
    """Un seul worker : une generation a la fois, comme avant."""
    threading.Thread(target=file.travailler, args=(config,), daemon=True).start()
