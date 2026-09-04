"""Le profil du locataire : la source de verite de tout ce qui s'ecrit.

Le filtre est une liste blanche : une cle inconnue n'est pas envoyee au modele,
meme si elle apparait plus tard dans le profil. C'est la sa valeur reelle.

`chiffres_verifies` et `formulations_fortes` sont du contenu de premiere valeur :
le premier est la liste des metriques verifiees, donc l'antidote direct aux
chiffres inventes ; le second est le corpus deja distille en cinq formulations
avec leur justification. Les exclure obligeait le modele a redecouvrir dans 88 Ko
de corpus ce que 1,6 Ko de profil disaient deja mieux.

IL A QUITTE LE DISQUE POUR LA BASE, ET CE N'ETAIT PAS UN DETAIL. `profil.contenu`,
`profil.corpus`, `profil.cible` et `profil.garde_fous` existaient depuis
`001_socle.sql` et personne ne les lisait : le code allait chercher
`profil/profile.json` et `profil/corpus.txt` sur le disque de la machine. Trois
choses le rendaient intenable :

    - **un deuxieme serveur ne voit pas le disque du premier.** Le defaut
      n'apparait pas en developpement, il apparait le jour de la mise a
      l'echelle, sur une requete sur deux ;
    - **une sauvegarde de base ne sauvegardait pas le profil.** On aurait
      restaure des candidatures sans la personne a qui elles appartiennent ;
    - **le RLS ne protege pas un fichier.** L'isolation reposait sur un chemin
      bien construit — c'est-a-dire sur la discipline, exactement ce que le
      passage en base a servi a supprimer partout ailleurs.

Le fichier reste un format d'IMPORT et d'EXPORT (`supabase/reprise_profil.py`,
`python -m cvgen obsidian`), plus jamais une source de lecture.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from cvgen.app import espace

# Seules ces cles racines partent vers le modele.
ALLOWED_KEYS = [
    "profile",
    "atouts",
    "experience",
    "freelance_clients",
    "projects",
    "chiffres_verifies",
    "tech_stack",
    "education",
    "languages",
    "certifications",
    "formulations_fortes",
    "cv_rules",
    "known_gaps",
    "hard_exclusions",
]

# Sous-cles retirees a l'interieur des blocs autorises. Actuellement inerte : le profil
# ne porte plus de `statut_actuel`. On garde le mecanisme, il coute une boucle et il
# rattrapera la cle si elle revient.
STRIPPED_SUBKEYS = {
    "profile": ["statut_actuel"],
}

# Ce que l'application lit sur la ligne de profil. `contenu` porte le profil
# structure, `corpus` les anciens documents, le reste l'identite affichable.
COLONNES_SOCLE = ("nom, titre, localisation, courriel, telephone, liens, contenu, "
                  "garde_fous, cible, corpus")

# Les colonnes venues par migration, PAR GROUPE : chaque groupe tombe si la base
# ne le connait pas. On ne veut pas qu'un ecran devienne blanc parce qu'une
# migration attend — le code a deja paye ce defaut une fois, avec 003. Il
# manquera la reprise du parcours (003) ou le compteur du mois (002, lu par
# `app/quota.py`, absence = zero), pas le profil.
COLONNES_003 = ("etape_bienvenue", "bienvenue_finie_le", "visite_faite_le")
COLONNES_QUOTA = ("generations_du_mois", "mois_compte")
FACULTATIVES = (COLONNES_003, COLONNES_QUOTA)

COLONNES = ", ".join((COLONNES_SOCLE, *COLONNES_003, *COLONNES_QUOTA))


class SourceError(RuntimeError):
    pass


def ligne() -> dict:
    """La ligne de profil du locataire courant, ou un profil vide.

    Elle ne peut pas manquer : `Comptes.assurer_profil` la cree a la premiere
    requete authentifiee. Elle peut en revanche etre VIDE, et c'est un etat
    normal — celui d'un compte qui vient d'etre cree.
    """
    base = espace.base()
    moi = espace.actuel()

    def lire(colonnes: str):
        # LE FILTRE EST EXPLICITE, ET IL N'EST PAS UN DOUBLON DU RLS. Sous le
        # client d'une personne, la politique le rend inutile — elle ne rend
        # deja que ses lignes. Sous la CLE DE SERVICE, que les scripts de
        # reprise portent legitimement, `limit(1)` sans clause rend la premiere
        # ligne venue : le profil d'un autre locataire, ecrase juste apres.
        return base.table("profil").select(colonnes).eq(
            "utilisateur", moi).limit(1).execute().data

    # PostgREST nomme LA colonne qu'il ne connait pas (« column profil.x does
    # not exist ») ; les colonnes d'une migration arrivent ensemble, donc on
    # retire le groupe entier et on relit. La boucle est bornee par le nombre
    # de groupes : chaque tour en retire un, ou remonte l'erreur.
    groupes = list(FACULTATIVES)
    while True:
        try:
            lignes = lire(", ".join((COLONNES_SOCLE, *(c for g in groupes for c in g))))
            break
        except Exception as exc:                               # noqa: BLE001
            texte = str(exc)
            fautif = next((g for g in groupes if any(c in texte for c in g)), None)
            if fautif is None:
                raise
            groupes.remove(fautif)
    return dict(lignes[0]) if lignes else {}


def enregistrer(champs: dict) -> None:
    """Ecrit quelques colonnes du profil. Le RLS decide de qui il s'agit."""
    if not champs:
        return
    espace.base().table("profil").update(champs).eq(
        "utilisateur", espace.actuel()).execute()


