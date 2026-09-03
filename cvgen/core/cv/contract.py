"""Contrat de sortie du modele.

Le modele produit du CONTENU, jamais de la mise en page. Ce schema est passe au CLI
via --json-schema, ce qui garantit un objet exploitable sans parsing de texte.
`validate` repasse derriere pour les regles que JSON Schema ne sait pas exprimer.
"""
from __future__ import annotations

import re
from typing import Any

from cvgen.core.cv.cible import DEFAUT, Cible

MAX_EXPERIENCES = 5
MAX_BULLETS = 4
MAX_PROJECTS = 3

_STR = {"type": "string"}


def _arr(items: Any, max_items: int | None = None) -> dict:
    node: dict[str, Any] = {"type": "array", "items": items}
    if max_items:
        node["maxItems"] = max_items
    return node


def _obj(props: dict, required: list[str]) -> dict:
    return {
        "type": "object",
        "properties": props,
        "required": required,
        "additionalProperties": False,
    }


CV_SCHEMA: dict[str, Any] = _obj(
    {
        "company": _STR,
        "job_title": _STR,
        "location": _STR,
        "language": {"type": "string", "enum": ["fr", "en"]},
        "angle": _STR,
        "angle_rationale": _STR,
        # Le modele note chaque critere separement. Le total et les plafonds sont
        # calcules en Python : un LLM qui additionne narrativement rend 52 puis 57 sur
        # la meme offre, ce qui rend le tri inutilisable.
        "score_breakdown": _obj(
            {
                "competences_techniques": {"type": "integer", "minimum": 0, "maximum": 35},
                "seniorite": {"type": "integer", "minimum": 0, "maximum": 25},
                "nature_du_role": {"type": "integer", "minimum": 0, "maximum": 20},
                "formation": {"type": "integer", "minimum": 0, "maximum": 10},
                "contraintes_pratiques": {"type": "integer", "minimum": 0, "maximum": 10},
                "plafond_4_ans": {"type": "boolean"},
                "plafond_grande_ecole": {"type": "boolean"},
                "plafond_competence_centrale_absente": {"type": "boolean"},
            },
            ["competences_techniques", "seniorite", "nature_du_role", "formation",
             "contraintes_pratiques", "plafond_4_ans", "plafond_grande_ecole",
             "plafond_competence_centrale_absente"],
        ),
        # Second score, independant du premier : ce poste rapproche-t-il de la
        # CIBLE DE LA PERSONNE a l'horizon qu'elle a choisi. Un poste peut mal
        # matcher aujourd'hui et etre un excellent tremplin, ou bien matcher et
        # ne mener nulle part. Le bloc est celui de la cible par defaut ; il est
        # remplace a chaque appel par `schema_cv(cible)`.
        "trajectory": None,          # pose juste apres, voir schema_trajectoire
        "score_rationale": _STR,
        "matched_keywords": _arr(_STR, 25),
        "missing_requirements": _arr(_STR, 12),
        "exclusion_warning": _STR,
        "missing_info": _arr(_STR, 10),
        "application_contact": _STR,
        "cover_letter": _STR,
        "cv": _obj(
            {
                "headline": _STR,
                "specialties": _STR,
                "availability": _STR,
                "profile": _STR,
                "skills": _arr(
                    _obj({"label": _STR, "items": _arr(_STR, 14)}, ["label", "items"]),
                    7,
                ),
                "experiences": _arr(
                    _obj(
                        {
                            "role": _STR,
                            "employer": _STR,
                            "location": _STR,
                            "dates": _STR,
                            "descriptor": _STR,
                            "blocks": _arr(
                                _obj(
                                    {
                                        "heading": _STR,
                                        "bullets": _arr(
                                            _obj({"lead": _STR, "text": _STR}, ["text"]),
                                            MAX_BULLETS,
                                        ),
                                    },
                                    ["bullets"],
                                ),
                                3,
                            ),
                        },
                        ["role", "employer", "dates", "blocks"],
                    ),
                    MAX_EXPERIENCES,
                ),
                "projects": _arr(
                    _obj({"name": _STR, "description": _STR}, ["name", "description"]),
                    MAX_PROJECTS,
                ),
                "education": _arr(
                    _obj({"title": _STR, "school": _STR, "dates": _STR}, ["title", "school", "dates"]),
                    4,
                ),
                "languages": _arr(_STR, 4),
                "certifications": _arr(_STR, 4),
            },
            ["headline", "profile", "skills", "experiences", "education", "languages"],
        ),
    },
    [
        "company",
        "job_title",
        "language",
        "angle",
        "angle_rationale",
        # match_score n'est PAS demande au modele : il est calcule en Python depuis
        # score_breakdown. Le laisser en 'required' sans propriete correspondante rend
        # le schema impossible a satisfaire, avec additionalProperties a false.
        "score_rationale",
        "matched_keywords",
        "missing_requirements",
        "cover_letter",
        "cv",
        "score_breakdown",
        "trajectory",
    ],
)

