"""L'interface de Qandi, en FastAPI et Jinja2.

Elle a remplace `server.py` et sa chaine de `if route ==`, et `ui.py` et sa
chaine HTML de 1435 lignes. Ce module ne contient aucune logique metier : il
appelle `cvgen.app` exactement comme l'ancien serveur le faisait.

L'architecture d'information tient en quatre onglets :

    Accueil . Trouver . Suivre . Reglages

CE QUI CHANGE ICI, ET QUI EST LE PLUS GROS CHANGEMENT DEPUIS LA BASCULE.
`jeton_ok` a disparu. Il comparait la requete a UN secret, affiche au demarrage
du serveur, le meme pour tout le monde. Ce n'etait pas une authentification
faible : il n'y avait personne derriere. On ne pouvait donc rien isoler, et cinq
routes le prouvaient — `/fichier`, `set_stage`, `archive`, `counts()` et
`depot.dernier()` n'avaient aucun controle de propriete, parce qu'il n'y avait
pas de proprietaire.

A la place, trois couches qui ne se remplacent pas :

    1. la session       dit QUI. Un identifiant opaque dans un cookie httponly,
                        le JWT reste au serveur (voir `app/comptes.py`) ;
    2. le contexte      dit AU NOM DE QUI ce code lit. `espace.sous(...)` pose
                        le locataire et son client de base pour la duree de la
                        requete, et tout ce qui lit sans lui LEVE ;
    3. le RLS           dit CE QUI EST PERMIS, et c'est Postgres qui tranche.
                        Un filtre oublie dans ce fichier ne rend plus rien.

Le `with dedans(session)` est donc repete a chaque route plutot que cache dans
une dependance. FastAPI execute les dependances `def` dans un thread du pool, et
un `contextvars` pose dans ce thread-la n'existe pas dans celui de la route :
une dependance qui semblerait poser le contexte ne le poserait pas, et tout
marcherait — jusqu'a ce que quelqu'un lise les donnees de quelqu'un d'autre. Un
`with` visible qu'on peut oublier bruyamment vaut mieux qu'un mecanisme
invisible qui echoue en silence.
"""
from __future__ import annotations

import mimetypes
import tempfile
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime
from pathlib import Path

from fastapi import (Cookie, Depends, FastAPI, File, Form, Header, HTTPException,
                     Query, Request, Response, UploadFile)
from fastapi.responses import (HTMLResponse, JSONResponse, RedirectResponse)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from cvgen.app import applications as apps
# `parcours` et non `accueil` : `accueil` est deja le nom de la route du
# tableau de bord, et la fonction de route ecrase le module a l'import.
# Le collision se voyait a l'execution — « 'function' object has no
# attribute 'etat' » — et pas une seconde plus tot.
from cvgen.app import bienvenue as parcours
from cvgen.app import compte
from cvgen.app import comptes as _comptes
from cvgen.app import depot
from cvgen.app import espace
from cvgen.app import ingest
from cvgen.app import quota
from cvgen.app import tracking as suivi
from cvgen.app import watch as veille
from cvgen.settings import load_config
from cvgen.web.file import demarrer_le_worker, file

ICI = Path(__file__).resolve().parent
COOKIE = "qandi_session"
ENTETE_CLE = "X-Qandi-Cle"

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


MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre")


def jour_long(iso: str) -> str:
    """Une date ISO en « 17 septembre », ou une chaine vide si elle manque.

    Pour une phrase qui se lit (« range dans ton profil le 17 septembre »), la
    ou `jour()` sert les colonnes serrees d'un tableau.
    """
    if not iso or len(iso) < 10:
        return ""
    try:
        return f"{int(iso[8:10])} {MOIS[int(iso[5:7]) - 1]}"
    except (ValueError, IndexError):
        return ""


def _jours_depuis(iso: str) -> int | None:
    if not iso or len(iso) < 10:
        return None
    try:
        # Les horodatages viennent de Postgres avec un fuseau ; `datetime.now()`
        # n'en a pas. Les comparer leve TypeError, et une carte « sans reponse »
        # faisait alors tomber tout l'accueil.
        quand = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        maintenant = datetime.now(quand.tzinfo) if quand.tzinfo else datetime.now()
        return (maintenant - quand).days
    except ValueError:
        return None


config = load_config()
comptes = _comptes.Comptes(config)


@asynccontextmanager
async def cycle(_: FastAPI):
    demarrer_le_worker(config, comptes)
    yield


app = FastAPI(title="Qandi", docs_url=None, redoc_url=None, lifespan=cycle)
# Les polices sont servies par Qandi (static/fonts/, voir atelier.css). La
# table des types de Windows ignore `.woff2` : sans cette ligne, StaticFiles
# les rendait en `application/octet-stream`.
mimetypes.add_type("font/woff2", ".woff2")
app.mount("/static", StaticFiles(directory=ICI / "static"), name="static")

gabarits = Jinja2Templates(directory=str(ICI / "templates"))
gabarits.env.globals.update(libelle=LIBELLE, pastille=pastille, etapes=apps.BOARD_STAGES,
                            # Le pied de page lit l'adresse de contact a chaque
                            # rendu, par une fonction : `config` peut changer
                            # sous les tests, un global fige ne le verrait pas.
                            contact=lambda: config.contact)
gabarits.env.filters["jour"] = jour


# --------------------------------------------------------------------- acces


class Dehors(HTTPException):
    """401 qui sait qu'un navigateur veut une page et une API veut du JSON."""

    def __init__(self, detail: str = "connexion nécessaire") -> None:
        super().__init__(status_code=401, detail=detail)


def locataire(
    request: Request,
    biscuit: str | None = Cookie(default=None, alias=COOKIE),
) -> _comptes.Session:
    """Qui fait cette requete. Rien d'autre : le droit de faire quoi vit en base.

    LE COOKIE NE PORTE PAS DE JETON. Il porte 32 octets aleatoires qui n'ont de
    sens que par leur empreinte dans la table des sessions. Vole, il vaut
    jusqu'a la deconnexion, sur toute instance — un JWT vole, lui, vaut une
    heure quoi qu'on fasse, parce qu'un JWT ne se revoque pas.
    """
    session = comptes.reprendre(biscuit)
    if session is None:
        raise Dehors()
    request.state.session = session      # lu par `reposer_le_cookie`, rien d'autre
    return session


def locataire_ou_cle(
    request: Request,
    biscuit: str | None = Cookie(default=None, alias=COOKIE),
    cle: str | None = Header(default=None, alias=ENTETE_CLE),
) -> _comptes.Session:
    """Comme `locataire`, plus la cle d'extension.

    L'ANCIENNE ROUTE QUI RENDAIT LE JETON A DU JAVASCRIPT EST SUPPRIMEE. Elle
    transformait un cookie httponly en valeur lisible par un script — c'est-a-
    dire qu'elle defaisait exactement ce que httponly protege. C'etait tenable
    avec un seul utilisateur et un secret deja affiche au demarrage ; avec des
    comptes, ce secret est la session, et la rendre lisible offre le compte
    entier a la premiere extension curieuse installee a cote.

    La cle d'extension est un autre objet : elle ne sert qu'a mettre une capture
    en file, elle se revoque seule sans deconnecter les navigateurs, et elle ne
    se relit jamais — on la montre une fois.

    Elle emprunte ensuite la session de la personne pour travailler. Si aucun
    onglet Qandi n'est ouvert, la capture est refusee avec le geste qui la
    debloque, plutot que d'ecrire avec la cle de service : voir
    `Comptes.client_vivant` pour pourquoi ce refus est le bon.
    """
    session = comptes.reprendre(biscuit)
    if session is not None:
        request.state.session = session
        return session
    if cle:
        proprietaire = comptes.resoudre_cle(cle)
        if proprietaire:
            vivante = comptes.session_de(proprietaire)
            if vivante is not None:
                return vivante
            raise HTTPException(
                status_code=409,
                detail="ouvre Qandi dans un onglet, puis recapture cette offre")
        raise Dehors("clé d’extension inconnue ou révoquée")
    raise Dehors()


