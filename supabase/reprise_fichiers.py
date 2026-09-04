"""Range les fichiers restants dans l'espace du locataire.

`reprise.py` a mis en base ce qui devait y aller : 113 candidatures, 95
questions, 58 documents dans le stockage. Il reste des fichiers qui ne sont pas
encore des tables — le profil, le corpus, les documents sources, les
propositions de depot — et qui vivaient a des chemins derives du repertoire
d'installation :

    profile/profile.json          ->  donnees/<uid>/profil/profile.json
    profile/corpus.txt            ->  donnees/<uid>/profil/corpus.txt
    profile/sources/*             ->  donnees/<uid>/profil/sources/*
    out/.depots/*.json            ->  donnees/<uid>/depots/*.json

CE SCRIPT COPIE, IL NE DEPLACE PAS. La difference est tout ce qui separe une
migration d'un pari : `out/` et `profile/` restent exactement ou ils sont, et
un retour en arriere est un `git revert` plus rien du tout. Le cout est
quelques megaoctets en double sur une machine ; le benefice est de pouvoir se
tromper.

CE QU'IL NE REPREND PAS, ET POURQUOI :

    out/<jour>/*.pdf        les 58 documents sont deja dans le bucket, ranges
                            sous <uid>/<uuid>.pdf. Les recopier en local
                            recreerait la deuxieme source de verite qu'on vient
                            de supprimer.
    out/.applications.json  les candidatures sont en base. Le fichier reste sur
                            le disque comme sauvegarde froide, plus personne ne
                            le lit.

    python supabase/reprise_fichiers.py --compte adresse@exemple.fr
    python supabase/reprise_fichiers.py --compte adresse@exemple.fr --vraiment
"""
from __future__ import annotations

import argparse
import getpass
import shutil
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

from cvgen.app import comptes as _comptes      # noqa: E402
from cvgen.app import espace                   # noqa: E402
from cvgen.settings import load_config         # noqa: E402

ANCIEN_PROFIL = RACINE / "profile"
ANCIEN_OUT = RACINE / "out"


def copier(source: Path, cible: Path, vraiment: bool) -> tuple[int, int]:
    """Copie un fichier ou un dossier. Rend (copies, ignores)."""
    if not source.exists():
        return 0, 0
    if source.is_file():
        if cible.exists():
            return 0, 1
        if vraiment:
            cible.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, cible)
        return 1, 0

    copies = ignores = 0
    for element in sorted(source.iterdir()):
        if element.is_dir():
            continue
        c, i = copier(element, cible / element.name, vraiment)
        copies += c
        ignores += i
    return copies, ignores


def main() -> int:
    parseur = argparse.ArgumentParser(description=__doc__)
    parseur.add_argument("--compte", required=True, help="adresse du compte Qandi")
    parseur.add_argument("--vraiment", action="store_true",
                         help="ecrit vraiment (sinon : simulation)")
    args = parseur.parse_args()

    config = load_config()
    if not config.supabase_prete:
        print("SUPABASE_URL et SUPABASE_ANON_KEY manquent dans .env")
        return 1

    gestion = _comptes.Comptes(config)
    try:
        session = gestion.entrer(
            args.compte, getpass.getpass(f"mot de passe Qandi pour {args.compte} : "))
    except _comptes.CompteRefuse as exc:
        print(f"connexion refusee : {exc}")
        return 1

    mode = "ECRITURE" if args.vraiment else "SIMULATION"
    print(f"\n  {mode} — compte {session.courriel} ({session.utilisateur[:8]}…)")

    # Fermee dans un `finally` : depuis que les sessions vivent en base, une
    # session ouverte par un script et laissee la est une ligne qui porte un
    # JWT pour rien, jusqu'a la purge.
    try:
        return _copier_tout(args, gestion, session)
    finally:
        gestion.sortir(session.id)


def _copier_tout(args, gestion, session) -> int:
    with espace.sous(session.utilisateur, gestion.client(session)):
        if args.vraiment:
            espace.preparer()
        print(f"  espace : {espace.racine()}\n")

        taches = [
            ("profil", ANCIEN_PROFIL / "profile.json", espace.profil_json()),
            ("corpus", ANCIEN_PROFIL / "corpus.txt", espace.corpus_txt()),
            ("sources", ANCIEN_PROFIL / "sources", espace.sources()),
            ("depots", ANCIEN_OUT / ".depots", espace.depots()),
        ]
        total = deja = 0
        for nom, source, cible in taches:
            if not source.exists():
                print(f"  {nom:<10} absent a la source, rien a faire")
                continue
            copies, ignores = copier(source, cible, args.vraiment)
            total += copies
            deja += ignores
            detail = f"{copies} fichier(s)"
            if ignores:
                detail += f", {ignores} deja present(s) — laisses tels quels"
            print(f"  {nom:<10} {detail}")

        print(f"\n  {total} fichier(s) {'copies' if args.vraiment else 'a copier'}"
              + (f", {deja} deja en place" if deja else ""))
        if not args.vraiment:
            print("  Rien n'a ete ecrit. Relance avec --vraiment.")
        else:
            print("  Les originaux n'ont pas bouge : profile/ et out/ sont intacts.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