def schema_trajectoire(cible: Cible) -> dict:
    """Le bloc `trajectory` du schema, pour CETTE cible.

    Les bornes de chaque critere sont ses poids : le modele ne peut pas noter
    30 sur un critere qui en vaut 25, et `compute_trajectory` n'a donc rien a
    ecreter en temps normal — l'ecretage qui y reste est un filet, pas la regle.
    """
    props: dict = {}
    for cle, poids, _ in cible.bareme():
        props[cle] = {"type": "integer", "minimum": 0, "maximum": poids}
    if cible.condition_plafond:
        props[cible.condition_plafond] = {"type": "boolean"}
    props["rationale"] = _STR
    props["apports"] = _arr(_STR, 5)
    props["impasses"] = _arr(_STR, 4)
    return _obj(props, cible.cles_requises())


CV_SCHEMA["properties"]["trajectory"] = schema_trajectoire(DEFAUT)


def schema_cv(cible: Cible) -> dict:
    """Le contrat de generation, avec le bloc de trajectoire de cette cible.

    UNE COPIE, PAS UNE MUTATION. `CV_SCHEMA` est partage par tout le processus ;
    y ecrire le bloc d'un locataire le poserait pour le suivant, jusqu'au
    prochain appel. C'est exactement le genre de fuite que « construit a
    l'import, donc fige pour tout le monde » finit par produire dans l'autre
    sens : construit par le dernier, donc impose a tous.
    """
    schema = dict(CV_SCHEMA)
    schema["properties"] = dict(CV_SCHEMA["properties"])
    schema["properties"]["trajectory"] = schema_trajectoire(cible)
    return schema


def schema_prescore(cible: Cible) -> dict:
    """Les deux baremes, sans le CV. Sert a arbitrer quelles offres meritent une
    generation complete, qui coute cinq a six minutes chacune."""
    return _obj(
        {
            "company": _STR,
            "job_title": _STR,
            "score_breakdown": CV_SCHEMA["properties"]["score_breakdown"],
            "trajectory": schema_trajectoire(cible),
            "verdict": _STR,
            "exclusion_warning": _STR,
        },
        ["company", "job_title", "score_breakdown", "trajectory", "verdict"],
    )


# La forme par defaut, pour ce qui n'a pas de locataire sous la main : les
# tests, et l'inspection du contrat.
PRESCORE_SCHEMA: dict = schema_prescore(DEFAUT)


def _assert_satisfiable(schema: dict, path: str = "racine") -> None:
    """Un schema dont une cle requise n'est pas declaree est impossible a satisfaire.

    Le CLI ne le detecte pas : il laisse le modele essayer cinq fois, ce qui coute une
    dizaine de minutes et plus d'un dollar avant d'echouer sur un message qui ne dit
    pas ou est le probleme. Ce controle tourne a l'import, il ne coute rien.
    """
    if not isinstance(schema, dict):
        return
    if schema.get("type") == "object":
        declared = set(schema.get("properties") or {})
        missing = [k for k in (schema.get("required") or []) if k not in declared]
        if missing and schema.get("additionalProperties") is False:
            raise RuntimeError(
                f"schema impossible a satisfaire en '{path}' : "
                f"{missing} sont requis mais absents des proprietes"
            )
        for name, child in (schema.get("properties") or {}).items():
            _assert_satisfiable(child, f"{path}.{name}")
    if isinstance(schema.get("items"), dict):
        _assert_satisfiable(schema["items"], f"{path}[]")


_assert_satisfiable(CV_SCHEMA)
_assert_satisfiable(PRESCORE_SCHEMA, "prescore")


