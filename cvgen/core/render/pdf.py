"""Rendu PDF deterministe, calque sur le template de reference Prose ATS.

Le modele ne touche jamais a ce fichier. Il rend un dictionnaire de contenu, ce module
pose le texte bloc par bloc, du haut vers le bas, sur une seule colonne. Produire un
tableau, une image ou un ordre de lecture non lineaire reste structurellement impossible.

Geometrie reprise du template (mesuree au point pres dans le PDF d'origine) :
- A4, marge texte a 19,1 mm, bandeau de section de 16,6 mm a 193,4 mm
- nom 22 pt gras majuscules, accroche 10 pt, contact 8,7 pt sur deux lignes
- titres de section 9,4 pt gras majuscules sur bandeau #E6EBEF de 24 pt de haut
- corps 8,9 pt, interligne 12,7 pt
- intitule de poste 9,0 pt gras majuscules, descriptif d'entreprise 8,0 pt italique
- puces indentees de 10 pt, amorce en gras suivie du texte en romain
- pied de page 6,8 pt : identite a gauche, pagination a droite

Deux pages au maximum. Le saut de page automatique est desactive : chaque bloc est
mesure avant d'etre ecrit, et si le document deborde de la page 2 le moteur reessaie
plus serre, puis coupe dans un ordre defini.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import XPos, YPos

from cvgen.core.text import fold_typography, winansi

MAX_PAGES = 2

PT = 0.352778  # 1 pt en mm

LABELS = {
    "fr": {
        "profile": "PROFIL",
        "experiences": "EXPÉRIENCES PROFESSIONNELLES",
        "projects": "PROJETS",
        "skills": "COMPÉTENCES",
        "education": "FORMATION & CERTIFICATIONS",
        "education_only": "FORMATION",
        "languages": "LANGUES",
    },
    "en": {
        "profile": "SUMMARY",
        "experiences": "EXPERIENCE",
        "projects": "SHIPPED PRODUCTS",
        "skills": "SKILLS",
        "education": "EDUCATION & CERTIFICATIONS",
        "education_only": "EDUCATION",
        "languages": "LANGUAGES",
    },
}

# Les polices sont INJECTEES, jamais cherchees ici. Chercher `C:\Windows\Fonts`
# depuis le noyau faisait echouer les deux familles sur un conteneur Linux : les
# tenants basculaient alors silencieusement sur Helvetica latin-1, qui decompose les
# accents et supprime ce qu'il ne sait pas encoder. La resolution appartient a
# `cvgen/adapters/fonts.py`, qui sait ou regarder selon la machine.
FontSet = list  # [(famille, {"": chemin, "B": ..., "I": ..., "BI": ...})]


class _Overflow(Exception):
    """Le contenu depasse le nombre de pages autorise avec le style courant."""


class LayoutError(RuntimeError):
    """Meme au style le plus serre et apres coupes, le contenu ne tient pas."""


@dataclass(frozen=True)
class Style:
    body: float          # corps de texte, en points
    lead: float          # interligne en points
    margin: float        # marge texte en mm
    top: float           # marge haute en mm
    band_bleed: float    # debordement du bandeau de part et d'autre du texte, en mm
    band_height: float   # hauteur du bandeau, en points
    section_gap: float   # espace avant un bandeau, en mm
    block_gap: float     # espace entre deux blocs
    bullet_gap: float    # espace entre deux puces

    @property
    def name(self) -> float:
        return round(self.body * 2.472, 2)      # 8.9 -> 22.0

    @property
    def tagline(self) -> float:
        return round(self.body * 1.124, 2)      # 8.9 -> 10.0

    @property
    def contact(self) -> float:
        return round(self.body * 0.978, 2)      # 8.9 -> 8.7

    @property
    def section(self) -> float:
        return round(self.body * 1.056, 2)      # 8.9 -> 9.4

    @property
    def role(self) -> float:
        return round(self.body * 1.011, 2)      # 8.9 -> 9.0

    @property
    def descriptor(self) -> float:
        return round(self.body * 0.899, 2)      # 8.9 -> 8.0

    @property
    def subheading(self) -> float:
        return round(self.body * 0.944, 2)      # 8.9 -> 8.4

    @property
    def footer(self) -> float:
        return round(self.body * 0.764, 2)      # 8.9 -> 6.8

    @property
    def line(self) -> float:
        """Hauteur d'une ligne de corps, en mm."""
        return round(self.lead * PT, 3)


