"""Chargement des sources : profil JSON filtre + corpus extrait des anciens CV.

Le filtre est une whitelist : une cle inconnue n'est pas envoyee au modele, meme si
elle apparait plus tard dans le fichier. C'est la sa valeur reelle. Les cles
strategiques que ce filtre protegeait a l'origine (voie Asie, fourchettes de salaire,
arbitrages, offres suivies) ont ete retirees du profil lors de la reconstruction du
01/08/2026 : elles ne subsistent que dans `meta.usage`, qui decrit le filtre lui-meme
et reste exclu a ce titre.

`chiffres_verifies` et `formulations_fortes` sont en revanche du contenu de premiere
valeur : le premier est la liste des metriques verifiees, donc l'antidote direct aux
chiffres inventes ; le second est le corpus deja distille en cinq formulations avec
leur justification. Les exclure obligeait le modele a redecouvrir dans 88 Ko de corpus
ce que 1,6 Ko de profil disaient deja mieux.
"""
from __future__ import annotations

import json
from pathlib import Path

from cvgen.app import espace

# Seules ces cles racines partent vers le modele.
ALLOWED_KEYS = [
    "profile",
    "atouts",
    "experience",
    "freelance_clients",
    "projects",
    "chiffres_verifies",
    "tech_stack",
    "education",
    "languages",
    "certifications",
    "formulations_fortes",
    "cv_rules",
    "known_gaps",
    "hard_exclusions",
]

# Sous-cles retirees a l'interieur des blocs autorises. Actuellement inerte : le profil
# ne porte plus de `statut_actuel`. On garde le mecanisme, il coute une boucle et il
# rattrapera la cle si elle revient.
STRIPPED_SUBKEYS = {
    "profile": ["statut_actuel"],
}


class SourceError(RuntimeError):
    pass


def load_profile() -> dict:
    if not espace.profil_json().exists():
        raise SourceError(
            f"profil introuvable : {espace.profil_json()}\n"
            "Depose ton JSON de profil a cet emplacement."
        )
    try:
        raw = json.loads(espace.profil_json().read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SourceError(f"{espace.profil_json().name} n'est pas un JSON valide : {exc}") from exc

    filtered: dict = {}
    for key in ALLOWED_KEYS:
        if key not in raw:
            continue
        value = raw[key]
        for subkey in STRIPPED_SUBKEYS.get(key, []):
            if isinstance(value, dict) and subkey in value:
                value = {k: v for k, v in value.items() if k != subkey}
        filtered[key] = value

    if "profile" not in filtered:
        raise SourceError("le JSON de profil ne contient pas de bloc 'profile'")
    return filtered


def load_rules() -> list:
    """Garde-fous du tenant, lus **hors whitelist**.

    Le profil a deux consommateurs aux besoins opposes. Le prompt recoit une version
    filtree : `garde_fous` n'a rien a y faire, les interdits y sont deja exprimes en
    prose et 45 regles de plus ne feraient que gonfler l'entree. La validation, elle,
    a besoin de la liste exacte. D'ou deux fonctions plutot qu'une whitelist elargie
    qui servirait mal les deux.
    """
    from cvgen.core import rules as _rules

    if not espace.profil_json().exists():
        return []
    try:
        raw = json.loads(espace.profil_json().read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return _rules.derive(raw)


def load_corpus() -> str:
    if not espace.corpus_txt().exists():
        return ""
    return espace.corpus_txt().read_text(encoding="utf-8", errors="replace").strip()


def profile_block() -> str:
    profile = load_profile()
    parts = [
        "=== PROFIL STRUCTURE (source de verite) ===",
        json.dumps(profile, ensure_ascii=False, indent=1),
    ]
    corpus = load_corpus()
    if corpus:
        parts += [
            "",
            "=== ANCIENS CV ET DOCUMENTS DE PARCOURS (formulations deja utilisees) ===",
            "Ces documents servent de reservoir de formulations et de dates. En cas de",
            "contradiction avec le profil structure, le profil structure gagne.",
            "",
            corpus,
        ]
    return "\n".join(parts)


def corpus_status() -> str:
    if not espace.corpus_txt().exists():
        return "corpus absent (lance : python -m cvgen ingest)"
    size = espace.corpus_txt().stat().st_size
    return f"corpus {espace.corpus_txt().name} : {size // 1024} Ko"


def sources_present() -> list[Path]:
    dossier = espace.sources()
    if not dossier.exists():
        return []
    return sorted(p for p in dossier.iterdir() if p.suffix.lower() == ".pdf")
