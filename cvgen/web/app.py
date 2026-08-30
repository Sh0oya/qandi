"""L'interface de Qandi, en FastAPI et Jinja2.

Elle remplace `server.py` et sa chaine de `if route ==`, et `ui.py` et sa chaine
HTML de 1435 lignes. Les deux anciens modules restent en place le temps que
celui-ci soit prouve : ils ecoutent sur des ports differents et lisent les memes
donnees, on peut comparer avant de basculer.

Ce module ne contient aucune logique metier. Il appelle `cvgen.app` exactement
comme l'ancien serveur le faisait — c'est ce que le travail d'architecture a
rendu possible : changer de mecanisme de livraison sans toucher au reste.

L'architecture d'information passe de sept onglets a quatre :

    Accueil . Trouver . Suivre . Reglages

« Veille » et « Nouvelle offre » fusionnent dans Trouver — trois portes vers la
meme chose, faire entrer une offre. « Postule » disparait dans Suivre : une offre
avec un CV existait en double, dans deux onglets, avec deux cartes et deux jeux
d'actions. « File » devient un bandeau d'en-tete, parce que c'est un etat et non
une destination — et l'application ne change plus d'onglet toute seule.
"""
from __future__ import annotations

import secrets
import tempfile
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import (Cookie, Depends, FastAPI, File, Header, HTTPException, Query,
                     Request, UploadFile)
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse,
                               RedirectResponse)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from cvgen.app import applications as apps
from cvgen.app import depot
from cvgen.app import ingest
from cvgen.app import tracking as suivi
from cvgen.app import watch as veille
from cvgen.settings import load_config
from cvgen.web.file import demarrer_le_worker, file

ICI = Path(__file__).resolve().parent
COOKIE = "qandi_token"
ENTETE = "X-Qandi-Jeton"

# La page que voit un navigateur arrive sans jeton. Ecrite en dur et sans
# dependance : elle doit s'afficher meme si les gabarits ou le statique sont
# casses, puisque c'est justement la page des cas ou quelque chose ne va pas.
REFUS_HTML = """<!doctype html><html lang=fr><meta charset=utf-8>
<title>Qandi</title>
<style>
 body{margin:0;min-height:100vh;display:grid;place-items:center;
      background:#f4f0e2;color:#2f322a;
      font:400 16px/1.6 'Hanken Grotesk','Segoe UI',system-ui,sans-serif}
 main{max-width:34rem;padding:2rem}
 p.marque{font:700 12px/1 sans-serif;letter-spacing:.18em;text-transform:uppercase;
      color:rgba(47,50,42,.70);margin:0 0 1rem}
 p.marque i{font-style:normal;color:#456135}
 h1{font:400 2rem/1.15 Newsreader,Georgia,serif;margin:0 0 .75rem}
 p{margin:0 0 1rem;color:rgba(47,50,42,.70)}
 code{font:400 .85em ui-monospace,Consolas,monospace;background:#ece7d5;
      padding:.15em .45em;border-radius:6px;color:#2f322a}
</style>
<main>
 <p class=marque>Qand<i>i</i></p>
 <h1>Cette page demande une clé</h1>
 <p>Qandi n'accepte que les requêtes portant sa clé. Elle s'affiche au démarrage
 du serveur, dans la fenêtre où tu as lancé <code>cvgen.bat</code>, et se
 retrouve avec <code>python -m cvgen token</code>.</p>
 <p>Elle n'est volontairement pas remise dans ce lien : elle finirait dans
 l'historique du navigateur à chaque navigation.</p>
</main>"""

# Au-dela de ce delai, une candidature postulee remonte dans « A faire ». Le
# seuil vivait en dur dans le JavaScript de l'ancienne interface, sans reglage.
JOURS_RELANCE = 10

# Un CV avec photo depasse regulierement 4 Mo, la borne de l'ancien serveur. 12 Mo
# laisse passer un scan genereux sans laisser uvicorn mettre en tampon n'importe quoi.
MAX_DEPOT = 12 * 1024 * 1024

