"""Le parcours complet, d'un compte vide a un CV genere.

`verifier_isolation.py` interroge la base. `verifier_application.py` verifie que
l'application isole. Celui-ci fait autre chose : il VIT le parcours d'une vraie
personne, du premier ecran au premier CV, en HTTP, avec de vrais appels modele.

    creation du compte
      -> identite
      -> depot de plusieurs CV, lus vraiment
      -> relecture des elements et de leurs citations
      -> discussion : le modele pose des questions, on repond, on range
      -> cible de carriere
      -> tableau de bord, visite guidee
      -> generation d'un CV sur une offre
      -> la question nee de cette generation, repondue depuis Profil
      -> suppression du compte, base ET disque

CE SCRIPT DEPENSE DE L'ARGENT. Six a huit appels modele, soit quelques dizaines
de centimes et cinq a dix minutes. Il n'a rien a faire dans une boucle
d'integration continue : il sert a repondre a la question « est-ce que ca marche
vraiment, de bout en bout, pour quelqu'un qui arrive » — question qu'aucune suite
de tests ne pose, parce qu'aucune suite de tests n'appelle le modele.

    python supabase/verifier_parcours.py --port 8765
    python supabase/verifier_parcours.py --port 8765 --cv "mon cv.pdf" "autre.pdf"
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.cookiejar import CookieJar
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

from cvgen.adapters import base                # noqa: E402
from cvgen.app import espace                   # noqa: E402
from cvgen.settings import load_config         # noqa: E402

# Une offre courte mais complete : de quoi noter, sans payer 40 000 caracteres
# d'entree pour une verification.
OFFRE = """\
Forward Deployed Engineer — Notion

As a Forward Deployed Engineer on Notion's Services team, you will lead the
hands-on technical delivery of our most complex customer engagements. You will
design, build and deploy production-ready solutions that help enterprise
customers integrate Notion as the operating layer for their business.

You will embed with enterprise customers to design and build solutions that
integrate Notion deeply into their technical environments: writing and
maintaining custom code, designing production-grade agents and AI workflows with
MCP and Agent APIs, building data pipelines, and resolving complex challenges
around scale, permissions and governance.

What you'll achieve
- Own the hands-on technical delivery of customer engagements, from discovery to
  end-to-end implementation.
- Act as a trusted technical advisor on architectural decisions.
- Design, build and operate custom agents, integrations, automations and data
  pipelines connecting Notion with customer systems.
- Lead large-scale content and data migrations: scoping, data modeling,
  transformation logic, validation, post-migration optimisation.
- Troubleshoot complex issues across APIs, integrations, automation logic, data
  quality, permissions, authentication and system limits.

Skills you'll need
- 5+ years in a customer-facing or forward deployed engineering role.
- Proficiency in at least one language among Java, JavaScript, Node.js, SQL or
  Python, and comfort writing production-quality code.
- Hands-on experience with APIs and data integration.
- Ability to lead technical discovery, assess feasibility, scope work and
  translate ambiguous requirements into an executable plan.
- Strong debugging skills across code, APIs, permissions and integrations.
- Strong written and verbal communication with technical and business audiences.

Nice to have
- Experience deploying AI agents in complex coding or business workflows.
- Experience with MCPs, LLM applications, prompt engineering, RAG systems or
  workflow orchestration.
- Experience with ETL/ELT workflows, schema mapping and large-scale migration
  tooling.

