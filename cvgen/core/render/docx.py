"""Export DOCX, produit depuis le MEME dictionnaire de contenu que le PDF.

Pourquoi ce format existe : Textkernel/Sovren Tx emet un signalement qualite pour le
seul fait qu'un document soit un PDF (code 300, bande "Major Issues Found"), et il
n'existe aucun code equivalent pour DOCX, RTF ou TXT dans tout son referentiel. Le meme
editeur ecrit "If you want to minimize conversion problems, don't use PDF documents".

A ne pas surinterpreter : ce n'est pas un echec de parsing, la documentation interdit
explicitement cette lecture, et cette preuve vient d'un seul editeur. Le PDF reste donc
le format par defaut pour un envoi a un humain. Le DOCX se joint quand un formulaire de
candidature l'accepte.

Contraintes identiques au PDF : une colonne, aucun tableau, aucune zone de texte, aucune
image, memes intitules de section, meme ordre de lecture.
"""
from __future__ import annotations

import io

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

from cvgen.core.render.pdf import LABELS, _groups, _pipe
from cvgen.core.text import fold_typography

FONT = "Arial"


def _style(document: Document) -> None:
    normal = document.styles["Normal"]
    normal.font.name = FONT
    normal.font.size = Pt(10)
    normal.paragraph_format.space_after = Pt(2)
    normal.paragraph_format.space_before = Pt(0)


def _para(document: Document, text: str = "", size: float = 10, bold: bool = False,
          italic: bool = False, space_before: float = 0, space_after: float = 2):
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    paragraph.paragraph_format.space_before = Pt(space_before)
    paragraph.paragraph_format.space_after = Pt(space_after)
    if text:
        run = paragraph.add_run(fold_typography(text))
        run.font.name = FONT
        run.font.size = Pt(size)
        run.bold = bold
        run.italic = italic
    return paragraph


def _lead_para(document: Document, lead: str, body: str, size: float = 10,
               bullet: bool = True):
    """Puce avec amorce en gras, sans tableau ni retrait exotique."""
    paragraph = document.add_paragraph(style="List Bullet" if bullet else None)
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    paragraph.paragraph_format.space_after = Pt(2)
    if lead:
        run = paragraph.add_run(fold_typography(lead))
        run.font.name = FONT
        run.font.size = Pt(size)
        run.bold = True
        separator = " " if lead.rstrip().endswith((":", ",", "-")) else " - "
        tail = paragraph.add_run(separator + fold_typography(body))
    else:
        tail = paragraph.add_run(fold_typography(body))
    tail.font.name = FONT
    tail.font.size = Pt(size)
    return paragraph


def _section(document: Document, title: str) -> None:
    paragraph = _para(document, title.upper(), size=11, bold=True,
                      space_before=10, space_after=4)
    for run in paragraph.runs:
        run.font.color.rgb = RGBColor(0x1A, 0x1A, 0x1A)


def render(cv: dict, header: dict, language: str) -> bytes:
    labels = LABELS.get(language, LABELS["fr"])
    document = Document()
    _style(document)

    for section in document.sections:
        section.left_margin = section.right_margin = Pt(48)
        section.top_margin = section.bottom_margin = Pt(40)

    _para(document, header.get("name", "").upper(), size=20, bold=True, space_after=2)
    tagline = _pipe(cv.get("headline", ""), cv.get("specialties", ""))
    if tagline:
        _para(document, tagline, size=11, space_after=4)
    if cv.get("availability"):
        _para(document, str(cv["availability"]), size=9, space_after=1)
    contact = _pipe(header.get("city"), header.get("phone"), header.get("email"),
                    header.get("portfolio"), header.get("linkedin"))
    if contact:
        _para(document, contact, size=9, space_after=2)

    if cv.get("profile"):
        _section(document, labels["profile"])
        _para(document, cv["profile"])

    if cv.get("experiences"):
        _section(document, labels["experiences"])
        for job in cv["experiences"]:
            _para(document,
                  _pipe(job.get("role"), job.get("employer"), job.get("location"),
                        job.get("dates")).upper(),
                  size=10, bold=True, space_before=6, space_after=1)
            if job.get("descriptor"):
                _para(document, job["descriptor"], size=9, italic=True, space_after=2)
            for group in _groups(job):
                if group.get("heading"):
                    _para(document, group["heading"], size=10, bold=True,
                          space_before=3, space_after=1)
                for bullet in group.get("bullets") or []:
                    _lead_para(document, str(bullet.get("lead") or ""),
                               str(bullet.get("text") or ""))

    if cv.get("projects"):
        _section(document, labels["projects"])
        for project in cv["projects"]:
            _lead_para(document, str(project.get("name") or ""),
                       str(project.get("description") or ""))

    if cv.get("skills"):
        _section(document, labels["skills"])
        for group in cv["skills"]:
            items = ", ".join(str(i).strip() for i in group.get("items") or [] if str(i).strip())
            label = str(group.get("label", "")).strip().rstrip(":").strip()
            _lead_para(document, f"{label} :" if label else "", items)

    education = cv.get("education") or []
    certifications = [str(x) for x in cv.get("certifications") or [] if str(x).strip()]
    if education or certifications:
        _section(document, labels["education"] if certifications else labels["education_only"])
        for entry in education:
            tail = _pipe(entry.get("school"), entry.get("dates"))
            _lead_para(document, str(entry.get("title") or ""), tail, bullet=False)
        for certification in certifications:
            _para(document, certification)

    if cv.get("languages"):
        _section(document, labels["languages"])
        _para(document, _pipe(*[str(x) for x in cv["languages"]]))

    # Octets plutot qu'un fichier, comme le PDF : le noyau ne choisit pas ou ca
    # atterrit, et la mise en page devient testable sans systeme de fichiers.
    tampon = io.BytesIO()
    document.save(tampon)
    return tampon.getvalue()
