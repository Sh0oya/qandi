"""Reprise des trois anciens magasins vers l'entite `Application`.

Le point delicat est l'appariement. Une trace ne porte pas l'identifiant de l'offre
dont elle vient — seulement son URL. On rapproche donc par URL exacte, puis par
entreprise + intitule normalises. Ce qui ne s'apparie pas devient une candidature a
part entiere : une offre sans CV reste une piste, un CV sans offre reste une
candidature reelle. Perdre l'un ou l'autre serait pire que de garder un doublon.

Ce module est jetable : une fois la reprise faite, il ne sert plus. Il reste au depot
parce qu'une reprise de donnees non reproductible est une reprise qu'on ne peut pas
verifier.
"""
from __future__ import annotations

import json
import unicodedata
from pathlib import Path

from cvgen.settings import OUT_DIR

from .applications import (APPLIED, Application, REJECTED, SPOTTED, load, save)

SCOUT = OUT_DIR / ".scout.json"
REVIEW = OUT_DIR / ".review.json"

# Ancien modele de la relecture. `valide` signifiait « ce CV est bon », pas « je l'ai
# envoye » : il redevient donc `reperee`. `ecarte` signifiait « je l'abandonne », ce
# qui n'est pas un refus d'employeur : il devient archive, pas refuse.
LEGACY_STAGE = {"nouveau": SPOTTED, "valide": SPOTTED, "ecarte": None,
                SPOTTED: SPOTTED, APPLIED: APPLIED, "entretien": "entretien",
                "offre": "offre", REJECTED: REJECTED}


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFD", str(text or "").lower().strip())
    return "".join(c for c in text if not unicodedata.combining(c))


def _cle_metier(company: str, title: str) -> tuple[str, str]:
    return (_fold(company), _fold(title))