Estimated total on-target earnings: EUR 123,000 - 166,000 per year.
"""


class Navigateur:
    """Un client HTTP qui garde ses cookies, comme un vrai."""

    def __init__(self, racine: str) -> None:
        self.racine = racine.rstrip("/")
        self.pot = CookieJar()
        self.ouvreur = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.pot), _SansRedirection())

    def demander(self, chemin, donnees=None, entetes=None, json_corps=None,
                 brut=None, delai=180):
        entetes = dict(entetes or {})
        corps = None
        if brut is not None:
            corps = brut
        elif json_corps is not None:
            corps = json.dumps(json_corps).encode("utf-8")
            entetes["Content-Type"] = "application/json"
        elif donnees is not None:
            corps = urllib.parse.urlencode(donnees).encode("utf-8")
            entetes["Content-Type"] = "application/x-www-form-urlencoded"
        requete = urllib.request.Request(self.racine + chemin, data=corps, headers=entetes)
        try:
            with self.ouvreur.open(requete, timeout=delai) as reponse:
                return reponse.status, reponse.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace")

    def json(self, chemin, **kw):
        code, corps = self.demander(chemin, **kw)
        try:
            return code, json.loads(corps)
        except ValueError:
            return code, {}


class _SansRedirection(urllib.request.HTTPRedirectHandler):
    """On veut VOIR la redirection : c'est elle qu'on verifie."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

    def http_error_303(self, req, fp, code, msg, headers):
        return fp


class Journal:
    """La sortie. UN OUTIL DE DIAGNOSTIC NE MEURT PAS SUR UN ENCODAGE.

    Une console Windows en cp1252 leve `UnicodeEncodeError` sur un tiret
    cadratin, sur l'accent d'un titre d'offre ou sur un emoji — et le script
    s'arrete avant d'avoir dit ce qui n'allait pas. C'est le piege que
    `file.dire()` ferme depuis un incident ; il vaut ici pour la meme raison, et
    davantage : c'est precisement l'outil qu'on lance quand quelque chose ne va
    pas.
    """

    def __init__(self) -> None:
        self.echecs = 0
        self.debut = time.time()
        for flux in (sys.stdout, sys.stderr):
            try:
                flux.reconfigure(errors="replace")
            except (AttributeError, ValueError):
                pass

    def etape(self, titre: str) -> None:
        print(f"\n  -- {titre} " + "-" * max(0, 58 - len(titre)), flush=True)

    def ok(self, quoi: str, condition: bool, detail: str = "") -> bool:
        if not condition:
            self.echecs += 1
        marque = "ok  " if condition else "!!  "
        ligne = f"    {marque}{quoi}"
        if detail:
            ligne += f"   ({detail})"
        print(ligne, flush=True)
        return bool(condition)

    def dire(self, mot: str) -> None:
        print(f"       {mot}", flush=True)


def multipart(fichiers: list[Path]) -> tuple[bytes, str]:
    limite = uuid.uuid4().hex
    morceaux = []
    for f in fichiers:
        type_mime = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        morceaux += [
            f"--{limite}\r\n".encode(),
            f'Content-Disposition: form-data; name="fichier"; filename="{f.name}"\r\n'.encode(),
            f"Content-Type: {type_mime}\r\n\r\n".encode(),
            f.read_bytes(), b"\r\n",
        ]
    morceaux.append(f"--{limite}--\r\n".encode())
    return b"".join(morceaux), f"multipart/form-data; boundary={limite}"


def attendre(vu: Navigateur, chemin: str, fini, j: Journal, mot: str,
             plafond: int = 900) -> dict:
    """Interroge jusqu'a ce que `fini(etat)` soit vrai. Rend le dernier etat."""
    debut = time.time()
    dernier: dict = {}
    trace = ""
    while time.time() - debut < plafond:
        code, dernier = vu.json(chemin)
        if code != 200:
            j.ok(f"{mot} : le serveur repond {code}", False)
            return dernier
        courant = str(dernier.get("etape") or "")
        if courant and courant != trace:
            trace = courant
            j.dire(f"{int(time.time() - debut):>3}s  {courant}")
        if fini(dernier):
            return dernier
        time.sleep(4)
    j.ok(f"{mot} : temps depasse", False)
    return dernier


