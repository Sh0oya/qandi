"""L'application isole-t-elle vraiment, une fois branchee ?

`verifier_isolation.py` interroge la BASE directement : il prouve que le RLS
refuse. Celui-ci passe par l'APPLICATION, en HTTP, comme un navigateur — parce
que c'est la que les fuites vivent reellement. Une base parfaitement isolee ne
protege de rien si le serveur interroge tout le monde avec la cle de service, ou
si un ecran affiche un etat garde en memoire.

    python supabase/verifier_application.py --port 8791

Il cree un locataire jetable, entre dans l'application avec, regarde ce qu'il
voit, et l'efface. Rien n'est ecrit dans les donnees de personne.

CE QU'IL PROUVE EN PLUS DEPUIS 004 ET LA SUPPRESSION DE COMPTE. Apres
`POST /entrer`, la cle de service voit UNE ligne `session` pour l'uid ; apres
`POST /sortir`, zero — c'est la preuve que 004 est appliquee et que la
revocation est immediate. Et le nettoyage n'est plus un `delete_user` a la
main : il depose un objet sous `<uid>/`, passe par `POST /api/compte/supprimer`
comme le ferait la page Reglages, puis verifie avec la cle de service que le
bucket est vide, que GoTrue ne connait plus l'uid et que `donnees/<uid>/` a
disparu. `delete_user` + `rmtree` restent en dernier recours si la route
echoue, pour ne jamais laisser un compte jetable derriere soi.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
import uuid
from http.cookiejar import CookieJar
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

from cvgen.adapters import base                # noqa: E402
from cvgen.settings import load_config         # noqa: E402


class Navigateur:
    """Un client HTTP qui garde ses cookies, comme un vrai."""

    def __init__(self, racine: str) -> None:
        self.racine = racine.rstrip("/")
        self.pot = CookieJar()
        self.ouvreur = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.pot),
            _SansRedirection())

    def demander(self, chemin: str, donnees=None, entetes=None, json_corps=None):
        url = self.racine + chemin
        corps = None
        entetes = dict(entetes or {})
        if json_corps is not None:
            corps = json.dumps(json_corps).encode("utf-8")
            entetes["Content-Type"] = "application/json"
        elif donnees is not None:
            corps = urllib.parse.urlencode(donnees).encode("utf-8")
            entetes["Content-Type"] = "application/x-www-form-urlencoded"
        requete = urllib.request.Request(url, data=corps, headers=entetes)
        try:
            with self.ouvreur.open(requete, timeout=30) as reponse:
                return reponse.status, reponse.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace")


class _SansRedirection(urllib.request.HTTPRedirectHandler):
    """On veut VOIR la redirection, pas la suivre : c'est elle qu'on verifie."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

    def http_error_303(self, req, fp, code, msg, headers):
        return fp