LIBELLE = {
    apps.SPOTTED: "Repérée",
    apps.APPLIED: "Postulée",
    apps.INTERVIEW: "Entretien",
    apps.OFFER: "Offre",
    apps.REJECTED: "Refusée",
}

# Le tag rond : la source en pastille. Neutre, parce qu'une source n'est pas un
# etat et n'a donc pas a porter une des quatre teintes.
PASTILLE = {
    "france-travail": ("FT", "France Travail"), "francetravail": ("FT", "France Travail"),
    "greenhouse": ("GH", "Greenhouse"), "lever": ("LV", "Lever"), "ashby": ("AS", "Ashby"),
    "linkedin": ("LI", "LinkedIn, avant le blocage"),
    "genere": ("✎", "Collée à la main"), "colle": ("✎", "Collée à la main"),
}


def pastille(source: str) -> tuple[str, str]:
    s = (source or "").strip().lower()
    return PASTILLE.get(s, (s[:2].upper() or "?", source or "Source inconnue"))


def jour(iso: str) -> str:
    """Une date ISO en JJ.MM, ou un tiret cadratin si elle manque."""
    if not iso or len(iso) < 10:
        return "—"
    return f"{iso[8:10]}.{iso[5:7]}"


def _jours_depuis(iso: str) -> int | None:
    if not iso or len(iso) < 10:
        return None
    try:
        return (datetime.now() - datetime.fromisoformat(iso[:19])).days
    except ValueError:
        return None


config = load_config()


@asynccontextmanager
async def cycle(_: FastAPI):
    demarrer_le_worker(config)
    yield


app = FastAPI(title="Qandi", docs_url=None, redoc_url=None, lifespan=cycle)
app.mount("/static", StaticFiles(directory=ICI / "static"), name="static")

gabarits = Jinja2Templates(directory=str(ICI / "templates"))
gabarits.env.globals.update(libelle=LIBELLE, pastille=pastille, etapes=apps.BOARD_STAGES)
gabarits.env.filters["jour"] = jour


# --------------------------------------------------------------------- acces


def jeton_ok(
    token: str | None = Query(default=None),
    biscuit: str | None = Cookie(default=None, alias=COOKIE),
    entete: str | None = Header(default=None, alias=ENTETE),
) -> str:
    """Le jeton arrive par l'URL la premiere fois, puis par un cookie.

    L'ancienne interface le remettait dans chaque lien, ce qui le faisait
    apparaitre dans l'historique du navigateur a chaque navigation.

    LA TROISIEME SOURCE EXISTE POUR L'EXTENSION, ET ELLE N'EST PAS UN CONFORT.
    Le cookie est pose en samesite="lax" : le navigateur ne l'envoie pas sur une
    requete POST venue d'une autre origine, et une extension emet depuis
    chrome-extension://<id>. Le paramètre d'URL marcherait, mais il ecrit le
    secret dans les journaux du serveur a chaque capture. Restait l'en-tete, que
    seul du code peut poser — un formulaire d'un site tiers ne le peut pas, ce
    qui en fait aussi la seule des trois voies qui ne soit pas exposee au CSRF.

    La comparaison passe par compare_digest : sur un secret compare avec !=, le
    temps de reponse fuit le nombre de caracteres devines.

    SUR DES OCTETS, ET PAS SUR DES CHAINES. compare_digest refuse un str
    contenant du non-ASCII et leve TypeError. Comme la valeur comparee vient de
    la requete, `?token=é` faisait sortir un TypeError de la dependance, donc un
    500 la ou un 401 etait du — et n'importe quelle page tierce pouvait le
    declencher en boucle par une simple navigation. Pire, le code de statut
    devenait un oracle : 500 disait « non ASCII », 401 disait « ASCII mais
    faux », ce qui rendait a l'attaquant l'information que la comparaison en
    temps constant venait de lui refuser.
    """
    fourni = token or biscuit or entete
    if not config.token or not fourni:
        raise HTTPException(status_code=401, detail="jeton invalide")
    attendu = config.token.encode("utf-8", "surrogatepass")
    recu = fourni.encode("utf-8", "surrogatepass")
    if not secrets.compare_digest(recu, attendu):
        raise HTTPException(status_code=401, detail="jeton invalide")
    return config.token