def filtrer(brut: dict) -> dict:
    """Applique la liste blanche. C'est la seule porte vers le prompt."""
    filtre: dict = {}
    for cle in ALLOWED_KEYS:
        if cle not in brut:
            continue
        valeur = brut[cle]
        for sous_cle in STRIPPED_SUBKEYS.get(cle, []):
            if isinstance(valeur, dict) and sous_cle in valeur:
                valeur = {k: v for k, v in valeur.items() if k != sous_cle}
        filtre[cle] = valeur
    return filtre


def profil_depuis(donnees: dict) -> dict:
    """Le profil filtre, a partir d'une ligne DEJA LUE.

    `generate()` lisait la ligne pour le quota puis la relisait ici, deux
    lignes plus bas : la meme ligne, sous le meme contexte, deux allers-retours
    — et le second porte le corpus, jusqu'a 120 Ko. Recevoir la ligne retire
    le select sans rien changer a la garantie : elle a ete lue sous le RLS de
    la personne, par `ligne()`.
    """
    contenu = donnees.get("contenu") or {}
    if not contenu:
        raise SourceError(
            "ton profil est vide : depose ton CV depuis Réglages, ou reprends "
            "le parcours de bienvenue.")
    filtre = filtrer(contenu)
    if "profile" not in filtre:
        raise SourceError("le profil ne contient pas de bloc 'profile'")
    return filtre


def load_profile() -> dict:
    return profil_depuis(ligne())


def profil_pret() -> bool:
    """Y a-t-il de quoi rediger un CV ? Sans lever, pour les ecrans."""
    contenu = ligne().get("contenu") or {}
    return bool(contenu.get("profile"))


def load_rules() -> list:
    """Garde-fous du locataire, lus **hors liste blanche**.

    Le profil a deux consommateurs aux besoins opposes. Le prompt recoit une
    version filtree : `garde_fous` n'a rien a y faire, les interdits y sont deja
    exprimes en prose et 45 regles de plus ne feraient que gonfler l'entree. La
    validation, elle, a besoin de la liste exacte. D'ou deux fonctions plutot
    qu'une liste blanche elargie qui servirait mal les deux.
    """
    from cvgen.core import rules as _rules

    donnees = ligne()
    contenu = donnees.get("contenu") or {}
    if not contenu:
        return []
    # LA COLONNE EST REATTACHEE AVANT LA DERIVATION, PAS AJOUTEE APRES. Les
    # garde-fous sont hors liste blanche : ils n'existent pas dans `contenu`, et
    # `derive` doit pourtant les voir pour en faire des `Rule` — les concatener
    # ensuite melangerait des objets et des chaines.
    complet = dict(contenu)
    complet["garde_fous"] = decoder_gardes(donnees.get("garde_fous") or [])
    return _rules.derive(complet)


def encoder_gardes(regles: list) -> list[str]:
    """Serialise les garde-fous pour une colonne `text[]`.

    UNE REGLE EST UN OBJET, LA COLONNE EST DU TEXTE. `str(dict)` donne du Python
    litteral que `derive` refuse en silence : 45 regles ecrites, 4 relues, et les
    41 perdues sont exactement celles qui interdisent d'ecrire une certification
    non obtenue. Le JSON, lui, fait l'aller-retour.
    """
    sortie = []
    for regle in regles:
        if isinstance(regle, dict) and regle.get("target"):
            sortie.append(json.dumps(regle, ensure_ascii=False))
        elif isinstance(regle, str) and regle.strip():
            sortie.append(regle.strip())
    return sortie