class ParcoursInacheve(HTTPException):
    """307 vers /bienvenue. Ni une erreur, ni un refus : un detour."""

    def __init__(self) -> None:
        super().__init__(status_code=307, detail="parcours de bienvenue à terminer")


def _exiger_le_parcours() -> None:
    """A appeler DANS le contexte : le tableau de bord suppose un profil.

    POURQUOI UN GARDE PLUTOT QU'UN BANDEAU. Un tableau de bord sans profil ne
    montre rien, ne genere rien, et n'explique pas pourquoi : « Trouver » rend
    une liste vide qui ressemble a « aucune offre ne correspond » alors que la
    vraie cause est qu'on ne sait pas encore qui cherche. La premiere generation,
    elle, echoue apres quatre-vingts secondes d'attente et un appel modele paye.

    Le detour n'est pas un mur : chaque etape du parcours se passe en un clic.
    Ce qui est exige, c'est d'avoir vu ce que l'outil attend.
    """
    if not parcours.etat()["finie"]:
        raise ParcoursInacheve()


@contextmanager
def dedans(session: _comptes.Session):
    """Le contexte du locataire pour la duree d'un traitement.

    Deux choses y entrent ensemble et ne se separent jamais : l'identifiant, qui
    sert aux chemins et aux colonnes `utilisateur`, et le client de base, qui
    porte le JWT de la personne. Les separer permettrait de lire avec le client
    de l'un sous l'identite de l'autre.
    """
    with espace.sous(session.utilisateur, comptes.client(session)):
        espace.preparer()
        yield


@app.exception_handler(307)
def vers_le_parcours(request: Request, exc: HTTPException):
    if "text/html" not in (request.headers.get("accept") or ""):
        return JSONResponse({"detail": exc.detail, "bienvenue": True}, status_code=409)
    return RedirectResponse(url="/bienvenue", status_code=303)


def _veut_une_page(request: Request) -> bool:
    return "text/html" in (request.headers.get("accept") or "")


@app.exception_handler(401)
def refus_lisible(request: Request, exc: HTTPException):
    """Un navigateur qui arrive sans session va sur la page de connexion.

    Elle ne dit pas si l'adresse essayee existe, et l'URL demandee n'est pas
    remise dans le lien : une redirection qui transporte le chemin d'origine est
    une redirection ouverte des qu'on oublie de la valider.

    UN COOKIE PRESENT MAIS MORT DIT « EXPIREE ». Quelqu'un qui avait une
    session et n'en a plus (trente jours sans venir, une sortie faite ailleurs,
    un serveur redemarre sans la table des sessions) arrivait sur « Tes
    candidatures t'attendent » sans un mot sur ce qui venait de se passer. Le
    mot ne transporte rien d'autre qu'une raison en clair, et un cookie mort
    n'est pas une information : il ne dit pas a qui il appartenait.

    ET LE COOKIE MORT EST EFFACE avec la redirection. Sinon la phrase se
    relisait a CHAQUE page protegee jusqu'a la prochaine entree, et un passage
    par la page publique n'y changeait rien : la personne repart propre, la
    phrase se lit une fois.
    """
    if not _veut_une_page(request):
        return JSONResponse({"detail": exc.detail}, status_code=401)
    if request.cookies.get(COOKIE):
        reponse = RedirectResponse(url="/entrer?raison=expiree", status_code=303)
        _retirer_session(reponse)
        return reponse
    return RedirectResponse(url="/entrer", status_code=303)


@app.exception_handler(404)
def introuvable(request: Request, exc: HTTPException):
    """Un navigateur voit une page, une API garde son JSON. La page ne dit pas
    plus que le JSON : « introuvable », que la chose n'existe pas ou qu'elle
    soit a quelqu'un d'autre (voir `debrief`)."""
    if not _veut_une_page(request):
        return JSONResponse({"detail": exc.detail}, status_code=404)
    return gabarits.TemplateResponse(request, "introuvable.html", {}, status_code=404)


@app.exception_handler(500)
def panne(request: Request, exc: Exception):
    """Une erreur non prevue. Le JSON dit « Qandi n'a pas pu repondre » et
    rien de la trace ; la page non plus. La trace va dans le journal du
    serveur, ou elle sert a quelqu'un."""
    if not _veut_une_page(request):
        return JSONResponse({"detail": "Qandi n’a pas pu répondre"}, status_code=500)
    return gabarits.TemplateResponse(request, "panne.html", {}, status_code=500)


@app.middleware("http")
async def reposer_le_cookie(request: Request, appeler):
    """LE SEUL POINT OU LE COOKIE EST RE-POSE, pour les pages comme pour le
    JSON.

    La ligne de session gagne trente jours a chaque visite espacee de cinq
    minutes (`Comptes.reprendre` reecrit `vue_le`), mais le cookie gardait le
    `max_age` de sa pose : quelqu'un qui venait tous les jours etait
    deconnecte au trente-et-unieme, par son navigateur, sans raison visible.
    `reprendre` leve `session.repose` ; `locataire` note la session sur la
    requete ; ici, une fois la reponse fabriquee, le cookie repart avec les
    memes attributs — et le drapeau est baisse. Un middleware plutot que
    `page()` ET chaque route JSON : c'est un endroit, pas trois.

    JAMAIS PAR-DESSUS UN EFFACEMENT. La suppression de compte passe par
    `locataire`, donc par `reprendre`, qui leve le drapeau des que `vue_le` a
    plus de cinq minutes — le cas courant : on lit Reglages, on hesite, on
    supprime. La route effacait le cookie, puis ce middleware en ajoutait un
    second, vivant trente jours, avec l'identifiant de la session detruite ;
    le navigateur garde le dernier, et la visite suivante disait « ta session
    a expire » pour un compte qu'on venait de supprimer. Une reponse qui a
    deja tranche pour ce cookie n'est pas retouchee.
    """
    reponse = await appeler(request)
    session = getattr(request.state, "session", None)
    if session is not None and session.repose and session.id:
        if not any(v.startswith(COOKIE + "=") for v in reponse.headers.getlist("set-cookie")):
            _poser_session(reponse, session)
        session.repose = False
    return reponse


def page(request: Request, gabarit: str, session: _comptes.Session, **contexte):
    contexte.setdefault("comptes", suivi.counts())
    contexte.setdefault("moi", {"courriel": session.courriel})
    # UNE REQUETE DE PLUS PAR ECRAN, ET ELLE EST JUSTIFIEE. Sans ce chiffre dans
    # l'en-tete, les questions s'accumulent dans une page que personne n'a de
    # raison d'ouvrir : c'est exactement ce qui s'est passe — 99 en attente,
    # aucune reponse. C'est un `count` sur un index partiel, pas une lecture.
    contexte.setdefault("questions_en_attente", parcours.combien_ouvertes())
    return gabarits.TemplateResponse(request, gabarit, contexte)


def _poser_session(reponse: Response, session: _comptes.Session) -> None:
    """Pose le cookie de session.

    `secure` suit le schema d'ecoute : en local le serveur est en clair, et un
    cookie `secure` ne serait jamais renvoye — donc personne ne pourrait entrer.
    En ligne il devient obligatoire. La valeur se regle par `QANDI_HTTPS=1`
    plutot que par un oubli.
    """
    reponse.set_cookie(
        COOKIE, session.id, httponly=True, samesite="lax",
        secure=config.https, max_age=_comptes.DUREE_SESSION, path="/",
    )


