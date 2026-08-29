"""Boards ATS publics : Greenhouse, Lever, Ashby.

Ces editeurs publient un JSON documente, sans authentification, precisement pour que
leurs offres soient reprises. C'est l'inverse exact du scraping : la donnee est
proposee, pas prise.

Contrepartie : on n'interroge pas un moteur de recherche mais des entreprises nommees.
Il faut donc une liste de boards a suivre. Elle se remplit dans profile.json, bloc
`veille`, cle `boards`. En echange la couverture est excellente sur la tech et les
startups, et la description arrive complete des la recherche, ce qui evite une
requete de detail par offre.
"""
from __future__ import annotations

import re
from html import unescape

from .base import ConnectorError, Query, RawOffer, get_json

# Chaque entree : (editeur, jeton du board). Le jeton est ce qui apparait dans l'URL
# publique du board de l'entreprise.
DEFAULT_BOARDS = [
    ("greenhouse", "stripe"),
    ("greenhouse", "figma"),
    ("lever", "palantir"),
    ("ashby", "openai"),
    ("ashby", "ramp"),
]

GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true"
LEVER = "https://api.lever.co/v0/postings/{}?mode=json"
ASHBY = "https://api.ashbyhq.com/posting-api/job-board/{}?includeCompensation=false"


def _texte(html: str) -> str:
    """Les trois editeurs rendent du HTML dans la description."""
    body = re.sub(r"<(br|/p|/li|/div|/h\d)[^>]*>", "\n", str(html or ""))
    body = re.sub(r"<[^>]+>", " ", body)
    body = unescape(body)
    body = "\n".join(line.strip() for line in body.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", body).strip()


def _greenhouse(token: str) -> list[RawOffer]:
    data = get_json(GREENHOUSE.format(token))
    out = []
    for job in data.get("jobs", []) or []:
        lieu = (job.get("location") or {}).get("name", "") if isinstance(job.get("location"), dict) else ""
        out.append(RawOffer(
            id=f"gh-{token}-{job.get('id')}",
            source=f"greenhouse:{token}",
            title=str(job.get("title") or ""),
            company=str(job.get("company_name") or token),
            location=str(lieu or ""),
            url=str(job.get("absolute_url") or ""),
            posted=str(job.get("first_published") or job.get("updated_at") or "")[:10],
            description=_texte(job.get("content")),
        ))
    return out


def _lever(token: str) -> list[RawOffer]:
    data = get_json(LEVER.format(token))
    out = []
    for job in data if isinstance(data, list) else []:
        cat = job.get("categories") or {}
        created = job.get("createdAt")
        # Lever donne un horodatage en millisecondes.
        posted = ""
        if isinstance(created, (int, float)):
            from datetime import datetime, timezone
            posted = datetime.fromtimestamp(created / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        out.append(RawOffer(
            id=f"lv-{token}-{job.get('id')}",
            source=f"lever:{token}",
            title=str(job.get("text") or ""),
            company=token,
            location=str(cat.get("location") or ""),
            url=str(job.get("hostedUrl") or job.get("applyUrl") or ""),
            posted=posted,
            description=str(job.get("descriptionPlain") or _texte(job.get("description"))),
        ))
    return out


def _ashby(token: str) -> list[RawOffer]:
    data = get_json(ASHBY.format(token))
    out = []
    for job in data.get("jobs", []) or []:
        out.append(RawOffer(
            id=f"ab-{token}-{job.get('id')}",
            source=f"ashby:{token}",
            title=str(job.get("title") or ""),
            company=token,
            location=str(job.get("location") or (job.get("address") or {}).get("postalAddress", {}).get("addressLocality") or ""),
            url=str(job.get("jobUrl") or job.get("applyUrl") or ""),
            posted=str(job.get("publishedAt") or "")[:10],
            description=str(job.get("descriptionPlain") or _texte(job.get("descriptionHtml"))),
        ))
    return out


FETCHERS = {"greenhouse": _greenhouse, "lever": _lever, "ashby": _ashby}


class ATSBoards:
    kind = "ats"
    label = "Boards ATS publics (Greenhouse, Lever, Ashby)"

    def __init__(self, boards: list | None = None):
        self.boards = [tuple(b) for b in (boards or DEFAULT_BOARDS) if len(tuple(b)) == 2]

    def available(self) -> tuple[bool, str]:
        if not self.boards:
            return False, "aucun board suivi, renseigne veille.boards dans profile.json"
        return True, f"{len(self.boards)} board(s) suivi(s)"

    def search(self, queries: list[Query], log=print) -> list[RawOffer]:
        """Recupere tout le board puis laisse `scout.judge` trancher.

        Les boards ATS n'ont pas de recherche par mot-cle : on prend le catalogue
        complet de chaque entreprise suivie. C'est acceptable parce qu'il s'agit
        d'entreprises explicitement choisies, et le filtre local est deja fait pour
        ecarter les deux tiers d'un flux bruite.
        """
        out: list[RawOffer] = []
        for editeur, token in self.boards:
            fetch = FETCHERS.get(editeur)
            if fetch is None:
                log(f"  editeur inconnu, ignore : {editeur}")
                continue
            try:
                offres = fetch(token)
            except ConnectorError as exc:
                log(f"  {editeur}:{token} : {exc}")
                continue
            out.extend(offres)
            log(f"  {editeur + ':' + token:<28} {len(offres):>4} offres au catalogue")
        return out