@app.exception_handler(401)
def refus_lisible(request: Request, exc: HTTPException):
    """Un navigateur qui arrive sans jeton doit lire une phrase, pas du JSON.

    L'ancien serveur avait une page pour ca ; elle a disparu dans la bascule, et
    les trois boutons « Ouvrir Qandi » de l'extension tombaient donc sur
    {"detail":"jeton invalide"} affiche brut. Le jeton n'est pas remis dans le
    lien : il s'affiche au demarrage du serveur, c'est la qu'on va le chercher.
    """
    if "text/html" not in (request.headers.get("accept") or ""):
        return JSONResponse({"detail": exc.detail}, status_code=401)
    return HTMLResponse(REFUS_HTML, status_code=401)


def page(request: Request, gabarit: str, **contexte):
    contexte.setdefault("comptes", suivi.counts())
    reponse = gabarits.TemplateResponse(request, gabarit, contexte)
    reponse.set_cookie(COOKIE, config.token, httponly=True, samesite="lax")
    return reponse


# --------------------------------------------------------------------- pages


@app.get("/")
def racine(jeton: str = Depends(jeton_ok)):
    return RedirectResponse(url="/suivre", status_code=307)


@app.get("/accueil")
def accueil(request: Request, jeton: str = Depends(jeton_ok)):
    entrees = suivi.load_entries()
    comptes = suivi.counts()

    sans_reponse = [e for e in entrees if e.stage == apps.APPLIED
                    and (_jours_depuis(e.stage_at) or 0) > JOURS_RELANCE]
    a_evaluer = [e for e in entrees if e.stage == apps.SPOTTED
                 and not e.has_document and e.score is None]

    # « Une liste de zeros n'est pas une liste de taches » : on ne garde que ce
    # qui attend vraiment une decision.
    a_faire = [
        {"nombre": comptes["a_envoyer"], "titre": "CV prêts, pas encore envoyés",
         "detail": "Le PDF existe, la carte est encore dans Repérée.",
         "action": "Les voir", "href": "/suivre", "teinte": "avocat"},
        {"nombre": len(sans_reponse), "titre": "Candidatures sans réponse",
         "detail": f"Postulées il y a plus de {JOURS_RELANCE} jours. "
                   f"Le seuil se règle dans Réglages.",
         "action": "Relancer", "href": "/suivre", "teinte": "moutarde"},
        {"nombre": len(a_evaluer), "titre": "Pistes pas encore évaluées",
         "detail": "Quatre-vingts secondes chacune, en fond. Tu peux trier avant la fin.",
         "action": "Évaluer", "href": "/trouver", "teinte": "turquoise"},
    ]
    a_faire = [t for t in a_faire if t["nombre"] > 0]

    plafond = max(1, comptes["reperee"], comptes["postulee"],
                  comptes["entretien"], comptes["offre"])
    entonnoir = [
        {"libelle": LIBELLE[e], "valeur": comptes[e],
         "largeur": round(100 * comptes[e] / plafond), "teinte": t}
        for e, t in [(apps.SPOTTED, "pale"), (apps.APPLIED, "mi"),
                     (apps.INTERVIEW, "plein"), (apps.OFFER, "plein")]
    ]

    instant = file.instantane()
    activite = []
    if instant["actif"]:
        activite.append({"teinte": "moutarde",
                         "texte": instant["actif"]["libelle"],
                         "quand": "en cours · " + instant["actif"]["ecoule"]})
    for r in instant["recents"]:
        if r.get("ok"):
            # Un travail qui n'est pas une generation porte sa propre phrase : sans
            # elle, l'accueil affichait « None — None · None/100 ».
            activite.append({"teinte": "avocat",
                             "texte": r.get("resume")
                                      or f"{r.get('entreprise')} — {r.get('intitule')}",
                             "quand": r.get("detail")
                                      or f"{r.get('note')}/100 · {r['quand']}"})
        else:
            activite.append({"teinte": "terre",
                             "texte": f"{r.get('libelle')} — {r.get('erreur')}",
                             "quand": r["quand"]})

    dernier = apps.last_run()
    return page(request, "accueil.html", onglet="accueil", comptes=comptes,
                a_faire=a_faire, entonnoir=entonnoir, activite=activite,
                veille={"quand": jour(dernier), "lues": None,
                        "retenues": len(veille.load().get("offers", [])),
                        "ecartees": None} if dernier else None)


