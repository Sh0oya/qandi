"""Charge le profil et le corpus du disque vers la base.

`reprise_fichiers.py` a range `profile/` dans `donnees/<uid>/profil/`. C'etait
la bonne premiere marche, et une marche seulement : un fichier reste un fichier,
et l'application le lit maintenant dans `profil.contenu` et `profil.corpus`.

CE QUE CE SCRIPT DEPLACE, ET POURQUOI CA COMPTE :

    profil/profile.json  ->  profil.contenu (jsonb) + les colonnes d'identite
    profil/corpus.txt    ->  profil.corpus (text)
    garde-fous derives   ->  profil.garde_fous (text[])
    profile.json.cible   ->  profil.cible (jsonb), si le fichier en porte une

Sans ca, le compte est vu comme neuf : le tableau de bord renvoie vers le
parcours de bienvenue, et une generation echoue sur « ton profil est vide ». Le
fichier est intact apres coup — on lit, on n'efface pas.

LA LISTE BLANCHE S'APPLIQUE A L'ECRITURE, PAS SEULEMENT A LA LECTURE. Le profil
d'origine porte des blocs qui n'ont jamais eu a partir vers un modele
(`meta.usage` decrit le filtre lui-meme). Ils ne sont pas recopies : une cle
inconnue qui entre en base finit un jour dans un prompt, parce que quelqu'un
elargira la lecture sans savoir ce qu'il y a dedans.

    python supabase/reprise_profil.py --compte moi@exemple.fr
    python supabase/reprise_profil.py --compte moi@exemple.fr --vraiment
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

from cvgen.adapters import base                # noqa: E402
from cvgen.app import comptes as _comptes      # noqa: E402
from cvgen.app import espace                   # noqa: E402
from cvgen.app import profile as _profil       # noqa: E402
from cvgen.core import rules as _rules         # noqa: E402
from cvgen.settings import load_config         # noqa: E402


def identite_depuis(contenu: dict) -> dict:
    """Les colonnes d'identite, tirees du bloc `profile`."""
    bloc = contenu.get("profile") or {}
    liens = [str(bloc.get(c) or "").strip()
             for c in ("linkedin", "github", "portfolio")]
    return {
        "nom": str(bloc.get("nom") or "").strip(),
        "titre": str(bloc.get("positionnement") or "").strip()[:200],
        "localisation": str(bloc.get("localisation") or "").strip(),
        "courriel": str(bloc.get("contact") or "").strip(),
        "telephone": str(bloc.get("telephone_international")
                         or bloc.get("telephone") or "").strip(),
        "liens": [l for l in liens if l],
    }


def main() -> int:
    parseur = argparse.ArgumentParser(description=__doc__)
    parseur.add_argument("--compte", required=True, help="adresse du compte Qandi")
    parseur.add_argument("--vraiment", action="store_true",
                         help="ecrit vraiment (sinon : simulation)")
    parseur.add_argument("--service", action="store_true",
                         help="passe par la cle de service au lieu du mot de passe")
    args = parseur.parse_args()

    config = load_config()
    if not config.supabase_prete:
        print("SUPABASE_URL et SUPABASE_ANON_KEY manquent dans .env")
        return 1

    gestion = session = None
    if args.service:
        # USAGE N. 2 DE LA LISTE ECRITE DANS adapters/base.py : « la reprise des
        # donnees ». Une migration ponctuelle, lancee a la main, sur un compte
        # nomme. Le RLS ne s'applique pas — d'ou le filtre explicite que
        # `profile.ligne()` porte desormais.
        service = base.service(config)
        cible = next((u for u in service.auth.admin.list_users()
                      if (u.email or "").lower() == args.compte.lower()), None)
        if cible is None:
            print(f"aucun compte pour {args.compte}")
            return 1
        utilisateur, courriel, client = str(cible.id), str(cible.email), service
    else:
        gestion = _comptes.Comptes(config)
        try:
            session = gestion.entrer(
                args.compte, getpass.getpass(f"mot de passe Qandi pour {args.compte} : "))
        except _comptes.CompteRefuse as exc:
            print(f"connexion refusee : {exc}")
            return 1
        utilisateur, courriel, client = (session.utilisateur, session.courriel,
                                         gestion.client(session))

    mode = "ECRITURE" if args.vraiment else "SIMULATION"
    porte = "cle de service" if args.service else "session"
    print(f"\n  {mode} — compte {courriel} ({utilisateur[:8]}…) via {porte}")

    # La session est fermee dans un `finally` : depuis que les sessions vivent
    # en base, une session ouverte par un script et jamais fermee est une ligne
    # qui porte un JWT pour rien, jusqu'a la purge.
    try:
        return _reprendre(args, utilisateur, client)
    finally:
        if args.service:
            base.fermer(client)
        elif gestion is not None and session is not None:
            gestion.sortir(session.id)