CRITERIA = [
    ("competences_techniques", 35, "competences techniques exigees et prouvees"),
    ("seniorite", 25, "seniorite face a ce que l'offre demande"),
    ("nature_du_role", 20, "nature du role et secteur"),
    ("formation", 10, "formation exigee"),
    ("contraintes_pratiques", 10, "langue, localisation, contraintes"),
]
CAPS = [
    ("plafond_4_ans", 55, "offre exigeant 4 ans d'experience ou plus"),
    ("plafond_grande_ecole", 60, "filtre explicite sur ecole d'ingenieur ou grande ecole"),
    ("plafond_competence_centrale_absente", 65, "competence centrale absente du profil"),
]


# Le bareme et le plafond de trajectoire PAR DEFAUT — ceux de `cible.DEFAUT`,
# derives et non recopies, pour qu'ils ne puissent pas diverger. Le calcul reel
# prend la cible de la personne : voir `compute_trajectory`.
TRAJECTORY = DEFAUT.bareme()
INTERNAL_CAP = DEFAUT.plafond


def compute_trajectory(trajectory: dict, cible: Cible | None = None) -> tuple[int, list[str]]:
    """Somme le bareme de trajectoire de CETTE cible, et applique son plafond.

    Sans cible, le defaut — ce qui reproduit exactement les notes des 105
    candidatures calculees avant que la cible ne soit une donnee. C'est ce qui
    rend le changement verifiable.
    """
    cible = cible or DEFAUT
    total = 0
    detail = []
    for key, weight, label in cible.bareme():
        value = trajectory.get(key)
        value = 0 if not isinstance(value, int) else max(0, min(weight, value))
        total += value
        detail.append(f"{label} : {value}/{weight}")
    if (cible.condition_plafond and trajectory.get(cible.condition_plafond)
            and total > cible.plafond):
        detail.append(f"plafonne a {cible.plafond} ({cible.libelle_plafond})")
        total = cible.plafond
    return max(0, min(100, total)), detail


def compute_score(breakdown: dict) -> tuple[int, list[str]]:
    """Additionne le bareme et applique les plafonds, en Python.

    Rend (score, explications). Deux appels sur la meme offre donnent le meme total des
    lors que le modele a note les criteres pareil, ce qui n'etait pas le cas quand il
    rendait directement le total.
    """
    total = 0
    detail = []
    for key, weight, label in CRITERIA:
        value = breakdown.get(key)
        value = 0 if not isinstance(value, int) else max(0, min(weight, value))
        total += value
        detail.append(f"{label} : {value}/{weight}")

    applied = []
    for key, ceiling, label in CAPS:
        if breakdown.get(key) and total > ceiling:
            applied.append(f"plafonne a {ceiling} ({label})")
            total = ceiling
    return max(0, min(100, total)), detail + applied


from cvgen.core import rules as _rules


class ContentError(ValueError):
    """Le modele a rendu quelque chose d'inexploitable ou d'interdit."""


# Les listes noires qui vivaient ici sont devenues des donnees, dans le profil,
# et le moteur est dans core/rules.py. Voir ARCHITECTURE.md : c'etait le principal
# obstacle au multi-tenant, deux utilisateurs auraient partage les interdits du
# premier. Equivalence verifiee contre les 55 traces existantes avant bascule.


def _walk(node: Any):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def _check_types(cv: dict) -> None:
    """Verifie les types, pas seulement la presence des cles.

    Le schema n'est applique que si le CLI rend une sortie structuree. Quand la reponse
    retombe sur l'extraction de JSON en texte, plus rien ne garantit les types : une
    section `languages` rendue en chaine produit un PDF illisible qui part quand meme
    par mail.
    """
    lists_of_str = ("languages", "certifications")
    for key in lists_of_str:
        value = cv.get(key)
        if value is None:
            continue
        if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
            raise ContentError(f"cv.{key} doit etre une liste de chaines, recu {type(value).__name__}")

    for key in ("skills", "experiences", "education", "projects"):
        value = cv.get(key)
        if value is None:
            continue
        if not isinstance(value, list) or any(not isinstance(v, dict) for v in value):
            raise ContentError(f"cv.{key} doit etre une liste d'objets, recu {type(value).__name__}")

    for group in cv.get("skills") or []:
        items = group.get("items")
        if not isinstance(items, list) or any(not isinstance(v, str) for v in items):
            raise ContentError("chaque entree de cv.skills doit avoir des 'items' en liste de chaines")

    for job in cv.get("experiences") or []:
        blocks = job.get("blocks")
        if not isinstance(blocks, list) or any(not isinstance(b, dict) for b in blocks):
            raise ContentError(
                f"cv.experiences['{job.get('employer', '?')}'].blocks doit etre une liste d'objets"
            )
        for block in blocks:
            bullets = block.get("bullets")
            if not isinstance(bullets, list):
                raise ContentError("chaque bloc d'experience doit avoir des 'bullets' en liste")
            for bullet in bullets:
                if not isinstance(bullet, dict) or not isinstance(bullet.get("text"), str):
                    raise ContentError("chaque puce doit etre un objet avec un 'text' en chaine")

    for key in ("headline", "profile"):
        if not isinstance(cv.get(key), str):
            raise ContentError(f"cv.{key} doit etre une chaine")