@app.get("/trouver")
def trouver(request: Request, jeton: str = Depends(jeton_ok)):
    donnees = veille.load()
    offres = []
    for o in donnees.get("offers", []):
        age = _jours_depuis(o.get("posted", ""))
        offres.append({
            "id": o.get("id"), "source": o.get("source", ""), "title": o.get("title", ""),
            "company": o.get("company", ""), "location": o.get("location", ""),
            "url": o.get("url", ""), "posted": o.get("posted", ""), "age_jours": age,
            "score": o.get("score"), "reasons": o.get("reasons") or [],
            "match": o.get("match_estimate"), "trajectoire": o.get("trajectory_estimate"),
            "verdict": o.get("verdict", ""), "apports": o.get("apports") or [],
            "impasses": o.get("impasses") or [],
            "evaluee": o.get("match_estimate") is not None,
        })
    offres.sort(key=lambda o: -(o["score"] or 0))

    return page(request, "trouver.html", onglet="trouver", offres=offres,
                restent_a_evaluer=sum(1 for o in offres if not o["evaluee"]),
                dernier_scan=jour(apps.last_run()),
                # Le filtre connait le motif de chaque ecart mais ne le conserve
                # pas encore : la liste reste vide tant que watch.judge ne le
                # remonte pas.
                ecartees=[])


@app.get("/suivre")
def suivre(request: Request, jeton: str = Depends(jeton_ok)):
    entrees = suivi.load_entries()
    colonnes = {e: [] for e in apps.BOARD_STAGES}
    refusees = []
    for entree in entrees:
        if entree.stage == apps.REJECTED:
            refusees.append(entree)
        elif entree.stage in colonnes:
            colonnes[entree.stage].append(entree)
    return page(request, "suivre.html", onglet="suivre", colonnes=colonnes,
                refusees=refusees, total=len(entrees))


@app.get("/debrief/{cle:path}")
def debrief(request: Request, cle: str, jeton: str = Depends(jeton_ok)):
    for e in suivi.load_entries():
        if e.key == cle:
            return page(request, "debrief.html", onglet="suivre", c=e)
    raise HTTPException(status_code=404, detail="candidature introuvable")


@app.get("/reglages")
def reglages(request: Request, jeton: str = Depends(jeton_ok)):
    reglage = veille.load_config()
    sante = [
        {"libelle": "Moteur", "valeur": f"{config.engine} · modèle {config.model}",
         "ok": True, "detail": ""},
        {"libelle": "Authentification", "valeur": "jeton présent" if config.token else "absent",
         "ok": bool(config.token), "detail": ""},
        {"libelle": "Profil", "valeur": "profile/profile.json",
         "ok": (Path("profile") / "profile.json").exists(),
         "detail": "Il porte ton nom et tes chiffres vérifiés ; il n’est jamais envoyé au dépôt."},
        {"libelle": "Serveur", "valeur": f"127.0.0.1:{config.port + 1}", "ok": True,
         "detail": "L’écoute est locale uniquement."},
        {"libelle": "Titres recherchés", "valeur": ", ".join(reglage.get("titres_recherches", [])[:4]) or "aucun",
         "ok": bool(reglage.get("titres_recherches")),
         "detail": "Ils dérivent les requêtes de la veille."},
    ]
    return page(request, "reglages.html", onglet="reglages", sante=sante,
                jeton_masque="•" * min(len(config.token), 32),
                extension={"dossier": "extension\\", "raccourci": "Ctrl+Shift+Y"},
                jours_relance=JOURS_RELANCE)