# ------------------------------------------------------------------ entrer


BASE_MUETTE = "Qandi n’arrive pas à joindre sa base."
ATTENTE_OUBLI = "Si cette adresse a un compte, un courriel arrive. Regarde aussi les indésirables."
ATTENTE_RENVOI = "Si cette adresse attend une confirmation, le courriel est reparti."
SESSION_EXPIREE = ("Ta session a expiré : trente jours sans venir, ou une sortie faite "
                   "ailleurs. Entre à nouveau, tout est là.")


def _porte(request: Request, mode: str, statut: int = 200, **contexte):
    """entrer.html dans l'un de ses cinq modes. `souci` est le refus (terre),
    `attente` ce qui attend (moutarde), `mot` remplace le mot du bandeau."""
    contexte.setdefault("souci", "")
    contexte.setdefault("attente", "")
    contexte.setdefault("mot", "")
    return gabarits.TemplateResponse(request, "entrer.html", dict(contexte, mode=mode),
                                     status_code=statut)


def _entrer_avec(session: _comptes.Session):
    """La reponse qui ouvre la session : 303 vers la bonne page, cookie pose."""
    reponse = RedirectResponse(url=_ou_aller(session), status_code=303)
    _poser_session(reponse, session)
    return reponse


@app.get("/entrer", response_class=HTMLResponse)
def page_entrer(request: Request, parti: str = Query(default=""),
                raison: str = Query(default=""),
                biscuit: str | None = Cookie(default=None, alias=COOKIE)):
    if comptes.reprendre(biscuit) is not None:
        return RedirectResponse(url="/accueil", status_code=303)
    # `parti=1` : la personne vient de supprimer son compte. Le mot remplace
    # celui du bandeau — « tes candidatures t'attendent » serait faux — et il
    # reste neutre : ce n'est pas un refus, c'est un au revoir. Lu en TEXTE,
    # pas en entier : c'est la porte d'entree, et un lien tronque ou retape
    # (`parti=x`) rendait un 422 JSON de validation a la place de la page.
    # `raison=expiree` : le handler 401 y envoie un cookie mort ; le mot est
    # en moutarde, ce qui attend, pas un refus.
    mot = "Ton compte est supprimé, et tout ce qu’il portait avec lui." if parti == "1" else ""
    attente = SESSION_EXPIREE if raison == "expiree" else ""
    return _porte(request, "entrer", mot=mot, attente=attente)


@app.post("/entrer")
def faire_entrer(request: Request,
                 courriel: str = Form(default=""), motdepasse: str = Form(default="")):
    try:
        session = comptes.entrer(courriel, motdepasse)
    except _comptes.CompteRefuse as exc:
        return _porte(request, "entrer", 401, souci=str(exc), courriel=courriel)
    except Exception:                                        # noqa: BLE001
        return _porte(request, "entrer", 503, souci=BASE_MUETTE, courriel=courriel)
    return _entrer_avec(session)


# --------------------------------------------------- mot de passe oublie


@app.get("/oublie", response_class=HTMLResponse)
def page_oublie(request: Request):
    return _porte(request, "oublie")


@app.post("/oublie")
def faire_oublie(request: Request, courriel: str = Form(default="")):
    """LA MEME PAGE QUE L'ADRESSE EXISTE OU NON. `comptes.oublier` ne rend
    rien et n'echoue que si la base est muette — ce qui est pareil pour tout
    le monde. L'adresse n'est pas re-rendue : la reponse est identique a
    l'octet pres pour une adresse connue et une inconnue."""
    try:
        comptes.oublier(courriel)
    except Exception:                                        # noqa: BLE001
        return _porte(request, "oublie", 503, souci=BASE_MUETTE)
    return _porte(request, "oublie", attente=ATTENTE_OUBLI)


@app.get("/reinitialiser", response_class=HTMLResponse)
def page_reinitialiser(request: Request, token_hash: str = Query(default=""),
                       type: str = Query(default="")):
    """Le lien du courriel « mot de passe oublie ». Le jeton reste dans l'URL :
    le formulaire poste sur cette meme URL (`action=""`), et le HTML rendu ne
    le contient pas. Il n'est consomme qu'au POST, jamais a l'ouverture du
    lien — un lecteur de courriel qui « visite » les liens ne le grille pas."""
    if not token_hash or type != "recovery":
        return _porte(request, "entrer", 400, souci=_comptes.LIEN_PERIME)
    return _porte(request, "reinitialiser")


@app.post("/reinitialiser")
def faire_reinitialiser(request: Request, token_hash: str = Query(default=""),
                        motdepasse: str = Form(default="")):
    try:
        session = comptes.reinitialiser(token_hash, motdepasse)
    except _comptes.CompteRefuse as exc:
        return _porte(request, "reinitialiser", 400, souci=str(exc))
    except Exception:                                        # noqa: BLE001
        return _porte(request, "reinitialiser", 503, souci=BASE_MUETTE)
    return _entrer_avec(session)


# ------------------------------------------------- confirmation par courriel


@app.get("/confirme")
def confirmer(request: Request, token_hash: str = Query(default=""),
              type: str = Query(default="")):
    """Le lien d'un courriel de Supabase : inscription (`signup`), changement
    d'adresse (`email_change`), ou recuperation si le gabarit y envoie. Le
    jeton est consomme, la session s'ouvre, la personne arrive ou elle en
    etait. Un jeton deja servi rend la porte avec la phrase, sans cookie."""
    try:
        session = comptes.confirmer(token_hash, type)
    except _comptes.CompteRefuse as exc:
        return _porte(request, "entrer", 400, souci=str(exc))
    except Exception:                                        # noqa: BLE001
        return _porte(request, "entrer", 503, souci=BASE_MUETTE)
    return _entrer_avec(session)


@app.post("/confirmer/renvoyer")
def renvoyer_confirmation(request: Request, courriel: str = Form(default="")):
    """Renvoie le courriel d'inscription. Meme page, meme phrase, que
    l'adresse attende une confirmation ou non."""
    try:
        comptes.renvoyer_confirmation(courriel)
    except Exception:                                        # noqa: BLE001
        return _porte(request, "confirme", 503, souci=BASE_MUETTE, courriel=courriel)
    return _porte(request, "confirme", attente=ATTENTE_RENVOI, courriel=courriel)


def _ou_aller(session: _comptes.Session) -> str:
    """Ou envoyer quelqu'un qui vient d'entrer.

    Sans ce detour decide ici, la connexion renvoyait vers le tableau, qui
    renvoyait vers /bienvenue : deux redirections pour arriver au meme endroit.
    Un navigateur les suit sans broncher ; une extension ou un client HTTP,
    non — et la deuxieme rend 409, ce qui ressemble a un echec de connexion.

    L'ACCUEIL, PAS LE TABLEAU. La connexion deposait sur /suivre : quatre
    colonnes vides pour un compte neuf. L'accueil est l'ecran « ce qu'il y a
    a faire » du cahier, et il sait etre vide sans mentir.
    """
    try:
        with dedans(session):
            return "/accueil" if parcours.etat()["finie"] else "/bienvenue"
    except Exception:                                          # noqa: BLE001
        # La base peut etre momentanement muette : on entre quand meme, et
        # l'ecran suivant dira ce qui ne va pas.
        return "/accueil"


