"""La candidature : entite unique du suivi.

Avant, la meme recherche d'emploi vivait dans trois magasins qui ne se parlaient pas :

- `.scout.json`  — les offres reperees, avec leur propre statut `nouveau|ignore|envoye`
- `.review.json` — les CV generes, avec leur propre etape de pipeline
- `out/AAAA-MM-JJ/*.json` — les traces, seule source des scores et du contenu

Le cout de cette separation etait mesurable : sur 58 traces, **7 seulement**
correspondaient a une offre de la veille. 53 offres n'avaient jamais produit de CV,
51 CV ne venaient d'aucune offre suivie. Le tableau de bord affichait « 53 a trier »
et « 55 CV » comme deux univers, alors que c'est le meme entonnoir.

Ici, l'offre n'est plus un objet parallele : c'est un **attribut** de la candidature.
Une candidature peut exister sans document (reperee, pas encore redigee) ; un document
ne peut pas exister sans candidature. Ca supprime le statut `envoye`, la synchronisation
implicite entre deux fichiers, et le parcours recursif de `out/` a chaque affichage.

Le stockage reste un fichier JSON tant que PostgreSQL n'est pas la. Ce qui compte est
que le *modele* soit juste : le remplacer par une table ne changera que `_load`/`_save`.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime

from cvgen.settings import OUT_DIR

STORE = OUT_DIR / ".applications.json"

# Etapes du pipeline. `refusee` est terminale mais reste une etape : une candidature
# refusee garde son histoire, elle quitte seulement le tableau.
SPOTTED = "reperee"
APPLIED = "postulee"
INTERVIEW = "entretien"
OFFER = "offre"
REJECTED = "refusee"
STAGES = (SPOTTED, APPLIED, INTERVIEW, OFFER, REJECTED)
BOARD_STAGES = (SPOTTED, APPLIED, INTERVIEW, OFFER)

STAGE_LABELS = {SPOTTED: "Reperee", APPLIED: "Postulee", INTERVIEW: "Entretien",
                OFFER: "Offre", REJECTED: "Refusee"}


@dataclass
class Application:
    id: str

    # --- l'offre, comme attributs et non comme objet separe ---
    company: str = ""
    job_title: str = ""
    location: str = ""
    url: str = ""
    source: str = ""
    posted: str = ""
    # Pertinence de tri, calculee en local et gratuitement. A ne pas confondre avec
    # les deux notes du modele.
    relevance: int = 0
    reasons: list[str] = field(default_factory=list)

    # --- pre-evaluation, avant toute generation ---
    match_estimate: int | None = None
    trajectory_estimate: int | None = None
    verdict: str = ""
    apports: list[str] = field(default_factory=list)
    impasses: list[str] = field(default_factory=list)

    # --- generation, absente tant que le CV n'est pas redige ---
    document_key: str = ""        # chemin du PDF relatif a out/
    generated_at: str = ""
    match_score: int | None = None
    trajectory_score: int | None = None
    score_rationale: str = ""
    trajectory_rationale: str = ""
    angle: str = ""
    language: str = "fr"
    pages: int = 0
    matched_keywords: list[str] = field(default_factory=list)
    missing_requirements: list[str] = field(default_factory=list)
    missing_info: list[str] = field(default_factory=list)
    exclusion_warning: str = ""
    application_contact: str = ""
    cover_letter: str = ""
    trims: list[str] = field(default_factory=list)

    # --- pipeline ---
    stage: str = SPOTTED
    stage_at: str = ""
    # Remplace l'ancien statut `ignore` : ecartee de la veille sans etre refusee par
    # un employeur. Les deux etaient confondus, ce qui ecrivait une histoire fausse.
    archived: bool = False

    @property
    def has_document(self) -> bool:
        return bool(self.document_key)

    def as_dict(self) -> dict:
        data = asdict(self)
        data["has_document"] = self.has_document
        return data


# --------------------------------------------------------------------- stockage


class MagasinIllisible(RuntimeError):
    """Le fichier existe mais ne se lit pas. On refuse de continuer.

    C'est deliberement une exception et non une liste vide. Avant, un fichier
    abime etait rattrape et rendu comme « aucune candidature » — et la premiere
    ecriture qui suivait gravait ce vide par-dessus les donnees. Un octet de
    travers effacait tout, en silence.

    Un magasin qui refuse de s'ouvrir est reparable. Un magasin qui s'ouvre vide
    ne l'est pas.
    """


# Le cycle lire-modifier-ecrire n'est pas atomique, et les routes FastAPI sont
# declarees en `def` : Starlette les execute donc dans un pool de threads, en
# parallele. Deux deplacements de cartes simultanes se relisaient l'un l'autre et
# l'un des deux etait perdu.
_verrou = threading.RLock()


def _load_raw() -> list[dict]:
    if not STORE.exists():
        return []
    try:
        brut = STORE.read_text(encoding="utf-8")
    except OSError as exc:
        raise MagasinIllisible(f"{STORE} est illisible : {exc}") from exc
    try:
        data = json.loads(brut)
    except json.JSONDecodeError as exc:
        raise MagasinIllisible(
            f"{STORE} n'est pas un JSON valide (ligne {exc.lineno}). "
            f"Une copie de la version precedente existe peut-etre sous "
            f"{STORE.name}{_SUFFIXE_COPIE}. Rien n'a ete ecrit."
        ) from exc
    return data.get("applications", []) if isinstance(data, dict) else []


def _champs() -> set[str]:
    return set(Application.__dataclass_fields__)


def load() -> list[Application]:
    connus = _champs()
    out = []
    for brut in _load_raw():
        if isinstance(brut, dict) and brut.get("id"):
            out.append(Application(**{k: v for k, v in brut.items() if k in connus}))
    out.sort(key=lambda a: (a.generated_at or a.posted or "", a.id), reverse=True)
    return out


_SUFFIXE_COPIE = ".precedent"


def save(applications: list[Application]) -> None:
    """Ecrit le magasin sans jamais laisser un fichier a moitie ecrit.

    ECRITURE ATOMIQUE. write_text tronque le fichier PUIS ecrit : un plantage, un
    disque plein ou une seconde ecriture pendant ce laps laissaient un JSON
    coupe au milieu. On ecrit a cote, on remplace d'un coup — os.replace est
    atomique sur Windows comme sur POSIX.

    UNE COPIE DE LA VERSION PRECEDENTE. Un remplacement atomique protege de la
    troncature, pas d'une erreur de logique qui ecrirait des donnees fausses. La
    copie coute une ecriture de plus sur une operation rare, et elle a deja une
    raison d'exister : le magasin porte des mois de travail.
    """
    STORE.parent.mkdir(parents=True, exist_ok=True)
    charge = json.dumps(
        {"applications": [a.as_dict() for a in applications],
         "saved_at": datetime.now().isoformat(timespec="seconds")},
        ensure_ascii=False, indent=1,
    )

    with _verrou:
        if STORE.exists():
            try:
                shutil.copy2(STORE, STORE.with_name(STORE.name + _SUFFIXE_COPIE))
            except OSError:
                pass          # une copie ratee ne doit pas empecher l'ecriture

        provisoire = STORE.with_name(STORE.name + ".en-cours")
        provisoire.write_text(charge, encoding="utf-8")
        os.replace(provisoire, STORE)


def upsert(application: Application) -> None:
    # Le verrou couvre la LECTURE ET l'ecriture : le proteger seulement a
    # l'ecriture ne servirait a rien, c'est la relecture entre les deux qui perd
    # la modification de l'autre.
    with _verrou:
        toutes = load()
        for i, existante in enumerate(toutes):
            if existante.id == application.id:
                toutes[i] = application
                break
        else:
            toutes.append(application)
        save(toutes)


def set_stage(ids: list[str], stage: str) -> dict:
    if stage not in STAGES:
        raise ValueError(f"etape inconnue : {stage}")
    with _verrou:
        toutes = load()
        vises = set(ids)
        change = 0
        for a in toutes:
            if a.id in vises:
                a.stage = stage
                a.stage_at = datetime.now().isoformat(timespec="seconds")
                change += 1
        save(toutes)
        return {"changed": change, "counts": counts()}


def archive(ids: list[str], archived: bool = True) -> dict:
    with _verrou:
        toutes = load()
        vises = set(ids)
        change = 0
        for a in toutes:
            if a.id in vises:
                a.archived = archived
                change += 1
        save(toutes)
        return {"changed": change, "counts": counts()}


def counts() -> dict:
    tally = {s: 0 for s in STAGES}
    actives = 0
    for a in load():
        if a.archived:
            continue
        tally[a.stage] = tally.get(a.stage, 0) + 1
        actives += 1
    tally["total"] = actives
    tally["a_rediger"] = sum(1 for a in load()
                             if not a.archived and a.stage == SPOTTED and not a.has_document)
    tally["a_envoyer"] = sum(1 for a in load()
                             if not a.archived and a.stage == SPOTTED and a.has_document)
    return tally


def last_run() -> str:
    """Horodatage du dernier enregistrement, affiche comme date de derniere veille."""
    if not STORE.exists():
        return ""
    try:
        data = json.loads(STORE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return ""
    return str(data.get("saved_at") or "") if isinstance(data, dict) else ""
