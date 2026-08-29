"""Point d'entree CLI : python -m cvgen <commande>"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from cvgen.settings import OUT_DIR, PROFILE_JSON, ROOT, load_config


def _read_clipboard() -> str:
    if sys.platform == "win32":
        command = ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"]
    elif sys.platform == "darwin":
        command = ["pbpaste"]
    else:
        command = ["xclip", "-selection", "clipboard", "-o"]
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=20, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"lecture du presse-papier impossible : {exc}")
    if done.returncode != 0:
        raise SystemExit(f"lecture du presse-papier impossible : {done.stderr.strip()}")
    return done.stdout


def cmd_ingest(_args) -> int:
    from cvgen.app import ingest as ingest

    print(f"lecture des documents dans {ingest.SOURCES_DIR}")
    report = ingest.build()
    print(f"\ncorpus ecrit : {report['path']}")
    print(f"  {report['documents']} documents, {report['chars']} caracteres")
    if report["truncated"]:
        print("  corpus tronque, il depassait la limite")
    for problem in report["ignored"]:
        print(f"  ignore : {problem}")
    return 0


def cmd_serve(_args) -> int:
    from cvgen.web.server import serve

    config = load_config()
    _warn_if_incomplete(config)
    serve(config)
    return 0


def cmd_token(_args) -> int:
    print(load_config().token)
    return 0


def cmd_review(args) -> int:
    """Ouvre la file de relecture dans le navigateur, ou la resume en console."""
    import urllib.error
    import urllib.request
    import webbrowser

    from cvgen.app import tracking as review

    config = load_config()
    entries = review.load_entries()
    tally = review.counts()
    print(f"{len(entries)} CV generes : " + ", ".join(
        f"{tally[s]} {review.STAGE_LABELS[s].lower()}" for s in review.STAGES if tally[s]
    ))
    flags = {review.SPOTTED: " ", review.APPLIED: ">", review.INTERVIEW: "!",
             review.OFFER: "*", review.REJECTED: "-"}
    for entry in entries[:12]:
        flag = flags.get(entry.stage, "?")
        print(f"  {flag} {entry.score:>3}/100  {entry.company[:28]:<28} {entry.job_title[:40]}")
    if len(entries) > 12:
        print(f"  ... et {len(entries) - 12} autres")

    url = f"http://127.0.0.1:{config.port}/review?token={config.token}"
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{config.port}/health", timeout=3
        ):
            pass
    except (urllib.error.URLError, OSError):
        print("\nLe serveur ne tourne pas. Lance dans un autre terminal :")
        print("  python -m cvgen serve")
        return 1

    print(f"\n{url}")
    if not args.no_open:
        webbrowser.open(url)
    return 0


def cmd_run(args) -> int:
    from cvgen.app.generate import generate, read_offers_from_file

    config = load_config()
    if args.no_mail:
        config.mail_enabled = False
    _warn_if_incomplete(config)

    offers: list[tuple[str, str]] = []
    if args.file:
        path = Path(args.file)
        if not path.exists():
            raise SystemExit(f"fichier introuvable : {path}")
        offers = read_offers_from_file(path)
    elif args.text:
        offers = [(args.text, args.url or "")]
    elif args.clip:
        offers = [(_read_clipboard(), args.url or "")]
    else:
        print("colle l'offre puis Ctrl+Z entree (Windows) ou Ctrl+D (Unix)")
        offers = [(sys.stdin.read(), args.url or "")]

    if not offers:
        raise SystemExit("aucune offre a traiter")

    failures = 0
    for index, (text, url) in enumerate(offers, start=1):
        print(f"\n=== offre {index}/{len(offers)} ===")
        try:
            outcome = generate(text, url or (args.url or ""), config)
        except Exception as exc:  # noqa: BLE001
            print(f"ECHEC : {str(exc).splitlines()[0]}", file=sys.stderr)
            failures += 1
            continue
        result = outcome["result"]
        print(f"\n{result.get('company')} - {result.get('job_title')}")
        print(f"match {result.get('match_score')}/100 | angle : {result.get('angle')}")
        print(f"PDF  : {outcome['pdf']}")
        print(f"mail : {outcome['mail']}")
        if args.verbose:
            print("\n" + outcome["debrief"])
    return 1 if failures else 0


def _warn_if_incomplete(config) -> None:
    if not PROFILE_JSON.exists():
        raise SystemExit(
            f"profil absent : {PROFILE_JSON}\nDepose ton JSON de profil a cet emplacement."
        )
    if config.mail_enabled and not config.mail_ready:
        print(
            "attention : mail non configure, les PDF seront ecrits en local uniquement "
            "(voir .env.example)",
            file=sys.stderr,
        )


def cmd_obsidian(args) -> int:
    """Exporte le profil vers le vault, reimporte les notes, ou rejoue l'historique."""
    import json

    from cvgen.adapters import vault as obsidian
    from cvgen.app import tracking as review
    from cvgen.settings import PROFILE_JSON
    from cvgen.app.generate import build_header

    config = load_config()
    if not config.vault:
        raise SystemExit(
            "OBSIDIAN_VAULT absent de .env.\n"
            'Ajoute la ligne : OBSIDIAN_VAULT=C:\\chemin\\vers\\ton\\vault'
        )
    try:
        vault = obsidian.resolve(config.vault)
    except obsidian.VaultError as exc:
        raise SystemExit(str(exc))
    assert vault is not None

    if args.import_profile:
        data = obsidian.import_profile(vault)
        PROFILE_JSON.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"profil reimporte depuis le vault vers {PROFILE_JSON}")
        return 0

    raw = json.loads(PROFILE_JSON.read_text(encoding="utf-8"))
    rules = (
        "- e-Enfance / 3018 associe a Salesforce sans mention d'un build custom\n"
        "- PPC Digital presente comme une agence, une startup ou une co-fondation\n"
        "- Bloomberg Market Concepts, double diplome GEM, MSc Albert School x Mines\n"
        "- vocabulaire d'alternance : alternance, alternant, apprenti, work-study\n"
        "- Chine, chinois, mandarin, Singapour, HSK, V.I.E.\n"
        "- diplome en cours sur un CV CDI temps plein\n"
        "- niveau d'anglais chiffre tant que le Cambridge n'est pas passe\n"
        "- certification absente des sources, ou non obtenue sans '(en cours)'\n"
        "- chevauchement de dates entre deux postes a temps plein\n"
        "- melange de francais et d'anglais dans un meme document\n"
    )
    written = obsidian.export_profile(vault, raw, rules)
    for path in written:
        print(f"  ecrit : {path}")

    if args.history:
        header = build_header(raw)
        count = 0
        for entry in review.load_entries():
            trace = entry.pdf.with_suffix(".json")
            if not trace.exists():
                continue
            data = json.loads(trace.read_text(encoding="utf-8"))
            note = obsidian.write_application(
                vault, data.get("result", {}), header, entry.pdf,
                data.get("render", {}), data.get("offer_url", ""),
            )
            count += 1
        print(f"  {count} candidatures rejouees dans {vault / obsidian.FOLDER / obsidian.APPLICATIONS}")
    return 0