@app.get("/creer", response_class=HTMLResponse)
def page_creer(request: Request, biscuit: str | None = Cookie(default=None, alias=COOKIE)):
    # La meme garde que /entrer : quelqu'un d'entre n'a pas de compte a creer.
    if comptes.reprendre(biscuit) is not None:
        return RedirectResponse(url="/accueil", status_code=303)
    return _porte(request, "creer")


@app.post("/creer")
def faire_creer(request: Request,
                courriel: str = Form(default=""), motdepasse: str = Form(default="")):
    """Deux issues, deux reponses : une session (303, cookie), ou l'attente
    d'un courriel (200, page moutarde). L'attente est aussi ce que rend une
    adresse deja inscrite — la page ne dit pas laquelle des deux."""
    try:
        resultat = comptes.inscrire(courriel, motdepasse)
    except _comptes.CompteRefuse as exc:
        return _porte(request, "creer", 400, souci=str(exc), courriel=courriel)
    except Exception:                                        # noqa: BLE001
        return _porte(request, "creer", 503, souci=BASE_MUETTE, courriel=courriel)

    if isinstance(resultat, _comptes.EnAttenteDeConfirmation):
        return _porte(request, "confirme", courriel=resultat.courriel)

    with dedans(resultat):
        pass          # cree l'arborescence du nouveau locataire des l'inscription
    return _entrer_avec(resultat)


@app.post("/sortir")
def sortir(biscuit: str | None = Cookie(default=None, alias=COOKIE)):
    comptes.sortir(biscuit)
    reponse = RedirectResponse(url="/entrer", status_code=303)
    _retirer_session(reponse)
    return reponse


def _retirer_session(reponse: Response) -> None:
    """Efface le cookie AVEC LES MEMES ATTRIBUTS qu'a la pose. Un `delete`
    sans `path` ni `samesite` laisse le navigateur garder l'original : la
    deconnexion parait fonctionner et ne fait rien."""
    reponse.delete_cookie(COOKIE, path="/", httponly=True, samesite="lax",
                          secure=config.https)


class MotDePasse(BaseModel):
    motdepasse: str = ""


@app.post("/api/compte/supprimer")
def supprimer_compte(corps: MotDePasse, session: _comptes.Session = Depends(locataire),
                     site: str | None = Header(default=None, alias="Sec-Fetch-Site")):
    """Supprime le compte de la session, et tout ce qu'il porte.

    PAS DE `with dedans(session)` ICI, ET C'EST VOULU. La sequence vit dans
    `app/compte.py` ; elle vide le bucket avec `comptes.client(session)`, qui
    suffit, et elle efface `donnees/<uid>/` avec un uid explicite. Un contexte
    pose autour recreerait l'arborescence a son entree et ferait de
    `racine()` sans argument un chemin valide — celui qu'on est en train de
    supprimer.

    LA MEME GARDE QUE LA CLE D'EXTENSION : Sec-Fetch-Site « same-origin »,
    parce qu'un cookie ignore le port et qu'une page servie par un autre outil
    local pourrait poster ici avec le cookie attache. Et le mot de passe,
    retape : le corps ne porte que lui, jamais un identifiant.

    Les codes : 409 quand un travail tourne (route navigateur, pas
    l'extension : ici 409 veut bien dire « attends »), 403 sur le mot de
    passe, 500 quand le stockage ne se vide pas ou que le compte reste.
    """
    if site != "same-origin":
        raise HTTPException(status_code=403,
                            detail="la suppression ne se demande que depuis Qandi")
    try:
        bilan = compte.supprimer(session, comptes, file, corps.motdepasse, config)
    except compte.Occupe as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except compte.MotDePasseFaux as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except compte.StockageNonVide as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except compte.SuppressionEchouee as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    reponse = JSONResponse(bilan)
    _retirer_session(reponse)
    return reponse


class NouveauMotDePasse(BaseModel):
    actuel: str = ""
    nouveau: str = ""


class NouveauCourriel(BaseModel):
    actuel: str = ""
    nouveau: str = ""


def _depuis_qandi(site: str | None, geste: str) -> None:
    """La garde de la suppression et de la cle d'extension, pour les deux
    gestes de « Mon compte » : un cookie ignore le port, Sec-Fetch-Site non."""
    if site != "same-origin":
        raise HTTPException(status_code=403, detail=f"{geste} ne se demande que depuis Qandi")


@app.post("/api/compte/mot-de-passe")
def changer_mot_de_passe(corps: NouveauMotDePasse,
                         session: _comptes.Session = Depends(locataire),
                         site: str | None = Header(default=None, alias="Sec-Fetch-Site")):
    """L'ancien mot de passe retape, le nouveau, et les autres sessions
    tombent. 403 sur l'ancien faux, 400 sur un nouveau trop court."""
    _depuis_qandi(site, "le changement de mot de passe")
    try:
        comptes.changer_mot_de_passe(session, corps.actuel, corps.nouveau)
    except _comptes.MotDePasseFaux as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except _comptes.CompteRefuse as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"change": True}


@app.post("/api/compte/courriel")
def changer_courriel(corps: NouveauCourriel,
                     session: _comptes.Session = Depends(locataire),
                     site: str | None = Header(default=None, alias="Sec-Fetch-Site")):
    """Demande le changement d'adresse : rien ne change avant le lien du
    courriel (/confirme, type email_change). La reponse ne dit pas si la
    nouvelle adresse a deja un compte."""
    _depuis_qandi(site, "le changement d’adresse")
    try:
        comptes.changer_courriel(session, corps.actuel, corps.nouveau)
    except _comptes.MotDePasseFaux as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except _comptes.CompteRefuse as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"envoye": True}


# --------------------------------------------------------------------- pages


@app.get("/")
def racine(request: Request, biscuit: str | None = Cookie(default=None, alias=COOKIE)):
    """La page publique pour un inconnu ; pour quelqu'un d'entre, son tableau.

    Avant, `/` exigeait une session : l'inconnu tombait sur « Entrer » sans
    qu'une ligne lui dise ce que fait Qandi.
    """
    session = comptes.reprendre(biscuit)
    if session is None:
        return gabarits.TemplateResponse(request, "porte.html", {})
    return RedirectResponse(url=_ou_aller(session), status_code=303)


@app.get("/aide", response_class=HTMLResponse)
def aide(request: Request):
    return gabarits.TemplateResponse(request, "aide.html", {})


@app.get("/confidentialite", response_class=HTMLResponse)
def confidentialite(request: Request):
    return gabarits.TemplateResponse(request, "confidentialite.html", {})


@app.get("/conditions", response_class=HTMLResponse)
def conditions(request: Request):
    return gabarits.TemplateResponse(request, "conditions.html", {})


@app.get("/mentions", response_class=HTMLResponse)
def mentions(request: Request):
    return gabarits.TemplateResponse(request, "mentions.html", {})


