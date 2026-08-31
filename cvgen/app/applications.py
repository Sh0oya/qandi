"""La candidature : entite unique du suivi, desormais en base.

Avant, la meme recherche d'emploi vivait dans trois magasins qui ne se parlaient pas :

- `.scout.json`  — les offres reperees, avec leur propre statut `nouveau|ignore|envoye`
- `.review.json` — les CV generes, avec leur propre etape de pipeline
- `out/AAAA-MM-JJ/*.json` — les traces, seule source des scores et du contenu

Le cout de cette separation etait mesurable : sur 58 traces, **7 seulement**
correspondaient a une offre de la veille. Ici, l'offre n'est plus un objet
parallele : c'est un **attribut** de la candidature.

CE QUI CHANGE AUJOURD'HUI. Le stockage passe du fichier JSON a la table
`candidature` de Supabase. La promesse du module d'avant — « le remplacer par
une table ne changera que `_load`/`_save` » — est tenue : le modele n'a pas
bouge d'un champ.

Ce que la table apporte et que le fichier ne pouvait pas donner :

    - **l'isolation est une garantie, pas une discipline.** Le client porte le
      JWT de la personne ; un `select` sans clause `where` ne rend que ses
      lignes. Les cinq endroits qui avaient oublie un controle de propriete
      deviennent sans effet ;
    - **une ecriture ne reecrit plus tout.** Deplacer une carte coutait ~680 Ko
      de reecriture, plus une copie de securite ;
    - **`counts()` ne relit plus le magasin trois fois** — l'accueil l'analysait
      huit fois par affichage.

LES NOMS DE COLONNES SONT EN FRANCAIS, LES CHAMPS DU MODELE EN ANGLAIS. Ce n'est
pas une elegance : c'est la trace d'une reprise qui a du traduire, et la
traduction vit ici, a un seul endroit, dans `_VERS_BASE`. La renommer des deux
cotes est un travail de fond qui n'a pas sa place dans une bascule de stockage.
"""
from __future__ import annotations

from dataclasses import MISSING, dataclass, field
from datetime import datetime

from cvgen.app import espace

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

TABLE = "candidature"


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
    document_key: str = ""        # cle de l'objet dans le bucket `documents`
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
        from dataclasses import asdict
        data = asdict(self)
        data["has_document"] = self.has_document
        return data


# ------------------------------------------------------------------ traduction

# champ du modele -> colonne de la table. `missing_info` n'y est pas : les
# questions ont leur propre table, parce qu'une question a une reponse, une date
# et un genre — un tableau de chaines ne sait rien porter de tout ca.
_VERS_BASE = {
    "company": "entreprise", "job_title": "intitule", "location": "lieu",
    "url": "url", "source": "source", "posted": "publiee_le",
    "relevance": "pertinence", "reasons": "motifs",
    "match_estimate": "match_estime", "trajectory_estimate": "trajectoire_estimee",
    "verdict": "verdict", "apports": "apports", "impasses": "impasses",
    "document_key": "document_cle", "generated_at": "genere_le",
    "match_score": "match_note", "trajectory_score": "trajectoire_note",
    "score_rationale": "match_motif", "trajectory_rationale": "trajectoire_motif",
    "angle": "angle", "language": "langue", "pages": "pages",
    "matched_keywords": "mots_cles", "missing_requirements": "exigences_absentes",
    "exclusion_warning": "avertissement_exclusion",
    "application_contact": "contact", "cover_letter": "lettre", "trims": "coupes",
    "stage": "etape", "stage_at": "etape_le", "archived": "ecartee",
}
_VERS_MODELE = {v: k for k, v in _VERS_BASE.items()}

COLONNES = "id," + ",".join(_VERS_BASE.values())

# Colonnes qui refusent la chaine vide : la contrainte `url_absolue` exige
# `^https?://` ou NULL, `document_cle_non_vide` refuse '', et une date vide n'est
# pas une date. `""` est la valeur par defaut naturelle d'un dataclass — c'est
# elle qu'il faut convertir, pas la contrainte qu'il faut assouplir.
_VIDE_VAUT_NULL = {"url", "publiee_le", "genere_le", "etape_le", "document_cle"}


def _texte(v) -> str:
    return "" if v is None else str(v)