def _check_factual_rules(cv: dict, letter: str, profile: dict | None) -> None:
    """Les corrections factuelles de Mathieu, verifiees en Python et pas seulement demandees.

    Le corpus d'anciens CV injecte dans le prompt contient reellement ces formulations
    fautives (niveau d'anglais chiffre, mentions de master, PPC Digital en "agence").
    Le prompt seul ne suffit pas : ce qu'on presente au modele comme une source de verite
    finit par ressortir.
    """
    document = " ".join(_walk({"cv": cv, "letter": letter})).lower()

    # Anglais : aucun score chiffre tant que le Cambridge n'est pas passe.
    languages = " ".join(_walk(cv.get("languages"))).lower()
    # La fenetre doit tolerer la virgule : "Anglais (professionnel, C1)" est le cas reel,
    # present tel quel dans le corpus. Seul le pipe borne, il separe deux langues.
    level = re.search(
        r"(?:anglais|english)[^|;]{0,40}?\b(c1|c2|b1|b2|a2|toeic|toefl|ielts|\d{3,4})\b",
        languages,
    )
    if level:
        raise ContentError(
            f"niveau d'anglais chiffre interdit tant que le Cambridge n'est pas passe : "
            f"'{level.group(1)}'"
        )

    # PPC Digital est une micro-entreprise, jamais une agence ni une co-fondation.
    for job in cv.get("experiences") or []:
        blob = " ".join(_walk(job)).lower()
        if "ppc" in blob and re.search(r"\b(agence|agency|co-?fond|co-?found|startup)\w*\b", blob):
            raise ContentError(
                "PPC Digital presente comme une agence ou une co-fondation, "
                "c'est une micro-entreprise en auto-entrepreneur"
            )

    # Aucun diplome en cours sur un CV CDI temps plein.
    ongoing = re.search(
        r"\b(master|msc|mast[eè]re|bac\s*\+\s*5)\b[^.;|]{0,60}?"
        r"\b(en cours|a venir|ongoing|expected|202[6-9])\b",
        document,
    )
    if ongoing:
        raise ContentError(
            f"diplome en cours mentionne sur un CV CDI temps plein : '{ongoing.group(0)[:60]}'"
        )

    # Aucune certification inventee, et celles en cours restent marquees comme telles.
    known = profile.get("certifications", {}) if isinstance(profile, dict) else {}
    in_progress = [str(c).lower() for c in (known.get("en_cours") or [])]
    obtained = [str(c).lower() for c in (known.get("obtenues") or [])]
    for certification in cv.get("certifications") or []:
        text = str(certification).strip()
        low = text.lower()
        if any(_key(c) and _key(c) in _key(low) for c in obtained):
            continue
        matched = next((c for c in in_progress if _key(c) and _key(c) in _key(low)), None)
        if (in_progress or obtained) and not matched:
            raise ContentError(
                f"certification absente des sources, donc inventee : '{text}'"
            )
        if matched and not re.search(r"\((en cours|in progress)\)", low):
            raise ContentError(
                f"certification non obtenue presentee comme acquise : '{text}'"
            )