@app.get("/accueil")
def accueil(request: Request, session: _comptes.Session = Depends(locataire)):
    with dedans(session):
        _exiger_le_parcours()
        entrees = suivi.load_entries()
        nombres = suivi.counts()

        sans_reponse = [e for e in entrees if e.stage == apps.APPLIED
                        and (_jours_depuis(e.stage_at) or 0) > JOURS_RELANCE]
        a_evaluer = [e for e in entrees if e.stage == apps.SPOTTED
                     and not e.has_document and e.score is None]

        # « Une liste de zeros n'est pas une liste de taches » : on ne garde que
        # ce qui attend vraiment une decision.
        a_faire = [
            {"nombre": nombres["a_envoyer"], "titre": "CV prêts, pas encore envoyés",
             "detail": "Le PDF existe, la carte est encore dans Repérée.",
             "action": "Les voir", "href": "/suivre", "teinte": "avocat"},
            {"nombre": len(sans_reponse), "titre": "Candidatures sans réponse",
             "detail": f"Postulées il y a plus de {JOURS_RELANCE} jours. "
                       f"Le seuil se lit dans Réglages.",
             "action": "Relancer", "href": "/suivre", "teinte": "moutarde"},
            {"nombre": len(a_evaluer), "titre": "Pistes pas encore évaluées",
             "detail": "Quatre-vingts secondes chacune, en fond. Tu peux trier avant la fin.",
             "action": "Évaluer", "href": "/trouver", "teinte": "turquoise"},
            # Une question sans reponse est un trou dans le prochain CV. Elle a
            # donc sa place dans la liste de ce qui attend une decision, au meme
            # titre qu'une relance.
            {"nombre": parcours.combien_ouvertes(), "titre": "Questions sans réponse",
             "detail": "Ce que ton CV ne dit pas, et qui manque à chaque rédaction.",
             "action": "Répondre", "href": "/profil", "teinte": "moutarde"},
        ]
        a_faire = [t for t in a_faire if t["nombre"] > 0]

        plafond = max(1, nombres["reperee"], nombres["postulee"],
                      nombres["entretien"], nombres["offre"])
        entonnoir = [
            {"libelle": LIBELLE[e], "valeur": nombres[e],
             "largeur": round(100 * nombres[e] / plafond), "teinte": t}
            for e, t in [(apps.SPOTTED, "pale"), (apps.APPLIED, "mi"),
                         (apps.INTERVIEW, "plein"), (apps.OFFER, "plein")]
        ]

        instant = file.instantane(session.utilisateur)
        activite = []
        if instant["actif"]:
            activite.append({"teinte": "moutarde",
                             "texte": instant["actif"]["libelle"],
                             "quand": "en cours · " + instant["actif"]["ecoule"]})
        for r in instant["recents"]:
            if r.get("ok"):
                # Un travail qui n'est pas une generation porte sa propre phrase :
                # sans elle, l'accueil affichait « None — None · None/100 ».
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
        # La visite ne coute une requete de plus que sur cet ecran-la, et une
        # seule fois : `visite_faite_le` la retire des le premier pas.
        etat_parcours = parcours.etat()
        return page(request, "accueil.html", session, onglet="accueil", comptes=nombres,
                    visite=not etat_parcours["visite_faite"],
                    a_faire=a_faire, entonnoir=entonnoir, activite=activite,
                    veille={"quand": jour(dernier), "lues": None,
                            "retenues": len(veille.load().get("offers", [])),
                            "ecartees": None} if dernier else None)


@app.get("/trouver")
def trouver(request: Request, session: _comptes.Session = Depends(locataire)):
    with dedans(session):
        _exiger_le_parcours()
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

        return page(request, "trouver.html", session, onglet="trouver", offres=offres,
                    restent_a_evaluer=sum(1 for o in offres if not o["evaluee"]),
                    # Les intitules vises, ceux de la veille : le chapeau les
                    # montre au lieu de nommer un fichier.
                    cible=parcours.cible_actuelle(),
                    dernier_scan=jour(apps.last_run()),
                    # Le filtre connait le motif de chaque ecart mais ne le
                    # conserve pas encore : la liste reste vide tant que
                    # watch.judge ne le remonte pas.
                    ecartees=[])


@app.get("/suivre")
def suivre(request: Request, session: _comptes.Session = Depends(locataire)):
    with dedans(session):
        _exiger_le_parcours()
        entrees = suivi.load_entries()
        colonnes = {e: [] for e in apps.BOARD_STAGES}
        refusees = []
        for entree in entrees:
            if entree.stage == apps.REJECTED:
                refusees.append(entree)
            elif entree.stage in colonnes:
                colonnes[entree.stage].append(entree)
        return page(request, "suivre.html", session, onglet="suivre", colonnes=colonnes,
                    refusees=refusees, total=len(entrees))


@app.get("/debrief/{cle:path}")
def debrief(request: Request, cle: str, session: _comptes.Session = Depends(locataire)):
    with dedans(session):
        _exiger_le_parcours()
        entree = suivi.entry(cle)
        if entree is None:
            # 404 QUELLE QUE SOIT LA RAISON. La candidature d'un autre locataire
            # est invisible : le RLS ne rend rien, donc `entry` rend None, donc
            # la reponse est identique a celle d'un identifiant inexistant.
            # Distinguer les deux dirait « cet identifiant existe, mais pas chez
            # toi » — ce qui est deja une information de trop.
            raise HTTPException(status_code=404, detail="candidature introuvable")
        # La note de trajectoire est calculee sur la cible de la personne :
        # le gabarit la nomme, au lieu de graver celle de l'auteur (piege 27).
        return page(request, "debrief.html", session, onglet="suivre", c=entree,
                    cible=parcours.cible_actuelle())


@app.get("/health")
def sante():
    """Sans session, et volontairement muette.

    Elle sert au lanceur pour savoir si le serveur repond avant d'ouvrir un
    navigateur. Elle ne dit rien d'autre que « je suis la » : ni version, ni
    nombre de candidatures, ni chemin. Une sonde qui renseigne est une sonde qui
    renseigne aussi celui qui scanne.
    """
    return {"ok": True}


@app.get("/reglages")
def reglages(request: Request, session: _comptes.Session = Depends(locataire)):
    with dedans(session):
        try:
            cle = comptes.etat_cle(session)
        except Exception:                                    # noqa: BLE001
            cle = {"existe": False, "emise_le": "", "vue_le": ""}
        # « Ce mois » dit aussi ce qui attend en file : ces travaux compteront
        # quand ils seront rediges, et le chiffre seul aurait l'air faux. Les
        # generations seulement : un depot de CV en file ne compte pas.
        ce_mois = quota.etat(config.generations_par_mois)
        ce_mois["en_file"] = file.instantane(session.utilisateur)["generations_en_file"]
        return page(request, "reglages.html", session, onglet="reglages",
                    cle_extension=cle,
                    jours_relance=JOURS_RELANCE,
                    quota=ce_mois,
                    # La note « applique 004 » ne s'adresse qu'a qui tient le
                    # serveur : l'abonne ne la voit pas (QANDI_EXPLOITANT).
                    exploitant=config.exploitant,
                    sessions_persistantes=comptes.persistant())


@app.get("/profil")
def profil(request: Request, session: _comptes.Session = Depends(locataire)):
    """Ce que Qandi sait de toi, et ce qu'il te reste a lui dire.

    LES QUESTIONS SONT ICI, ET PLUS SEULEMENT DANS LE PARCOURS. Elles naissent
    de deux sources et ne s'arretent jamais : `a_confirmer` a chaque depot, et
    `missing_info` a chaque generation. Les avoir logees dans l'ecran de
    premiere connexion revenait a dire qu'on n'y repond que le premier jour —
    ce qui est faux pour la seconde, qui en produit deux ou trois par CV.
    """
    with dedans(session):
        propose = depot.fusionne()
        # Les reponses qui attendent d'etre rangees sont RENDUES, pas seulement
        # comptees : sans elles, une reponse refusee au rangement n'avait
        # aucune existence a l'ecran hors du stockage de session — « Ranger
        # 1 reponse » sans dire laquelle, et la carte rouverte par le script
        # ne trouvait rien a remplacer.
        a_verser = [q for q in parcours.questions_repondues(limite=40, genre=None)
                    if not q.get("versee_le")]
        return page(request, "profil.html", session, onglet="profil",
                    fichier=" · ".join(propose.get("fichiers") or []),
                    lus=len(propose.get("fichiers") or []),
                    maximum=depot.MAX_DEPOTS,
                    propose=propose,
                    accepte_le=jour_long(propose.get("accepte_le") or ""),
                    non_etaye=propose.get("non_etaye") or [],
                    # L'identite et la cible s'editent ici : le parcours n'est
                    # pas le seul jour ou l'on se corrige.
                    identite=parcours.identite_actuelle(),
                    cible=parcours.cible_actuelle(),
                    groupes=parcours.questions_par_genre(),
                    ouvertes=parcours.combien_ouvertes(),
                    a_verser=a_verser,
                    repondues=a_verser,
                    illisible=propose.get("illisible") or [])


