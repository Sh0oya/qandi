"""Envoi du mail de candidature : un mail par offre, PDF en piece jointe."""
from __future__ import annotations

import mimetypes
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

from cvgen.settings import Config


class MailError(RuntimeError):
    pass


def subject_for(result: dict) -> str:
    company = (result.get("company") or "Entreprise inconnue").strip()
    title = (result.get("job_title") or "Poste inconnu").strip()
    traj = result.get("trajectory_score")
    suffix = f" - trajectoire {traj}/100" if isinstance(traj, int) else ""
    return f"[CV] {company} - {title} - match {result.get('match_score', '?')}/100{suffix}"


def _bullets(items, empty: str) -> str:
    items = [str(x).strip() for x in (items or []) if str(x).strip()]
    if not items:
        return f"  {empty}"
    return "\n".join(f"  - {x}" for x in items)


def body_for(result: dict, render_report: dict | None = None, offer_url: str = "") -> str:
    contact = (result.get("application_contact") or "").strip()
    warning = (result.get("exclusion_warning") or "").strip()
    missing_info = result.get("missing_info") or []

    sections = []

    if warning:
        sections.append(f"ALERTE\n  {warning}\n")

    sections.append(
        "OFFRE\n"
        f"  Entreprise : {result.get('company', '?')}\n"
        f"  Poste      : {result.get('job_title', '?')}\n"
        f"  Lieu       : {result.get('location') or 'non precise'}\n"
        f"  Langue CV  : {result.get('language', 'fr')}\n"
        f"  Source     : {offer_url or 'texte colle'}"
    )

    detail = result.get("score_detail") or []
    sections.append(
        f"MATCH : {result.get('match_score', '?')}/100\n"
        + ("\n".join(f"  {d}" for d in detail) + "\n" if detail else "")
        + f"  {result.get('score_rationale', '').strip()}"
    )

    traj = result.get("trajectory") or {}
    if result.get("trajectory_score") is not None and traj:
        sections.append(
            f"TRAJECTOIRE VERS FORWARD DEPLOYED A 2 ANS : {result.get('trajectory_score')}/100\n"
            + "\n".join(f"  {d}" for d in (result.get("trajectory_detail") or []))
            + f"\n  {str(traj.get('rationale', '')).strip()}\n"
            + "\n  CE QUE CE POSTE TE CONSTRUIT\n"
            + _bullets(traj.get("apports"), "rien d'identifie")
            + "\n\n  CE QU'IL NE T'APPORTERA PAS\n"
            + _bullets(traj.get("impasses"), "rien d'identifie")
        )

    sections.append(
        f"ANGLE RETENU : {result.get('angle', '?')}\n"
        f"  {result.get('angle_rationale', '').strip()}"
    )

    sections.append(
        "MOTS-CLES DE L'OFFRE REPRIS DANS LE CV\n"
        + _bullets(result.get("matched_keywords"), "aucun, c'est mauvais signe")
    )

    sections.append(
        "CE QUE L'OFFRE DEMANDE ET QUE TU N'AS PAS\n"
        + _bullets(result.get("missing_requirements"), "rien d'identifie")
    )

    if missing_info:
        sections.append(
            "INFOS ABSENTES DE TES SOURCES (non inventees, a completer toi-meme)\n"
            + _bullets(missing_info, "")
        )

    sections.append(
        "CANDIDATURE\n"
        f"  {contact if contact else 'aucune adresse de candidature dans l offre'}"
    )

    sections.append(
        "LETTRE DE MOTIVATION (a copier-coller)\n"
        "----------------------------------------\n"
        f"{(result.get('cover_letter') or '').strip()}\n"
        "----------------------------------------"
    )

    if render_report:
        trims = render_report.get("trims") or []
        pages = render_report.get("pages", 1)
        line = f"  corps {render_report.get('font_size')} pt, {pages} page(s)"
        if render_report.get("docx"):
            line += "\n  version .docx jointe au dossier, a utiliser quand un formulaire l'accepte"
        issues = render_report.get("extraction_issues") or []
        if render_report.get("extraction_ok"):
            line += (f"\n  controle d'extraction : OK, "
                     f"{render_report.get('extraction_chars', '?')} caracteres relus dans le PDF")
        elif issues:
            line += "\n  controle d'extraction : A VERIFIER\n" + "\n".join(
                f"    - {i}" for i in issues
            )
        if trims:
            line += "\n  coupes pour tenir sur la page :\n" + "\n".join(
                f"    - {t}" for t in trims
            )
        sections.append("RENDU\n" + line)

    sections.append("Relis le PDF avant d'envoyer quoi que ce soit.")

    return "\n\n".join(sections)


def send(config: Config, destinataire: str, result: dict, pdf_path: Path,
         render_report: dict | None = None, offer_url: str = "") -> None:
    """Un CV a UNE personne : celle dont le profil porte `destinataire`.

    L'adresse est un argument et non un reglage : `config` ne connait plus de
    destinataire, parce qu'un serveur qui sert plusieurs comptes n'en a pas.
    """
    if not config.mail_ready:
        raise MailError(
            "configuration SMTP incomplete : renseigne SMTP_USER et SMTP_APP_PASSWORD "
            "dans .env"
        )
    if not (destinataire or "").strip():
        raise MailError("aucun destinataire : le profil ne porte pas de courriel")

    message = EmailMessage()
    message["Subject"] = subject_for(result)
    message["From"] = config.smtp_user
    message["To"] = destinataire.strip()
    message.set_content(body_for(result, render_report, offer_url))

    if pdf_path.exists():
        guessed = mimetypes.guess_type(pdf_path.name)[0] or "application/pdf"
        maintype, _, subtype = guessed.partition("/")
        message.add_attachment(
            pdf_path.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=pdf_path.name,
        )

    try:
        with smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=45) as server:
            server.ehlo()
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
            server.login(config.smtp_user, config.smtp_password)
            server.send_message(message)
    except smtplib.SMTPAuthenticationError:
        raise MailError(
            "Gmail refuse l'authentification.\n"
            "Verifie que SMTP_APP_PASSWORD est un mot de passe d'application "
            "(16 caracteres) et non ton mot de passe de compte."
        ) from None
    except (smtplib.SMTPException, OSError) as exc:
        raise MailError(f"{exc}") from None
