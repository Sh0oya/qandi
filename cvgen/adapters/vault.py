"""Miroir Obsidian : le profil devient des notes editables, chaque CV genere une note.

Deux usages, ceux demandes :

1. Reproduire le projet Claude dans le vault. Le profil et les regles dures sortent en
   markdown lisible. Tu les modifies dans Obsidian, `cvgen obsidian --import` les relit
   et met a jour profile.json. Les notes deviennent la source, pas une copie morte.

2. Garder un historique en texte. Chaque generation ecrit une note avec frontmatter
   (entreprise, poste, score, statut, date), le CV en clair, la lettre, et les manques.
   Le frontmatter rend le tout interrogeable en Dataview.

Le vault n'est jamais obligatoire : sans OBSIDIAN_VAULT dans .env, ce module ne fait rien.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from cvgen.core.text import slugify

FOLDER = "CV"
PROFILE_NOTE = "00 - Profil.md"
RULES_NOTE = "00 - Regles.md"
APPLICATIONS = "Candidatures"

# Marqueurs delimitant le bloc genere dans la note de profil. Ce qui est ecrit en
# dehors par Mathieu n'est jamais ecrase.
BEGIN = "<!-- cvgen:debut -->"
END = "<!-- cvgen:fin -->"


class VaultError(RuntimeError):
    pass


def resolve(vault: str | Path | None) -> Path | None:
    if not vault:
        return None
    path = Path(str(vault)).expanduser()
    if not path.exists():
        raise VaultError(f"vault Obsidian introuvable : {path}")
    if not path.is_dir():
        raise VaultError(f"le chemin du vault n'est pas un dossier : {path}")
    return path


def _yaml_value(value) -> str:
    text = str(value if value is not None else "").replace('"', "'").replace("\n", " ")
    return f'"{text}"'


def _bullets(items, empty: str = "aucun") -> str:
    items = [str(x).strip() for x in (items or []) if str(x).strip()]
    return "\n".join(f"- {x}" for x in items) or f"- {empty}"


# --------------------------------------------------------------- CV en texte


def cv_to_markdown(cv: dict, header: dict) -> str:
    """Le CV en clair, la forme que Mathieu preferait a l'origine."""
    out = [f"# {header.get('name', '')}", ""]
    tagline = " | ".join(
        p for p in (cv.get("headline", ""), cv.get("specialties", "")) if str(p).strip()
    )
    if tagline:
        out += [f"**{tagline}**", ""]
    if cv.get("availability"):
        out += [cv["availability"], ""]
    contact = " | ".join(
        p for p in (header.get("city"), header.get("phone"), header.get("email"),
                    header.get("portfolio")) if p
    )
    out += [contact, ""]

    if cv.get("profile"):
        out += ["## Profil", "", cv["profile"], ""]

    if cv.get("experiences"):
        out += ["## Experiences professionnelles", ""]
        for job in cv["experiences"]:
            head = " | ".join(
                p for p in (job.get("role"), job.get("employer"), job.get("location"),
                            job.get("dates")) if p
            )
            out += [f"### {head}", ""]
            if job.get("descriptor"):
                out += [f"*{job['descriptor']}*", ""]
            for block in job.get("blocks") or []:
                if block.get("heading"):
                    out += [f"**{block['heading']}**", ""]
                for bullet in block.get("bullets") or []:
                    lead = str(bullet.get("lead") or "").strip()
                    text = str(bullet.get("text") or "").strip()
                    out.append(f"- **{lead}** : {text}" if lead else f"- {text}")
                out.append("")

    if cv.get("projects"):
        out += ["## Projets", ""]
        for project in cv["projects"]:
            out.append(f"- **{project.get('name', '')}** : {project.get('description', '')}")
        out.append("")

    if cv.get("skills"):
        out += ["## Competences", ""]
        for group in cv["skills"]:
            items = ", ".join(str(i) for i in group.get("items") or [])
            out.append(f"- **{group.get('label', '')}** : {items}")
        out.append("")

    if cv.get("education"):
        out += ["## Formation", ""]
        for entry in cv["education"]:
            tail = " | ".join(p for p in (entry.get("school"), entry.get("dates")) if p)
            out.append(f"- **{entry.get('title', '')}** - {tail}")
        out.append("")

    if cv.get("languages"):
        out += ["## Langues", "", " | ".join(str(x) for x in cv["languages"]), ""]

    if cv.get("certifications"):
        out += ["## Certifications", "", _bullets(cv["certifications"]), ""]

    return "\n".join(out).strip() + "\n"


# --------------------------------------------------------- note de candidature