# ------------------------------------------------------------------ bienvenue


class Identite(BaseModel):
    nom: str = ""
    titre: str = ""
    localisation: str = ""
    courriel: str = ""
    telephone: str = ""
    liens: list[str] = []


class Reponse(BaseModel):
    id: str
    texte: str = ""


class Libre(BaseModel):
    texte: str = ""


class CibleVoulue(BaseModel):
    role: str = ""
    horizon: str = "deux ans"
    titres: list[str] = []
    lieu: str = ""


class Etape(BaseModel):
    etape: str


@app.get("/bienvenue")
def bienvenue(request: Request, session: _comptes.Session = Depends(locataire)):
    with dedans(session):
        etat = parcours.etat()
        propose = depot.fusionne()
        instant = file.instantane(session.utilisateur)
        return gabarits.TemplateResponse(request, "bienvenue.html", {
            "onglet": "", "moi": {"courriel": session.courriel},
            "etat": etat, "etapes": parcours.ETAPES, "titres": parcours.TITRES,
            "etiquettes": parcours.ETIQUETTES,
            "propose": propose,
            "non_etaye": propose.get("non_etaye") or [],
            # `_questions.html` boucle sur `groupes` : le meme gabarit que
            # Profil, compact parce que la place est comptee.
            "groupes": parcours.groupes_pour_le_parcours(),
            "compact": True,
            "repondues": parcours.questions_repondues(limite=20),
            # Le script n'appelle le modele tout seul que si ce nombre vaut
            # zero : au-dessus, il y a deja de quoi lire ou repondre.
            "questions_connues": parcours.combien_connues(),
            "cible": parcours.cible_actuelle(),
            "file": instant,
            # Les echecs du lot en cours, rendus par le gabarit : au retour
            # apres un onglet ferme, ou apres le rechargement qui ouvre la
            # relecture, le sondage du script ne tourne plus pour les dire.
            "echecs": parcours.echecs_de_lecture(instant),
        })


@app.post("/api/bienvenue/identite")
def bienvenue_identite(corps: Identite,
                       session: _comptes.Session = Depends(locataire)):
    with dedans(session):
        try:
            parcours.poser_identite(corps.model_dump())
        except parcours.BienvenueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return parcours.etat() | {"profil": None}


@app.post("/api/bienvenue/etape")
def bienvenue_etape(corps: Etape, session: _comptes.Session = Depends(locataire)):
    """Avancer, revenir, ou passer. Une etape sautee reste sautable plus tard.

    L'etape demandee est celle qu'on rend : « Deposer un autre CV » ecrivait
    « cv », puis `etat()` re-promouvait « relecture » dans la meme requete —
    deux ecritures, et une reponse qui contredisait l'ecran.
    """
    with dedans(session):
        try:
            parcours.avancer(corps.etape)
        except parcours.BienvenueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return parcours.etat(promouvoir=False) | {"profil": None}


@app.get("/api/bienvenue/lecture")
def bienvenue_lecture(session: _comptes.Session = Depends(locataire)):
    """Ou en est la lecture du CV. L'ecran interroge, il n'attend pas bloque.

    Une extraction prend de trente a quatre-vingts secondes. Tenir la requete
    HTTP ouverte pendant ce temps immobilise un thread du pool, et le premier
    proxy venu la coupe a soixante secondes — sans que rien ne le dise a la
    personne, qui voit une page qui charge puis une erreur.
    """
    with dedans(session):
        instant = file.instantane(session.utilisateur)
        lectures = depot.tous()
        propose = depot.fusionne() if lectures else {}
        # LA QUESTION N'EST PAS « UNE LECTURE EST-ELLE FINIE » MAIS « LA FILE
        # EST-ELLE VIDE ». Poser les questions apres le premier CV d'un lot de
        # dix, c'est les poser sur un dixieme du parcours — et les reposer
        # ensuite, autrement formulees, sur les neuf autres.
        return {
            "pret": bool(propose) and not instant["en_file"],
            "en_cours": bool(instant["actif"]) or instant["en_file"] > 0,
            "restants": instant["en_file"],
            "etape": (instant["actif"] or {}).get("etape", ""),
            # Un echec se voit tout de suite, pas douze minutes plus tard ; et
            # « occupee » dit que quelqu'un d'autre passe avant, sans dire quoi.
            "echecs": parcours.echecs_de_lecture(instant),
            "occupee": bool(instant["occupee"]),
            "lus": len(lectures),
            "maximum": depot.MAX_DEPOTS,
            "fichiers": propose.get("fichiers") or [],
            "experiences": len(propose.get("experiences") or []),
            "questions": len(propose.get("a_confirmer") or []),
            "questions_avant_fusion": propose.get("questions_avant_fusion", 0),
            "non_etaye": len(propose.get("non_etaye") or []),
        }


@app.post("/api/bienvenue/accepter")
def bienvenue_accepter(session: _comptes.Session = Depends(locataire)):
    with dedans(session):
        propose = depot.fusionne()
        if not propose.get("fichiers"):
            raise HTTPException(status_code=409,
                                detail="aucune lecture de CV à accepter")
        return parcours.accepter_depot(propose)


@app.post("/api/questions/suivantes")
def questions_suivantes(session: _comptes.Session = Depends(locataire)):
    with dedans(session):
        try:
            return parcours.prochaines_questions(config)
        except parcours.BienvenueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:                             # noqa: BLE001
            premiere = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            raise HTTPException(status_code=503, detail=premiere) from exc


@app.post("/api/questions/repondre")
def questions_repondre(corps: Reponse,
                       session: _comptes.Session = Depends(locataire)):
    with dedans(session):
        try:
            if corps.texte.strip():
                parcours.repondre(corps.id, corps.texte)
            else:
                # « Je ne sais pas » est une reponse : elle ferme la question
                # sans mentir. Sans ce geste, la seule facon d'avancer serait
                # d'inventer quelque chose.
                parcours.passer(corps.id)
        except parcours.BienvenueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"restantes": parcours.combien_ouvertes()}


@app.post("/api/questions/verser")
def questions_verser(session: _comptes.Session = Depends(locataire)):
    with dedans(session):
        try:
            return parcours.verser(config)
        except parcours.BienvenueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:                             # noqa: BLE001
            premiere = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            raise HTTPException(status_code=503, detail=premiere) from exc


@app.post("/api/questions/libre")
def questions_libre(corps: Libre, session: _comptes.Session = Depends(locataire)):
    """La carte libre : une question deja repondue, que `verser` range comme
    les autres — meme citation, meme verification."""
    with dedans(session):
        try:
            ident = parcours.ajouter_libre(corps.texte)
        except parcours.BienvenueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"id": ident, "texte": parcours.TEXTE_LIBRE,
                "restantes": parcours.combien_ouvertes()}


@app.post("/api/bienvenue/cible")
def bienvenue_cible(corps: CibleVoulue,
                    session: _comptes.Session = Depends(locataire)):
    with dedans(session):
        try:
            parcours.poser_cible(corps.model_dump())
        except parcours.BienvenueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return parcours.etat() | {"profil": None}