def main() -> int:
    parseur = argparse.ArgumentParser(description=__doc__)
    parseur.add_argument("--port", type=int, default=8765)
    args = parseur.parse_args()
    racine = f"http://127.0.0.1:{args.port}"

    # LE SERVEUR D'ABORD, LE COMPTE JETABLE ENSUITE. Sans lui, le script creait
    # le compte, tombait sur « connexion refusee » a la premiere requete, et
    # finissait sur une trace de vingt lignes apres avoir efface le compte en
    # dernier recours. La cause tenait en une phrase.
    try:
        urllib.request.urlopen(racine + "/entrer", timeout=5).close()
    except (urllib.error.URLError, OSError) as exc:
        print(f"\n  aucun serveur ne repond sur {racine} ({getattr(exc, 'reason', exc)}).\n"
              f"  Lance-le d'abord :  CVGEN_PORT={args.port} python -m cvgen serve\n")
        return 2

    config = load_config()
    service = base.service(config)

    courriel = f"essai-appli-{uuid.uuid4().hex[:10]}@exemple.invalid"
    motdepasse = uuid.uuid4().hex + "Aa1!"
    intrus = None
    echecs = 0

    def verifier(quoi: str, condition: bool, detail: str = "") -> None:
        nonlocal echecs
        if condition:
            print(f"    ok   {quoi}" + (f"   ({detail})" if detail else ""))
        else:
            echecs += 1
            print(f"    !!   {quoi}   {detail}")

    try:
        total = service.table("candidature").select("id", count="exact").execute().count
        print(f"\n  la base contient {total} candidature(s), toutes a quelqu'un d'autre\n")

        cree = service.auth.admin.create_user({
            "email": courriel, "password": motdepasse, "email_confirm": True})
        intrus = cree.user.id
        print(f"  locataire jetable : {intrus[:8]}…\n")

        print("  Avant d'entrer, l'application ne doit rien laisser voir :")
        anonyme = Navigateur(racine)
        for chemin in ("/suivre", "/accueil", "/trouver", "/reglages", "/profil"):
            code, corps = anonyme.demander(chemin, entetes={"Accept": "text/html"})
            verifier(f"{chemin:<10} sans session", code in (303, 401), f"{code}")
        code, corps = anonyme.demander("/api/etat")
        verifier("/api/etat  rend du JSON, pas une page", code == 401 and "detail" in corps)

        print("\n  Il entre avec son propre compte :")
        vu = Navigateur(racine)
        code, corps = vu.demander("/entrer", donnees={"courriel": courriel,
                                                      "motdepasse": motdepasse})
        verifier("la connexion aboutit", code == 303, f"{code}")
        biscuits = [c.name for c in vu.pot]
        verifier("un cookie de session est pose", "qandi_session" in biscuits, str(biscuits))

        # LA TABLE DES SESSIONS, VUE PAR LA CLE DE SERVICE. Une ligne, pas
        # zero (004 absente : le serveur tourne en memoire) et pas deux.
        lignes = service.table("session").select("empreinte").eq(
            "utilisateur", intrus).execute().data
        verifier("une ligne `session` existe pour lui (004 appliquee)",
                 len(lignes) == 1, f"{len(lignes)} ligne(s)")

        code, corps = vu.demander("/api/etat")
        verifier("/api/etat repond une fois connecte", code == 200, f"{code}")
        comptes = json.loads(corps)["comptes"] if code == 200 else {}
        verifier("il voit ZERO candidature", comptes.get("total") == 0,
                 f"il en voit {comptes.get('total')} sur les {total} de la base")

        print("\n  Le tableau de bord est ferme tant que le parcours n'est pas fait :")
        for chemin in ("/accueil", "/trouver", "/suivre"):
            code, corps = vu.demander(chemin, entetes={"Accept": "text/html"})
            verifier(f"{chemin:<10} renvoie au parcours", code == 303, f"{code}")
        for chemin in ("/reglages", "/profil", "/bienvenue"):
            code, corps = vu.demander(chemin, entetes={"Accept": "text/html"})
            verifier(f"{chemin:<10} reste atteignable", code == 200, f"{code}")

        print("\n  Il fait son parcours, en sautant tout ce qui se saute :")
        code, corps = vu.demander("/api/bienvenue/identite",
                                  json_corps={"nom": "Locataire d'essai"})
        verifier("identite posee", code == 200, corps[:90])
        code, _ = vu.demander("/api/bienvenue/etape", json_corps={"etape": "cible"})
        verifier("etapes intermediaires sautees", code == 200)
        code, corps = vu.demander("/api/bienvenue/cible",
                                  json_corps={"role": "Poste vise"})
        verifier("cible posee, parcours fini", code == 200 and '"fini"' in corps,
                 corps[:90])

        print("\n  Les ecrans repondent, et sont vides :")
        for chemin in ("/accueil", "/trouver", "/suivre", "/reglages", "/profil"):
            code, corps = vu.demander(chemin, entetes={"Accept": "text/html"})
            verifier(f"{chemin:<10} repond 200", code == 200, f"{code}")
            if code == 200:
                verifier(f"{chemin:<10} ne montre aucune entreprise connue",
                         not _fuite(corps, service))

        print("\n  La cle d'extension ne sert qu'a lui :")
        # `json_corps={}` et pas seulement des en-tetes : sans corps, le client
        # emet un GET, et la route ne repond qu'au POST.
        code, corps = vu.demander("/api/extension/cle", json_corps={},
                                  entetes={"Sec-Fetch-Site": "same-origin"})
        verifier("emise", code == 200 and '"cle"' in corps, corps[:90])
        if code == 200:
            import json as _json
            cle = _json.loads(corps)["cle"]
            profils = service.table("profil").select(
                "utilisateur, cle_extension_empreinte").not_.is_(
                "cle_extension_empreinte", "null").execute().data
            verifier("la base n'en garde que l'empreinte",
                     all(cle not in str(p) for p in profils))
            verifier("elle resout vers SON proprietaire et lui seul",
                     sum(1 for p in profils
                         if str(p["utilisateur"]) == intrus) == 1)

        print("\n  Il ne peut pas agir sur les candidatures d'un autre :")
        victime = service.table("candidature").select("id").limit(1).execute().data
        if victime:
            cible = victime[0]["id"]
            code, corps = vu.demander("/api/etape",
                                      json_corps={"cles": [cible], "etape": "offre"})
            change = json.loads(corps).get("changed") if code == 200 else None
            verifier("deplacer la carte d'un autre ne change rien", change == 0,
                     f"code {code}, changed={change}")

            code, corps = vu.demander(f"/debrief/{cible}", entetes={"Accept": "text/html"})
            # 404 quelle que soit la raison : le RLS ne rend rien, donc la
            # reponse est identique a celle d'un identifiant inexistant.
            # Distinguer les deux dirait « cet identifiant existe, mais pas chez
            # toi » — ce qui est deja une information de trop.
            verifier("le debrief d'un autre rend 404", code == 404, f"{code}")

            code, corps = vu.demander(f"/fichier?cle={cible}")
            verifier("le document d'un autre rend 404", code == 404, f"{code}")

        print("\n  Le profil se cree tout seul a la premiere requete authentifiee :")
        sien = service.table("profil").select("utilisateur").eq(
            "utilisateur", intrus).execute().data
        verifier("une ligne de profil existe", len(sien) == 1,
                 "c'est ce que 001_socle.sql confie au serveur faute de trigger")

        print("\n  La sortie revoque la session, partout :")
        code, _ = vu.demander("/sortir", donnees={})
        verifier("/sortir repond", code == 303, f"{code}")
        lignes = service.table("session").select("empreinte").eq(
            "utilisateur", intrus).execute().data
        verifier("zero ligne `session` apres la sortie", len(lignes) == 0,
                 f"{len(lignes)} ligne(s)")
        code, _ = vu.demander("/api/etat")
        verifier("et le cookie ne vaut plus rien", code == 401, f"{code}")

    finally:
        if intrus:
            try:
                efface = _supprimer_par_l_application(racine, service, intrus, courriel,
                                                      motdepasse, verifier)
            except Exception as exc:                            # noqa: BLE001 — le repli suit
                efface = False
                print(f"    !!   la route de suppression a leve : {type(exc).__name__} {exc}")
            if not efface:
                # DERNIER RECOURS. La route a echoue (serveur arrete, 004 ou
                # 005 absente, mot de passe refuse) : on ne laisse pas un
                # compte jetable derriere soi, ni son repertoire — c'etait
                # exactement le trou que la suppression de compte a ferme.
                import shutil

                from cvgen.app import espace

                service.auth.admin.delete_user(intrus)
                shutil.rmtree(espace.racine(intrus), ignore_errors=True)
                print(f"\n  locataire jetable efface EN DERNIER RECOURS : {intrus[:8]}… "
                      "(delete_user + rmtree, la route n'a pas repondu)")
        base.fermer(service)

    # LE BILAN VIENT APRES LE NETTOYAGE, PARCE QUE LE NETTOYAGE EST UN TEST.
    # Il etait dans le `try` : `return 1 if echecs else 0` etait evalue AVANT
    # que `_supprimer_par_l_application` n'incremente `echecs`, et le script
    # affichait des « !! » en sortant avec le code 0.
    print("\n  " + ("DES FUITES ONT ETE TROUVEES" if echecs
                    else "Aucune fuite. L'application isole ce que la base isole."))
    return 1 if echecs else 0


