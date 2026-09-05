"""Orchestration : texte d'offre en entree, PDF plus mail en sortie."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Callable

from cvgen.adapters import llm as llm
from cvgen.adapters import mail as mailer
from cvgen.adapters import vault as obsidian
from cvgen.core.render import docx as render_docx
from cvgen.core.render import pdf as render_pdf
from cvgen.app import profile as sources
from cvgen.app import quota
from cvgen.settings import Config
from cvgen.app import espace
from cvgen.core.prompt import build_system_prompt, build_user_prompt
from cvgen.core.cv.contract import ContentError, schema_cv, validate
from cvgen.core.text import clean_scrape, slugify

Logger = Callable[[str], None]
MAX_ATTEMPTS = 3


class PipelineError(RuntimeError):
    pass


# Tarifs API en dollars par million de tokens. L'ecriture de cache coute 1,25x le tarif
# d'entree en TTL 5 min et 2x en 1 h ; la lecture coute 0,1x. On applique 1,25x, qui est
# le TTL du gros bloc : le bloc systeme en 1 h est marginal et toujours deja ecrit.
PRICING = {
    "claude-opus-5": (5.0, 25.0),
    "claude-sonnet-5": (3.0, 15.0),
    "claude-haiku-4-5": (1.0, 5.0),
}


def summarise_spend(calls: list[dict]) -> dict:
    """Agrege la consommation des tentatives en une ligne de cout.

    Un CV peut couter trois appels quand la validation rejette deux fois : c'est le
    seul poste capable de tripler la facture d'une generation, il doit donc etre
    visible dans la trace plutot que devine a la fin du mois.
    """
    if not calls:
        return {}
    total = {"calls": len(calls), "input_tokens": 0, "output_tokens": 0,
             "cache_write_tokens": 0, "cache_read_tokens": 0, "usd": 0.0}
    for call in calls:
        model = call.get("model", "")
        price_in, price_out = PRICING.get(
            model, PRICING.get(model.rsplit("-", 1)[0], (5.0, 25.0))
        )
        frais = call.get("input_tokens", 0)
        ecrits = call.get("cache_creation_input_tokens", 0)
        lus = call.get("cache_read_input_tokens", 0)
        sortis = call.get("output_tokens", 0)
        total["input_tokens"] += frais
        total["output_tokens"] += sortis
        total["cache_write_tokens"] += ecrits
        total["cache_read_tokens"] += lus
        total["usd"] += (
            frais * price_in + ecrits * price_in * 1.25 + lus * price_in * 0.1
            + sortis * price_out
        ) / 1e6
    total["usd"] = round(total["usd"], 4)
    return total


def build_header(profile: dict) -> dict:
    """Bloc identite du CV. Construit depuis le profil, jamais par le modele.

    Le nom, le mail et le telephone sont les seules donnees qu'un ATS lit a coup sur.
    Elles ne passent pas par un LLM.
    """
    block = profile.get("profile", {})
    raw_contact = str(block.get("contact", ""))
    email, phone = "", ""
    for piece in re.split(r"[/|]", raw_contact):
        piece = piece.strip()
        if not piece:
            continue
        if "@" in piece and not email:
            email = piece
        elif re.search(r"\d", piece) and not phone:
            phone = piece

    city = str(block.get("localisation", "")).strip()
    portfolio = str(block.get("portfolio", "")).strip()
    permis = str(block.get("permis", "")).strip()

    name = str(block.get("nom", "")).strip()
    return {
        "name": name,
        "email": email,
        "phone": phone,
        "city": city,
        "portfolio": portfolio,
        "linkedin": str(block.get("linkedin", "")).strip(),
        "extra": f"Permis {permis}" if permis else "",
        # Pied de page du template : identite rappelee sur chaque page.
        "footer": "  |  ".join(p for p in (name, email, phone, portfolio) if p),
    }


def _ask(
    config: Config,
    system: str,
    sources_block: str,
    user: str,
    schema: dict,
    log: Logger,
    on_usage: Callable[[dict], None] | None = None,
) -> dict:
    engine = config.engine
    try:
        return llm.call(
            engine, system, sources_block, user, schema, config.model,
            config.api_key, config.oauth_token, on_usage,
        )
    except llm.LLMError as exc:
        # Bascule de secours si l'abonnement est indisponible et qu'une cle existe.
        if engine == "cli" and config.api_key:
            log(f"backend cli en echec ({str(exc).splitlines()[0]}), bascule sur l'API")
            return llm.call(
                "api", system, sources_block, user, schema, config.model,
                config.api_key, on_usage=on_usage,
            )
        raise


def generate(offer_text: str, offer_url: str, config: Config, log: Logger = print) -> dict:
    offer_text = clean_scrape(offer_text)
    if len(offer_text) < 200:
        raise PipelineError(
            f"offre trop courte pour etre exploitable ({len(offer_text)} caracteres). "
            "La page n'a probablement pas ete capturee entierement."
        )

    # LA GARDE EST ICI PARCE QUE C'EST ICI QUE TOUT CONVERGE. Les routes de
    # mise en file refusent en 402, mais la CLI (`python -m cvgen run`) appelle
    # generate() directement, et un travail mis en file a 29/30 arrive au
    # worker apres qu'un autre a pris la derniere place. Avant le premier appel
    # modele, donc avant le premier centime.
    #
    # UNE LECTURE POUR LES DEUX. La ligne de profil porte le compteur ET le
    # profil (et le corpus, lourd) : la relire pour le second coutait un
    # select par CV. Lue une fois, sous le contexte de la personne.
    ligne = sources.ligne()
    quota.verifier(config.generations_par_mois, ligne)

    profile = sources.profil_depuis(ligne)
    header = build_header(profile)
    if not header["name"]:
        raise PipelineError("le profil ne contient pas de nom, verifie profile/profile.json")

    # LA CIBLE DE LA PERSONNE, PAS CELLE DU CODE. Le prompt disait « pour Mathieu
    # Haye », « vers un poste de Forward Deployed Engineer dans deux ans », et le
    # schema de trajectoire etait une constante : un deuxieme compte etait note
    # contre la trajectoire du premier, et son ecran « Ou tu veux aller » n'avait
    # aucun effet. Trois choses en decoulent, dans cet ordre : le schema, la
    # consigne, la validation — toutes trois pour cette cible-la.
    cible = sources.cible()
    schema = schema_cv(cible)

    # Trois blocs distincts, parce qu'ils n'ont pas la meme duree de vie en cache :
    # le systeme est stable pour un meme locataire, les sources sont propres a une
    # personne, l'offre est volatile. Les recoller ici reviendrait a tout invalider a
    # chaque offre, ce que faisait l'ancienne version.
    system_prompt = build_system_prompt(schema, cible, header["name"])
    sources_block = sources.profile_block()
    user_prompt = build_user_prompt(offer_text, offer_url)

    spend: list[dict] = []
    result: dict | None = None
    last_error = ""
    last_payload: dict | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        prompt = user_prompt
        if last_error:
            # On renvoie la reponse precedente. Sans elle, le modele reçoit un motif de
            # rejet sans disposer de son propre texte : il ne peut pas localiser la
            # phrase fautive, et il rejoue la meme erreur a la tentative suivante.
            previous = ""
            if last_payload is not None:
                previous = (
                    "\n\nVoici la reponse que tu avais rendue, celle qui a ete rejetee :\n"
                    "<reponse_rejetee>\n"
                    + json.dumps(last_payload, ensure_ascii=False, indent=1)[:14000]
                    + "\n</reponse_rejetee>"
                )
            prompt += (
                f"{previous}\n\nCette reponse a ete rejetee par la validation, motif :\n"
                f"{last_error}\n\n"
                "Reprends TA reponse ci-dessus, trouve la phrase exacte qui declenche ce "
                "motif, corrige-la, et rends l'objet complet. Ne change rien d'autre."
            )
        log(f"appel du modele ({config.engine}, tentative {attempt}/{MAX_ATTEMPTS}), "
            "compte 5 a 6 minutes")
        payload = _ask(config, system_prompt, sources_block, prompt, schema, log,
                       spend.append)
        try:
            # Les regles et la cible viennent d'ICI, pas du noyau : c'est la
            # couche qui connait l'utilisateur qui sait lesquelles s'appliquent.
            result = validate(payload, profile, sources.load_rules(), cible)
            break
        except ContentError as exc:
            last_error = str(exc)
            last_payload = payload if isinstance(payload, dict) else None
            log(f"validation refusee : {last_error}")
    if result is None:
        raise PipelineError(f"le modele n'a pas produit de contenu valide : {last_error}")

    result["cible_role"] = cible.role
    result["cible_horizon"] = cible.horizon

    language = result.get("language", "fr")
    day = datetime.now().strftime("%Y-%m-%d")
    stamp = datetime.now().strftime("%H%M%S")
    folder = espace.sortie() / day
    base = (
        f"CV_{slugify(header['name'], 20)}_{slugify(result.get('company', ''), 24)}"
        f"_{slugify(result.get('job_title', ''), 28)}"
    )
    pdf_path = folder / f"{base}.pdf"
    if pdf_path.exists():
        pdf_path = folder / f"{base}_{stamp}.pdf"

    log("rendu du PDF")
    # La resolution des polices appartient a l'adaptateur : le noyau recoit ce qui
    # existe reellement sur la machine et n'a plus a deviner.
    from cvgen.adapters import fonts as _fonts

    pdf_bytes, report = render_pdf.render(result["cv"], header, language, _fonts.resolve())
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(pdf_bytes)
    if report["trims"]:
        log("coupes pour tenir sur une page : " + " ; ".join(report["trims"]))
    if report.get("extraction_issues"):
        log("extraction imparfaite : " + " ; ".join(report["extraction_issues"]))

    # Le DOCX se joint quand un formulaire de candidature l'accepte. Le PDF reste le
    # format par defaut pour un envoi direct a un humain.
    docx_path = pdf_path.with_suffix(".docx")
    try:
        docx_path.write_bytes(render_docx.render(result["cv"], header, language))
        report["docx"] = str(docx_path)
    except Exception as exc:  # noqa: BLE001 - un DOCX rate ne doit pas perdre le PDF
        log(f"export DOCX ignore : {str(exc).splitlines()[0]}")
        report["docx"] = ""

    debrief = mailer.body_for(result, report, offer_url)
    (pdf_path.with_suffix(".md")).write_text(debrief, encoding="utf-8")
    (pdf_path.with_suffix(".json")).write_text(
        json.dumps(
            {"offer_url": offer_url, "generated_at": datetime.now().isoformat(timespec="seconds"),
             "render": {k: v for k, v in report.items()},
             "spend": summarise_spend(spend), "result": result},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    # La generation renseigne SA candidature. Sans ce raccordement, un CV produit
    # laisserait une trace sur disque sans jamais rejoindre le pipeline — c'est
    # exactement la coupure qui laissait 51 CV sans offre et 53 offres sans CV.
    _rattacher(result, report, pdf_path, offer_url)

    # Le CV est produit : la candidature existe, le PDF est dans le bucket.
    # C'est ce qui compte, et c'est maintenant qu'on le compte — avant Obsidian
    # et le mail, qui ne sont pas des CV. `compter` ne leve jamais.
    quota.compter(log)

    vault_note = ""
    if config.vault:
        try:
            vault = obsidian.resolve(config.vault)
            if vault:
                note = obsidian.write_application(
                    vault, result, header, pdf_path, report, offer_url
                )
                vault_note = str(note)
                log(f"note Obsidian : {note.name}")
        except obsidian.VaultError as exc:
            # Le vault ne doit jamais faire echouer une generation reussie.
            log(f"Obsidian ignore : {exc}")

    # LE DESTINATAIRE EST LA PERSONNE, JAMAIS UNE ADRESSE DU .env. Chaque CV
    # partait a MAIL_TO, l'adresse globale du serveur : des le deuxieme
    # compte, le CV de l'un arrivait dans la boite de l'exploitant — une fuite
    # entre locataires, et une copie qu'aucune suppression de compte ne
    # rattrape. Le courriel vient de la ligne de profil deja lue, sous le
    # contexte de la personne ; s'il manque, rien ne part, et on le dit.
    mail_status = "desactive"
    if config.mail_enabled:
        destinataire = str(ligne.get("courriel") or "").strip()
        if not destinataire:
            mail_status = "sans destinataire : aucun courriel sur le profil"
            log(f"mail {mail_status}")
        elif not config.mail_ready:
            mail_status = "non configure (SMTP_USER / SMTP_APP_PASSWORD)"
            log(f"mail {mail_status}")
        else:
            try:
                mailer.send(config, destinataire, result, pdf_path, report, offer_url)
                mail_status = f"envoye a {destinataire}"
                log(f"mail {mail_status}")
            except mailer.MailError as exc:
                mail_status = f"echec : {str(exc).splitlines()[0]}"
                log(f"mail {mail_status}")

    return {
        "result": result,
        "pdf": pdf_path,
        "debrief": debrief,
        "render": report,
        "mail": mail_status,
        "vault": vault_note,
    }


def read_offers_from_file(path: Path) -> list[tuple[str, str]]:
    """Decoupe un fichier contenant plusieurs offres separees par une ligne de tirets."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    chunks = [c.strip() for c in re.split(r"\n-{5,}\n", raw) if c.strip()]
    offers = []
    for chunk in chunks:
        url = ""
        match = re.match(r"^\s*(https?://\S+)\s*\n", chunk)
        if match:
            url = match.group(1)
            chunk = chunk[match.end():]
        offers.append((chunk, url))
    return offers