@app.post("/api/bienvenue/visite")
def bienvenue_visite(session: _comptes.Session = Depends(locataire)):
    """La visite guidee a ete vue. On ne la remontre pas."""
    with dedans(session):
        parcours.visite_vue()
        return {"vue": True}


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


class Offre(BaseModel):
    id: str


@app.post("/api/etape")
def deplacer(corps: Deplacement, session: _comptes.Session = Depends(locataire)):
    if corps.etape not in apps.STAGES:
        raise HTTPException(status_code=400, detail=f"étape inconnue : {corps.etape}")
    with dedans(session):
        return suivi.set_stage(corps.cles, corps.etape)


@app.post("/api/ecarter")
def ecarter(corps: Cles, session: _comptes.Session = Depends(locataire)):
    """Ecarter n'est pas se faire refuser. L'ancien modele confondait les deux."""
    with dedans(session):
        return suivi.archive(corps.cles)


@app.get("/api/etat")
def etat(session: _comptes.Session = Depends(locataire)):
    with dedans(session):
        return {"comptes": suivi.counts(), "file": file.instantane(session.utilisateur)}


@app.get("/api/file")
def etat_file(session: _comptes.Session = Depends(locataire)):
    return file.instantane(session.utilisateur)


@app.post("/api/extension/cle")
def emettre_cle(session: _comptes.Session = Depends(locataire),
                site: str | None = Header(default=None, alias="Sec-Fetch-Site")):
    """Fabrique une cle d'extension et la rend UNE fois.

    LE POST NE SUFFIT PAS, ET SAMESITE NON PLUS. Un cookie ignore le port :
    il part vers TOUT serveur ecoutant sur 127.0.0.1, et samesite raisonne en
    SITE et non en origine — 127.0.0.1:3000 et 127.0.0.1:8765 sont le meme site.
    N'importe quelle page servie par un autre outil local pouvait donc poster
    ici avec le cookie attache. Sec-Fetch-Site vaut « same-origin » uniquement
    si l'origine coincide port compris ; le navigateur le pose lui-meme et une
    page ne peut pas le falsifier.
    """
    if site != "same-origin":
        raise HTTPException(status_code=403,
                            detail="cette clé ne se demande que depuis Qandi")
    with dedans(session):
        try:
            return {"cle": comptes.emettre_cle(session)}
        except Exception as exc:                             # noqa: BLE001
            # UNE MIGRATION NON APPLIQUEE DOIT SE DIRE, PAS SE PLANTER. Sans
            # 002_extension.sql, la colonne n'existe pas et PostgREST rend
            # « column ... does not exist » — un 500 opaque cote navigateur,
            # pour une cause qui tient en une commande a lancer.
            if "cle_extension" in str(exc):
                raise HTTPException(
                    status_code=503,
                    detail="applique d’abord supabase/002_extension.sql "
                           "dans l’éditeur SQL du projet") from exc
            raise


@app.post("/api/extension/revoquer")
def revoquer_cle(session: _comptes.Session = Depends(locataire),
                 site: str | None = Header(default=None, alias="Sec-Fetch-Site")):
    if site != "same-origin":
        raise HTTPException(status_code=403, detail="révocation refusée")
    with dedans(session):
        comptes.revoquer_cle(session)
    return {"revoquee": True}


@app.post("/api/profil/deposer")
async def deposer_cv(fichiers: list[UploadFile] = File(..., alias="fichier"),
                     session: _comptes.Session = Depends(locataire)):
    """Recoit un CV, en propose un profil. N'ecrit jamais le profil lui-meme.

    ASYNC, contrairement aux autres routes de ce fichier : lire un televersement
    par morceaux demande d'attendre le reseau, et le faire dans une route
    synchrone immobiliserait un thread du pool pendant tout le transfert.

    LA BORNE EST A LA LECTURE, PAS SUR L'EN-TETE. L'ancien serveur refusait sur
    le Content-Length declare : c'est bien, ca refuse avant de lire, mais un
    client qui ment sur l'en-tete passe a travers. On compte les octets recus.
    """
    with dedans(session):
        deja = depot.combien()
    reste = depot.MAX_DEPOTS - deja
    if reste <= 0:
        raise HTTPException(
            status_code=409,
            detail=f"tu as déjà {deja} CV lus, le maximum. Supprime-en un avant d’en ajouter.")
    if len(fichiers) > reste:
        raise HTTPException(
            status_code=409,
            detail=f"{len(fichiers)} fichiers pour {reste} place(s) restante(s) "
                   f"sur {depot.MAX_DEPOTS}.")

    # ON LIT TOUT AVANT DE METTRE QUOI QUE CE SOIT EN FILE. Un lot dont le
    # troisieme fichier est illisible ne doit pas laisser les deux premiers en
    # cours de lecture : la personne corrigerait son lot et redeposerait les
    # trois, et les deux premiers seraient lus deux fois — deux appels modele
    # payes pour rien.
    lus: list[tuple[str, str]] = []
    for fichier in fichiers:
        nom = Path(fichier.filename or "cv").name
        suffixe = Path(nom).suffix.lower()
        if suffixe not in (".pdf", ".docx", ".txt", ".md"):
            raise HTTPException(
                status_code=422,
                detail=f"{nom} : formats acceptés PDF, DOCX, TXT. "
                       "L’ancien format .doc n’est pas lisible.")

        recu = bytearray()
        while morceau := await fichier.read(64 * 1024):
            recu.extend(morceau)
            if len(recu) > MAX_DEPOT:
                raise HTTPException(
                    status_code=413,
                    detail=f"{nom} dépasse {MAX_DEPOT // (1024 * 1024)} Mo")
        if not recu:
            raise HTTPException(status_code=422, detail=f"{nom} est vide")

        # Le fichier passe par le disque parce que pypdf et python-docx veulent
        # un chemin. Il est ecrit sous un nom que NOUS choisissons : celui du
        # client ne decide d'aucun chemin.
        with tempfile.TemporaryDirectory() as bac:
            chemin = Path(bac) / f"depot{suffixe}"
            chemin.write_bytes(bytes(recu))
            texte, souci = ingest.extract(chemin)
        if souci:
            # LE MESSAGE NOMME LE FICHIER DE LA PERSONNE. `extract` construit le
            # sien a partir du chemin qu'il recoit — « depot.pdf », le nom
            # temporaire que NOUS choisissons pour qu'un client ne decide
            # d'aucun chemin. Avec un seul fichier c'etait deja opaque ; avec
            # dix, ca ne dit meme plus lequel corriger.
            raise HTTPException(status_code=422,
                                detail=souci.replace(chemin.name, nom, 1))
        lus.append((texte, nom))

    # Un seul lot : ses fichiers portent le meme numero, et l'ecran ne montre
    # que les echecs de ce lot-la (voir `file.deposer_lot`).
    ok, message = file.deposer_lot(lus, session.utilisateur)
    if not ok:
        raise HTTPException(status_code=409, detail=message)

    signes = sum(len(t) for t, _ in lus)
    return {"message": f"{len(lus)} CV en file de lecture", "signes": signes,
            "deposes": deja + len(lus), "maximum": depot.MAX_DEPOTS}


@app.post("/api/generer")
def generer(corps: Texte, session: _comptes.Session = Depends(locataire_ou_cle)):
    """Le seuil de 200 caracteres n'etait dit nulle part et le bouton restait
    desactive sans expliquer pourquoi."""
    if len(corps.texte.strip()) < 200:
        manque = 200 - len(corps.texte.strip())
        raise HTTPException(status_code=422,
                            detail=f"il manque {manque} caractères sur les 200 nécessaires")
    # Le contexte est pose ici aussi, pour la session du cookie comme pour
    # celle que la cle d'extension emprunte : le plafond se lit sur le profil
    # de la personne, sous son RLS.
    with dedans(session):
        _exiger_le_quota()
        ident = _mettre_en_file({"texte": corps.texte, "url": corps.url,
                                 "titre": corps.titre or corps.url,
                                 "provenance": corps.provenance,
                                 "utilisateur": session.utilisateur})
        return {"id": ident, "en_file": file.instantane(session.utilisateur)["en_file"]}