def decoder_gardes(brutes: list) -> list[dict]:
    """L'inverse. Une entree illisible est ignoree, pas devinee."""
    sortie = []
    for brute in brutes:
        if isinstance(brute, dict):
            sortie.append(brute)
            continue
        try:
            objet = json.loads(str(brute))
        except (ValueError, TypeError):
            continue
        if isinstance(objet, dict) and objet.get("target"):
            sortie.append(objet)
    return sortie


def load_corpus() -> str:
    return str(ligne().get("corpus") or "").strip()


# Au-dela, le corpus coute plus qu'il ne rend : il pese deja 66 % de l'entree
# d'une generation. Meme borne que `ingest.MAX_CORPUS_CHARS`, tenue ici pour
# que les deux chemins d'alimentation ne puissent pas diverger.
MAX_CORPUS = 120_000


def ajouter_au_corpus(nom: str, texte: str) -> int:
    """Ajoute un document lu au corpus du locataire. Rend la taille apres coup.

    UN CV DEPOSE EST UN ANCIEN CV. Le corpus est « anciens CV et documents de
    parcours, reservoir de formulations deja utilisees » — et il n'etait
    alimente que par `python -m cvgen ingest`, depuis des fichiers poses a la
    main. Un compte neuf, qui depose ses CV par l'ecran, n'en avait donc aucun :
    le modele redigeait sans le reservoir, a partir du seul profil structure.

    Un meme document ne compte qu'une fois — par son nom ET par son empreinte,
    parce que dix versions d'un CV portent dix noms et parfois le meme texte.
    Le plus ancien reste en tete : c'est lui que `fusion` prend comme squelette.
    """
    propre = str(texte or "").strip()
    if not propre:
        return len(load_corpus())
    actuel = load_corpus()
    entete = f"--- DOCUMENT : {nom} ---"
    empreinte = re.sub(r"\W+", "", propre.lower())[:600]
    if entete in actuel or (empreinte and empreinte in re.sub(r"\W+", "", actuel.lower())):
        return len(actuel)
    morceau = f"{entete}\n{propre}"
    corpus = f"{actuel}\n\n{morceau}" if actuel else morceau
    if len(corpus) > MAX_CORPUS:
        corpus = corpus[:MAX_CORPUS] + "\n[...corpus tronque...]"
    enregistrer({"corpus": corpus})
    return len(corpus)


def cible():
    """La cible de carriere de la personne, ou le defaut si elle n'en a pas.

    C'est la seule porte entre `profil.cible` et le noyau. Le defaut reproduit
    exactement le bareme qui existait en dur : un compte sans cible est note
    comme avant, ce qui rend le changement verifiable sur les 105 candidatures
    deja calculees.
    """
    from cvgen.core.cv.cible import Cible

    return Cible.depuis(ligne().get("cible"))


def profile_block() -> str:
    profile = load_profile()
    parts = [
        "=== PROFIL STRUCTURE (source de verite) ===",
        json.dumps(profile, ensure_ascii=False, indent=1),
    ]
    corpus = load_corpus()
    if corpus:
        parts += [
            "",
            "=== ANCIENS CV ET DOCUMENTS DE PARCOURS (formulations deja utilisees) ===",
            "Ces documents servent de reservoir de formulations et de dates. En cas de",
            "contradiction avec le profil structure, le profil structure gagne.",
            "",
            corpus,
        ]
    return "\n".join(parts)


def corpus_status() -> str:
    taille = len(load_corpus())
    if not taille:
        return "corpus absent (dépose tes anciens CV depuis Réglages)"
    return f"corpus : {taille // 1024} Ko"


def sources_present() -> list[Path]:
    """Les PDF sources encore sur le disque du locataire.

    Ils restent des fichiers : ce sont des pieces jointes, pas de la donnee
    structuree, et `ingest` en tire le corpus qui, lui, part en base.
    """
    dossier = espace.sources()
    if not dossier.exists():
        return []
    return sorted(p for p in dossier.iterdir() if p.suffix.lower() == ".pdf")