def _reprendre(args, utilisateur: str, client) -> int:
    with espace.sous(utilisateur, client):
        fichier = espace.profil_json()
        corpus_fichier = espace.corpus_txt()
        print(f"  source : {fichier}\n")

        if not fichier.exists():
            print("  aucun profile.json dans l'espace de ce compte.")
            print("  Lance d'abord : python supabase/reprise_fichiers.py --compte … --vraiment")
            return 1

        try:
            brut = json.loads(fichier.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"  {fichier.name} n'est pas un JSON valide : {exc}")
            return 1

        contenu = _profil.filtrer(brut)
        ecartees = sorted(set(brut) - set(contenu))
        # LA COLONNE RECOIT LES REGLES BRUTES DU FICHIER, PAS LES DERIVEES.
        # `derive` les relit et en tire des `Rule` au chargement ; y ecrire son
        # propre resultat les compterait deux fois. Et elles partent en JSON :
        # une regle est un objet, la colonne est un `text[]`.
        gardes = _profil.encoder_gardes(brut.get("garde_fous") or [])
        derivees = _rules.derive(brut)
        corpus = (corpus_fichier.read_text(encoding="utf-8", errors="replace").strip()
                  if corpus_fichier.exists() else "")
        identite = identite_depuis(contenu)

        print(f"  blocs repris          : {len(contenu)} — {', '.join(sorted(contenu))}")
        if ecartees:
            print(f"  blocs ecartes         : {', '.join(ecartees)}   (hors liste blanche)")
        print(f"  garde-fous du fichier : {len(gardes)}   -> {len(derivees)} regles une fois derivees")
        print(f"  corpus                : {len(corpus)} signes")
        print(f"  identite              : {identite['nom'] or '(vide)'} · "
              f"{identite['localisation'] or '—'} · {len(identite['liens'])} lien(s)")

        experiences = len(contenu.get("experience") or {})
        projets = len(contenu.get("projects") or [])
        chiffres = len(contenu.get("chiffres_verifies") or [])
        print(f"  dedans                : {experiences} experience(s), "
              f"{projets} projet(s), {chiffres} chiffre(s) verifie(s)")

        deja = _profil.ligne()
        if (deja.get("contenu") or {}) and not args.vraiment:
            print("\n  ATTENTION : ce compte a deja un profil en base. "
                  "L'ecriture le remplacera.")

        champs = {**identite, "contenu": contenu, "garde_fous": gardes,
                  "corpus": corpus}
        cible = brut.get("cible")
        if isinstance(cible, dict) and cible.get("criteres"):
            champs["cible"] = cible
            print("  cible                 : reprise depuis le fichier")

        if args.vraiment:
            _profil.enregistrer(champs)
            # Le parcours de bienvenue n'a plus lieu d'etre pour ce compte : il
            # a deja tout. Le lui imposer serait lui faire redecrire ce qu'il
            # vient de reprendre.
            try:
                _profil.enregistrer({"etape_bienvenue": "fini",
                                     "bienvenue_finie_le": "now()"})
                print("  parcours de bienvenue : marque termine")
            except Exception:                                  # noqa: BLE001
                print("  parcours de bienvenue : colonne absente "
                      "(applique supabase/003_profil.sql)")
            relu = _profil.ligne()
            ok = bool((relu.get("contenu") or {}).get("profile"))
            print(f"\n  relu depuis la base   : {'profil complet' if ok else 'VIDE — a verifier'}")
            print(f"  corpus en base        : {len(relu.get('corpus') or '')} signes")
            print("\n  Le fichier n'a pas bouge.")
        else:
            print("\n  Rien n'a ete ecrit. Relance avec --vraiment.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