def _supprimer_par_l_application(racine: str, service, intrus: str, courriel: str,
                                 motdepasse: str, verifier) -> bool:
    """Le nettoyage EST le test de la suppression de compte.

    Un objet est depose sous `<uid>/` avec la cle de service (le bucket doit
    avoir quelque chose a vider), puis la route fait ce que la page Reglages
    ferait : mot de passe retape, `Sec-Fetch-Site: same-origin`. Ensuite, la
    cle de service verifie ce que la route affirme — c'est elle qui voit tout,
    donc elle seule peut dire « il ne reste rien ».
    """
    from cvgen.app import espace

    print("\n  Il supprime son compte, par la route :")
    cle = f"{intrus}/essai-suppression.pdf"
    try:
        service.storage.from_("documents").upload(
            cle, b"%PDF-1.4 essai", {"content-type": "application/pdf", "upsert": "true"})
        depose = True
    except Exception as exc:                                    # noqa: BLE001
        depose = False
        verifier("un objet est depose sous <uid>/", False, f"{type(exc).__name__} : {exc}")
    if depose:
        noms = [e.get("name") for e in service.storage.from_("documents").list(f"{intrus}/")]
        verifier("la liste rend des noms RELATIFS au prefixe",
                 noms == ["essai-suppression.pdf"], str(noms))

    vu = Navigateur(racine)
    code, _ = vu.demander("/entrer", donnees={"courriel": courriel, "motdepasse": motdepasse})
    if code != 303:
        verifier("il rentre pour supprimer", False, f"{code}")
        return False
    code, corps = vu.demander("/api/compte/supprimer", json_corps={"motdepasse": "faux"},
                              entetes={"Sec-Fetch-Site": "same-origin"})
    verifier("un mot de passe faux est refuse, 403", code == 403, f"{code} {corps[:80]}")
    code, corps = vu.demander("/api/compte/supprimer", json_corps={"motdepasse": motdepasse})
    verifier("sans Sec-Fetch-Site, refuse, 403", code == 403, f"{code} {corps[:80]}")
    code, corps = vu.demander("/api/compte/supprimer", json_corps={"motdepasse": motdepasse},
                              entetes={"Sec-Fetch-Site": "same-origin"})
    # Le corps se PARSE, il ne se cherche pas : JSONResponse serialise compact
    # (`{"supprime":true,...}`, sans espace), et une sous-chaine avec l'espace
    # disait « !! » sur une suppression qui avait reussi.
    try:
        bilan = json.loads(corps) if code == 200 else {}
    except ValueError:
        bilan = {}
    verifier("la suppression aboutit", code == 200 and bilan.get("supprime") is True,
             f"{code} {corps[:120]}")
    if code != 200:
        return False
    verifier("le disque est parti selon la route", bilan.get("disque") is True, corps[:120])

    reste = service.storage.from_("documents").list(f"{intrus}/", {"limit": 1})
    verifier("la cle de service ne voit plus rien sous <uid>/", reste == [], str(reste)[:80])
    try:
        service.auth.admin.get_user_by_id(intrus)
        verifier("GoTrue ne connait plus l'uid", False, "get_user_by_id a repondu")
    except Exception as exc:                                    # noqa: BLE001 — c'est le succes
        verifier("GoTrue ne connait plus l'uid", True, type(exc).__name__)
    lignes = service.table("session").select("empreinte").eq("utilisateur", intrus).execute().data
    verifier("zero ligne `session` (cascade 004)", len(lignes) == 0, f"{len(lignes)}")
    verifier("donnees/<uid>/ n'existe plus", not espace.racine(intrus).exists())
    code, _ = vu.demander("/api/etat")
    verifier("le cookie de la session supprimee ne vaut plus rien", code == 401, f"{code}")
    print(f"\n  locataire jetable efface par la route : {intrus[:8]}…")
    return True


def _fuite(page: str, service) -> bool:
    """Un nom d'entreprise d'un autre locataire apparait-il dans la page ?"""
    noms = {str(l.get("entreprise") or "").strip()
            for l in service.table("candidature").select("entreprise").limit(200)
            .execute().data}
    return any(nom and len(nom) > 3 and nom in page for nom in noms)


if __name__ == "__main__":
    raise SystemExit(main())