def application_note(result: dict, header: dict, pdf: Path, render: dict,
                     offer_url: str, status: str = "nouveau") -> str:
    cv = result.get("cv", {})
    front = {
        "entreprise": result.get("company", ""),
        "poste": result.get("job_title", ""),
        "lieu": result.get("location", ""),
        "score": result.get("match_score", 0),
        "trajectoire": result.get("trajectory_score", 0),
        "statut": status,
        "date": datetime.now().strftime("%Y-%m-%d"),
        "langue": result.get("language", "fr"),
        "angle": result.get("angle", ""),
        "contact": result.get("application_contact", ""),
        "url": offer_url,
        "pdf": str(pdf),
    }
    lines = ["---"]
    for key, value in front.items():
        lines.append(f"{key}: {value}" if isinstance(value, int) else f"{key}: {_yaml_value(value)}")
    lines += ["tags:", "  - candidature", "---", ""]

    traj = result.get("trajectory") or {}
    lines += [
        f"# {front['entreprise']} - {front['poste']}", "",
        f"**Match {front['score']}/100.** {result.get('score_rationale', '')}", "",
    ]
    if traj:
        lines += [
            f"**Trajectoire vers {result.get('cible_role') or 'la cible'} a "
            f"{result.get('cible_horizon') or '2 ans'} : {front['trajectoire']}/100.** "
            f"{traj.get('rationale', '')}", "",
            "### Ce que ce poste construit", "",
            _bullets(traj.get("apports"), "rien d'identifie"), "",
            "### Ce qu'il n'apportera pas", "",
            _bullets(traj.get("impasses"), "rien d'identifie"), "",
        ]
    lines += [f"**Angle retenu :** {front['angle']}. {result.get('angle_rationale', '')}", ""]
    if result.get("exclusion_warning"):
        lines += [f"> [!warning] {result['exclusion_warning']}", ""]
    if result.get("missing_info"):
        lines += ["> [!info] Infos absentes des sources",
                  "> " + " ; ".join(str(x) for x in result["missing_info"]), ""]

    lines += [
        "## Mots-cles de l'offre repris dans le CV", "",
        ", ".join(str(k) for k in result.get("matched_keywords") or []) or "aucun", "",
        "## Ce que l'offre demande et que je n'ai pas", "",
        _bullets(result.get("missing_requirements"), "rien d'identifie"), "",
        "## Lettre de motivation", "",
        (result.get("cover_letter") or "").strip(), "",
        "## CV en clair", "",
        cv_to_markdown(cv, header), "",
        "---", "",
        f"PDF : [[{pdf.name}]] &middot; {render.get('pages', 1)} page(s), "
        f"corps {render.get('font_size', '?')} pt",
    ]
    if render.get("trims"):
        lines.append("Coupes pour tenir : " + " ; ".join(render["trims"]))
    return "\n".join(lines) + "\n"


def write_application(vault: Path, result: dict, header: dict, pdf: Path,
                      render: dict, offer_url: str) -> Path:
    folder = vault / FOLDER / APPLICATIONS
    folder.mkdir(parents=True, exist_ok=True)
    name = (f"{datetime.now():%Y-%m-%d} - {slugify(result.get('company', ''), 26)} - "
            f"{slugify(result.get('job_title', ''), 34)}.md")
    path = folder / name
    path.write_text(application_note(result, header, pdf, render, offer_url), encoding="utf-8")
    return path


# ------------------------------------------------------------- profil <-> notes


def _profile_markdown(profile: dict) -> str:
    """Le profil en markdown lisible, entre marqueurs pour rester reimportable."""
    body = [
        "---", "tags:", "  - profil", "---", "",
        "# Profil", "",
        "Cette note est la source de verite du generateur de CV.",
        "Modifie ce qui est entre les marqueurs, puis lance `python -m cvgen obsidian --import`.",
        "Ce que tu ecris en dehors des marqueurs n'est jamais ecrase.", "",
        BEGIN, "",
        "```json",
        json.dumps(profile, ensure_ascii=False, indent=2),
        "```", "",
        END, "",
    ]
    return "\n".join(body)


def export_profile(vault: Path, profile: dict, rules: str = "") -> list[Path]:
    folder = vault / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    written = []

    note = folder / PROFILE_NOTE
    if note.exists():
        # On remplace uniquement le bloc genere, le reste appartient a Mathieu.
        existing = note.read_text(encoding="utf-8")
        payload = "```json\n" + json.dumps(profile, ensure_ascii=False, indent=2) + "\n```"
        if BEGIN in existing and END in existing:
            updated = re.sub(
                re.escape(BEGIN) + r".*?" + re.escape(END),
                f"{BEGIN}\n\n{payload}\n\n{END}",
                existing, flags=re.S,
            )
            note.write_text(updated, encoding="utf-8")
        else:
            note.write_text(_profile_markdown(profile), encoding="utf-8")
    else:
        note.write_text(_profile_markdown(profile), encoding="utf-8")
    written.append(note)

    if rules:
        rules_note = folder / RULES_NOTE
        rules_note.write_text(
            "---\ntags:\n  - profil\n---\n\n# Regles dures\n\n"
            "Ces regles sont appliquees en Python, pas seulement demandees au modele.\n"
            "Les modifier ici ne change rien : elles vivent dans `cvgen/schema.py`.\n\n"
            + rules, encoding="utf-8")
        written.append(rules_note)
    return written


def import_profile(vault: Path) -> dict:
    """Relit le JSON du bloc genere de la note de profil."""
    note = vault / FOLDER / PROFILE_NOTE
    if not note.exists():
        raise VaultError(f"note de profil absente : {note}")
    text = note.read_text(encoding="utf-8")
    match = re.search(r"```json\s*(.*?)\s*```", text, re.S)
    if not match:
        raise VaultError(f"aucun bloc json dans {note.name}")
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise VaultError(f"le json de {note.name} est invalide : {exc}") from exc
    if not isinstance(data, dict) or "profile" not in data:
        raise VaultError("le json importe ne contient pas de bloc 'profile'")
    return data
