"""L'entretien de profil : le modele POSE DES QUESTIONS, il n'affirme rien.

C'est le meme principe que `depot.py`, applique a une autre source. Un depot
extrait d'un document et doit citer le document. Un entretien extrait d'une
REPONSE et doit citer la reponse. Dans les deux cas, la personne reste la source
de verite et le modele n'a que le droit de proposer.

POURQUOI DEUX APPELS ET PAS UN. On pourrait demander au modele, en une fois, de
mener la conversation et d'ecrire le profil. C'est plus court et c'est faux : le
meme appel qui redige a interet a ce que sa question ait ete utile, et comblera
les trous plutot que de les signaler. Les deux moments sont donc separes :

    1. QUESTIONNER — le modele lit le profil et rend des questions. Le schema ne
       lui offre aucun endroit ou ecrire une affirmation : il n'y a pas de champ
       pour ca. Ce n'est pas une consigne qu'il peut ignorer, c'est une forme
       qu'il ne peut pas remplir autrement.

    2. VERSER — le modele lit les couples (question, reponse) et propose des
       ajouts au profil. Chaque ajout porte la `citation` : un fragment EXACT de
       la reponse. `verifier_versement` la cherche dans la reponse, en Python.
       Un ajout dont la citation ne se retrouve pas est marque, pas ecrit.

LE VERROU EST DANS LA VERIFICATION, PAS DANS LA CONSIGNE. « Ne cite que ce qui
est ecrit » est une phrase ; « ce fragment se retrouve-t-il dans la reponse »
est un test. Seul le second tient quand le modele change.
"""
from __future__ import annotations

from typing import Any

from cvgen.core.text import pour_comparer

_STR = {"type": "string"}

MAX_QUESTIONS = 4
MAX_AJOUTS = 12
# Une relance par reponse floue, pas un second questionnaire : au-dela, le
# rangement devient un tour de questions deguise.
MAX_RELANCES = 3

# En dessous, une « citation » ne prouve rien : « Python » se retrouve dans
# n'importe quelle reponse qui parle de code. Le seuil est le meme que celui du
# depot, et pour la meme raison.
MIN_CITATION = 12


def _arr(items: Any, max_items: int | None = None) -> dict:
    node: dict[str, Any] = {"type": "array", "items": items}
    if max_items:
        node["maxItems"] = max_items
    return node


def _obj(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required,
            "additionalProperties": False}


# ------------------------------------------------------------------ questionner

# `sujet` sert a regrouper et a dedoublonner. Les 97 questions heritees sont 96
# formulations distinctes, donc indedoublonnables telles quelles : un sujet
# stable (« experience:concilium ») rend le regroupement possible sans avoir a
# comparer des phrases.
#
# `pourquoi` n'est pas du confort. Une question dont on ne voit pas l'usage se
# repond mal, ou pas du tout — et la personne a le droit de savoir ce que sa
# reponse va changer avant de la donner.
_QUESTION = _obj(
    {
        "texte": _STR,
        "sujet": _STR,
        "pourquoi": _STR,
        "exemple": _STR,       # une reponse-type, pour montrer le niveau de detail
    },
    ["texte", "sujet", "pourquoi"],
)

QUESTIONS_SCHEMA = _obj(
    {
        "questions": _arr(_QUESTION, MAX_QUESTIONS),
        # Ce que le modele estime deja suffisant. Sert a savoir quand s'arreter :
        # une conversation qui ne finit jamais est une conversation qu'on quitte.
        "suffisant": {"type": "boolean"},
        "reste_a_couvrir": _arr(_STR, 8),
    },
    ["questions", "suffisant", "reste_a_couvrir"],
)


# ---------------------------------------------------------------------- verser

# Un ajout vise un bloc du profil. La liste est fermee : c'est la meme liste
# blanche que `profile.ALLOWED_KEYS`, restreinte a ce qu'une reponse d'entretien
# peut raisonnablement enrichir. Un modele ne peut donc pas ecrire dans
# `cv_rules` ou `hard_exclusions`, qui decident du comportement du generateur.
BLOCS = ("experience", "projects", "chiffres_verifies", "atouts",
         "tech_stack", "certifications", "known_gaps")

def _ajout(cles_connues: tuple[str, ...] = (),
           reperes: tuple[str, ...] = ()) -> dict:
    """La forme d'un ajout, pour CE profil-la.

    `cle` DESIGNE UNE LIGNE QUI EXISTE DEJA, ET LE SCHEMA L'IMPOSE. Un texte
    libre a ete essaye : sur un vrai appel, le modele a rendu
    `cle: "concilium_pipeline"` — un identifiant de sujet, pas de ligne — et
    l'ecriture a cree un employeur qui n'existe pas. Chaque citation etait
    pourtant exacte : c'est la structure qui a ete inventee, et la verification
    de citation ne regarde pas la structure.

    Un enum ferme le trou a la source : la case n'accepte que ce qui est deja
    dans le profil, plus la chaine vide pour les blocs qui sont des listes.
    """
    cle = ({"type": "string", "enum": [""] + list(cles_connues)}
           if cles_connues else {"type": "string", "enum": [""]})
    return _obj(
        {
            "bloc": {"type": "string", "enum": list(BLOCS)},
            "cle": cle,
            "valeur": _STR,
            "citation": _STR,
            # L'identifiant de la question d'ou vient la reponse citee. Sans
            # lui, on ne saurait pas dans QUELLE reponse chercher la citation,
            # et la verification porterait sur la concatenation de toutes — ce
            # qui la rendrait presque toujours vraie, donc inutile.
            # UN REPERE COURT, PAS UN UUID. On a demande au modele de recopier
            # `bd12d43e-a621-44c3-8493-00044b4393da` : trente-six caracteres
            # sans structure ni sens. Sur un vrai appel, deux ajouts sur deux
            # ont ete refuses avec « cite une reponse qui n'existe pas », alors
            # que leurs citations etaient exactes. Le refus etait juste — on ne
            # verifie pas contre une source qu'on n'identifie pas — mais la
            # faute etait dans la question posee. Un enum de « 1 », « 2 », « 3 »
            # ne se recopie pas de travers.
            "question": ({"type": "string", "enum": list(reperes)} if reperes
                         else _STR),
        },
        ["bloc", "cle", "valeur", "citation", "question"],
    )