def _liste(v) -> list[str]:
    return [str(x) for x in v if str(x).strip()] if isinstance(v, (list, tuple)) else []


def _instant(brut: str) -> str | None:
    """Une date ISO utilisable par Postgres, ou NULL.

    Les donnees portent des formes variees — `2026-08-30T14:02:11`, `2026-08-30`,
    `''`. Postgres refuse la derniere ; les deux premieres passent telles quelles.
    """
    brut = (brut or "").strip()
    if len(brut) < 10:
        return None
    return brut


def _jour(brut: str) -> str | None:
    brut = (brut or "").strip()
    return brut[:10] if len(brut) >= 10 else None


def vers_base(a: Application) -> dict:
    ligne: dict = {}
    for champ, colonne in _VERS_BASE.items():
        valeur = getattr(a, champ)
        if colonne == "publiee_le":
            valeur = _jour(valeur)
        elif colonne in ("genere_le", "etape_le"):
            valeur = _instant(valeur)
        elif colonne == "url":
            valeur = valeur.strip() or None
        elif colonne == "document_cle":
            valeur = valeur.strip() or None
        elif colonne == "langue":
            valeur = valeur if valeur in ("fr", "en") else "fr"
        elif isinstance(valeur, list):
            valeur = _liste(valeur)
        ligne[colonne] = valeur
    return ligne


def _defaut(champ: str):
    """La valeur par defaut du dataclass pour ce champ.

    UN NULL NE DOIT JAMAIS ARRIVER TEL QUEL DANS LE MODELE. Les colonnes de
    tableaux sont en `not null default '{}'`, donc en theorie la question ne se
    pose pas — jusqu'a ce qu'une ligne vienne d'ailleurs : une reprise, une
    migration, une colonne ajoutee apres coup. `reasons=None` ne se voit pas a
    la lecture, il se voit trois appels plus loin, dans un `list(a.reasons)` qui
    leve TypeError au milieu de l'affichage de la veille.
    """
    f = Application.__dataclass_fields__[champ]
    if f.default_factory is not MISSING:            # type: ignore[misc]
        return f.default_factory()                  # type: ignore[misc]
    return f.default if f.default is not MISSING else None


def depuis_base(ligne: dict, questions: list[str] | None = None) -> Application:
    donnees: dict = {"id": str(ligne.get("id") or "")}
    for colonne, champ in _VERS_MODELE.items():
        valeur = ligne.get(colonne)
        if valeur is None:
            valeur = _defaut(champ)
        if valeur is None and colonne in _VIDE_VAUT_NULL:
            valeur = ""
        donnees[champ] = valeur
    # Les timestamptz reviennent en `2026-08-30T14:02:11+00:00` ; l'interface
    # decoupe sur des positions fixes et n'a jamais lu au-dela de la seconde.
    for champ in ("generated_at", "stage_at", "posted"):
        donnees[champ] = _texte(donnees.get(champ))
    donnees["missing_info"] = list(questions or [])
    connus = set(Application.__dataclass_fields__)
    return Application(**{k: v for k, v in donnees.items() if k in connus})


# --------------------------------------------------------------------- lecture


def load(inclure_ecartees: bool = True) -> list[Application]:
    """Toutes les candidatures du locataire courant, la plus recente d'abord.

    UNE SEULE REQUETE, PLUS UNE POUR LES QUESTIONS. L'ancien magasin relisait et
    reparsait 340 Ko a chaque appel, et `page()` le faisait huit fois par
    affichage de l'accueil.
    """
    requete = espace.base().table(TABLE).select(COLONNES).order("cree_le", desc=True)
    if not inclure_ecartees:
        requete = requete.eq("ecartee", False)
    lignes = requete.execute().data or []
    return [depuis_base(l, _questions_par_candidature().get(str(l.get("id")), []))
            for l in lignes]


def _questions_par_candidature() -> dict[str, list[str]]:
    """Les trous releves a la generation, regroupes par candidature.

    Elles vivent dans leur propre table depuis la reprise : une question a un
    genre, une reponse et une date, ce qu'un tableau de chaines ne portait pas.
    L'interface, elle, n'en affiche encore que le texte.
    """
    try:
        lignes = espace.base().table("question").select(
            "candidature, texte").is_("reponse", "null").execute().data or []
    except Exception:              # noqa: BLE001 — pas de questions n'est pas une panne
        return {}
    groupes: dict[str, list[str]] = {}
    for ligne in lignes:
        cle = str(ligne.get("candidature") or "")
        if cle:
            groupes.setdefault(cle, []).append(str(ligne.get("texte") or ""))
    return groupes


