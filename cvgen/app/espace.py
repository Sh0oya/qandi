"""L'espace d'un locataire sur le disque. Fermé par defaut.

Ce qui n'est pas encore en base vit dans des fichiers : le profil, le corpus,
les documents sources, la veille, les propositions de depot. Ces chemins etaient
des constantes derivees de `__file__` — c'est-a-dire que le repertoire
d'installation faisait office de frontiere de locataire. Avec un seul
utilisateur ca fonctionne ; avec deux, B lit le profil de A.

Trois choses seulement, mais elles decident de tout :

1. **Il n'y a pas de valeur par defaut.** Demander un chemin sans avoir dit de
   qui on parle leve `HorsLocataire`. Un oubli devient un plantage bruyant a la
   premiere requete, jamais une lecture chez le voisin. Le piege n° 1 du backlog
   dit qu'un prefixe de repertoire ne suffit pas — c'est vrai, et c'est
   exactement pourquoi le prefixe ne doit pas etre facultatif.

2. **L'identifiant est verifie avant de devenir un chemin.** Il vient de la
   reponse d'authentification, donc il est deja sur ; il est quand meme
   confronte a la forme d'un uuid, parce qu'un identifiant qui devient un
   segment de chemin est une remontee de repertoire en puissance, et qu'on ne
   fait pas dependre une garantie de la couche du dessus.

3. **Le contexte se pose explicitement.** `contextvars` ne traverse pas un
   `threading.Thread` : le worker le repose lui-meme, a partir du proprietaire
   inscrit dans le travail. C'est voulu — un contexte qui se propage tout seul
   se propage aussi la ou on ne l'attendait pas.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from cvgen.settings import ROOT

# Tous les espaces sous une seule racine, a cote du code plutot que dedans : un
# `git clean` ne doit pas pouvoir effacer les donnees de quelqu'un.
DONNEES = ROOT / "donnees"

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

_locataire: ContextVar[str] = ContextVar("locataire")
_client: ContextVar[object] = ContextVar("client")


class HorsLocataire(RuntimeError):
    """Un chemin a ete demande sans qu'on sache de qui il s'agit.

    Volontairement une exception. Rendre un chemin « par defaut » serait rendre
    celui de quelqu'un.
    """


def valide(utilisateur: str) -> str:
    identifiant = (utilisateur or "").strip().lower()
    if not UUID.match(identifiant):
        raise HorsLocataire(f"identifiant de locataire mal forme : {utilisateur!r}")
    return identifiant


def actuel() -> str:
    try:
        return _locataire.get()
    except LookupError as exc:
        raise HorsLocataire(
            "aucun locataire dans le contexte : ce code lit des donnees sans "
            "savoir a qui elles appartiennent"
        ) from exc


def pose() -> bool:
    """Y a-t-il un locataire ? Pour les rares endroits qui ont le droit de s'en passer."""
    try:
        _locataire.get()
    except LookupError:
        return False
    return True


def base():
    """Le client Supabase du locataire courant.

    IL PORTE LE JWT DE LA PERSONNE, pas la cle de service : c'est ce qui fait
    que les vingt politiques s'appliquent, et qu'un `select` sans clause `where`
    ne rend que ce qui appartient a l'appelant. Le prendre dans le contexte
    plutot que de le passer en argument a travers huit modules est un choix de
    volume de code — mais il ne coute aucune garantie, parce qu'il n'existe
    aucune valeur par defaut : hors contexte, ca leve.
    """
    try:
        return _client.get()
    except LookupError as exc:
        raise HorsLocataire(
            "aucun client de base dans le contexte : ce code interroge la base "
            "sans savoir au nom de qui"
        ) from exc


@contextmanager
def sous(utilisateur: str, client: object | None = None):
    """Le contexte d'un locataire, pose et repris proprement.

    Le jeton de `reset` est indispensable : dans un pool de threads, remettre la
    valeur precedente « a la main » remet celle qu'on croyait, pas celle qui
    etait la.
    """
    jeton = _locataire.set(valide(utilisateur))
    jeton_client = _client.set(client) if client is not None else None
    try:
        yield
    finally:
        _locataire.reset(jeton)
        if jeton_client is not None:
            _client.reset(jeton_client)


# ------------------------------------------------------------------ chemins


def racine(utilisateur: str | None = None) -> Path:
    return DONNEES / valide(utilisateur or actuel())


def profil_json(utilisateur: str | None = None) -> Path:
    return racine(utilisateur) / "profil" / "profile.json"


def corpus_txt(utilisateur: str | None = None) -> Path:
    return racine(utilisateur) / "profil" / "corpus.txt"


def sources(utilisateur: str | None = None) -> Path:
    return racine(utilisateur) / "profil" / "sources"


def sortie(utilisateur: str | None = None) -> Path:
    """Ou les documents se fabriquent avant de partir au stockage.

    Ce n'est plus une archive : le PDF de reference vit dans le bucket
    `documents`, sous `<uid>/<uuid>.pdf`. Ici, c'est un plan de travail.
    """
    return racine(utilisateur) / "travaux"


def veille_json(utilisateur: str | None = None) -> Path:
    return racine(utilisateur) / "veille.json"


def depots(utilisateur: str | None = None) -> Path:
    return racine(utilisateur) / "depots"


def preparer(utilisateur: str | None = None) -> Path:
    """Cree l'arborescence d'un locataire. Idempotent."""
    base = racine(utilisateur)
    for dossier in (base / "profil", base / "profil" / "sources",
                    base / "travaux", base / "depots"):
        dossier.mkdir(parents=True, exist_ok=True)
    return base
