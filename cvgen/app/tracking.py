"""Suivi de candidature : adaptateur de presentation au-dessus de `applications`.

Ce module ne detient aucun etat. Il projette une `Application` vers la forme
qu'attend l'interface, et sert le document d'une candidature.

Ce qu'il faisait il y a deux versions : un `rglob` recursif sur tout `out/` **a
chaque appel**, plus la lecture d'un second fichier pour les etapes, sans verrou
ni index. C'etait la base de donnees. Elle est maintenant dans Postgres, et la
phrase ecrite ici en prevision de ce jour — « seul ce module-la change » — s'est
averee juste a une chose pres : le document aussi a demenage.

LE DOCUMENT N'EST PLUS UN CHEMIN. Il vit dans le bucket `documents`, sous
`<uid>/<uuid>.pdf`, et se lit avec le JWT de la personne. Ce que ca supprime :

    `resolve_pdf` verifiait qu'une cle venue de l'URL ne sortait pas de `out/`.
    C'etait la bonne garde pour un chemin de fichier — mais elle protegeait une
    frontiere qui n'existe plus. Aujourd'hui la cle n'est jamais fournie par le
    client : on lui demande un IDENTIFIANT de candidature, la base rend la cle
    du document si la ligne lui appartient, et la politique de stockage refuse
    de toute facon tout prefixe qui n'est pas le sien. Trois refus au lieu d'un,
    dont deux que le code de l'application ne peut pas oublier.

    Ca corrige au passage un bug ecrit mais jamais declenche : l'interface
    passait `Entry.key` (= l'identifiant) la ou `resolve_pdf` attendait
    `document_key`. Des qu'une generation se serait rattachee a une offre deja
    reperee, « voir le PDF » aurait rendu 404.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import applications as _apps
from . import espace
from .applications import (APPLIED, BOARD_STAGES, INTERVIEW, OFFER, REJECTED,  # noqa: F401
                           SPOTTED, STAGE_LABELS, STAGES)

BUCKET = "documents"


@dataclass
class Entry:
    """Vue d'une candidature pour l'interface.

    `key` est l'identifiant de la candidature, pas le chemin d'un document : une
    candidature reperee mais pas encore redigee n'a pas de document, et doit
    quand meme pouvoir vivre dans le tableau. C'est precisement ce que l'ancien
    modele ne savait pas representer.
    """

    key: str
    document: str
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
    # La source etait perdue a la frontiere : la carte affiche une pastille
    # (FT, GH, LV...) et en a besoin.
    source: str = ""

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def _to_entry(a: _apps.Application) -> Entry:
    return Entry(
        key=a.id,
        document=a.document_key,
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
    return [_to_entry(a) for a in _apps.load(inclure_ecartees=False)]


def entry(identifiant: str) -> Entry | None:
    a = _apps.get(identifiant)
    return _to_entry(a) if a else None


def set_stage(keys: list[str], stage: str) -> dict:
    return _apps.set_stage(keys, stage)


def archive(keys: list[str]) -> dict:
    return _apps.archive(keys, True)


def counts() -> dict:
    return _apps.counts()


# ------------------------------------------------------------------ documents


def document(identifiant: str) -> tuple[bytes, str] | None:
    """Les octets du document d'une candidature, et le nom a proposer.

    Le client donne un IDENTIFIANT DE CANDIDATURE et rien d'autre. Il ne choisit
    ni prefixe, ni chemin, ni extension : la cle de stockage sort de la ligne,
    et la ligne ne lui est rendue que si elle est a lui.
    """
    candidature = _apps.get(identifiant)
    if candidature is None or not candidature.document_key:
        return None
    try:
        octets = espace.base().storage.from_(BUCKET).download(candidature.document_key)
    except Exception:              # noqa: BLE001 — objet absent, ou refuse par la politique
        return None
    if not octets:
        return None
    nom = _nom_lisible(candidature)
    return bytes(octets), nom


def _nom_lisible(a: _apps.Application) -> str:
    """Le nom que verra la personne en enregistrant le fichier.

    Il vit ici et pas dans la cle de stockage : sortir le patronyme des
    identifiants n'aurait servi a rien s'il restait dans un chemin qui voyage
    dans les URL signees.
    """
    morceaux = [m for m in (a.company, a.job_title) if m]
    base = " — ".join(morceaux) or "candidature"
    propre = "".join(c if c.isalnum() or c in " -_—" else " " for c in base).strip()
    return f"{propre[:80]}.pdf"


def televerser(identifiant: str, contenu: bytes, extension: str = "pdf") -> str:
    """Range un document sous `<uid>/<uuid>.<ext>` et rend sa cle.

    Le prefixe est l'identifiant du locataire courant, jamais une valeur venue
    d'ailleurs : la politique `objet_du_locataire` le compare a `auth.uid()` et
    refuse aussi bien un chemin absolu qu'un saut de repertoire.
    """
    cle = f"{espace.actuel()}/{identifiant}.{extension}"
    type_mime = ("application/pdf" if extension == "pdf" else
                 "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    espace.base().storage.from_(BUCKET).upload(
        cle, contenu, {"content-type": type_mime, "upsert": "true"})
    return cle