def get(identifiant: str) -> Application | None:
    lignes = espace.base().table(TABLE).select(COLONNES).eq(
        "id", identifiant).limit(1).execute().data or []
    return depuis_base(lignes[0]) if lignes else None


# --------------------------------------------------------------------- ecriture


def upsert(application: Application) -> Application:
    """Cree ou met a jour une candidature, et rend celle que la base a acceptee.

    L'IDENTIFIANT EST ATTRIBUE PAR LA BASE. Il vient d'un `gen_random_uuid()`,
    pas du code appelant : c'est ce qui a fait disparaitre le patronyme des
    identifiants — l'ancien modele fabriquait des cles comme
    `CV_mathieu_haye_entreprise.pdf`, qui voyageaient ensuite dans les URL.
    """
    ligne = vers_base(application)
    ligne["utilisateur"] = espace.actuel()
    if application.id:
        ligne["id"] = application.id
        rendu = espace.base().table(TABLE).upsert(ligne).execute().data
    else:
        rendu = espace.base().table(TABLE).insert(ligne).execute().data
    return depuis_base(rendu[0]) if rendu else application


def mettre_a_jour(identifiant: str, champs: dict) -> None:
    """Ecrit quelques colonnes, sans relire ni reecrire la candidature entiere."""
    if not champs:
        return
    espace.base().table(TABLE).update(champs).eq("id", identifiant).execute()


def set_stage(ids: list[str], stage: str) -> dict:
    if stage not in STAGES:
        raise ValueError(f"etape inconnue : {stage}")
    if not ids:
        return {"changed": 0, "counts": counts()}
    rendu = espace.base().table(TABLE).update({
        "etape": stage,
        "etape_le": datetime.now().astimezone().isoformat(timespec="seconds"),
    }).in_("id", ids).execute().data or []
    # `changed` compte les lignes que la BASE a acceptees, pas celles qu'on a
    # demandees : viser la candidature de quelqu'un d'autre rend zero, et
    # l'interface doit le voir plutot que d'afficher un succes imaginaire.
    return {"changed": len(rendu), "counts": counts()}


def archive(ids: list[str], archived: bool = True) -> dict:
    if not ids:
        return {"changed": 0, "counts": counts()}
    rendu = espace.base().table(TABLE).update(
        {"ecartee": archived}).in_("id", ids).execute().data or []
    return {"changed": len(rendu), "counts": counts()}


# --------------------------------------------------------------------- comptes


def counts() -> dict:
    """Les compteurs de l'en-tete et de l'accueil, en une requete.

    L'ancienne version appelait `load()` trois fois — donc relisait et reparsait
    le magasin trois fois — pour produire ce dictionnaire.
    """
    lignes = espace.base().table(TABLE).select(
        "etape, document_cle").eq("ecartee", False).execute().data or []
    tally = {s: 0 for s in STAGES}
    tally["total"] = len(lignes)
    tally["a_rediger"] = 0
    tally["a_envoyer"] = 0
    for ligne in lignes:
        etape = str(ligne.get("etape") or SPOTTED)
        tally[etape] = tally.get(etape, 0) + 1
        if etape == SPOTTED:
            if ligne.get("document_cle"):
                tally["a_envoyer"] += 1
            else:
                tally["a_rediger"] += 1
    return tally


def last_run() -> str:
    """Date de la candidature la plus recemment creee.

    ELLE NE MENT PLUS. L'ancienne version rendait `saved_at`, l'horodatage de la
    derniere ecriture QUELCONQUE du magasin : deplacer une carte rajeunissait le
    « dernier scan ». `cree_le` ne bouge pas quand on modifie une ligne.
    """
    lignes = espace.base().table(TABLE).select("cree_le").order(
        "cree_le", desc=True).limit(1).execute().data or []
    return str(lignes[0]["cree_le"]) if lignes else ""
