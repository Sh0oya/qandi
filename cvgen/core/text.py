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


# Une ligne est dite lettre-espacee quand la plupart de ses « mots » font un
# seul caractere. Le seuil est haut : on prefere laisser passer une ligne abimee
# plutot que d'en abimer une saine. « J ai 3 ans d XP » ne doit pas etre touche.
_PART_UNITAIRE = 0.6
_MOTS_MINIMUM = 6


def _ligne_lettre_espacee(ligne: str) -> bool:
    """Vrai seulement si la ligne est recollable SANS PERDRE LES MOTS.

    LA DEUXIEME CONDITION A ETE TROUVEE SUR DES DONNEES REELLES, ET ELLE EST LA
    PLUS IMPORTANTE. Le corpus de production porte la meme deformation mais
    SANS les doubles espaces : une normalisation anterieure les avait deja
    reduits a un. Recoller cette ligne-la donne
    « fortpourl'integrationd'API(REST,webhooks) » — les lettres se rejoignent, et
    les mots avec. On aurait echange un texte lisible par une machine contre un
    texte lisible par personne.

    Sans double espace, la frontiere de mot n'existe plus dans la donnee : elle
    n'est pas devinable, donc on ne devine pas. On laisse la ligne telle quelle.
    """
    mots = ligne.split(" ")
    utiles = [m for m in mots if m]
    if len(utiles) < _MOTS_MINIMUM:
        return False
    if "  " not in ligne:
        return False
    unitaires = sum(1 for m in utiles if len(m) == 1)
    return unitaires / len(utiles) >= _PART_UNITAIRE


def deserrer(texte: str) -> str:
    """Recolle un texte dont chaque lettre a ete separee par une espace.

    Certains PDF encodent le crenage comme de l'espacement de caracteres, et
    l'extraction le prend au mot : « V a i r e s - s u r - M a r n e  /  P e r m
    i s  B ». Mesure sur un CV reel du depot : 52,4 % du texte extrait etait des
    espaces.

    LA CONVENTION QUI REND CA REVERSIBLE : dans ces lignes, les lettres sont
    separees par UNE espace et les mots par DEUX. On protege les doubles, on
    retire les simples, on rend les doubles.

    Ligne par ligne, et seulement sur celles qui sont vraiment dans cet etat :
    un document mixte — une moitie de tableau, une moitie de prose — ne doit pas
    voir sa prose recollee.
    """
    if not texte:
        return ""
    sorties = []
    for ligne in texte.split("\n"):
        if _ligne_lettre_espacee(ligne):
            ligne = ligne.replace("  ", "\x00").replace(" ", "").replace("\x00", " ")
        sorties.append(ligne)
    return "\n".join(sorties)


def part_espaces(texte: str) -> float:
    """La proportion d'espaces. Au-dela de ~35 %, un texte est suspect."""
    if not texte:
        return 0.0
    return texte.count(" ") / len(texte)


def pour_comparer(text: str) -> str:
    """Reduit un texte a ce qui a ete DIT, pas a la facon dont il a ete encode.

    Sert a verifier qu'une citation se retrouve dans sa source. Trois familles
    de differences doivent disparaitre, parce qu'aucune ne change le sens :

        la ponctuation   une extraction de PDF change les espaces, les tirets et
                         les guillemets. « trois jours » et « trois  jours »
                         sont le meme texte ;
        la casse         un modele qui recopie majuscule une phrase de debut de
                         ligne n'invente rien ;
        les accents      la personne tape « passés », le modele recopie depuis
                         une extraction ou l'accent a saute. Confondre e et é ne
                         permet de fabriquer aucune affirmation differente.

    Ce qui NE disparait pas : les chiffres, les lettres, l'ordre. C'est ce qui
    fait qu'une citation inventee reste detectable.
    """
    if not text:
        return ""
    plie = unicodedata.normalize("NFD", str(text))
    return "".join(c.lower() for c in plie
                   if c.isalnum() and not unicodedata.combining(c))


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