def _relance(reperes: tuple[str, ...] = ()) -> dict:
    """Une question de plus, nee d'une reponse. LA MEME FORME QUE `_QUESTION`.

    Le modele peut relancer sur une reponse floue — « un gros gain de temps »
    appelle « combien, sur quoi ? » — mais il ne peut que DEMANDER : il n'y a
    ici ni `valeur` ni `reponse`, seulement le texte de la question, ce que
    sa reponse changera, et le repere de la reponse qui l'a provoquee. La
    reponse repassera par la meme porte citee que les autres.
    """
    return _obj(
        {
            "texte": _STR,
            "pourquoi": _STR,
            "repere": ({"type": "string", "enum": list(reperes)} if reperes
                       else _STR),
        },
        ["texte", "pourquoi", "repere"],
    )


def schema_versement(cles_connues: tuple[str, ...] = (),
                     reperes: tuple[str, ...] = ()) -> dict:
    """Le contrat de versement, ajuste au profil et aux reponses du moment."""
    return _obj(
        {
            "ajouts": _arr(_ajout(cles_connues, reperes), MAX_AJOUTS),
            # Ce que la reponse dit mais qu'on ne peut pas ranger : une
            # contradiction avec le profil. Une note, pas une question.
            "signale": _arr(_STR, 6),
            # Ce que la reponse laisse flou et qu'une question de plus
            # eclaircirait. Distinct de `signale` : une relance devient une
            # question ouverte, une note reste une note.
            "relances": _arr(_relance(reperes), MAX_RELANCES),
        },
        ["ajouts", "signale", "relances"],
    )


# La forme sans profil : celle des tests, et le repli quand aucune experience
# n'existe encore.
VERSEMENT_SCHEMA = schema_versement()


def _examiner(propose: dict, reponses: dict[str, str]) -> list[tuple[dict, dict | None]]:
    """Chaque ajout, avec son refus s'il en a un. LA VERIFICATION VIT ICI, UNE
    FOIS : `verifier_versement` rend les refus, `etayes` rend le reste, et les
    deux lisent le meme examen — sinon un ajout pouvait etre refuse d'un cote
    et garde de l'autre.
    """
    sources = {cle: pour_comparer(texte) for cle, texte in reponses.items()}
    examines: list[tuple[dict, dict | None]] = []

    for ajout in propose.get("ajouts") or []:
        if not isinstance(ajout, dict):
            continue
        citation = str(ajout.get("citation") or "")
        valeur = str(ajout.get("valeur") or "")[:80]
        origine = str(ajout.get("question") or "")

        def refus(motif: str) -> dict:
            # `repere` est vide quand la reponse designee n'existe pas : il n'y
            # a alors aucune question a rouvrir, et l'appelant doit le savoir.
            return {"valeur": valeur, "motif": motif,
                    "repere": origine if origine in sources else ""}

        if len(citation.strip()) < MIN_CITATION:
            examines.append((ajout, refus("citation trop courte pour prouver quoi que ce soit")))
            continue
        source = sources.get(origine)
        if source is None:
            examines.append((ajout, refus("cite une réponse qui n’existe pas")))
            continue
        if pour_comparer(citation) not in source:
            examines.append((ajout, refus("cette phrase n’est pas dans ta réponse")))
            continue
        examines.append((ajout, None))
    return examines


def verifier_versement(propose: dict, reponses: dict[str, str]) -> list[dict]:
    """Rend les ajouts dont la citation ne se retrouve pas, STRUCTURES.

    `reponses` associe un repere de question au texte repondu. Un ajout qui
    cite une question inconnue est non etaye : il n'y a aucune source ou
    verifier, donc il n'y en a pas.

    Chaque refus porte `valeur` (ce que le modele a compris), `motif` (la
    phrase montree) et `repere` (la reponse en cause, vide si elle n'existe
    pas). Une chaine ne suffisait plus : pour que la personne puisse
    CORRIGER, l'ecran doit savoir quelle carte rouvrir.
    """
    return [refus for _, refus in _examiner(propose, reponses) if refus is not None]


def etayes(propose: dict, reponses: dict[str, str]) -> list[dict]:
    """Les ajouts qui ont passe la verification. Eux seuls peuvent etre ecrits."""
    return [ajout for ajout, refus in _examiner(propose, reponses)
            if refus is None and ajout.get("bloc") in BLOCS]