# Du plus fidele au template au plus serre.
STYLES = [
    Style(body=8.9, lead=12.7, margin=19.1, top=17.0, band_bleed=2.5, band_height=24.0,
          section_gap=3.4, block_gap=2.0, bullet_gap=1.2),
    Style(body=8.6, lead=12.2, margin=18.0, top=16.0, band_bleed=2.5, band_height=22.5,
          section_gap=3.0, block_gap=1.7, bullet_gap=1.0),
    Style(body=8.3, lead=11.7, margin=17.0, top=15.0, band_bleed=2.4, band_height=21.0,
          section_gap=2.7, block_gap=1.5, bullet_gap=0.9),
    Style(body=8.0, lead=11.2, margin=16.0, top=14.0, band_bleed=2.3, band_height=20.0,
          section_gap=2.4, block_gap=1.3, bullet_gap=0.8),
    Style(body=7.7, lead=10.7, margin=15.0, top=13.0, band_bleed=2.2, band_height=19.0,
          section_gap=2.1, block_gap=1.1, bullet_gap=0.7),
    Style(body=7.4, lead=10.2, margin=14.0, top=12.0, band_bleed=2.0, band_height=18.0,
          section_gap=1.9, block_gap=1.0, bullet_gap=0.6),
]

BAND_FILL = (230, 235, 239)   # #E6EBEF, releve dans le template
RULE_GREY = (120, 120, 120)


def _md_escape(text: str) -> str:
    """Neutralise ce que le rendu markdown inline de fpdf2 interpreterait."""
    return text.replace("**", "").replace("__", "").replace("--", "-")


class _Doc(FPDF):
    """FPDF sans en-tete ni pied automatiques : la pagination est geree a la main."""

    def header(self) -> None:  # noqa: D102
        return

    def footer(self) -> None:  # noqa: D102
        return


