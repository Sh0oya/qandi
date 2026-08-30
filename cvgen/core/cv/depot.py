"""Contrat du depot de CV : ce qu'on accepte de lire dans un CV televerse.

CE MODULE PROPOSE, IL N'ECRIT JAMAIS. Le profil est la source de verite dont depend
tout le systeme anti-invention : si un modele y ecrit directement, les garde-fous
n'ont plus de sol. Un depot produit donc une PROPOSITION que quelqu'un valide.

D'ou la regle qui structure tout ce schema : `citation`. Chaque element propose doit
rapporter la phrase du CV d'ou il sort. Un modele qui doit citer invente beaucoup
moins, et surtout son invention devient VISIBLE — il suffit de chercher la citation
dans le document. C'est le meme principe que `chiffres_verifies` dans le profil, qui
existe precisement comme antidote aux chiffres inventes.
"""
from __future__ import annotations

from typing import Any

_STR = {"type": "string"}

MAX_EXPERIENCES = 12
MAX_PROJETS = 10
MAX_LIGNES = 8


def _arr(items: Any, max_items: int | None = None) -> dict:
    node: dict[str, Any] = {"type": "array", "items": items}
    if max_items:
        node["maxItems"] = max_items
    return node


def _obj(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required,
            "additionalProperties": False}


# Une experience telle qu'un CV la presente. `citation` porte la ligne d'ou vient
# l'intitule : c'est ce qui permet de verifier sans relire tout le document.
_EXPERIENCE = _obj(
    {
        "employeur": _STR,
        "intitule": _STR,
        "debut": _STR,          # tel qu'ecrit, pas normalise : « 2024 », « mars 2024 »
        "fin": _STR,            # « en cours » est une reponse valable
        "lieu": _STR,
        "realisations": _arr(_STR, MAX_LIGNES),
        "technologies": _arr(_STR, MAX_LIGNES),
        "citation": _STR,
    },
    ["employeur", "intitule", "debut", "fin", "realisations", "citation"],
)

_PROJET = _obj(
    {"nom": _STR, "quoi": _STR, "technologies": _arr(_STR, MAX_LIGNES), "citation": _STR},
    ["nom", "quoi", "citation"],
)

# Un chiffre sans son contexte ne vaut rien, et un chiffre sans sa citation est une
# invention en puissance. Les deux sont donc requis.
_CHIFFRE = _obj(
    {"chiffre": _STR, "contexte": _STR, "citation": _STR},
    ["chiffre", "contexte", "citation"],
)

DEPOT_SCHEMA: dict[str, Any] = _obj(
    {
        "identite": _obj(
            {
                "nom": _STR, "titre": _STR, "localisation": _STR,
                "courriel": _STR, "telephone": _STR,
                "liens": _arr(_STR, MAX_LIGNES),
            },
            ["nom"],
        ),
        "experiences": _arr(_EXPERIENCE, MAX_EXPERIENCES),
        "projets": _arr(_PROJET, MAX_PROJETS),
        "formation": _arr(
            _obj({"etablissement": _STR, "diplome": _STR, "annee": _STR, "citation": _STR},
                 ["etablissement", "diplome", "citation"]),
            MAX_LIGNES,
        ),
        "langues": _arr(
            _obj({"langue": _STR, "niveau": _STR, "citation": _STR},
                 ["langue", "niveau", "citation"]),
            MAX_LIGNES,
        ),
        "certifications": _arr(
            _obj({"nom": _STR, "organisme": _STR, "annee": _STR, "citation": _STR},
                 ["nom", "citation"]),
            MAX_LIGNES,
        ),
        "technologies": _obj(
            {"citees": _arr(_STR, 40)},
            ["citees"],
        ),
        "chiffres": _arr(_CHIFFRE, MAX_LIGNES),

        # LES DEUX CHAMPS QUI FONT LE PRODUIT.
        # `a_confirmer` : ce que le CV laisse ambigu et qu'un humain doit trancher.
        # C'est la matiere premiere des questions d'accueil.
        "a_confirmer": _arr(_STR, 12),
        # `illisible` : ce que le modele n'a pas su lire. Un depot qui rend une page
        # blanche sans le dire est pire qu'un depot qui echoue.
        "illisible": _arr(_STR, 6),
    },
    ["identite", "experiences", "technologies", "a_confirmer", "illisible"],
)


class DepotInvalide(ValueError):
    """La proposition ne respecte pas ce que le contrat promet."""


def verifier(propose: dict, texte_source: str) -> list[str]:
    """Rend la liste des elements dont la citation est INTROUVABLE dans le document.

    JSON Schema garantit qu'une citation est presente ; il ne peut pas garantir
    qu'elle est vraie. C'est ici que ca se joue, et ca se joue en Python parce
    qu'aucun prompt ne remplace une recherche de sous-chaine.

    On compare sur les caracteres alphanumeriques seuls : une extraction de PDF
    change les espaces, les tirets et les guillemets sans changer le texte.
    """
    if not isinstance(propose, dict):
        raise DepotInvalide("la proposition n'est pas un objet")

    fondu = _reduire(texte_source)
    orphelines: list[str] = []

    def controler(ou: str, element: dict) -> None:
        citation = _reduire(str(element.get("citation") or ""))
        # Une citation trop courte matcherait n'importe quoi : elle ne prouve rien.
        if len(citation) < 12 or citation not in fondu:
            orphelines.append(f"{ou} : « {str(element.get('citation') or '')[:70]} »")

    for e in propose.get("experiences") or []:
        controler(f"experience {e.get('employeur', '?')}", e)
    for p in propose.get("projets") or []:
        controler(f"projet {p.get('nom', '?')}", p)
    for c in propose.get("chiffres") or []:
        controler(f"chiffre {c.get('chiffre', '?')}", c)
    for f in propose.get("formation") or []:
        controler(f"formation {f.get('etablissement', '?')}", f)

    return orphelines


def _reduire(texte: str) -> str:
    return "".join(c for c in (texte or "").lower() if c.isalnum())
