"""Suivi de candidature : adaptateur de presentation au-dessus de `applications`.

Ce module ne detient plus d'etat. Il ne fait plus que projeter une `Application` vers
la forme qu'attend l'interface, et resoudre un chemin de PDF sans sortir de `out/`.

Ce qu'il faisait avant : un `rglob` recursif sur tout `out/` **a chaque appel**, plus
la lecture d'un second fichier pour les etapes, sans verrou ni index. C'etait la base
de donnees. Elle est maintenant dans `applications.py`, et le jour ou PostgreSQL
arrive, seul ce module-la change.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from cvgen.settings import OUT_DIR

from . import applications as _apps
from .applications import (APPLIED, BOARD_STAGES, INTERVIEW, OFFER, REJECTED,  # noqa: F401
                           SPOTTED, STAGE_LABELS, STAGES)


@dataclass
class Entry:
    """Vue d'une candidature pour l'interface.

    `key` est l'identifiant de la candidature, plus le chemin d'un PDF : une
    candidature reperee mais pas encore redigee n'a pas de document, et doit quand
    meme pouvoir vivre dans le tableau. C'est precisement ce que l'ancien modele ne
    savait pas representer.
    """

    key: str
    pdf: Path | None
    has_document: bool
    company: str
    job_title: str
    location: str
    score: int | None
    trajectory_score: int | None
    trajectory_rationale: str
    angle: str
    score_rationale: str
    matched_keywords: list[str]
    missing_requirements: list[str]
    missing_info: list[str]
    exclusion_warning: str
    application_contact: str
    cover_letter: str
    offer_url: str
    language: str
    generated_at: str
    pages: int
    relevance: int = 0
    verdict: str = ""
    trims: list[str] = field(default_factory=list)
    apports: list[str] = field(default_factory=list)
    impasses: list[str] = field(default_factory=list)
    stage: str = SPOTTED
    stage_at: str = ""
    # La source etait perdue a la frontiere : la carte affiche desormais une
    # pastille (FT, GH, LV...) et en a besoin.
    source: str = ""

    def as_dict(self) -> dict:
        data = self.__dict__.copy()
        data["pdf"] = str(self.pdf) if self.pdf else ""
        return data


def _to_entry(a: _apps.Application) -> Entry:
    return Entry(
        key=a.id,
        pdf=(OUT_DIR / a.document_key) if a.document_key else None,
        has_document=a.has_document,
        company=a.company or "Entreprise inconnue",
        job_title=a.job_title or "Poste inconnu",
        location=a.location,
        # Le score affiche est celui du CV s'il existe, sinon l'estimation de la
        # pre-evaluation. Les confondre serait faux ; ne rien montrer, inutile.
        score=a.match_score if a.match_score is not None else a.match_estimate,
        trajectory_score=(a.trajectory_score if a.trajectory_score is not None
                          else a.trajectory_estimate),
        trajectory_rationale=a.trajectory_rationale,
        angle=a.angle,
        score_rationale=a.score_rationale or a.verdict,
        matched_keywords=a.matched_keywords,
        missing_requirements=a.missing_requirements,
        missing_info=a.missing_info,
        exclusion_warning=a.exclusion_warning,
        application_contact=a.application_contact,
        cover_letter=a.cover_letter,
        offer_url=a.url,
        language=a.language,
        generated_at=a.generated_at or a.posted,
        pages=a.pages,
        relevance=a.relevance,
        verdict=a.verdict,
        trims=a.trims,
        apports=a.apports,
        impasses=a.impasses,
        stage=a.stage,
        stage_at=a.stage_at,
        source=a.source,
    )


def load_entries() -> list[Entry]:
    return [_to_entry(a) for a in _apps.load() if not a.archived]


def set_stage(keys: list[str], stage: str) -> dict:
    return _apps.set_stage(keys, stage)


def archive(keys: list[str]) -> dict:
    return _apps.archive(keys, True)


def counts() -> dict:
    return _apps.counts()


def resolve_pdf(key: str) -> Path | None:
    """Resout une cle vers un PDF, sans sortir de out/.

    Le parametre vient d'une URL : sans cette verification, un '../..' permettrait de
    lire n'importe quel fichier de la machine via le serveur local.
    """
    if not key:
        return None
    candidat = (OUT_DIR / key).resolve()
    racine = OUT_DIR.resolve()
    try:
        candidat.relative_to(racine)
    except ValueError:
        return None
    if candidat.suffix.lower() != ".pdf" or not candidat.is_file():
        return None
    return candidat
