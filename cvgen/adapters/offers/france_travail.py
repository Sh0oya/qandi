"""API Offres d'emploi de France Travail.

Source officielle, gratuite, sous **Licence Ouverte 2.0** : la reutilisation
commerciale est explicitement autorisee. C'est la difference de nature avec un
endpoint scrape, et c'est ce qui rend cette source utilisable dans un produit paye.

Inscription sur https://francetravail.io/inscription puis creation d'une application
avec l'API « Offres d'emploi v2 ». On obtient un identifiant et une cle a poser dans
`.env` sous FT_CLIENT_ID et FT_CLIENT_SECRET.

Le quota annonce est de l'ordre de 10 appels par seconde. On reste tres en dessous :
une passe de veille fait une requete par intitule cible.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from .base import UA, ConnectorError, Query, RawOffer, get_json

TOKEN_URL = ("https://entreprise.francetravail.fr/connexion/oauth2/access_token"
             "?realm=%2Fpartenaire")
SEARCH_URL = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"
SCOPE = "api_offresdemploiv2 o2dsoffre"

# L'API borne `publieeDepuis` a un jeu de valeurs, pas un entier libre.
PUBLIEE_DEPUIS = (1, 3, 7, 14, 31)

PAGE = 50          # `range` est inclusif : 0-49 rend 50 resultats
DELAY = 0.4        # tres en dessous du quota, on surveille un marche


def _publiee_depuis(jours: int) -> int:
    """Arrondit au palier accepte immediatement superieur."""
    for palier in PUBLIEE_DEPUIS:
        if jours <= palier:
            return palier
    return PUBLIEE_DEPUIS[-1]


class FranceTravail:
    kind = "france_travail"
    label = "API France Travail (Licence Ouverte 2.0)"

    def __init__(self, client_id: str = "", client_secret: str = ""):
        self.client_id = client_id or os.getenv("FT_CLIENT_ID", "").strip()
        self.client_secret = client_secret or os.getenv("FT_CLIENT_SECRET", "").strip()
        self._token = ""
        self._expire = 0.0

    def available(self) -> tuple[bool, str]:
        if not (self.client_id and self.client_secret):
            return False, ("identifiants absents. Inscris-toi sur francetravail.io, "
                           "cree une application avec l'API « Offres d'emploi v2 », "
                           "puis renseigne FT_CLIENT_ID et FT_CLIENT_SECRET dans .env")
        return True, "identifiants presents"

    # ------------------------------------------------------------------ auth

    def _access_token(self) -> str:
        """Jeton client_credentials, garde en memoire jusqu'a sa peremption."""
        if self._token and time.time() < self._expire - 30:
            return self._token
        ok, raison = self.available()
        if not ok:
            raise ConnectorError(raison)
        data = urllib.parse.urlencode({
            "grant_type": "client_credentials",
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "scope": SCOPE,
        }).encode("utf-8")
        request = urllib.request.Request(
            TOKEN_URL, data=data, method="POST",
            headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:200]
            raise ConnectorError(
                f"France Travail refuse les identifiants (HTTP {exc.code}).\n{detail}\n"
                "Verifie FT_CLIENT_ID / FT_CLIENT_SECRET et que l'API « Offres d'emploi v2 » "
                "est bien activee sur ton application."
            ) from None
        except urllib.error.URLError as exc:
            raise ConnectorError(f"France Travail injoignable : {exc.reason}") from None

        self._token = str(payload.get("access_token") or "")
        self._expire = time.time() + float(payload.get("expires_in") or 1500)
        if not self._token:
            raise ConnectorError("France Travail n'a pas rendu de jeton d'acces")
        return self._token

    # ------------------------------------------------------------------ recherche

    def _page(self, query: Query, debut: int) -> list[dict]:
        params = {
            "motsCles": query.terms,
            "publieeDepuis": _publiee_depuis(query.since_days),
            "range": f"{debut}-{debut + PAGE - 1}",
            "sort": 1,                     # 1 = par date de creation decroissante
        }
        if query.place:
            params["commune"] = query.place if query.place.isdigit() else ""
            if not params["commune"]:
                params.pop("commune")
                params["departement"] = _departement(query.place)
                if not params["departement"]:
                    params.pop("departement")
        url = f"{SEARCH_URL}?{urllib.parse.urlencode({k: v for k, v in params.items() if v != ''})}"
        data = get_json(url, headers={"Authorization": f"Bearer {self._access_token()}"})
        # Une reponse vide rend 204 sans corps, get_json leve alors sur le JSON.
        return (data or {}).get("resultats", []) or []

    def search(self, queries: list[Query], log=print) -> list[RawOffer]:
        out: list[RawOffer] = []
        vus: set[str] = set()
        for query in queries:
            try:
                lot = self._page(query, 0)
            except ConnectorError as exc:
                log(f"  {query.terms} : {exc}")
                # Un echec d'identifiants se repetera a chaque requete : inutile
                # d'insister vingt fois pour afficher vingt fois la meme chose.
                if "identifiants" in str(exc) or "refuse" in str(exc):
                    break
                continue
            neufs = 0
            for brut in lot:
                offre = _to_offer(brut)
                if offre.id in vus:
                    continue
                vus.add(offre.id)
                out.append(offre)
                neufs += 1
            log(f"  {query.terms:<32} {neufs:>4} offres")
            time.sleep(DELAY)
        return out


def _to_offer(brut: dict) -> RawOffer:
    entreprise = brut.get("entreprise") or {}
    lieu = brut.get("lieuTravail") or {}
    origine = brut.get("origineOffre") or {}
    identifiant = str(brut.get("id") or "")
    return RawOffer(
        id=f"ft-{identifiant}",
        source="france_travail",
        title=str(brut.get("intitule") or ""),
        company=str(entreprise.get("nom") or "entreprise non precisee"),
        location=str(lieu.get("libelle") or ""),
        url=str(origine.get("urlOrigine")
                or f"https://candidat.francetravail.fr/offres/recherche/detail/{identifiant}"),
        posted=str(brut.get("dateCreation") or "")[:10],
        description=str(brut.get("description") or ""),
        extra={"typeContrat": str(brut.get("typeContratLibelle") or brut.get("typeContrat") or "")},
    )


_DEPARTEMENTS = {
    "paris": "75", "ile-de-france": "75", "lyon": "69", "marseille": "13",
    "toulouse": "31", "bordeaux": "33", "lille": "59", "nantes": "44",
    "rennes": "35", "strasbourg": "67", "montpellier": "34", "nice": "06",
}


def _departement(place: str) -> str:
    """Traduit un nom de ville courant en code departement.

    L'API attend un code INSEE de commune ou un numero de departement, jamais un nom
    en clair. Une table courte couvre les grandes villes ; au-dela, la recherche se
    fait sans filtre geographique et `scout.judge` bonifie ensuite sur le lieu.
    """
    from cvgen.app.watch import _fold

    cle = _fold(place).split(",")[0].strip()
    return _DEPARTEMENTS.get(cle, "")