class _Writer:
    def __init__(self, style: Style, header: dict, max_pages: int = MAX_PAGES, fonts=None):
        self.style = style
        self.header = header
        self.max_pages = max_pages
        self.pdf = _Doc(orientation="P", unit="mm", format="A4")
        self.pdf.set_auto_page_break(auto=False)
        self.pdf.set_margins(style.margin, style.top, style.margin)
        self.pdf.set_compression(True)

        self.unicode = self._load_fonts(fonts or [])
        self.family = "CVFont" if self.unicode else "Helvetica"
        self.usable = self.pdf.w - 2 * style.margin
        self.bottom = self.pdf.h - 14.0     # zone reservee au pied de page
        self._new_page()

    # -- polices ----------------------------------------------------------

    def _load_fonts(self, fonts) -> bool:
        """Enregistre la premiere famille complete fournie. Aucune recherche disque :
        l'appelant a deja resolu ce qui existe sur la machine."""
        for _, paths in fonts:
            if not paths or len(paths) < 4:
                continue
            for style, chemin in paths.items():
                self.pdf.add_font("CVFont", style, chemin)
            return True
        return False

    def _clean(self, text: str) -> str:
        text = fold_typography(str(text or ""))
        return text if self.unicode else winansi(text)

    def font(self, size: float, bold: bool = False, italic: bool = False) -> None:
        weight = ("B" if bold else "") + ("I" if italic else "")
        self.pdf.set_font(self.family, weight, size)

    # -- pagination -------------------------------------------------------

    def _new_page(self) -> None:
        if self.pdf.page_no() >= self.max_pages:
            raise _Overflow
        self.pdf.add_page()
        self._draw_footer()
        self.pdf.set_xy(self.style.margin, self.style.top)

    def _draw_footer(self) -> None:
        saved_x, saved_y = self.pdf.get_x(), self.pdf.get_y()
        y = self.pdf.h - 7.5
        self.font(self.style.footer)
        self.pdf.set_text_color(90, 90, 90)
        self.pdf.set_xy(15.0, y)   # 42,5 pt, aligne sur le pied de page du template
        self.pdf.cell(self.usable * 0.75, 3.0, self._clean(self.header.get("footer", "")),
                      new_x=XPos.RIGHT, new_y=YPos.TOP)
        self.pdf.set_xy(self.pdf.w - self.style.margin - 20.0, y)
        self.pdf.cell(20.0, 3.0, f"Page {self.pdf.page_no()}", align="R",
                      new_x=XPos.LMARGIN, new_y=YPos.TOP)
        self.pdf.set_text_color(0, 0, 0)
        self.pdf.set_xy(saved_x, saved_y)

    def _fits(self, height: float) -> None:
        """Bascule sur une nouvelle page si le bloc a venir ne tient pas."""
        if self.pdf.get_y() + height > self.bottom:
            self._new_page()

    def _measure(self, text: str, width: float, size: float, bold: bool, italic: bool,
                 markdown: bool) -> float:
        self.font(size, bold, italic)
        return self.pdf.multi_cell(
            width, self.style.line, text, markdown=markdown, align="L",
            dry_run=True, output="HEIGHT",
        )

    # -- primitives -------------------------------------------------------

    def text(self, content: str, size: float, bold: bool = False, italic: bool = False,
             indent: float = 0.0, markdown: bool = False, upper: bool = False,
             leading: float | None = None) -> None:
        content = self._clean(content).strip()
        if not content:
            return
        if upper:
            content = content.upper()
        if not markdown:
            content = _md_escape(content)
        width = self.usable - indent
        height = self._measure(content, width, size, bold, italic, markdown)
        self._fits(height)
        left = self.style.margin + indent
        self.pdf.set_left_margin(left)
        self.pdf.set_x(left)
        self.font(size, bold, italic)
        # align="L" et pas la justification par defaut de fpdf2 : justifier etire les
        # blancs, et l'extraction rend alors "prompt  engineering" au lieu de
        # "prompt engineering". Un ATS matche sur la chaine exacte, il rate le mot-cle.
        self.pdf.multi_cell(
            width, leading or self.style.line, content, markdown=markdown, align="L",
            new_x=XPos.LMARGIN, new_y=YPos.NEXT,
        )
        self.pdf.set_left_margin(self.style.margin)

    def bullet(self, lead: str, body: str, indent: float = 0.0) -> None:
        """Puce a retrait pendant. `lead` est rendu en gras, colle au texte."""
        lead = _md_escape(self._clean(lead).strip())
        body = _md_escape(self._clean(body).strip().lstrip("-*\u2022 ").strip())
        if not lead and not body:
            return
        if lead and body:
            if lead.endswith((":", ",", "-")):
                separator = " "          # l'amorce porte deja sa ponctuation
            elif body.startswith((":", "-", ",", "(")):
                separator = ""           # le texte ouvre sur sa propre ponctuation
            else:
                separator = " - "        # separateur du template
            content = f"**{lead}**{separator}{body}"
        elif lead:
            content = f"**{lead}**"
        else:
            content = body

        marker_indent = 3.53   # 10 pt, identique au template
        text_indent = indent + marker_indent
        width = self.usable - text_indent
        height = self._measure(content, width, self.style.body, False, False, True)
        self._fits(height)

        y = self.pdf.get_y()
        self.font(self.style.body)
        self.pdf.set_xy(self.style.margin + indent, y)
        self.pdf.cell(marker_indent, self.style.line, "-", new_x=XPos.RIGHT, new_y=YPos.TOP)
        self.pdf.set_left_margin(self.style.margin + text_indent)
        self.pdf.set_xy(self.style.margin + text_indent, y)
        self.pdf.multi_cell(
            width, self.style.line, content, markdown=True, align="L",
            new_x=XPos.LMARGIN, new_y=YPos.NEXT,
        )
        self.pdf.set_left_margin(self.style.margin)

    def gap(self, millimeters: float) -> None:
        self.pdf.set_y(self.pdf.get_y() + millimeters)

    def section(self, title: str) -> None:
        band = self.style.band_height * PT
        self.gap(self.style.section_gap)
        # Un bandeau ne doit jamais finir seul en bas de page.
        if self.pdf.get_y() + band + self.style.line * 2 > self.bottom:
            self._new_page()
        y = self.pdf.get_y()
        left = self.style.margin - self.style.band_bleed
        self.pdf.set_fill_color(*BAND_FILL)
        self.pdf.rect(left, y, self.usable + 2 * self.style.band_bleed, band, style="F")
        self.font(self.style.section, bold=True)
        self.pdf.set_xy(self.style.margin, y + (band - self.style.section * PT) / 2 - 0.3)
        self.pdf.cell(self.usable, self.style.section * PT * 1.2,
                      self._clean(title).upper(), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.pdf.set_y(y + band + 1.6)


class ExtractionError(RuntimeError):
    """Le PDF produit n'a pas de calque texte exploitable."""


def _verify_extraction(pdf_bytes: bytes, cv: dict, header: dict, language: str) -> dict:
    """Rouvre le PDF ecrit et verifie que son texte s'extrait correctement.

    Justification : le seul mode d'echec DUR documente par un editeur de parser est le
    document sans calque texte, classe `ovIsImage` parmi les erreurs, aux cotes de
    `ovCorrupt` et `ovIsEncrypted`, et dont la lecture exige une option OCR payante.
    C'est la version automatisee du test "enregistrer sous texte" que les editeurs
    recommandent. Le controle d'ordre verifie aussi l'invariant mono-colonne : si une
    evolution future introduisait un encadre lateral, l'ordre de lecture divergerait.
    """
    issues: list[str] = []
    try:
        import io

        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(pdf_bytes))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception as exc:  # noqa: BLE001
        raise ExtractionError(f"le PDF produit est illisible : {exc}") from exc

    flat = " ".join(text.split())
    if len(flat) < 200:
        raise ExtractionError(
            f"le PDF produit n'a quasiment pas de calque texte ({len(flat)} caracteres). "
            "Un parser le classerait comme une image et ne le lirait pas."
        )

    for label, value in (("nom", header.get("name", "")), ("email", header.get("email", ""))):
        if value and value.lower() not in flat.lower():
            issues.append(f"{label} absent du texte extrait")

    labels = LABELS.get(language, LABELS["fr"])
    expected = [labels["profile"]] if cv.get("profile") else []
    if cv.get("experiences"):
        expected.append(labels["experiences"])
    if cv.get("projects"):
        expected.append(labels["projects"])
    if cv.get("skills"):
        expected.append(labels["skills"])
    if cv.get("education") or cv.get("certifications"):
        expected.append(labels["education"] if cv.get("certifications") else labels["education_only"])
    if cv.get("languages"):
        expected.append(labels["languages"])

    positions = []
    upper = text.upper()
    for title in expected:
        index = upper.find(title.upper())
        if index == -1:
            issues.append(f"section '{title}' absente du texte extrait")
        else:
            positions.append((index, title))

    ordered = [title for _, title in sorted(positions)]
    if ordered != [title for _, title in positions]:
        issues.append(
            "l'ordre de lecture extrait diverge de l'ordre rendu : "
            f"{' > '.join(ordered)}"
        )

    return {"ok": not issues, "issues": issues, "chars": len(flat)}