def _rattacher(result: dict, report: dict, pdf_path: Path, offer_url: str) -> str:
    """Cree ou complete la candidature du CV qui vient d'etre produit, et range
    le document dans le stockage du locataire.

    On rapproche par URL d'offre quand elle existe : c'est le seul lien fiable
    entre une annonce reperee et le document qu'elle a fait naitre. Sans URL —
    offre collee a la main — la candidature est creee de toutes pieces, ce qui
    est correct : elle existe bel et bien.

    L'ORDRE N'EST PAS ARBITRAIRE. La ligne est ecrite d'abord, SANS document :
    c'est elle qui donne l'uuid, et l'uuid est le nom de l'objet dans le bucket.
    Le document est ensuite televerse sous `<uid>/<uuid>.pdf`, et seulement alors
    la ligne apprend qu'elle en a un. Une generation interrompue au milieu laisse
    donc une candidature sans document — ce que le modele sait representer depuis
    le debut — et jamais une ligne qui promet un fichier absent.

    LE NOM LISIBLE NE VOYAGE PAS DANS LA CLE. Le fichier local garde son nom
    parle (`CV_prenom_nom_entreprise.pdf`) parce qu'il sert a la piece jointe et
    a la note Obsidian ; la cle de stockage, elle, ne porte que des uuid. Sortir
    le patronyme des identifiants n'aurait servi a rien s'il etait reste dans un
    chemin qui voyage dans les URL signees.
    """
    from . import applications as apps
    from . import tracking

    traj = result.get("trajectory") or {}
    cible = None
    if offer_url:
        cible = next((a for a in apps.load()
                      if a.url == offer_url and not a.has_document), None)
    if cible is None:
        cible = apps.Application(id="", url=offer_url, source="genere")

    cible.generated_at = datetime.now().astimezone().isoformat(timespec="seconds")
    cible.company = str(result.get("company") or cible.company)
    cible.job_title = str(result.get("job_title") or cible.job_title)
    cible.location = str(result.get("location") or cible.location)
    cible.match_score = result.get("match_score")
    cible.trajectory_score = result.get("trajectory_score")
    cible.score_rationale = str(result.get("score_rationale") or "")
    cible.trajectory_rationale = str(traj.get("rationale") or "")
    cible.apports = [str(x) for x in (traj.get("apports") or [])]
    cible.impasses = [str(x) for x in (traj.get("impasses") or [])]
    cible.angle = str(result.get("angle") or "")
    cible.language = str(result.get("language") or "fr")
    cible.pages = int(report.get("pages") or 1)
    cible.trims = [str(t) for t in (report.get("trims") or [])]
    cible.matched_keywords = [str(x) for x in (result.get("matched_keywords") or [])]
    cible.missing_requirements = [str(x) for x in (result.get("missing_requirements") or [])]
    cible.exclusion_warning = str(result.get("exclusion_warning") or "")
    cible.application_contact = str(result.get("application_contact") or "")
    cible.cover_letter = str(result.get("cover_letter") or "")

    enregistree = apps.upsert(cible)
    cle = tracking.televerser(enregistree.id, pdf_path.read_bytes(), "pdf")
    apps.mettre_a_jour(enregistree.id, {"document_cle": cle})

    # Les trous releves par le modele deviennent des questions, dans leur propre
    # table. Un tableau de chaines sur la candidature ne savait porter ni le
    # genre du trou, ni sa reponse, ni sa date — et c'est ce qui rendait les 97
    # entrees existantes non dedoublonnables.
    _verser_les_questions(enregistree.id, result.get("missing_info") or [])
    return enregistree.id


# La consigne anti-injection ecrit dans `missing_info` quand elle n'a rien
# trouve. Deux entrees de la base disent seulement « aucune instruction suspecte
# detectee » : un non-evenement qui occupait une place dans une file de dix.
_NON_EVENEMENTS = ("aucune instruction", "aucune injection", "rien de suspect",
                   "pas d'instruction", "non detecte")


def _verser_les_questions(candidature_id: str, questions) -> None:
    from . import espace as _espace

    lignes = []
    for brut in questions:
        texte = str(brut or "").strip()
        if not texte or any(m in texte.lower() for m in _NON_EVENEMENTS):
            continue
        lignes.append({
            "utilisateur": _espace.actuel(), "candidature": candidature_id,
            "genre": "offre", "texte": texte[:2000], "sujet": "generation",
        })
    if not lignes:
        return
    try:
        _espace.base().table("question").insert(lignes).execute()
    except Exception:              # noqa: BLE001 — une question perdue ne perd pas le CV
        pass