# Marqueurs de langue. Le profil et le corpus sont en francais : quand le CV doit sortir
# en anglais, des fragments francais se recopient tels quels ("PRESENT", "en cours",
# "Micro-entreprise", les mois). Ca se lit comme un copier-coller mal fini.
_FR_MARKERS = re.compile(
    r"\b(pr[ée]sent|aujourd'hui|en cours|micro-entreprise|cabinet|soci[ée]t[ée]|"
    r"d[ée]veloppement|gestion de projets|comp[ée]tences|formation|langues|natif|courant)\b"
)
_EN_MARKERS = re.compile(
    r"\b(today|ongoing|skills|education|languages|native speaker|fluent)\b"
)
# Les mois ne comptent que colles a une annee : 'Mars' peut etre un nom de client,
# 'May' un verbe anglais courant. 'mars 2024' ne laisse aucun doute.
_FR_MONTH_YEAR = re.compile(
    r"\b(janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|"
    r"novembre|d[ée]cembre)\.?\s+20\d{2}\b"
)
_EN_MONTH_YEAR = re.compile(
    r"\b(january|february|march|april|june|july|august|september|october|november|"
    r"december)\.?\s+20\d{2}\b"
)


_MONTHS = {
    "janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "aout": 8, "août": 8, "septembre": 9, "octobre": 10, "novembre": 11,
    "decembre": 12, "décembre": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "janv": 1, "fev": 2, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}
_NOW = 9999 * 12  # borne haute pour "aujourd'hui" / "present"


def _month_index(text: str) -> int | None:
    """Convertit 'septembre 2024' ou '2024' en nombre de mois, pour comparer."""
    low = text.strip().lower()
    if re.search(r"\b(aujourd'hui|present|présent|today|now|en cours|ongoing)\b", low):
        return _NOW
    year = re.search(r"\b(20\d{2})\b", low)
    if not year:
        return None
    month = 1
    for name, number in _MONTHS.items():
        if re.search(rf"\b{name}", low):
            month = number
            break
    return int(year.group(1)) * 12 + month


def _check_date_overlap(cv: dict) -> None:
    """Interdit deux experiences a temps plein qui se chevauchent sans explication.

    Un freelance qui demarre pendant un poste salarie a temps plein, sans que ce soit
    dit, se lit comme un gonflage de CV. C'est le genre de detail qui fait fermer un
    dossier sans appel, donc il vaut mieux echouer et redemander.
    """
    spans = []
    for job in cv.get("experiences") or []:
        dates = str(job.get("dates") or "")
        parts = re.split(r"\s*[-–—]\s*|\s+(?:to|a|à)\s+", dates, maxsplit=1)
        if len(parts) != 2:
            continue
        start, end = _month_index(parts[0]), _month_index(parts[1])
        if start is None or end is None or start >= end:
            continue
        context = " ".join(_walk(job)).lower()
        parallel = re.search(
            r"\ben parall[eè]le\b|\balongside\b|\bin parallel\b|\btemps partiel\b|"
            r"\bpart[- ]time\b|\bsoir(?:s)? et week-?ends?\b", context
        )
        spans.append((start, end, job.get("employer", "?"), bool(parallel)))

    for i, (s1, e1, n1, p1) in enumerate(spans):
        for s2, e2, n2, p2 in spans[i + 1:]:
            overlap = min(e1, e2) - max(s1, s2)
            if overlap > 1 and not (p1 or p2):
                raise ContentError(
                    f"chevauchement de {overlap} mois entre '{n1}' et '{n2}' sans mention "
                    "d'un cumul. Corrige les dates, ou precise explicitement que l'activite "
                    "etait menee en parallele."
                )


def _check_language(cv: dict, language: str) -> None:
    """Un CV anglais ne doit pas contenir de fragments francais, et inversement."""
    blob = " ".join(_walk(cv)).lower()
    if language == "en":
        hit = _FR_MARKERS.search(blob) or _FR_MONTH_YEAR.search(blob)
        if hit:
            raise ContentError(
                f"fragment francais dans un CV en anglais : '{hit.group(0)}'. "
                "Le CV entier doit etre dans une seule langue, dates et libelles compris."
            )
    elif language == "fr":
        hit = _EN_MARKERS.search(blob) or _EN_MONTH_YEAR.search(blob)
        if hit:
            raise ContentError(
                f"fragment anglais dans un CV en francais : '{hit.group(0)}'. "
                "Les noms de technologies restent en anglais, pas les libelles."
            )


def _key(text: str) -> str:
    """Reduit un libelle de certification a ses lettres, pour comparer sans ponctuation."""
    return re.sub(r"[^a-z]", "", str(text).lower().split("(")[0])[:14]


