"""Contrat commun aux sources d'offres.

Chaque connecteur rend des `RawOffer`. Le tri, la deduplication et le classement
restent dans `scout.py` : ils sont agnostiques de la source et c'est la vraie valeur
accumulee du projet. Seule la couche de recuperation change.

Regle qui gouverne ce paquet : on n'interroge que des sources qui publient leurs
donnees pour etre consommees. Une API officielle, un board ATS documente, ou un
agregateur sous contrat. Pas de scraping d'un site qui l'interdit, quelle que soit la
facilite technique.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Protocol

# On s'identifie honnetement. Un User-Agent de navigateur usurpe serait le premier
# signe qu'on fait quelque chose qu'on prefererait ne pas assumer.
UA = "cvgen/1.0 (veille d'emploi personnelle; +https://github.com/cvgen)"

TIMEOUT = 20


class ConnectorError(RuntimeError):
    """Echec de recuperation. Le message doit dire quoi faire, pas seulement ce qui casse."""


@dataclass
class RawOffer:
    """Offre telle que la rend une source, avant tout jugement."""

    id: str
    source: str
    title: str
    company: str
    location: str
    url: str
    posted: str = ""            # AAAA-MM-JJ, chaine vide si la source ne la donne pas
    description: str = ""       # deja complete chez la plupart des sources
    extra: dict = field(default_factory=dict)


@dataclass
class Query:
    terms: str
    place: str = ""
    since_days: int = 30


class OfferSource(Protocol):
    """Une source *pull* : le serveur va chercher.

    L'extension et le collage manuel n'implementent volontairement pas ce protocole.
    Ce sont des sources *push* : c'est l'utilisateur qui envoie, depuis la page qu'il
    consulte. Les melanger permettrait a une tache planifiee d'aller interroger un site
    qui ne l'autorise pas, ce que cette asymetrie rend impossible par construction.
    """

    kind: str
    label: str

    def available(self) -> tuple[bool, str]:
        """(utilisable, raison). Une source sans identifiants n'est pas une erreur."""
        ...

    def search(self, queries: list[Query], log=print) -> list[RawOffer]:
        ...


def get_json(url: str, headers: dict | None = None, timeout: int = TIMEOUT):
    """GET JSON avec des erreurs lisibles. Les connecteurs ne parsent jamais de HTML."""
    request = urllib.request.Request(url, headers={"User-Agent": UA,
                                                   "Accept": "application/json",
                                                   **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:200]
        if exc.code == 429:
            raise ConnectorError("la source limite le debit (429), reessaie plus tard") from None
        raise ConnectorError(f"HTTP {exc.code} sur {url}\n{detail}") from None
    except urllib.error.URLError as exc:
        raise ConnectorError(f"source injoignable : {exc.reason}") from None
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        raise ConnectorError(f"reponse non JSON depuis {url}") from None