def main() -> int:
    parseur = argparse.ArgumentParser(description=__doc__)
    parseur.add_argument("--port", type=int, default=8765)
    parseur.add_argument("--cv", nargs="*", default=None,
                         help="les CV a deposer (par defaut : deux du depot)")
    parseur.add_argument("--garder", action="store_true",
                         help="ne pas supprimer le compte a la fin")
    args = parseur.parse_args()

    racine = f"http://127.0.0.1:{args.port}"
    config = load_config()
    service = base.service(config)
    j = Journal()

    cv = [Path(x) for x in (args.cv or [])]
    if not cv:
        cv = sorted(RACINE.glob("*.pdf"))[:2]
    cv = [c for c in cv if c.exists()]

    courriel = f"parcours-{uuid.uuid4().hex[:8]}@exemple.invalid"
    motdepasse = uuid.uuid4().hex + "Aa1!"
    intrus = None

    try:
        # ------------------------------------------------------ le compte
        j.etape("Un compte qui n'existait pas")
        cree = service.auth.admin.create_user({
            "email": courriel, "password": motdepasse, "email_confirm": True})
        intrus = str(cree.user.id)
        j.ok("compte cree", True, courriel)

        vu = Navigateur(racine)
        code, _ = vu.demander("/entrer", donnees={"courriel": courriel,
                                                  "motdepasse": motdepasse})
        j.ok("connexion", code == 303, str(code))
        j.ok("un compte neuf part au parcours, pas au tableau de bord",
             vu.demander("/accueil", entetes={"Accept": "text/html"})[0] == 303)

        # ------------------------------------------------------ 1. identite
        j.etape("1. Qui tu es")
        code, etat = vu.json("/api/bienvenue/identite", json_corps={
            "nom": "Camille Durand", "titre": "Alternance data & IA",
            "localisation": "Paris, France", "courriel": courriel,
            "telephone": "+33 6 00 00 00 00",
            "liens": ["https://linkedin.com/in/camille", "https://github.com/camille"]})
        j.ok("identite enregistree", code == 200, str(code))
        j.ok("l'etape suivante est le CV", etat.get("etape") == "cv",
             str(etat.get("etape")))

        # -------------------------------------------------------- 2. les CV
        j.etape(f"2. {len(cv)} CV, lus pour de vrai")
        if not cv:
            j.ok("des CV a deposer", False, "aucun PDF trouve")
        else:
            corps, type_mime = multipart(cv)
            code, rendu = vu.json("/api/profil/deposer", brut=corps,
                                  entetes={"Content-Type": type_mime}, delai=300)
            j.ok("depot accepte", code == 200, json.dumps(rendu)[:110])
            j.ok(f"{len(cv)} en file", rendu.get("deposes") == len(cv),
                 f"{rendu.get('deposes')} / {rendu.get('maximum')}")

            lecture = attendre(vu, "/api/bienvenue/lecture",
                               lambda e: e.get("pret") and not e.get("en_cours"),
                               j, "lecture")
            j.ok("tous les CV sont lus", lecture.get("lus") == len(cv),
                 f"{lecture.get('lus')} / {len(cv)}")
            j.ok("les questions n'arrivent qu'une fois la file vide",
                 lecture.get("restants") == 0)
            j.dire(f"{lecture.get('experiences')} experience(s) apres rapprochement, "
                   f"{lecture.get('questions')} question(s) "
                   f"(avant fusion : {lecture.get('questions_avant_fusion')})")
            if lecture.get("non_etaye"):
                j.dire(f"{lecture['non_etaye']} element(s) sans citation retrouvable "
                       f"— ils n'entreront pas")

            # --------------------------------------------- 3. la relecture
            j.etape("3. Ce qu'on a lu, et d'ou ca sort")
            code, page = vu.demander("/bienvenue", entetes={"Accept": "text/html"})
            # TOUS LES VOLETS SONT DANS LE HTML : « lu__cite est dans la page »
            # etait vrai quel que soit le volet ouvert. Ce qui compte, c'est
            # l'etape que la page OUVRE — la lecture finie devait ramener sur
            # un volet CV vide, et ce test ne le voyait pas.
            j.ok("la page s'ouvre sur la relecture, pas sur le volet CV",
                 code == 200 and _etape_ouverte(page) == "relecture",
                 f"data-etape={_etape_ouverte(page)!r}")
            j.ok("chaque ligne porte sa citation", "lu__cite" in page)
            j.ok("les realisations lues sont montrees avant d'entrer",
                 'class="lu__sous"' in page or lecture.get("experiences", 0) == 0)

            # `json_corps={}` et pas rien : sans corps, le client emet un GET,
            # et la route ne repond qu'au POST.
            code, accepte = vu.json("/api/bienvenue/accepter", json_corps={})
            j.ok("proposition acceptee", code == 200, json.dumps(accepte)[:110])

            # Les questions que le depot vient d'ouvrir sont DANS LE VOLET.
            code, page = vu.demander("/bienvenue", entetes={"Accept": "text/html"})
            du_depot = _identifiants(page)
            j.ok("la page s'ouvre sur la discussion",
                 _etape_ouverte(page) == "discussion", f"data-etape={_etape_ouverte(page)!r}")
            j.ok("les questions du depot s'affichent dans le volet, avec un champ",
                 (bool(du_depot) and 'data-agir="repondre"' in page)
                 or not accepte.get("questions"),
                 f"{len(du_depot)} question(s) pour {accepte.get('questions')} ouverte(s)")

        # ---------------------------------------------------- 4. discussion
        j.etape("4. Ce que ton CV ne dit pas — le modele demande")
        code, rendu = vu.json("/api/questions/suivantes", json_corps={}, delai=300)
        j.ok("le modele a pose des questions", code == 200 and rendu.get("questions"),
             f"{len(rendu.get('questions') or [])} question(s)")
        # Un tour est un tour (006) : la reponse le numerote, et `fin` ne dit
        # « assez de tours » que quand c'est le plafond qui a refuse.
        # Sans 006, `tour` vaut 0 et le second tour est refuse : c'est le
        # repli, pas un defaut du code — et c'est ici qu'il se lit.
        j.ok("c'est le premier tour, et le plafond n'a pas parle",
             rendu.get("tour") == 1 and not rendu.get("fin"),
             f"tour={rendu.get('tour')!r} fin={rendu.get('fin')!r}"
             + (" — tour 0 : la base n'a pas supabase/006_entretien.sql"
                if not rendu.get("tour") else ""))
        j.ok("chaque question dit pourquoi on la pose",
             all(q.get("pourquoi") for q in (rendu.get("questions") or [])))
        for q in (rendu.get("questions") or [])[:3]:
            j.dire("· " + str(q.get("texte"))[:96])
            if q.get("pourquoi"):
                j.dire("  pourquoi : " + str(q["pourquoi"])[:88])
        j.ok("aucune ne contient d'affirmation",
             all(set(q) <= {"texte", "sujet", "pourquoi", "exemple"}
                 for q in (rendu.get("questions") or [])),
             "le schema n'offre aucun champ pour affirmer")

        code, page = vu.demander("/profil", entetes={"Accept": "text/html"})
        ouvertes = _identifiants(page)
        j.ok("elles s'affichent sur Profil, avec un champ pour repondre",
             bool(ouvertes) and 'data-agir="repondre"' in page,
             f"{len(ouvertes)} question(s)")
        code, page = vu.demander("/bienvenue", entetes={"Accept": "text/html"})
        dans_le_volet = _identifiants(page)
        j.ok("et dans le volet Discussion du parcours, avec leur pourquoi",
             bool(dans_le_volet) and 'data-agir="repondre"' in page
             and 'class="demande__pourquoi"' in page,
             f"{len(dans_le_volet)} question(s) sur /bienvenue")

        if ouvertes:
            honnete = ("Chez Concilium j'ai construit le pipeline de reporting mensuel : "
                       "il faisait passer la production du bilan de trois jours a quatre "
                       "heures, sur environ 200 dossiers par mois, et je l'ai maintenu "
                       "seul pendant huit mois.")
            code, _ = vu.json("/api/questions/repondre",
                              json_corps={"id": ouvertes[0], "texte": honnete})
            j.ok("une reponse etayee est acceptee", code == 200, str(code))

            if len(ouvertes) > 1:
                invente = ("Je suis expert Kubernetes et j'administre des clusters en "
                           "production depuis cinq ans.")
                vu.json("/api/questions/repondre",
                        json_corps={"id": ouvertes[1], "texte": invente})
                j.dire("une seconde reponse, volontairement hors sujet, est donnee aussi")

            j.etape("5. Le rangement — ce qui n'est pas prouve n'entre pas")
            code, verse = vu.json("/api/questions/verser", json_corps={}, delai=400)
            j.ok("rangement effectue", code == 200, str(code))
            # `ajoutes` est une liste : ce qui est entre, avec sa citation.
            ajoutes = verse.get("ajoutes") or []
            j.ok("le rangement dit CE qui est entre, avec la citation",
                 isinstance(ajoutes, list) and all(a.get("citation") for a in ajoutes),
                 f"{verse.get('combien')} element(s)")
            for a in ajoutes[:3]:
                j.dire(f"entre   : {a.get('ou')} — {str(a.get('valeur'))[:60]} "
                       f"« {str(a.get('citation'))[:50]} »")
            for x in (verse.get("non_etayes") or [])[:3]:
                j.dire(f"refuse  : {str(x.get('valeur'))[:50]} — {x.get('motif')} "
                       f"[repere {x.get('repere')!r}]")
            for x in (verse.get("relances") or [])[:2]:
                j.dire("relance : " + str(x.get("texte"))[:90])
            for x in (verse.get("signale") or [])[:2]:
                j.dire("signale : " + str(x)[:96])

            profil = _profil(service, intrus)
            realisations = [r for e in (profil.get("experience") or {}).values()
                            for r in (e.get("realisations") or [])]
            j.ok("la reponse etayee est dans le profil",
                 any("reporting" in r.lower() or "bilan" in r.lower()
                     for r in realisations),
                 f"{len(realisations)} realisation(s)")
            j.ok("aucun employeur invente",
                 all(len(str(e.get("employeur") or "")) > 2
                     for e in (profil.get("experience") or {}).values()))

        # -------------------------------------------------------- 6. cible
        j.etape("6. Ou tu veux aller")
        code, etat = vu.json("/api/bienvenue/cible", json_corps={
            "role": "Forward Deployed Engineer", "horizon": "deux ans",
            "lieu": "Ile-de-France",
            "titres": ["forward deployed engineer", "solutions engineer"]})
        j.ok("cible posee, parcours termine",
             code == 200 and etat.get("etape") == "fini", str(etat.get("etape")))
        cible = (_ligne(service, intrus) or {}).get("cible") or {}
        j.ok("les poids totalisent 100",
             sum(c.get("poids", 0) for c in cible.get("criteres") or []) == 100)

        # ------------------------------------------------- 7. tableau de bord
        j.etape("7. Le tableau de bord s'ouvre")
        for chemin in ("/accueil", "/trouver", "/suivre", "/reglages", "/profil"):
            code, page = vu.demander(chemin, entetes={"Accept": "text/html"})
            j.ok(f"{chemin:<10} repond 200", code == 200, str(code))
        code, page = vu.demander("/accueil", entetes={"Accept": "text/html"})
        j.ok("la visite guidee se declenche", "/static/visite.js" in page)
        j.ok("le profil a sa porte dans l'en-tete", 'href="/profil"' in page)
        vu.json("/api/bienvenue/visite", json_corps={})
        code, page = vu.demander("/accueil", entetes={"Accept": "text/html"})
        j.ok("elle ne se remontre pas", "/static/visite.js" not in page)

        # --------------------------------------------------- 8. generation
        j.etape("8. Un CV, sur une vraie offre")
        code, mis = vu.json("/api/generer", json_corps={
            "texte": OFFRE, "url": "https://exemple.invalid/notion-fde",
            "titre": "Notion — Forward Deployed Engineer"})
        j.ok("mise en file", code == 200, json.dumps(mis)[:90])

        etat = attendre(vu, "/api/file",
                        lambda e: not e.get("actif") and not e.get("en_file"),
                        j, "generation", plafond=900)
        recents = etat.get("recents") or []
        reussite = next((r for r in recents if r.get("ok") and r.get("note")), None)
        j.ok("le CV est genere", reussite is not None,
             (recents[0].get("erreur") if recents and not recents[0].get("ok") else ""))
        if reussite:
            j.dire(f"{reussite.get('entreprise')} — {reussite.get('intitule')} : "
                   f"{reussite.get('note')}/100")

        lignes = service.table("candidature").select(
            "id, entreprise, match_note, trajectoire_note, document_cle, pages"
        ).eq("utilisateur", intrus).execute().data
        j.ok("la candidature est en base", len(lignes) == 1, f"{len(lignes)} ligne(s)")
        if lignes:
            l = lignes[0]
            j.ok("elle porte ses deux notes",
                 l["match_note"] is not None and l["trajectoire_note"] is not None,
                 f"match {l['match_note']} / trajectoire {l['trajectoire_note']}")
            j.ok("le document est sous le prefixe du locataire",
                 str(l["document_cle"] or "").startswith(intrus + "/"),
                 str(l["document_cle"]))
            octets = service.storage.from_("documents").download(l["document_cle"])
            j.ok("c'est un PDF, et il pese quelque chose",
                 octets[:4] == b"%PDF" and len(octets) > 20000,
                 f"{len(octets)} octets, {l['pages']} page(s)")

            code, page = vu.demander(f"/fichier?cle={l['id']}")
            j.ok("il se telecharge depuis l'interface", code == 200, str(code))

        # ------------------------------- 9. les questions nees de la generation
        j.etape("9. Ce que la generation a releve")
        nees = service.table("question").select("texte, genre, sujet").eq(
            "utilisateur", intrus).eq("sujet", "generation").execute().data
        j.ok("la generation a ouvert des questions", bool(nees), f"{len(nees)}")
        for q in nees[:2]:
            j.dire("· " + str(q["texte"])[:96])
        code, page = vu.demander("/profil", entetes={"Accept": "text/html"})
        j.ok("elles s'affichent sur Profil", all(str(q["texte"])[:40] in page
                                                 for q in nees[:1]) if nees else True)
        j.ok("le compteur de l'en-tete les compte",
             'class="compte-actuel__attente' in page)

        # ------------------------------------------------------ le verdict
        duree = int(time.time() - j.debut)
        print("\n  " + "-" * 66)
        if j.echecs:
            print(f"  {j.echecs} point(s) a regarder — {duree}s")
        else:
            print(f"  Le parcours tient de bout en bout, d'un compte vide a un CV. {duree}s")
        return 1 if j.echecs else 0

    finally:
        if intrus and not args.garder:
            service.auth.admin.delete_user(intrus)
            shutil.rmtree(espace.racine(intrus), ignore_errors=True)
            print(f"  compte d'essai efface : {intrus[:8]} (base et disque)")
        elif intrus:
            print(f"\n  compte garde : {courriel}")
            print(f"  mot de passe : {motdepasse}")
        base.fermer(service)


def _identifiants(page: str) -> list[str]:
    """Les identifiants de question presents dans la page."""
    import re

    return re.findall(r'data-question="([0-9a-f-]{36})"', page)


def _etape_ouverte(page: str) -> str:
    """L'etape que le parcours ouvre : celle de `#parcours`, pas d'un volet."""
    import re

    trouve = re.search(r'id="parcours"\s+data-etape="([a-z]+)"', page)
    return trouve.group(1) if trouve else ""


def _ligne(service, utilisateur: str) -> dict:
    lignes = service.table("profil").select("*").eq(
        "utilisateur", utilisateur).limit(1).execute().data
    return dict(lignes[0]) if lignes else {}


def _profil(service, utilisateur: str) -> dict:
    return (_ligne(service, utilisateur).get("contenu") or {})


if __name__ == "__main__":
    raise SystemExit(main())