def cmd_doctor(_args) -> int:
    from cvgen.settings import CORPUS_TXT
    from cvgen.app import profile as sources

    config = load_config()
    lines = []

    def check(label: str, ok: bool, detail: str = "") -> None:
        lines.append(f"  [{'ok ' if ok else 'KO '}] {label}{(' : ' + detail) if detail else ''}")

    lines.append(f"racine : {ROOT}")
    check("profil profile/profile.json", PROFILE_JSON.exists(), str(PROFILE_JSON))
    check("corpus profile/corpus.txt", CORPUS_TXT.exists(), sources.corpus_status())
    pdfs = sources.sources_present()
    check("documents sources", bool(pdfs), f"{len(pdfs)} PDF dans profile/sources")

    if config.engine == "cli":
        from cvgen.adapters.llm import ping

        binary = shutil.which("claude") or shutil.which("claude.exe")
        check("binaire claude", bool(binary), binary or "absent du PATH")
        if binary:
            source = "token de .env" if config.oauth_token else "session du CLI"
            works, detail = ping(config.model, config.oauth_token)
            check("authentification Claude", works, f"{detail} [{source}]")
    else:
        check("cle API Anthropic", bool(config.api_key),
              "presente" if config.api_key else "ANTHROPIC_API_KEY absente de .env")

    try:
        import fpdf  # noqa: F401
        check("fpdf2", True)
    except ImportError:
        check("fpdf2", False, "pip install -r requirements.txt")

    # Le repli sur Helvetica latin-1 est silencieux et degrade les accents : c'est
    # exactement le genre de panne qui ne se voit qu'a la lecture du PDF livre.
    from cvgen.adapters import fonts as _fonts

    check("polices", bool(_fonts.resolve()), _fonts.status())

    # Sources de veille. Une source indisponible n'est pas une panne : c'est une
    # source de moins, et le diagnostic doit dire laquelle et comment l'activer.
    from cvgen.adapters import offers as connectors
    from cvgen.app import watch as scout

    veille = scout.load_config()
    for source in connectors.build_sources(veille):
        ok, raison = source.available()
        check(f"veille {source.kind}", ok, raison)
    nb = len(connectors.build_queries(veille, scout._profile_raw()))
    check("requetes de veille", nb > 0,
          f"{nb} derivee(s) du profil" if nb else "renseigne veille.titres_recherches")

    check("mail SMTP", config.mail_ready,
          f"vers {config.mail_to}" if config.mail_ready else f"absent de .env : {config.mail_missing}")
    check("dossier de sortie", True, str(OUT_DIR))
    lines.append(f"  token serveur : {config.token}")

    print("\n".join(lines))
    failed = sum(1 for line in lines if line.startswith("  [KO"))
    return 1 if failed else 0


