"""La file de travail : generations, veille, pre-evaluations.

Elle etait melee a la boucle de routes de l'ancien serveur. Ici c'est un module
a part, que l'interface interroge et ne connait que par son instantane.

CHAQUE TRAVAIL PORTE SON PROPRIETAIRE, ET C'EST NEUF. La file etait un objet
unique : une seule liste d'attente, un seul historique, un seul etat de veille.
Le fil d'activite de l'accueil aurait montre a B les entreprises et les
intitules des offres de A — nom de societe, poste vise, notes. Aucune
disposition de repertoires ne corrigeait ca, parce que rien de tout cela n'etait
sur le disque : c'etait de la memoire partagee.

Trois choses en decoulent :

    - `ajouter()` refuse un travail sans locataire. Pas de valeur par defaut :
      un oubli devient un plantage a la mise en file, jamais une fuite ;
    - `instantane(uid)` exige lui aussi un locataire et ne rend que ce qui lui
      appartient — file, actif, attente, historique et veille ;
    - le worker repose le contexte du locataire avant chaque travail.
      `contextvars` ne traverse pas un `threading.Thread` : sans ce geste, la
      generation lirait le profil de personne et ecrirait dans le vide.

UN SEUL WORKER, ET C'EST TOUJOURS VOULU. Une generation a la fois pour tout le
monde : elles appellent le meme moteur paye a l'appel, et les paralleliser
multiplie la facture avant de multiplier le debit. La file est donc partagee
alors que sa VUE ne l'est pas.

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
from collections import deque
from datetime import datetime

from cvgen.app import espace
from cvgen.app import prescore
from cvgen.app import watch as veille
from cvgen.app.generate import generate


class SansLocataire(RuntimeError):
    """Un travail est arrive sans proprietaire, ou son proprietaire n'a plus de session."""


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


VEILLE_AU_REPOS = {"tourne": False, "ligne": "", "trouvees": 0}