def _pipe(*parts: str) -> str:
    return "  |  ".join(p for p in (str(x or "").strip() for x in parts) if p)


def _contact_lines(header: dict, availability: str) -> tuple[str, str]:
    line1 = availability.strip()
    line2 = _pipe(
        header.get("city", ""),
        header.get("phone", ""),
        header.get("email", ""),
        header.get("portfolio", ""),
        header.get("linkedin", ""),
    )
    return line1, line2


def _draw(cv: dict, header: dict, language: str, style: Style,
          max_pages: int = MAX_PAGES, fonts=None) -> _Doc:
    writer = _Writer(style, header, max_pages, fonts)
    labels = LABELS.get(language, LABELS["fr"])

    # --- bloc identite ---
    writer.text(header.get("name", ""), style.name, bold=True, upper=True,
                leading=style.name * PT * 1.05)
    tagline = _pipe(cv.get("headline", ""), cv.get("specialties", ""))
    if tagline:
        writer.gap(0.8)
        writer.text(tagline, style.tagline, leading=style.tagline * PT * 1.25)
    line1, line2 = _contact_lines(header, str(cv.get("availability", "")))
    writer.gap(1.4)
    if line1:
        writer.text(line1, style.contact, leading=style.contact * PT * 1.45)
    if line2:
        writer.text(line2, style.contact, leading=style.contact * PT * 1.45)

    # --- profil ---
    if cv.get("profile"):
        writer.section(labels["profile"])
        writer.text(cv["profile"], style.body)

    # --- experiences ---
    experiences = cv.get("experiences") or []
    if experiences:
        writer.section(labels["experiences"])
        for index, job in enumerate(experiences):
            if index:
                writer.gap(style.block_gap)
            writer.text(
                _pipe(job.get("role"), job.get("employer"), job.get("location"), job.get("dates")),
                style.role, bold=True, upper=True,
            )
            if job.get("descriptor"):
                writer.gap(0.4)
                writer.text(job["descriptor"], style.descriptor, italic=True)
            writer.gap(0.8)
            for group_index, group in enumerate(_groups(job)):
                if group.get("heading"):
                    if group_index:
                        writer.gap(style.bullet_gap)
                    writer.text(group["heading"], style.subheading, bold=True)
                    writer.gap(0.6)
                for bullet in group.get("bullets") or []:
                    writer.bullet(bullet.get("lead", ""), bullet.get("text", ""))
                    writer.gap(style.bullet_gap)

    # --- projets ---
    projects = cv.get("projects") or []
    if projects:
        writer.section(labels["projects"])
        for project in projects:
            writer.bullet(project.get("name", ""), project.get("description", ""))
            writer.gap(style.bullet_gap)

    # --- competences ---
    skills = [s for s in cv.get("skills") or [] if s.get("items")]
    if skills:
        writer.section(labels["skills"])
        for group in skills:
            items = ", ".join(str(i).strip() for i in group["items"] if str(i).strip())
            label = str(group.get("label", "")).strip().rstrip(":").strip()
            writer.bullet(f"{label} :" if label else "", items)
            writer.gap(style.bullet_gap)

    # --- formation ---
    education = cv.get("education") or []
    certifications = [str(x).strip() for x in cv.get("certifications") or [] if str(x).strip()]
    if education or certifications:
        # Un titre qui annonce des certifications alors qu'il n'y en a aucune se voit.
        writer.section(labels["education"] if certifications else labels["education_only"])
        for entry in education:
            tail = _pipe(entry.get("school"), entry.get("dates"))
            writer.text(
                f"**{_md_escape(str(entry.get('title', '')).strip())}**"
                + (f" - {_md_escape(tail)}" if tail else ""),
                style.body, markdown=True,
            )
            writer.gap(0.5)
        for certification in certifications:
            writer.text(_md_escape(certification), style.body)
            writer.gap(0.5)

    # --- langues ---
    languages = [str(x).strip() for x in cv.get("languages") or [] if str(x).strip()]
    if languages:
        writer.section(labels["languages"])
        writer.text(_pipe(*languages), style.body)

    return writer.pdf


