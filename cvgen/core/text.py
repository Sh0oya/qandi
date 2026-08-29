"""Nettoyage de texte.

Deux usages distincts :
- `clean_scrape` degraisse le texte brut d'une page web avant de l'envoyer au modele
- `winansi` rend une chaine imprimable par les polices core du PDF (encodage cp1252)

La couche texte d'un PDF sans police embarquee est celle que les ATS extraient le plus
proprement. Le prix a payer, c'est que tout caractere hors cp1252 doit etre traduit.
"""
from __future__ import annotations

import re
import unicodedata

# Ponctuation typographique -> equivalent plat. Le tiret cadratin saute au passage,
# ce qui est aussi une regle de style de Mathieu.
_REPLACEMENTS = {
    "‘": "'", "’": "'", "‚": "'", "‛": "'",
    "“": '"', "”": '"', "„": '"', "«": '"', "»": '"',
    "–": "-", "—": "-", "―": "-", "−": "-", "‐": "-", "‑": "-",
    "…": "...", "•": "-", "·": "-", "●": "-", "▪": "-",
    "■": "-", "‣": "-", "⁃": "-", "→": "->", "←": "<-",
    " ": " ", " ": " ", " ": " ", "​": "", "‌": "", "‍": "",
    "﻿": "", "™": "(TM)", "℗": "(P)",
    "⁄": "/", "′": "'", "″": '"',
}

# Applique uniquement en repli sur une police core, ou l'encodage est latin-1.
# Avec une police TrueType embarquee, ces caracteres sont parfaitement rendus et il
# serait absurde de transformer "150 000 €" en "150 000 EUR".
_LATIN1_FALLBACK = {
    "€": " EUR", "ƒ": "f", "†": "+", "‡": "++", "ˆ": "^", "‰": " pour mille",
    "Š": "S", "š": "s", "‹": "<", "›": ">", "Ž": "Z", "ž": "z", "Ÿ": "Y", "˜": "~",
    "œ": "oe", "Œ": "OE",
}

_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _fold(text: str) -> str:
    for src, dst in _REPLACEMENTS.items():
        text = text.replace(src, dst)
    return text


def fold_typography(text: str) -> str:
    """Aplatit la ponctuation typographique en gardant tout l'Unicode restant.

    Utilise avec une police embarquee, ou l'encodage n'est plus une contrainte. Supprime
    au passage les em-dashes, ce qui est aussi une regle de style de Mathieu.
    """
    if not text:
        return ""
    return _fold(_CTRL.sub("", str(text)))


def winansi(text: str) -> str:
    """Rend `text` ecrivable avec une police core de PDF.

    Le test porte sur latin-1 et pas sur cp1252 : c'est latin-1 que fpdf2 utilise pour
    les polices core. Le signe euro passe le test cp1252 et fait planter le rendu, ce
    qui n'arrive qu'une fois l'appel modele deja consomme.
    """
    if not text:
        return ""
    text = _fold(_CTRL.sub("", str(text)))
    for src, dst in _LATIN1_FALLBACK.items():
        text = text.replace(src, dst)
    out = []
    for ch in text:
        if ch in ("\n", "\t"):
            out.append(ch)
            continue
        try:
            ch.encode("latin-1")
            out.append(ch)
            continue
        except UnicodeEncodeError:
            pass
        # Deuxieme chance : decomposer et jeter les diacritiques (e.g. caracteres d'Europe de l'Est)
        stripped = "".join(
            c for c in unicodedata.normalize("NFD", ch) if not unicodedata.combining(c)
        )
        try:
            stripped.encode("latin-1")
            out.append(stripped)
        except UnicodeEncodeError:
            out.append("")
    return "".join(out)


def clean_scrape(raw: str, max_chars: int = 24000) -> str:
    """Degraisse l'innerText d'une page d'offre.

    On ne cherche pas a parser : on retire le bruit evident (lignes vides en rafale,
    lignes d'un seul caractere) et on borne la taille.
    """
    if not raw:
        return ""
    text = _CTRL.sub("", raw.replace("\r\n", "\n").replace("\r", "\n"))
    text = text.replace(" ", " ")
    lines = []
    blank_run = 0
    for line in text.split("\n"):
        line = re.sub(r"[ \t]+", " ", line).strip()
        if not line:
            blank_run += 1
            if blank_run <= 1 and lines:
                lines.append("")
            continue
        blank_run = 0
        lines.append(line)
    text = "\n".join(lines).strip()
    if len(text) > max_chars:
        text = text[:max_chars] + "\n[...tronque...]"
    return text


def slugify(text: str, max_len: int = 40) -> str:
    text = winansi(str(text or "")).lower()
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return (text[:max_len].strip("_") or "sans_titre")
