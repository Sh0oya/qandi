"""L'interface de Qandi, en FastAPI et Jinja2.

Elle remplace `server.py` et sa chaine de `if route ==`, et `ui.py` et sa chaine
HTML de 1435 lignes. Les deux anciens modules restent en place et fonctionnels le
temps que celui-ci soit prouve : ils ecoutent sur des ports differents, on peut
comparer les deux cote a cote.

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

from pathlib import Path

from fastapi import Cookie, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from cvgen.app import applications as apps
from cvgen.app import tracking as suivi
from cvgen.settings import load_config

ICI = Path(__file__).resolve().parent
COOKIE = "qandi_token"

# Les libelles stockes sont sans accent (ce sont des cles). Ceux qu'on affiche
# ne le sont pas : l'ancienne interface melangeait les deux registres, la moitie
# accentuee et l'autre non.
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
    "france-travail": ("FT", "France Travail"),
    "francetravail": ("FT", "France Travail"),
    "greenhouse": ("GH", "Greenhouse"),
    "lever": ("LV", "Lever"),
    "ashby": ("AS", "Ashby"),
    "linkedin": ("LI", "LinkedIn, avant le blocage"),
    "genere": ("✎", "Collée à la main"),
    "colle": ("✎", "Collée à la main"),
}


def pastille(source: str) -> tuple[str, str]:
    """Deux lettres et une infobulle. Une source inconnue garde ses initiales."""
    s = (source or "").strip().lower()
    if s in PASTILLE:
        return PASTILLE[s]
    return (s[:2].upper() or "?", source or "Source inconnue")


def jour(iso: str) -> str:
    """Une date ISO en JJ.MM, ou un tiret cadratin si elle manque."""
    if not iso or len(iso) < 10:
        return "—"
    return f"{iso[8:10]}.{iso[5:7]}"


config = load_config()

app = FastAPI(title="Qandi", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=ICI / "static"), name="static")

gabarits = Jinja2Templates(directory=str(ICI / "templates"))
gabarits.env.globals.update(libelle=LIBELLE, pastille=pastille,
                            etapes=apps.BOARD_STAGES)
gabarits.env.filters["jour"] = jour


# --------------------------------------------------------------------- acces


def jeton_ok(
    token: str | None = Query(default=None),
    biscuit: str | None = Cookie(default=None, alias=COOKIE),
) -> str:
    """Le jeton arrive par l'URL la premiere fois, puis par un cookie.

    L'ancienne interface le remettait dans chaque lien, ce qui le faisait
    apparaitre dans l'historique du navigateur a chaque navigation.
    """
    fourni = token or biscuit
    if not config.token or fourni != config.token:
        raise HTTPException(status_code=401, detail="jeton invalide")
    return config.token


def page(request: Request, gabarit: str, **contexte):
    reponse = gabarits.TemplateResponse(request, gabarit, contexte)
    reponse.set_cookie(COOKIE, config.token, httponly=True, samesite="lax")
    return reponse


# --------------------------------------------------------------------- pages


@app.get("/")
def racine(jeton: str = Depends(jeton_ok)):
    return RedirectResponse(url="/suivre", status_code=307)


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
    return page(request, "suivre.html", onglet="suivre",
                colonnes=colonnes, refusees=refusees,
                comptes=suivi.counts(), total=len(entrees))


@app.get("/accueil")
def accueil(request: Request, jeton: str = Depends(jeton_ok)):
    return page(request, "chantier.html", onglet="accueil", titre="Accueil",
                comptes=suivi.counts())


@app.get("/trouver")
def trouver(request: Request, jeton: str = Depends(jeton_ok)):
    return page(request, "chantier.html", onglet="trouver", titre="Trouver",
                comptes=suivi.counts())


@app.get("/reglages")
def reglages(request: Request, jeton: str = Depends(jeton_ok)):
    return page(request, "chantier.html", onglet="reglages", titre="Réglages",
                comptes=suivi.counts())


# ---------------------------------------------------------------------- api


class Deplacement(BaseModel):
    cles: list[str]
    etape: str


class Ecart(BaseModel):
    cles: list[str]


@app.post("/api/etape")
def deplacer(corps: Deplacement, jeton: str = Depends(jeton_ok)):
    if corps.etape not in apps.STAGES:
        raise HTTPException(status_code=400, detail=f"étape inconnue : {corps.etape}")
    return suivi.set_stage(corps.cles, corps.etape)


@app.post("/api/ecarter")
def ecarter(corps: Ecart, jeton: str = Depends(jeton_ok)):
    """Ecarter n'est pas se faire refuser. L'ancien modele confondait les deux."""
    return suivi.archive(corps.cles)


@app.get("/api/etat")
def etat(jeton: str = Depends(jeton_ok)):
    return {"comptes": suivi.counts(), "derniere_veille": apps.last_run()}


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
    """Sur 127.0.0.1 uniquement, comme l'ancien serveur.

    Le port par defaut est celui de la configuration plus un, pour que les deux
    interfaces puissent tourner en meme temps pendant la bascule.
    """
    import uvicorn

    p = port or (config.port + 1)
    print(f"  Qandi  ->  http://127.0.0.1:{p}/suivre?token={config.token}")
    uvicorn.run(app, host="127.0.0.1", port=p, log_level="warning")


if __name__ == "__main__":
    run()