def _groups(job: dict) -> list[dict]:
    """Normalise les deux formes acceptees : `blocks` structures, ou `bullets` a plat."""
    blocks = job.get("blocks")
    if blocks:
        return [
            {"heading": b.get("heading", ""), "bullets": _bullets(b.get("bullets"))}
            for b in blocks if b.get("bullets")
        ]
    return [{"heading": "", "bullets": _bullets(job.get("bullets"))}]


def _bullets(raw) -> list[dict]:
    out = []
    for item in raw or []:
        if isinstance(item, dict):
            out.append({"lead": item.get("lead", ""), "text": item.get("text", "")})
        else:
            out.append({"lead": "", "text": str(item)})
    return out


def _shrink(cv: dict) -> tuple[dict, str] | None:
    """Retire un element de contenu, du moins couteux au plus couteux."""
    cv = copy.deepcopy(cv)

    if cv.get("certifications"):
        cv["certifications"] = []
        return cv, "certifications retirees"

    projects = cv.get("projects") or []
    if len(projects) > 1:
        dropped = projects[-1].get("name", "projet")
        cv["projects"] = projects[:-1]
        return cv, f"projet retire : {dropped}"

    experiences = cv.get("experiences") or []
    for index in range(len(experiences) - 1, -1, -1):
        for group in reversed(_raw_groups(experiences[index])):
            bullets = group.get("bullets") or []
            if len(bullets) > 1:
                group["bullets"] = bullets[:-1]
                return cv, f"bullet retiree sur {experiences[index].get('employer', '?')}"

    if projects:
        cv["projects"] = []
        return cv, "section projets retiree"

    if len(experiences) > 2:
        dropped = experiences[-1].get("employer", "experience")
        cv["experiences"] = experiences[:-1]
        return cv, f"experience retiree : {dropped}"

    profile = str(cv.get("profile", ""))
    if len(profile) > 200:
        cv["profile"] = profile[:200].rsplit(" ", 1)[0]
        return cv, "profil raccourci"

    return None