def _mettre_en_file(charge: dict) -> int:
    """`file.ajouter`, et le seul refus qu'elle connaisse : un compte en cours
    de suppression. 409, comme tout ce qui dit « pas maintenant »."""
    try:
        return file.ajouter(charge)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _exiger_le_quota() -> None:
    """A appeler DANS le contexte, AVANT la mise en file.

    402 ET RIEN D'AUTRE. 409 veut dire « attends » pour l'extension : elle
    garde la capture et la rejoue toutes les trente secondes — jusqu'a la fin
    du mois. 401 et 403 lui font dire « la cle n'est plus acceptee ». 402 est
    le seul code qu'elle affiche tel quel, sans rejouer ni mentir. La phrase
    vient de `quota.PlafondAtteint` : une seule formulation, ici et dans le
    worker.
    """
    try:
        quota.verifier(config.generations_par_mois)
    except quota.PlafondAtteint as exc:
        raise HTTPException(status_code=402, detail=str(exc)) from exc


@app.post("/api/veille/lancer")
def lancer(session: _comptes.Session = Depends(locataire)):
    if not file.lancer_veille(session.utilisateur, comptes.client(session)):
        raise HTTPException(status_code=409, detail="une veille tourne déjà")
    return {"lancee": True}


@app.post("/api/veille/evaluer")
def evaluer(session: _comptes.Session = Depends(locataire)):
    ok, message = file.evaluer(config, session.utilisateur, comptes.client(session))
    if not ok:
        raise HTTPException(status_code=409, detail=message)
    return {"lancee": True, "message": message}


@app.post("/api/veille/ajouter")
def ajouter(corps: Lien, session: _comptes.Session = Depends(locataire)):
    """LinkedIn est refuse AVANT tout appel reseau, et le refus donne le geste
    exact qui le remplace : le CV produit est identique."""
    with dedans(session):
        try:
            offre = veille.add_from_url(corps.url)
        except (veille.ScoutError, ValueError) as exc:
            # Le refus porte le geste exact qui le remplace : il doit arriver a
            # l'utilisateur tel quel, pas se transformer en 500 opaque.
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        # LE CORPS DISTANT NE REVIENT PAS AU CLIENT. `as_dict()` rend tout
        # __dict__, dont `description` : jusqu'a 40 000 caracteres de la page lue
        # partaient dans cette reponse. C'est ce qui faisait la difference entre
        # une SSRF aveugle et une SSRF reflechie — la seconde se lit depuis un
        # navigateur. L'interface n'affiche que le nom de l'entreprise.
        lu = offre.as_dict()
        return {"ajoutee": {c: lu.get(c)
                            for c in ("id", "company", "title", "location", "url", "source")}}


@app.post("/api/generer-offre")
def generer_offre(corps: Offre, session: _comptes.Session = Depends(locataire)):
    """Rediger depuis une offre de la veille : la description est relue cote
    serveur a partir de son lien, l'interface n'a pas a la transporter."""
    with dedans(session):
        offre = veille.find(corps.id)
        if offre is None:
            raise HTTPException(status_code=404, detail="offre introuvable")
        # Avant la relecture distante : un mois plein n'a pas a payer un
        # aller-retour vers le site de l'offre pour apprendre qu'il est plein.
        _exiger_le_quota()
        try:
            texte = veille.fetch_description(offre)
        except (veille.ScoutError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if len(texte.strip()) < 200:
            raise HTTPException(status_code=422,
                                detail="la description lue est trop courte, ouvre l’offre "
                                       "et colle son texte")
        ident = _mettre_en_file({"texte": texte, "url": offre.url,
                                 "titre": f"{offre.company} — {offre.title}",
                                 "utilisateur": session.utilisateur})
        return {"id": ident, "en_file": file.instantane(session.utilisateur)["en_file"]}


@app.post("/api/veille/ecarter")
def ecarter_offre(corps: Cles, session: _comptes.Session = Depends(locataire)):
    with dedans(session):
        return veille.set_status(corps.cles, "ignore")


@app.get("/fichier")
def fichier(cle: str, session: _comptes.Session = Depends(locataire)):
    """Le document d'une candidature.

    LE CLIENT NE DONNE PLUS UN CHEMIN, IL DONNE UN IDENTIFIANT. L'ancienne
    version recevait une cle de fichier et la resolvait sous `out/`, avec une
    garde contre les `../..` — la bonne garde pour un chemin, mais elle
    protegeait une frontiere qui n'existe plus. La cle de stockage sort
    maintenant de la ligne, la ligne n'est rendue que si elle appartient a
    l'appelant, et la politique de stockage refuse de toute facon tout prefixe
    qui n'est pas le sien.
    """
    with dedans(session):
        trouve = suivi.document(cle)
        if trouve is None:
            raise HTTPException(status_code=404, detail="document introuvable")
        octets, nom = trouve
    # Content-Disposition en `attachment` et pas `inline` : un PDF servi inline
    # s'ouvre dans le visualiseur du navigateur, qui execute son JavaScript.
    #
    # LE NOM EST ENCODE DEUX FOIS, ET LA PREMIERE FOIS N'EST PAS DECORATIVE. Un
    # en-tete HTTP est du latin-1 : « Sillage — SE EMEA » contient un tiret
    # cadratin, que Starlette a refuse d'encoder — donc 500 sur le
    # telechargement, pour un nom d'entreprise parfaitement ordinaire. La forme
    # `filename*` (RFC 5987) porte l'UTF-8 pour les navigateurs qui la lisent,
    # `filename` garde un repli ASCII pour les autres.
    return Response(
        content=octets, media_type="application/pdf",
        headers={"Content-Disposition": _disposition(nom),
                 "X-Content-Type-Options": "nosniff"},
    )


def _disposition(nom: str) -> str:
    from urllib.parse import quote

    repli = nom.encode("ascii", "replace").decode("ascii").replace('"', "")
    return f"attachment; filename=\"{repli}\"; filename*=UTF-8''{quote(nom)}"


# -------------------------------------------------------------------- lancer


def run(port: int | None = None) -> None:
    """Sur 127.0.0.1 uniquement tant que ce n'est pas deploye."""
    import uvicorn

    p = port or config.port
    print(f"  Qandi  ->  http://127.0.0.1:{p}/", flush=True)
    if not config.supabase_prete:
        print("  ATTENTION : SUPABASE_URL / SUPABASE_ANON_KEY manquent dans .env — "
              "personne ne pourra se connecter.", flush=True)
    else:
        # Le repli en memoire marche, et c'est bien le probleme : sans cette
        # ligne, on ne saurait qu'au premier redemarrage en ligne que tout le
        # monde a ete deconnecte.
        try:
            persistantes = comptes.persistant()
        except Exception as exc:  # noqa: BLE001 — un avertissement, pas un refus de demarrer
            print(f"  ATTENTION : la base ne repond pas ({type(exc).__name__}) — "
                  "les sessions ne survivront pas au serveur.", flush=True)
        else:
            if not persistantes:
                print("  ATTENTION : sessions en memoire — un redemarrage deconnecte "
                      "tout le monde. Pose SUPABASE_SERVICE_KEY et applique "
                      "supabase/004_sessions.sql.", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=p, log_level="warning")


if __name__ == "__main__":
    run()