def validate(payload: Any, profile: dict | None = None,
             rules: list | None = None, cible: Cible | None = None) -> dict:
    """Verifie la forme, puis les regles dures de contenu. Leve ContentError sinon.

    `cible` dit contre quel bareme la trajectoire se verifie et se somme. Sans
    elle, le defaut : le comportement d'avant, a l'identique.
    """
    cible = cible or DEFAUT
    if not isinstance(payload, dict):
        raise ContentError(f"reponse de type {type(payload).__name__}, objet attendu")

    for key in CV_SCHEMA["required"]:
        if key not in payload:
            raise ContentError(f"cle absente de la reponse : {key}")

    cv = payload.get("cv")
    if not isinstance(cv, dict):
        raise ContentError("bloc 'cv' absent ou mal forme")
    for key in CV_SCHEMA["properties"]["cv"]["required"]:
        if not cv.get(key):
            raise ContentError(f"bloc cv incomplet : '{key}' vide")

    _check_types(cv)

    if not isinstance(cv.get("experiences"), list) or not cv["experiences"]:
        raise ContentError("aucune experience dans le CV")
    for job in cv["experiences"]:
        blocks = job.get("blocks") or []
        if not any((b.get("bullets") or []) for b in blocks):
            raise ContentError(
                f"l'experience '{job.get('employer', '?')}' n'a aucune puce"
            )

    breakdown = payload.get("score_breakdown")
    if not isinstance(breakdown, dict):
        raise ContentError("score_breakdown absent : le bareme doit etre note critere par critere")
    for key, weight, _ in CRITERIA:
        value = breakdown.get(key)
        if not isinstance(value, int) or not 0 <= value <= weight:
            raise ContentError(f"score_breakdown.{key} invalide : {value!r}, attendu 0 a {weight}")

    # Le total est recalcule ici, quoi qu'ait pu ecrire le modele.
    score, detail = compute_score(breakdown)
    payload["match_score"] = score
    payload["score_detail"] = detail

    trajectory = payload.get("trajectory")
    if not isinstance(trajectory, dict):
        raise ContentError("trajectory absent : le bareme de trajectoire doit etre note")
    for key, weight, _ in cible.bareme():
        value = trajectory.get(key)
        if not isinstance(value, int) or not 0 <= value <= weight:
            raise ContentError(f"trajectory.{key} invalide : {value!r}, attendu 0 a {weight}")
    payload["trajectory_score"], payload["trajectory_detail"] = compute_trajectory(
        trajectory, cible)

    # Garde-fous propres au tenant : des donnees, plus des constantes de module.
    # Les 45 regles qui vivaient ici encodaient la biographie d'une personne, ce qui
    # rendait le multi-tenant impossible. Elles sont desormais dans le profil et le
    # moteur est agnostique. Equivalence verifiee contre les 55 traces existantes.
    letter = str(payload.get("cover_letter", ""))
    if rules is None:
        # LE NOYAU NE VA CHERCHER LE PROFIL DE PERSONNE. Cette ligne faisait
        # « from cvgen.app import profile » puis lisait un chemin GLOBAL : le
        # moteur se disait agnostique et validait en fait contre les regles d'un
        # seul utilisateur. Un import paresseux dans une fonction, donc invisible
        # au test d'architecture, qui ne regardait que la racine du module.
        #
        # C'est le dernier endroit ou core/ savait qu'il n'existait qu'une
        # personne. L'appelant apporte les regles, ou il n'y a pas de validation
        # de contenu — pas de validation contre celles de quelqu'un d'autre.
        raise ContentError(
            "aucune regle de contenu fournie a validate() : le noyau ne peut pas "
            "aller les chercher, l'appelant doit les apporter"
        )
    violations = _rules.check(cv, letter, rules, payload)
    if violations:
        # Toutes les violations d'un coup : le prompt de reprise est bien plus
        # efficace quand il annonce ce qui cloche en une fois, plutot que de les
        # faire decouvrir une par une sur trois tentatives payantes.
        raise ContentError(" ; ".join(violations[:4]))

    _check_factual_rules(cv, letter, profile)
    _check_language(cv, str(payload.get("language") or "fr"))
    _check_date_overlap(cv)

    payload.setdefault("location", "")
    payload.setdefault("application_contact", "")
    payload.setdefault("exclusion_warning", "")
    payload.setdefault("missing_info", [])
    cv.setdefault("projects", [])
    cv.setdefault("certifications", [])
    return payload