def _lire(chemin: Path) -> dict | list:
    if not chemin.exists():
        return {}
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _traces() -> list[dict]:
    out = []
    if not OUT_DIR.exists():
        return out
    for chemin in sorted(OUT_DIR.rglob("*.json")):
        if chemin.name.startswith("."):
            continue
        try:
            data = json.loads(chemin.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        pdf = chemin.with_suffix(".pdf")
        if not isinstance(data, dict) or not data.get("result") or not pdf.exists():
            continue
        data["_key"] = pdf.relative_to(OUT_DIR).as_posix()
        out.append(data)
    return out


def _depuis_trace(trace: dict, etape: str, stage_at: str) -> Application:
    res = trace["result"]
    rendu = trace.get("render") or {}
    traj = res.get("trajectory") or {}
    return Application(
        id=trace["_key"],
        company=str(res.get("company") or "Entreprise inconnue"),
        job_title=str(res.get("job_title") or "Poste inconnu"),
        location=str(res.get("location") or ""),
        url=str(trace.get("offer_url") or ""),
        source="genere",
        document_key=trace["_key"],
        generated_at=str(trace.get("generated_at") or ""),
        match_score=res.get("match_score") if isinstance(res.get("match_score"), int) else None,
        trajectory_score=(res.get("trajectory_score")
                          if isinstance(res.get("trajectory_score"), int) else None),
        score_rationale=str(res.get("score_rationale") or ""),
        trajectory_rationale=str(traj.get("rationale") or ""),
        apports=[str(x) for x in (traj.get("apports") or [])],
        impasses=[str(x) for x in (traj.get("impasses") or [])],
        angle=str(res.get("angle") or ""),
        language=str(res.get("language") or "fr"),
        pages=int(rendu.get("pages") or 1),
        trims=[str(t) for t in (rendu.get("trims") or [])],
        matched_keywords=[str(x) for x in (res.get("matched_keywords") or [])],
        missing_requirements=[str(x) for x in (res.get("missing_requirements") or [])],
        missing_info=[str(x) for x in (res.get("missing_info") or [])],
        exclusion_warning=str(res.get("exclusion_warning") or ""),
        application_contact=str(res.get("application_contact") or ""),
        cover_letter=str(res.get("cover_letter") or ""),
        stage=etape,
        stage_at=stage_at,
    )


def _depuis_offre(offre: dict) -> Application:
    return Application(
        id=f"offre-{offre.get('id')}",
        company=str(offre.get("company") or ""),
        job_title=str(offre.get("title") or ""),
        location=str(offre.get("location") or ""),
        url=str(offre.get("url") or ""),
        source=str(offre.get("source") or ""),
        posted=str(offre.get("posted") or ""),
        relevance=int(offre.get("score") or 0),
        reasons=[str(r) for r in (offre.get("reasons") or [])],
        match_estimate=offre.get("match_estimate"),
        trajectory_estimate=offre.get("trajectory_estimate"),
        verdict=str(offre.get("verdict") or ""),
        apports=[str(x) for x in (offre.get("apports") or [])],
        impasses=[str(x) for x in (offre.get("impasses") or [])],
        stage=SPOTTED,
        archived=offre.get("status") == "ignore",
    )


def run(dry: bool = False) -> dict:
    """Fusionne les trois magasins. Rend un rapport chiffre, verifiable."""
    review = _lire(REVIEW)
    review = review if isinstance(review, dict) else {}
    offres = (_lire(SCOUT) or {}).get("offers", []) if isinstance(_lire(SCOUT), dict) else []

    applications: list[Application] = []
    par_url: dict[str, Application] = {}
    par_metier: dict[tuple, Application] = {}

    # 1. Une candidature par trace : c'est le fait le plus concret dont on dispose.
    for trace in _traces():
        etat = review.get(trace["_key"]) or {}
        ancien = etat.get("stage") or etat.get("status")
        etape = LEGACY_STAGE.get(ancien, SPOTTED)
        app = _depuis_trace(trace, etape or SPOTTED, str(etat.get("at") or ""))
        app.archived = etape is None          # ancien 'ecarte' : abandon, pas refus
        applications.append(app)
        if app.url:
            par_url.setdefault(app.url, app)
        par_metier.setdefault(_cle_metier(app.company, app.job_title), app)

    # 2. Les offres, fusionnees dans une candidature existante quand on les reconnait.
    fusion_url = fusion_metier = neuves = 0
    for offre in offres:
        cible = par_url.get(str(offre.get("url") or "")) if offre.get("url") else None
        if cible is not None:
            fusion_url += 1
        else:
            cible = par_metier.get(_cle_metier(offre.get("company"), offre.get("title")))
            if cible is not None:
                fusion_metier += 1
        if cible is not None:
            # L'offre enrichit la candidature : pertinence, pre-evaluation, fraicheur.
            cible.source = cible.source or str(offre.get("source") or "")
            cible.posted = cible.posted or str(offre.get("posted") or "")
            cible.relevance = cible.relevance or int(offre.get("score") or 0)
            cible.reasons = cible.reasons or [str(r) for r in (offre.get("reasons") or [])]
            if cible.match_estimate is None:
                cible.match_estimate = offre.get("match_estimate")
            if cible.trajectory_estimate is None:
                cible.trajectory_estimate = offre.get("trajectory_estimate")
            cible.verdict = cible.verdict or str(offre.get("verdict") or "")
            continue
        applications.append(_depuis_offre(offre))
        neuves += 1

    if not dry:
        save(applications)

    avec_doc = sum(1 for a in applications if a.has_document)
    return {
        "total": len(applications),
        "depuis_traces": len(applications) - neuves,
        "offres_sans_cv": neuves,
        "fusions_par_url": fusion_url,
        "fusions_par_entreprise_intitule": fusion_metier,
        "avec_document": avec_doc,
        "archivees": sum(1 for a in applications if a.archived),
        "par_etape": {s: sum(1 for a in applications if a.stage == s and not a.archived)
                      for s in (SPOTTED, APPLIED, "entretien", "offre", REJECTED)},
    }