def _safe_console() -> None:
    """Empeche la console Windows de faire tomber le programme sur un emoji.

    Les titres d'offres LinkedIn en contiennent souvent. Sans ca, un simple affichage
    leve UnicodeEncodeError sur une console cp1252.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    _safe_console()
    parser = argparse.ArgumentParser(
        prog="cvgen",
        description="Genere un CV cible et une lettre a partir d'une offre d'emploi.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("ingest", help="extrait les PDF de profile/sources vers un corpus texte")
    sub.add_parser("serve", help="lance le serveur local qui recoit l'extension Chrome")
    sub.add_parser("doctor", help="verifie la configuration")
    sub.add_parser("token", help="affiche le token du serveur local")

    rev = sub.add_parser("review", help="ouvre la file de relecture des CV generes")
    rev.add_argument("--no-open", action="store_true", help="n'ouvre pas le navigateur")

    obs = sub.add_parser("obsidian", help="synchronise le profil et l'historique avec un vault")
    obs.add_argument("--history", action="store_true",
                     help="rejoue toutes les candidatures deja generees dans le vault")
    obs.add_argument("--import", dest="import_profile", action="store_true",
                     help="relit le profil depuis la note du vault et ecrase profile.json")

    run = sub.add_parser("run", help="traite une ou plusieurs offres sans passer par Chrome")
    group = run.add_mutually_exclusive_group()
    group.add_argument("--file", help="fichier d'offres, separees par une ligne de 5 tirets")
    group.add_argument("--text", help="texte de l'offre en argument")
    group.add_argument("--clip", action="store_true", help="lit l'offre dans le presse-papier")
    run.add_argument("--url", default="", help="URL de l'offre, pour la tracabilite")
    run.add_argument("--no-mail", action="store_true", help="n'envoie pas de mail")
    run.add_argument("--verbose", action="store_true", help="affiche le debrief complet")

    args = parser.parse_args(argv)
    handlers = {
        "ingest": cmd_ingest,
        "serve": cmd_serve,
        "run": cmd_run,
        "doctor": cmd_doctor,
        "token": cmd_token,
        "review": cmd_review,
        "obsidian": cmd_obsidian,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
