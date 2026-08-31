"""Extraction one-shot des anciens CV vers un corpus texte unique.

Le profil de Mathieu est petit et stable : une quinzaine de documents qui ne bougent
quasiment jamais. Monter un index vectoriel pour ca serait de l'ingenierie decorative.
On extrait une fois, on relit le fichier a chaque offre, on l'envoie en entier.

A relancer uniquement quand un document source change.
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

from cvgen.app import espace
from cvgen.core.text import deserrer, clean_scrape

MAX_CHARS_PER_DOC = 9000
MAX_CORPUS_CHARS = 120000


def _from_pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def _from_zip(path: Path) -> str:
    """Certains 'PDF' exportes sont en realite des archives ZIP contenant du texte."""
    chunks: list[str] = []
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if name.lower().endswith((".txt", ".md")):
                chunks.append(archive.read(name).decode("utf-8", errors="replace"))
    return "\n".join(chunks)


def _from_docx(path: Path) -> str:
    """Paragraphes ET tableaux : beaucoup de CV rangent l'experience en tableau,
    et n'en lire que les paragraphes rendait un document a moitie vide."""
    from docx import Document

    doc = Document(str(path))
    morceaux = [p.text for p in doc.paragraphs]
    for tableau in doc.tables:
        for ligne in tableau.rows:
            morceaux.append("\t".join(c.text for c in ligne.cells))
    return "\n".join(morceaux)


def _from_texte(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def extract(path: Path) -> tuple[str, str | None]:
    """Rend (texte, erreur). L'un des deux est toujours vide.

    LE TEXTE EST DESERRE AVANT D'ETRE RENDU. Certains PDF encodent le crenage
    comme de l'espacement de caracteres : l'extraction rend alors une lettre par
    « mot ». Mesure sur un CV reel du depot : 52,4 % d'espaces. Le corpus pese
    66 % de l'entree d'une generation — le laisser dans cet etat double sa
    facture, pour un texte qu'un humain ne saurait meme pas relire.

    ON REGARDE LE SUFFIXE AVANT D'ESSAYER. Un .docx est un ZIP : il passait
    `zipfile.is_zipfile`, tombait dans `_from_zip` qui ne lit que .txt et .md, et
    rendait une chaine vide. L'echec etait doublement muet — et quand un message
    sortait quand meme, c'etait « Stream has ended unexpectedly », un diagnostic de
    pypdf sur un fichier qui n'a jamais ete un PDF.
    """
    suffixe = path.suffix.lower()

    if suffixe == ".docx":
        try:
            texte = deserrer(_from_docx(path))
            if texte.strip():
                return texte, None
            return "", f"{path.name} : document Word vide"
        except Exception as exc:  # noqa: BLE001
            return "", f"{path.name} : lecture Word impossible ({str(exc).splitlines()[0]})"

    if suffixe in (".txt", ".md"):
        try:
            texte = deserrer(_from_texte(path))
            if texte.strip():
                return texte, None
            return "", f"{path.name} : fichier vide"
        except Exception as exc:  # noqa: BLE001
            return "", f"{path.name} : lecture impossible ({str(exc).splitlines()[0]})"

    if suffixe == ".doc":
        # L'ancien format binaire de Word. Aucune bibliotheque du depot ne le lit, et
        # le dire vaut mieux que de laisser pypdf rendre un message incomprehensible.
        return "", (f"{path.name} : l'ancien format .doc n'est pas lisible. "
                    "Reenregistre-le en .docx ou en PDF.")

    try:
        text = deserrer(_from_pdf(path))
        if text.strip():
            return text, None
    except Exception as exc:  # noqa: BLE001 - on veut le message, quel qu'il soit
        pdf_error = str(exc).splitlines()[0]
    else:
        pdf_error = "aucune couche texte extraite, le PDF est sans doute une image"

    if zipfile.is_zipfile(path):
        try:
            text = deserrer(_from_zip(path))
            if text.strip():
                return text, None
        except Exception as exc:  # noqa: BLE001
            return "", f"{path.name} : lecture ZIP impossible ({str(exc).splitlines()[0]})"

    return "", f"{path.name} : {pdf_error}"


def _normalise(text: str) -> str:
    text = clean_scrape(text, max_chars=MAX_CHARS_PER_DOC)
    # Les extractions de PDF coupent souvent les mots en fin de ligne.
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    return text.strip()


def build(verbose: bool = True) -> dict:
    espace.sources().mkdir(parents=True, exist_ok=True)
    documents = sorted(
        p for p in espace.sources().iterdir()
        if p.is_file() and p.suffix.lower() in (".pdf", ".txt", ".md")
    )
    if not documents:
        raise FileNotFoundError(
            f"aucun document dans {espace.sources()}\n"
            "Copie tes anciens CV (PDF) dans ce dossier, puis relance l'ingestion."
        )

    parts: list[str] = []
    problems: list[str] = []
    seen: set[str] = set()

    for path in documents:
        if path.suffix.lower() in (".txt", ".md"):
            text, error = path.read_text(encoding="utf-8", errors="replace"), None
        else:
            text, error = extract(path)
        if error:
            problems.append(error)
            continue
        text = _normalise(text)
        if not text:
            problems.append(f"{path.name} : texte vide apres nettoyage")
            continue
        fingerprint = re.sub(r"\W+", "", text.lower())[:600]
        if fingerprint in seen:
            problems.append(f"{path.name} : doublon d'un document deja ingere, ignore")
            continue
        seen.add(fingerprint)
        parts.append(f"--- DOCUMENT : {path.name} ---\n{text}")
        if verbose:
            print(f"  ok   {path.name} ({len(text)} caracteres)")

    if not parts:
        raise RuntimeError(
            "aucun document exploitable.\n" + "\n".join(problems)
        )

    corpus = "\n\n".join(parts)
    truncated = False
    if len(corpus) > MAX_CORPUS_CHARS:
        corpus = corpus[:MAX_CORPUS_CHARS] + "\n[...corpus tronque...]"
        truncated = True

    # LE CORPUS PART EN BASE, ET UNE COPIE RESTE SUR LE DISQUE. La base est la
    # source : c'est elle que `profile.load_corpus()` lit, et elle seule qui
    # survit a un changement de machine. Le fichier reste parce qu'il est le
    # seul format qu'on puisse ouvrir et relire a la main quand une extraction
    # donne un resultat surprenant — et parce qu'il ne coute rien.
    from cvgen.app import profile as _profil

    _profil.enregistrer({"corpus": corpus})
    espace.corpus_txt().parent.mkdir(parents=True, exist_ok=True)
    espace.corpus_txt().write_text(corpus, encoding="utf-8")

    return {
        "documents": len(parts),
        "ignored": problems,
        "chars": len(corpus),
        "truncated": truncated,
        "path": espace.corpus_txt(),
    }