# ---------------------------------------------------------------------- api


class Deplacement(BaseModel):
    cles: list[str]
    etape: str


class Cles(BaseModel):
    cles: list[str]


class Lien(BaseModel):
    url: str


class Texte(BaseModel):
    texte: str
    url: str = ""
    # Le collage ne connait ni l'un ni l'autre ; l'extension connait les deux.
    # « titre » evite que la file s'affiche comme une liste d'URL, et
    # « provenance » dit par ou la page a ete lue (jsonld, selecteur, page) —
    # trois qualites de capture qui ne se valent pas.
    titre: str = ""
    provenance: str = ""


@app.post("/api/etape")
def deplacer(corps: Deplacement, jeton: str = Depends(jeton_ok)):
    if corps.etape not in apps.STAGES:
        raise HTTPException(status_code=400, detail=f"étape inconnue : {corps.etape}")
    return suivi.set_stage(corps.cles, corps.etape)


@app.post("/api/ecarter")
def ecarter(corps: Cles, jeton: str = Depends(jeton_ok)):
    """Ecarter n'est pas se faire refuser. L'ancien modele confondait les deux."""
    return suivi.archive(corps.cles)


@app.get("/api/etat")
def etat(jeton: str = Depends(jeton_ok)):
    return {"comptes": suivi.counts(), "file": file.instantane()}


@app.get("/api/file")
def etat_file(jeton: str = Depends(jeton_ok)):
    return file.instantane()


@app.post("/api/extension/cle")
def cle_extension(
    site: str | None = Header(default=None, alias="Sec-Fetch-Site"),
    jeton: str = Depends(jeton_ok),
):
    """Remet la cle a l'extension, depuis un onglet Qandi deja ouvert.

    Sans elle il n'existe aucun chemin : /reglages masque volontairement le
    jeton — cet onglet finit ouvert pendant un partage d'ecran — donc la seule
    facon de le donner a l'extension etait de le recopier depuis un terminal.

    LE POST NE SUFFIT PAS, ET SAMESITE NON PLUS. Un cookie ignore le port :
    qandi_token part vers TOUT serveur ecoutant sur 127.0.0.1, et samesite
    raisonne en SITE et non en origine — 127.0.0.1:3000 et 127.0.0.1:8766 sont
    le meme site. N'importe quelle page servie par un autre outil local (un
    serveur de developpement, un carnet de notes) pouvait donc poster ici avec
    le cookie attache. Sec-Fetch-Site vaut « same-origin » uniquement si
    l'origine coincide port compris ; le navigateur le pose lui-meme et une page
    ne peut pas le falsifier. Un client non navigateur ne l'envoie pas du tout,
    et n'a rien a faire ici.

    CE QUE CETTE ROUTE COUTE, ET QU'IL FAUDRA PAYER AU PASSAGE EN SAAS. Elle
    transforme un cookie httponly — qu'un script de la page ne peut pas lire —
    en une valeur que du JavaScript peut lire. C'est acceptable pour un serveur
    local mono-utilisateur, ou le jeton est deja affiche au demarrage. Ce ne le
    sera plus des qu'il y aura des comptes : il faudra alors delivrer une cle
    D'EXTENSION distincte, revocable seule, et non le jeton de session.
    """
    if site != "same-origin":
        raise HTTPException(status_code=403,
                            detail="cette clé ne se demande que depuis Qandi")
    return {"cle": config.token}