def _raw_groups(job: dict) -> list[dict]:
    """Vue mutable des groupes de puces d'une experience, pour les coupes."""
    if job.get("blocks"):
        return job["blocks"]
    if "bullets" in job:
        return [job]
    return []


# Deux pages sont un plafond, pas une cible : une page 2 remplie au tiers se lit comme
# du remplissage, et un saut de page au milieu des competences est encore pire.
# On tente donc une seule page sur presque toute l'echelle, en s'arretant avant le corps
# le plus serre : au-dela, deux pages lisibles valent mieux qu'une page ecrasee.
ONE_PAGE_STYLES = 5


def render(cv: dict, header: dict, language: str, fonts=None) -> tuple[bytes, dict]:
    """Rend le PDF en octets, plus un rapport (style retenu, coupes effectuees).

    Rend des octets et n'ecrit rien : c'est ce qui permet de servir un stockage objet
    aussi bien qu'un disque, et de tester la mise en page sans systeme de fichiers.
    """
    working = copy.deepcopy(cv)
    trims: list[str] = []

    def attempts():
        for index, style in enumerate(STYLES[:ONE_PAGE_STYLES]):
            yield index, style, 1
        for index, style in enumerate(STYLES):
            yield index, style, MAX_PAGES

    for _ in range(30):
        for index, style, max_pages in attempts():
            try:
                pdf = _draw(working, header, language, style, max_pages, fonts)
            except _Overflow:
                continue
            title = f"{header.get('name', 'CV')} - {cv.get('headline', '')}".strip(" -")
            pdf.set_title(fold_typography(title))
            pdf.set_author(fold_typography(header.get("name", "")))
            pdf.set_subject(fold_typography(str(cv.get("headline", ""))))
            pdf.set_creator("cvgen")
            octets = bytes(pdf.output())
            check = _verify_extraction(octets, working, header, language)
            return octets, {
                "style_index": index,
                "font_size": style.body,
                "trims": trims,
                "pages": pdf.page_no(),
                "extraction_ok": check["ok"],
                "extraction_issues": check["issues"],
                "extraction_chars": check["chars"],
            }
        reduced = _shrink(working)
        if reduced is None:
            break
        working, note = reduced
        trims.append(note)

    raise LayoutError(
        f"impossible de faire tenir ce CV sur {MAX_PAGES} pages, meme apres coupes.\n"
        f"coupes deja tentees : {trims or 'aucune'}"
    )