class File:
    def __init__(self) -> None:
        self.jobs: "queue.Queue[dict]" = queue.Queue()
        self.verrou = threading.Lock()
        self.compteur = 0
        self.actif: dict | None = None
        self.attente: list[dict] = []
        self.historique: list[dict] = []
        # Un etat de veille PAR LOCATAIRE : « une passe tourne deja » ne doit
        # pas empecher quelqu'un d'autre de lancer la sienne.
        self.veilles: dict[str, dict] = {}
        # Comment obtenir un client de base pour un locataire donne. Branche au
        # demarrage par `demarrer_le_worker` ; sans lui, le worker ne peut rien
        # ecrire et le dit plutot que d'echouer en silence.
        self.comptes = None
        # LES COMPTES SUPPRIMES, EN PIERRE TOMBALE. `oublier()` purge ce que la
        # file tient pour un locataire, mais ne peut rien retirer de la Queue :
        # un travail deja pousse en ressortira apres la purge, `_client_de`
        # levera « session expiree », et `_noter` reinscrirait dans l'historique
        # le titre de l'offre d'une personne qui n'existe plus. D'ou cette
        # liste, consultee avant d'executer, avant de noter, avant d'accepter.
        # Bornee a cent, les plus anciens sortent : une suppression par mois
        # pendant huit ans avant qu'un identifiant ne soit oublie deux fois.
        self.oublies: deque[str] = deque(maxlen=100)

    def brancher(self, comptes) -> None:
        self.comptes = comptes

    def veille_de(self, utilisateur: str) -> dict:
        return self.veilles.get(utilisateur) or dict(VEILLE_AU_REPOS)

    # ------------------------------------------------------------- la file

    def ajouter(self, charge: dict) -> int:
        """Met un travail en file. LE PROPRIETAIRE EST OBLIGATOIRE.

        `espace.valide` refuse tout ce qui n'a pas la forme d'un uuid : un
        travail sans locataire, ou avec un locataire fabrique, ne rentre pas.
        """
        utilisateur = espace.valide(str(charge.get("utilisateur") or ""))
        with self.verrou:
            if utilisateur in self.oublies:
                raise ValueError("ce compte est supprimé, rien ne peut plus être mis en file")
            self.compteur += 1
            ident = self.compteur
            # `lot` : les fichiers d'un meme depot portent le meme numero (celui
            # du premier). Un travail seul est son propre lot. C'est ce qui
            # permet de dire « ce qui a echoue DANS CE depot », et pas « depuis
            # la derniere lecture reussie » — voir `bienvenue.echecs_de_lecture`.
            lot = int(charge.get("lot") or ident)
            self.attente.append({
                "id": ident,
                "lot": lot,
                "utilisateur": utilisateur,
                "type": charge.get("type") or "generation",
                "libelle": (charge.get("titre") or charge.get("url") or "offre")[:110],
            })
        self.jobs.put({**charge, "id": ident, "lot": lot, "utilisateur": utilisateur})
        return ident

    def _demarrer(self, job: dict) -> None:
        with self.verrou:
            self.attente = [a for a in self.attente if a["id"] != job["id"]]
            self.actif = {
                "id": job["id"],
                "lot": int(job.get("lot") or job["id"]),
                "utilisateur": job.get("utilisateur", ""),
                "type": job.get("type") or "generation",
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

    def _noter(self, entree: dict, utilisateur: str = "") -> None:
        with self.verrou:
            entree["utilisateur"] = utilisateur or entree.get("utilisateur", "")
            # Un compte supprime pendant que son travail tournait : l'echec
            # (ou le succes) ne se note pas, sinon l'historique porterait le
            # titre de son offre apres que `oublier` l'a purge.
            if entree["utilisateur"] in self.oublies:
                return
            entree["quand"] = datetime.now().strftime("%H:%M")
            self.historique.append(entree)
            # L'historique est global mais borne PAR LOCATAIRE : trente entrees
            # au total, c'etait trente pour tout le monde — le onzieme locataire
            # effacait le fil du premier.
            garde: dict[str, int] = {}
            filtre = []
            for item in reversed(self.historique):
                cle = str(item.get("utilisateur", ""))
                garde[cle] = garde.get(cle, 0) + 1
                if garde[cle] <= 30:
                    filtre.append(item)
            self.historique = list(reversed(filtre))

    def instantane(self, utilisateur: str) -> dict:
        """Ce que l'interface affiche, POUR CE LOCATAIRE ET LUI SEUL.

        Aucune duree estimee : la generation va de cinquante secondes a six
        minutes, une jauge chiffree mentirait.

        `en_file` compte ce que CETTE personne attend, pas la profondeur de la
        file globale — sinon le nombre affiche renseigne sur l'activite des
        autres. Ce qui tourne pour quelqu'un d'autre se voit quand meme, mais
        sans un mot de son contenu : `occupee` dit qu'il faut patienter, et rien
        de plus.
        """
        a_moi = espace.valide(utilisateur)
        with self.verrou:
            actif = dict(self.actif) if self.actif else None
            occupee_par_un_autre = bool(actif) and actif.get("utilisateur") != a_moi
            if actif is not None and occupee_par_un_autre:
                actif = None
            if actif:
                actif.pop("utilisateur", None)
                ecoule = int(time.time() - actif.pop("depuis"))
                actif["ecoule"] = f"{ecoule // 60}:{ecoule % 60:02d}"
            attente = [dict(a) for a in self.attente if a.get("utilisateur") == a_moi]
            for a in attente:
                a.pop("utilisateur", None)
            recents = [dict(h) for h in self.historique
                       if h.get("utilisateur") == a_moi][-8:][::-1]
            for r in recents:
                r.pop("utilisateur", None)
            # Ce qui comptera au quota : les generations, pas les depots de
            # CV. « 2 en file, qui compteront » sur un depot annoncerait un
            # CV que personne ne redige.
            miens = [*attente, *([actif] if actif else [])]
            return {
                "en_file": len(miens),
                "generations_en_file": sum(1 for a in miens if a.get("type") != "depot"),
                "actif": actif,
                "occupee": occupee_par_un_autre,
                "attente": attente,
                "recents": recents,
                "veille": self.veille_de(a_moi),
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

    def _client_de(self, utilisateur: str):
        """Le client de base sous lequel ce travail va s'executer.

        Il vient de la SESSION de la personne, donc il porte son JWT, donc le
        RLS s'applique jusque dans le worker. Voir `Comptes.client_vivant` pour
        pourquoi ce n'est pas la cle de service.
        """
        if self.comptes is None:
            raise SansLocataire("le worker n'est pas branche aux comptes")
        client = self.comptes.client_vivant(utilisateur)
        if client is None:
            raise SansLocataire(
                "session expiree : ouvre Qandi dans un onglet, puis relance")
        return client

    def _executer(self, job: dict, config) -> None:
        libelle = job.get("titre") or job.get("url") or "offre"
        utilisateur = str(job.get("utilisateur") or "")
        # UN TRAVAIL D'UN COMPTE SUPPRIME NE S'EXECUTE PAS, ET NE LAISSE RIEN.
        # Ni `_demarrer` (il s'afficherait « en cours » a personne), ni
        # `_noter` : `generate` ecrirait le PDF dans `donnees/<uid>/` — que la
        # suppression vient d'effacer — avant d'echouer sur la cle etrangere.
        if utilisateur in self.oublies:
            dire(f"  job {job.get('id', '?')} | ignore : compte supprime")
            return
        dire(f"\n[{datetime.now():%H:%M:%S}] job {job['id']} : {libelle[:90]}")
        self._demarrer(job)

        def trace(message: str) -> None:
            dire(f"  job {job['id']} | {message}")
            self._etape(message)

        try:
            client = self._client_de(utilisateur)
        except SansLocataire as exc:
            dire(f"  job {job['id']} | ECHEC : {exc}")
            self._noter({"id": job["id"], "ok": False, "erreur": str(exc),
                         "libelle": libelle[:70]}, utilisateur)
            self._finir()
            return

        # LE CONTEXTE SE POSE ICI, ET PAS AILLEURS. `contextvars` ne traverse
        # pas un `threading.Thread` : la valeur posee par la requete HTTP
        # n'existe pas dans ce thread-ci. Sans ce `with`, `espace.actuel()` leve
        # — ce qui est le bon comportement, et exactement pourquoi il leve.
        with espace.sous(utilisateur, client):
            espace.preparer()
            self._travailler_un(job, config, trace, libelle, utilisateur)

    def _travailler_un(self, job, config, trace, libelle, utilisateur) -> None:
        # UN TRAVAIL DIT CE QU'IL EST. Sans ce test, generate() etait appele sur
        # tout ce qui sortait de la file, et un travail d'un autre type echouait
        # en silence — range dans l'historique comme une generation ratee.
        if job.get("type") == "depot":
            self._deposer(job, config, trace)
            return

        try:
            issue = generate(job.get("texte", ""), job.get("url", ""), config, trace)
            r = issue["result"]
            dire(f"  job {job['id']} | OK {r.get('company')} \u2014 {r.get('match_score')}/100")
            self._noter({
                "id": job["id"], "ok": True,
                "entreprise": r.get("company"), "intitule": r.get("job_title"),
                "note": r.get("match_score"), "courriel": issue.get("mail"),
            }, utilisateur)
        except Exception as exc:  # noqa: BLE001 - on remonte le message, pas la charge
            # La premiere ligne porte le motif : c'est elle qui s'affiche.
            premiere = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
            dire(f"  job {job['id']} | ECHEC : {premiere}")
            self._noter({"id": job["id"], "ok": False, "erreur": premiere,
                         "libelle": libelle[:70]}, utilisateur)
        finally:
            self._finir()

    # -------------------------------------------------------------- le depot

    def _deposer(self, job: dict, config, trace) -> None:
        """Lit un CV televerse et en propose un profil. N'ecrit jamais le profil."""
        from cvgen.app import depot as lecture

        nom = job.get("titre") or "cv"
        utilisateur = str(job.get("utilisateur") or "")
        try:
            trace("lecture du CV")
            propose = lecture.analyser(job.get("texte", ""), config)
            chemin = lecture.enregistrer(propose, nom)
            # UN CV DEPOSE EST UN ANCIEN CV : il rejoint le corpus, le reservoir
            # de formulations que la generation lit. Sans ce geste, un compte
            # neuf redigeait sans corpus — a partir du seul profil structure.
            from cvgen.app import profile as _profil

            _profil.ajouter_au_corpus(nom, job.get("texte", ""))

            experiences = len(propose.get("experiences") or [])
            questions = len(propose.get("a_confirmer") or [])
            douteux = len(propose.get("non_etaye") or [])
            dire(f"  job {job['id']} | OK {experiences} experience(s), "
                 f"{questions} question(s), {douteux} non etaye(s)")
            self._noter({
                "id": job["id"], "lot": int(job.get("lot") or job["id"]),
                "ok": True, "type": "depot",
                # `resume` existe parce que l'accueil lisait entreprise/intitule/note
                # sur TOUTE entree reussie : un depot s'y serait affiche
                # « None — None · None/100 ».
                "resume": f"CV lu — {experiences} expérience(s), {questions} question(s)",
                "detail": f"{douteux} élément(s) sans citation vérifiable" if douteux else "",
                "chemin": str(chemin),
            }, utilisateur)
        except Exception as exc:  # noqa: BLE001 — le worker ne meurt jamais
            premiere = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
            dire(f"  job {job['id']} | ECHEC : {premiere}")
            self._noter({"id": job["id"], "lot": int(job.get("lot") or job["id"]),
                         "ok": False, "type": "depot",
                         "erreur": premiere, "libelle": nom[:70]}, utilisateur)
        finally:
            self._finir()

    def occupee_pour(self, utilisateur: str) -> bool:
        """Ce locataire a-t-il deja quelque chose en cours — actif OU en attente ?

        LA QUESTION A CHANGE. Elle etait « la file est-elle occupee », toutes
        personnes confondues : le deuxieme locataire se voyait refuser un depot
        parce que le premier generait un CV, sans comprendre pourquoi. Le refus
        existe pour ne pas lancer deux appels modele du MEME utilisateur en
        parallele ; il n'a jamais eu de raison de traverser les comptes.
        """
        with self.verrou:
            if self.actif and self.actif.get("utilisateur") == utilisateur:
                return True
            return any(a.get("utilisateur") == utilisateur for a in self.attente)

    def oublier(self, utilisateur: str) -> None:
        """Le compte est supprime : plus rien a lui, plus rien pour lui.

        Sous le verrou, d'un seul geste : l'attente, l'historique et l'etat de
        veille de ce locataire partent, et son identifiant entre dans
        `oublies`. La Queue, elle, n'est pas touchee — un travail deja pousse
        en ressort et `_executer` le saute (voir `oublies` dans `__init__`).
        """
        utilisateur = espace.valide(utilisateur)
        with self.verrou:
            self.attente = [a for a in self.attente if a.get("utilisateur") != utilisateur]
            self.historique = [h for h in self.historique
                               if h.get("utilisateur") != utilisateur]
            self.veilles.pop(utilisateur, None)
            if utilisateur not in self.oublies:
                self.oublies.append(utilisateur)

    def condamner(self, utilisateur: str) -> bool:
        """Pose la pierre tombale SI rien ne tourne ni n'attend pour ce compte,
        d'un seul geste sous le verrou. Rend False, et ne pose rien, sinon.

        UN CONTROLE PUIS UNE PIERRE TOMBALE, C'EST UNE FENETRE. La suppression
        verifiait « rien ne tourne » a son etape 0 puis posait la pierre
        tombale a son etape 3, avec le mot de passe et le bucket entre les
        deux — des secondes de reseau. Un travail injecte par la cle
        d'extension pendant ces secondes entrait (`ajouter` ne refusait rien
        encore), le worker le depilait (`_executer` ne sautait rien encore),
        `client_vivant` rendait un client (le compte existait encore), et
        `generate` ecrivait un CV complet dans `donnees/<uid>/` APRES le
        rmtree. Ici, la lecture de `actif`/`attente` et l'entree dans
        `oublies` se font sous le meme verrou que `ajouter` et `_demarrer` :
        rien ne peut se glisser entre les deux, et des cet instant `ajouter`
        refuse et `_executer` saute. `gracier` defait le geste si la
        suppression echoue avant `delete_user`.
        """
        utilisateur = espace.valide(utilisateur)
        with self.verrou:
            if self.actif and self.actif.get("utilisateur") == utilisateur:
                return False
            if any(a.get("utilisateur") == utilisateur for a in self.attente):
                return False
            if (self.veilles.get(utilisateur) or VEILLE_AU_REPOS)["tourne"]:
                return False
            if utilisateur not in self.oublies:
                self.oublies.append(utilisateur)
            return True

    def gracier(self, utilisateur: str) -> None:
        """Retire la pierre tombale : la suppression a echoue avant que le
        compte ne parte, la personne est toujours la et doit pouvoir
        travailler. Sans effet si elle n'etait pas posee."""
        utilisateur = espace.valide(utilisateur)
        with self.verrou:
            if utilisateur in self.oublies:
                self.oublies.remove(utilisateur)

    def deposer(self, texte: str, nom: str, utilisateur: str) -> tuple[bool, str]:
        """Met un CV en file. Sans condition.

        LE REFUS QUI ETAIT ICI N'AVAIT PLUS DE RAISON D'ETRE, ET IL RENDAIT LE
        DEPOT MULTIPLE IMPOSSIBLE : le deuxieme fichier d'un lot de dix voyait le
        premier en file et se faisait refuser.

        Il venait de la pre-evaluation, ou il est justifie — `evaluer()` lance un
        thread A COTE du worker, donc deux appels modele tournent vraiment en
        parallele et se ralentissent. Un depot, lui, passe par la file : un seul
        worker la vide, les travaux s'executent l'un apres l'autre quoi qu'il
        arrive. Refuser d'y entrer ne serialisait rien de plus, ca empechait
        seulement de faire la queue.
        """
        return self.deposer_lot([(texte, nom)], utilisateur)

    def deposer_lot(self, fichiers: list[tuple[str, str]], utilisateur: str) -> tuple[bool, str]:
        """Met un lot de CV en file, tous marques du meme `lot`.

        LE LOT EST LA FRONTIERE DES ECHECS. « Ce qui a echoue depuis la derniere
        lecture reussie » melangeait deux histoires : un scan corrige et
        redepose (l'ancien echec n'a plus rien a dire) et un lot de deux ou le
        scan echoue avant que le DOCX soit lu (l'echec doit rester). Le numero
        de lot — celui du premier fichier — tranche : un nouveau depot est un
        nouveau lot, et l'ecran ne montre que les echecs du lot en cours.
        """
        lot: int | None = None
        for texte, nom in fichiers:
            try:
                ident = self.ajouter({"type": "depot", "texte": texte, "titre": nom,
                                      "url": "", "utilisateur": utilisateur,
                                      "lot": lot})
            except ValueError as exc:              # compte supprime entre-temps
                return False, str(exc)
            lot = lot or ident
        return True, f"{len(fichiers)} CV en file (lot n° {lot})"

    # ------------------------------------------------------------ la veille

    def _poser_veille(self, utilisateur: str, etat: dict) -> None:
        with self.verrou:
            self.veilles[utilisateur] = etat

    def lancer_veille(self, utilisateur: str, client) -> bool:
        with self.verrou:
            if self.veille_de(utilisateur)["tourne"]:
                return False
            self.veilles[utilisateur] = {"tourne": True, "ligne": "démarrage",
                                         "trouvees": 0}

        def fond() -> None:
            def trace(message: str) -> None:
                dire(f"  veille | {message}")
                with self.verrou:
                    self.veilles[utilisateur]["ligne"] = str(message)[:120]
            # Le thread nait sans contexte : il le pose lui-meme, avec le client
            # de la personne qui a lance la passe.
            with espace.sous(utilisateur, client):
                try:
                    offres = veille.run(log=trace)
                    veille.save(offres)
                    self._poser_veille(utilisateur, {
                        "tourne": False, "trouvees": len(offres),
                        "ligne": f"{len(offres)} offres retenues"})
                except Exception as exc:  # noqa: BLE001 — la veille ne tue pas le serveur
                    premiere = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
                    dire(f"  veille | ECHEC : {premiere}")
                    self._poser_veille(utilisateur, {
                        "tourne": False, "trouvees": 0, "ligne": f"échec : {premiere}"})

        threading.Thread(target=fond, daemon=True).start()
        return True

    def evaluer(self, config, utilisateur: str, client) -> tuple[bool, str]:
        """Note les offres pas encore evaluees, par ordre de pertinence."""
        with self.verrou:
            if self.veille_de(utilisateur)["tourne"]:
                return False, "une passe tourne déjà"
        if self.occupee_pour(utilisateur):
            message = "un CV est en cours, relance l’évaluation après"
            self._poser_veille(utilisateur,
                               {"tourne": False, "trouvees": 0, "ligne": message})
            return False, message
        self._poser_veille(utilisateur,
                           {"tourne": True, "ligne": "pré-évaluation", "trouvees": 0})

        def fond() -> None:
            with espace.sous(utilisateur, client):
                faites = 0
                try:
                    reste = veille.pending_prescore()
                    reste.sort(key=lambda o: -int(o.get("score") or 0))
                    for i, donnees in enumerate(reste, start=1):
                        etiquette = f"{donnees.get('company', '?')} — {donnees.get('title', '')}"[:70]
                        with self.verrou:
                            self.veilles[utilisateur]["ligne"] = f"{i}/{len(reste)} : {etiquette}"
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
                    self._poser_veille(utilisateur, {
                        "tourne": False, "trouvees": faites,
                        "ligne": f"{faites} offre(s) évaluée(s)"})

        threading.Thread(target=fond, daemon=True).start()
        return True, "évaluation lancée"


file = File()


def demarrer_le_worker(config, comptes=None) -> None:
    """Un seul worker : une generation a la fois, comme avant.

    `comptes` lui donne de quoi retrouver le client de base d'un locataire. Sans
    lui, chaque travail echoue avec une phrase explicite plutot que d'ecrire
    quelque part au hasard.
    """
    if comptes is not None:
        file.brancher(comptes)
    threading.Thread(target=file.travailler, args=(config,), daemon=True).start()