@app.post("/api/profil/deposer")
async def deposer_cv(
    fichier: UploadFile = File(...),
    jeton: str = Depends(jeton_ok),
):
    """Recoit un CV, en propose un profil. N'ecrit jamais le profil lui-meme.

    ASYNC, contrairement a toutes les autres routes de ce fichier : lire un
    televersement par morceaux demande d'attendre le reseau, et le faire dans une
    route synchrone immobiliserait un thread du pool pendant tout le transfert.

    LA BORNE EST A LA LECTURE, PAS SUR L'EN-TETE. L'ancien serveur refusait sur le
    Content-Length declare (server.py:302) : c'est bien, ca refuse avant de lire,
    mais un client qui ment sur l'en-tete passe a travers. On compte les octets
    reellement recus.
    """
    nom = Path(fichier.filename or "cv").name
    suffixe = Path(nom).suffix.lower()
    if suffixe not in (".pdf", ".docx", ".txt", ".md"):
        raise HTTPException(
            status_code=422,
            detail="formats acceptés : PDF, DOCX, TXT. L’ancien format .doc n’est pas lisible.")

    recu = bytearray()
    while morceau := await fichier.read(64 * 1024):
        recu.extend(morceau)
        if len(recu) > MAX_DEPOT:
            raise HTTPException(
                status_code=413,
                detail=f"ce fichier dépasse {MAX_DEPOT // (1024 * 1024)} Mo")
    if not recu:
        raise HTTPException(status_code=422, detail="ce fichier est vide")

    # Le fichier passe par le disque parce que pypdf et python-docx veulent un
    # chemin. Il est ecrit sous un nom que NOUS choisissons : celui du client ne
    # decide d'aucun chemin.
    with tempfile.TemporaryDirectory() as bac:
        chemin = Path(bac) / f"depot{suffixe}"
        chemin.write_bytes(bytes(recu))
        texte, souci = ingest.extract(chemin)
    if souci:
        raise HTTPException(status_code=422, detail=souci)

    ok, message = file.deposer(texte, nom)
    if not ok:
        raise HTTPException(status_code=409, detail=message)
    return {"message": message, "signes": len(texte)}


@app.get("/profil")
def profil(request: Request, jeton: str = Depends(jeton_ok)):
    """La derniere proposition, et rien de plus : elle attend d'etre acceptee."""
    dernier = depot.dernier()
    propose = (dernier or {}).get("propose") or {}
    # L'onglet reste « Réglages » : le profil vit sous lui, et
    # l'architecture a quatre onglets etait une decision, pas un hasard.
    return page(request, "profil.html", onglet="reglages",
                fichier=(dernier or {}).get("fichier", ""),
                propose=propose,
                non_etaye=propose.get("non_etaye") or [],
                questions=propose.get("a_confirmer") or [],
                illisible=propose.get("illisible") or [])


@app.post("/api/generer")
def generer(corps: Texte, jeton: str = Depends(jeton_ok)):
    """Le seuil de 200 caracteres n'etait dit nulle part et le bouton restait
    desactive sans expliquer pourquoi."""
    if len(corps.texte.strip()) < 200:
        manque = 200 - len(corps.texte.strip())
        raise HTTPException(status_code=422,
                            detail=f"il manque {manque} caractères sur les 200 nécessaires")
    ident = file.ajouter({"texte": corps.texte, "url": corps.url,
                          "titre": corps.titre or corps.url,
                          "provenance": corps.provenance})
    return {"id": ident, "en_file": file.instantane()["en_file"]}


@app.post("/api/veille/lancer")
def lancer(jeton: str = Depends(jeton_ok)):
    if not file.lancer_veille():
        raise HTTPException(status_code=409, detail="une veille tourne déjà")
    return {"lancee": True}


