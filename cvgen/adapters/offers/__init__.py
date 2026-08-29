"""Sources d'offres, et construction des requetes depuis le profil.

Ce paquet ne contient que des sources *pull*, celles que le serveur va interroger.
L'extension et le collage manuel restent en dehors, deliberement : ce sont des
sources *push*, declenchees par l'utilisateur sur une page qu'il consulte. Un
connecteur enregistre ici est un connecteur qu'une tache planifiee finira par
appeler, ce qui doit rester impossible pour un site qui ne l'autorise pas.
"""
from __future__ import annotations

from .ats import ATSBoards
from .base import ConnectorError, OfferSource, Query, RawOffer
from .france_travail import FranceTravail

__all__ = ["ATSBoards", "ConnectorError", "FranceTravail", "OfferSource", "Query",
           "RawOffer", "build_sources", "build_queries", "MAX_QUERIES"]

# France Travail rend beaucoup par requete ; au-dela d'une dizaine d'intitules la
# passe s'allonge sans rien apporter, le filtre local ecartant deja le surplus.
MAX_QUERIES = 10


def build_sources(veille: dict) -> list:
    """Instancie les sources activees. L'ordre fixe l'ordre d'interrogation."""
    boards = veille.get("boards") or None
    return [FranceTravail(), ATSBoards(boards)]


def build_queries(veille: dict, profile: dict | None = None) -> list[Query]:
    """Construit les requetes a partir du profil, pas d'une liste figee dans le code.

    Deux chemins. Si `veille.requetes` est renseigne, il fait autorite : c'est une
    intention explicite. Sinon les requetes sont derivees de `veille.titres_recherches`,
    qui vit deja dans profile.json et decrit ce que la personne vise. Le lieu vient
    de `profile.localisation`, avec repli sur la premiere requete explicite.

    C'est ce qui rend la veille personnelle sans rien demander de plus : le profil
    est deja la source de verite du CV, il devient celle de la recherche.
    """
    lieu = ""
    if isinstance(profile, dict):
        bloc = profile.get("profile") or {}
        lieu = str(bloc.get("localisation") or "").split("(")[0].strip()

    explicites = veille.get("requetes") or []
    if explicites:
        return [
            Query(terms=str(e.get("q", "")).strip(),
                  place=str(e.get("lieu", "") or lieu).strip())
            for e in explicites if str(e.get("q", "")).strip()
        ][:MAX_QUERIES]

    titres = [str(t).strip() for t in (veille.get("titres_recherches") or []) if str(t).strip()]
    # Les intitules d'une ou deux lettres ('fde') ne font pas une requete utile :
    # ils servent au filtre local, pas a la recherche.
    titres = [t for t in titres if len(t) >= 6]
    return [Query(terms=t, place=lieu) for t in titres[:MAX_QUERIES]]