@app.post("/api/veille/evaluer")
def evaluer(jeton: str = Depends(jeton_ok)):
    ok, message = file.evaluer(config)
    if not ok:
        raise HTTPException(status_code=409, detail=message)
    return {"lancee": True, "message": message}


@app.post("/api/veille/ajouter")
def ajouter(corps: Lien, jeton: str = Depends(jeton_ok)):
    """LinkedIn est refuse AVANT tout appel reseau, et le refus donne le geste
    exact qui le remplace : le CV produit est identique."""
    try:
        offre = veille.add_from_url(corps.url)
    except (veille.ScoutError, ValueError) as exc:
        # Le refus porte le geste exact qui le remplace : il doit arriver a
        # l'utilisateur tel quel, pas se transformer en 500 opaque.
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # LE CORPS DISTANT NE REVIENT PAS AU CLIENT. as_dict() rend tout __dict__, dont
    # `description` : jusqu'a 40 000 caracteres de la page lue partaient dans cette
    # reponse. C'est ce qui faisait la difference entre une SSRF aveugle et une SSRF
    # reflechie — la seconde se lit depuis un navigateur. L'interface n'affiche que
    # le nom de l'entreprise ; elle n'a jamais eu besoin du reste.
    lu = offre.as_dict()
    return {"ajoutee": {c: lu.get(c) for c in ("id", "company", "title", "location", "url", "source")}}


class Offre(BaseModel):
    id: str


@app.post("/api/generer-offre")
def generer_offre(corps: Offre, jeton: str = Depends(jeton_ok)):
    """Rediger depuis une offre de la veille : la description est relue cote
    serveur a partir de son lien, l'interface n'a pas a la transporter."""
    trouvee = None
    for o in veille.load().get("offers", []):
        if str(o.get("id")) == corps.id:
            trouvee = o
            break
    if trouvee is None:
        raise HTTPException(status_code=404, detail="offre introuvable")

    connus = set(veille.Offer.__dataclass_fields__)
    offre = veille.Offer(**{k: v for k, v in trouvee.items() if k in connus})
    try:
        texte = veille.fetch_description(offre)
    except (veille.ScoutError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if len(texte.strip()) < 200:
        raise HTTPException(status_code=422,
                            detail="la description lue est trop courte, ouvre l’offre "
                                   "et colle son texte")
    ident = file.ajouter({"texte": texte, "url": offre.url,
                          "titre": f"{offre.company} — {offre.title}"})
    return {"id": ident, "en_file": file.instantane()["en_file"]}


@app.post("/api/veille/ecarter")
def ecarter_offre(corps: Cles, jeton: str = Depends(jeton_ok)):
    return veille.set_status(corps.cles, "ignore")


@app.get("/fichier")
def fichier(cle: str, jeton: str = Depends(jeton_ok)):
    """Le PDF d'une candidature.

    `resolve_pdf` porte trois verifications qui doivent survivre a toute
    reecriture : le chemin est resolu sous OUT_DIR, il finit par .pdf, et c'est
    un fichier. Le parametre vient d'une URL — sans elles, un '../..' donnerait
    a lire n'importe quel fichier de la machine.
    """
    chemin = suivi.resolve_pdf(cle)
    if chemin is None:
        raise HTTPException(status_code=404, detail="document introuvable")
    return FileResponse(chemin, media_type="application/pdf", filename=chemin.name)


# -------------------------------------------------------------------- lancer


def run(port: int | None = None) -> None:
    """Sur 127.0.0.1 uniquement, comme l'ancien serveur."""
    import uvicorn

    p = port or (config.port + 1)
    # flush : sans lui, la seule ligne qui donne la cle reste dans le tampon des
    # que la sortie n'est pas un terminal — un lancement par script ou par
    # service n'affiche alors rien, et la page de refus promet pourtant qu'elle
    # s'affiche au demarrage.
    print(f"  Qandi  ->  http://127.0.0.1:{p}/suivre?token={config.token}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=p, log_level="warning")


if __name__ == "__main__":
    run()
