"""La premiere connexion : de « compte vide » a « prêt à rédiger ».

UN COMPTE NEUF NE POUVAIT RIEN FAIRE, ET RIEN NE LE DISAIT. Sans profil, la
premiere generation echouait sur « profil introuvable » — au bout de quatre-vingts
secondes d'attente et d'un appel modele paye. L'ecran Trouver affichait une liste
vide sans expliquer qu'il manquait la matiere, pas les offres. C'etait invisible
tant qu'un seul compte existait, avec un profil pose a la main des le depart.

Cinq etapes, dans cet ordre, et l'ordre porte le raisonnement :

    identite    ce que la personne sait sans reflechir. On commence par du
                certain : personne n'abandonne un formulaire de six champs.
    cv          le document fait le gros du travail. Une extraction remplit en
                quarante secondes ce qu'un questionnaire mettrait vingt minutes
                a obtenir, et moins bien.
    relecture   ce que le modele a lu, avec la citation en face. C'est LA le
                moment ou la personne devient la source de verite : elle valide
                ou elle corrige, rien n'entre dans le profil sans passer par la.
    discussion  ce qu'un CV ne dit jamais. Un CV dit « Data Analyst chez X,
                2023-2024 » ; il ne dit pas ce qui a ete construit, avec qui,
                pour quel resultat. C'est exactement la matiere qui manque pour
                bien noter une offre.
    cible       ou la personne veut etre dans deux ans. Sans elle, la note de
                trajectoire est calculee contre la cible de quelqu'un d'autre —
                c'est ce que `core/cv/cible.py` a servi a rendre impossible.

LE PARCOURS EST UN PASSAGE OBLIGE, ET CHAQUE ETAPE EST SAUTABLE. La nuance est
tout : on ne peut pas atteindre le tableau de bord sans etre alle jusqu'au bout,
parce qu'un tableau de bord sans profil ne fait rien et ne dit pas pourquoi — mais
aller au bout peut prendre quatre clics. Sans CV a deposer, on passe. Sans envie
de repondre, on passe. Ce qui est exige, c'est d'avoir VU ce que l'outil attend,
pas de l'avoir rempli.

L'etape atteinte est en base : fermer l'onglet au milieu ne recommence rien.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Callable

from cvgen.adapters import llm
from cvgen.app import depot as _depot
from cvgen.app import espace
from cvgen.app import profile as _profil
from cvgen.core.cv.entretien import (QUESTIONS_SCHEMA, etayes, schema_versement,
                                     verifier_versement)
from cvgen.core.cv.fusion import _proches, pour_comparer_mots
from cvgen.settings import Config

Logger = Callable[[str], None]

ETAPES = ("identite", "cv", "relecture", "discussion", "cible", "fini")

# Deux jeux de mots, et ce n'est pas une redondance. Le TITRE porte la voix : il
# a le droit d'etre long, il n'apparait qu'une fois par ecran. L'ETIQUETTE vit
# dans un fil de cinq pastilles ou la place est comptee — « Ce que ton CV ne dit
# pas » y arrivait tronque a « Ce que ton… », ce qui n'apprend rien.
TITRES = {
    "identite": "Qui tu es",
    "cv": "Ton CV",
    "relecture": "Ce qu’on a lu",
    "discussion": "Ce que ton CV ne dit pas",
    "cible": "Où tu veux aller",
    "fini": "Prêt",
}

ETIQUETTES = {
    "identite": "Identité",
    "cv": "CV",
    "relecture": "Relecture",
    "discussion": "Discussion",
    "cible": "Cible",
    "fini": "Prêt",
}

# Au-dela, la conversation lasse et rend moins que la fatigue qu'elle coute.
# Le seuil est un arbitrage, pas une mesure : il se deplacera quand on aura des
# abandons a regarder.
MAX_TOURS = 4

# Les colonnes de `question` venues par 006, EN GROUPE : la base les connait
# toutes ou aucune. Sans elles, on lit et on insere sans, et le compte des
# tours retombe sur l'ancien comptage par sujet — en le disant.
COLONNES_006 = ("tour", "pourquoi", "exemple")
SQL_006_ABSENTE = "discussion sans tours ni pourquoi : applique supabase/006_entretien.sql"

# Le pourquoi des questions que le depot ouvre : elles viennent du document,
# pas du modele questionneur, et n'en ont donc pas en propre.
POURQUOI_DEPOT = "Le CV laisse ce point ambigu ; ta réponse tranche."

# La question sous laquelle une carte libre range ce que la personne ajoute
# d'elle-meme. Une ligne `question` deja repondue : le rangement ne fait pas
# la difference, et c'est le but.
TEXTE_LIBRE = "Ce que tu as voulu ajouter toi-même"


class BienvenueError(RuntimeError):
    """Refus lisible par l'utilisateur. La premiere ligne porte le motif."""


def _maintenant() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------- l'etat


def etat(promouvoir: bool = True) -> dict:
    """Ou en est cette personne, et ce qui lui reste.

    Tolerant a une migration non appliquee : sans `etape_bienvenue`, on deduit
    l'etape du contenu. Un ecran ne doit pas devenir blanc parce qu'un `alter
    table` attend.

    LA LECTURE FINIE PROMEUT « cv » EN « relecture », ICI ET PAS DANS LE
    SCRIPT. Le worker lit le CV pendant que la page interroge ; quand la file
    est vide, la page se recharge et rendait « cv » tel quel : un champ de
    fichier vide apres une minute d'attente, et la personne croyait que rien ne
    s'etait passe. La promotion vit cote serveur pour couvrir aussi « j'ai
    ferme l'onglet et je reviens » — et elle s'ecrit, pour que la prochaine
    lecture de l'etat la trouve sans relire le disque.

    `promouvoir=False` quand l'etape vient d'etre DEMANDEE (« Deposer un autre
    CV » depuis la relecture) : promouvoir dans la meme requete ecrivait « cv »
    puis « relecture », et la reponse contredisait l'ecran. Le prochain
    chargement de la page promeut, comme au retour apres un onglet ferme.
    """
    ligne = _profil.ligne()
    etape = str(ligne.get("etape_bienvenue") or "")
    if etape not in ETAPES:
        etape = _deduire(ligne)
    if promouvoir and etape == "cv" and _lecture_a_relire():
        etape = "relecture"
        _enregistrer_tolerant({"etape_bienvenue": etape})
    return {
        "etape": etape,
        "indice": ETAPES.index(etape),
        "total": len(ETAPES) - 1,
        "titre": TITRES[etape],
        "etiquette": ETIQUETTES[etape],
        "finie": bool(ligne.get("bienvenue_finie_le")) or etape == "fini",
        "visite_faite": bool(ligne.get("visite_faite_le")),
        "profil": ligne,
    }


def _lecture_a_relire() -> bool:
    """Une proposition de depot existe et n'a pas encore ete acceptee."""
    propose = _depot.fusionne()
    return bool(propose.get("fichiers")) and not propose.get("accepte_le")


def _deduire(ligne: dict) -> str:
    """L'etape la plus avancee que les donnees justifient.

    Sert de repli, et de rattrapage pour les comptes anterieurs a 003 : le
    profil de quelqu'un qui a deja tout rempli ne doit pas le renvoyer a la
    premiere case.
    """
    contenu = ligne.get("contenu") or {}
    if ligne.get("cible") and contenu.get("profile"):
        return "fini"
    if contenu.get("experience") or contenu.get("projects"):
        return "cible"
    if contenu.get("profile") or ligne.get("nom"):
        return "cv"
    return "identite"


def avancer(etape: str) -> None:
    if etape not in ETAPES:
        raise BienvenueError(f"étape inconnue : {etape}")
    champs = {"etape_bienvenue": etape}
    if etape == "fini":
        champs["bienvenue_finie_le"] = _maintenant()
    _enregistrer_tolerant(champs)


def visite_vue() -> None:
    _enregistrer_tolerant({"visite_faite_le": _maintenant()})


def _enregistrer_tolerant(champs: dict) -> None:
    """Ecrit, et ne casse pas si 003 n'est pas encore applique."""
    try:
        _profil.enregistrer(champs)
    except Exception as exc:                                   # noqa: BLE001
        if not any(c in str(exc) for c in champs):
            raise


# ---------------------------------------------------------------- 1. identite


def poser_identite(champs: dict) -> None:
    """Les six champs que la personne connait par coeur.

    Ils vont a la fois dans les colonnes dediees — qui servent l'affichage et
    les futurs exports — et dans `contenu.profile`, qui est ce que le modele
    lit. Les deux, parce que ce ne sont pas les memes lecteurs : une colonne se
    trie et s'indexe, un bloc JSON se met dans un prompt.
    """
    nom = str(champs.get("nom") or "").strip()
    if not nom:
        raise BienvenueError("il manque ton nom : c’est lui qui s’imprime en haut du CV")

    liens = [str(l).strip() for l in (champs.get("liens") or []) if str(l).strip()][:8]
    identite = {
        "nom": nom,
        "titre": str(champs.get("titre") or "").strip(),
        "localisation": str(champs.get("localisation") or "").strip(),
        "courriel": str(champs.get("courriel") or "").strip(),
        "telephone": str(champs.get("telephone") or "").strip(),
        "liens": liens,
    }

    ligne = _profil.ligne()
    contenu = dict(ligne.get("contenu") or {})
    bloc = dict(contenu.get("profile") or {})
    bloc.update({
        "nom": identite["nom"],
        "localisation": identite["localisation"],
        "contact": identite["courriel"],
        "telephone_international": identite["telephone"],
        "positionnement": identite["titre"],
    })
    for lien in liens:
        minuscule = lien.lower()
        if "linkedin" in minuscule:
            bloc["linkedin"] = lien
        elif "github" in minuscule:
            bloc["github"] = lien
        else:
            bloc.setdefault("portfolio", lien)
    contenu["profile"] = bloc

    _profil.enregistrer({**identite, "contenu": contenu})
    # DEPUIS PROFIL, UN COMPTE FINI NE RECULE PAS. L'identite s'edite apres le
    # parcours ; avancer a « cv » ramenait l'etape en arriere pour quelqu'un
    # qui avait tout termine.
    if not ligne.get("bienvenue_finie_le"):
        avancer("cv")


def identite_actuelle() -> dict:
    """Les six champs tels que la personne les a poses, pour les reafficher."""
    ligne = _profil.ligne()
    return {
        "nom": str(ligne.get("nom") or ""),
        "titre": str(ligne.get("titre") or ""),
        "localisation": str(ligne.get("localisation") or ""),
        "courriel": str(ligne.get("courriel") or ""),
        "telephone": str(ligne.get("telephone") or ""),
        "liens": [str(l) for l in (ligne.get("liens") or []) if str(l).strip()],
    }


# ------------------------------------------------------- 2 et 3. le CV et sa relecture


def accepter_depot(propose: dict) -> dict:
    """Verse une proposition de depot dans le profil, et ouvre ses questions.

    CE QUI EST ECRIT EST CE QUI A UNE CITATION. `depot.analyser` a deja mis dans
    `non_etaye` ce qu'il n'a pas pu retrouver dans le document ; ces
    elements-la ne franchissent pas cette porte. C'est la difference entre un
    profil qu'on peut defendre en entretien et un profil qui contient ce qu'un
    modele a trouve vraisemblable.
    """
    ligne = _profil.ligne()
    contenu = dict(ligne.get("contenu") or {})
    refuses = {str(x)[:60] for x in (propose.get("non_etaye") or [])}

    def retenu(element: dict, etiquette: str) -> bool:
        return not any(etiquette[:60] in r or r.startswith(etiquette[:40])
                       for r in refuses)

    experiences = {}
    for exp in propose.get("experiences") or []:
        employeur = str(exp.get("employeur") or "").strip()
        if not employeur or not retenu(exp, employeur):
            continue
        cle = _cle_lisible(employeur)
        experiences[cle] = {
            "employeur": employeur,
            "intitule": str(exp.get("intitule") or ""),
            "periode": f"{exp.get('debut', '')} – {exp.get('fin', '')}".strip(" –"),
            "lieu": str(exp.get("lieu") or ""),
            "realisations": [str(r) for r in (exp.get("realisations") or [])],
            "technologies": [str(t) for t in (exp.get("technologies") or [])],
            "source": "CV déposé",
        }
    if experiences:
        contenu["experience"] = {**(contenu.get("experience") or {}), **experiences}

    projets = [
        {"nom": str(p.get("nom") or ""), "quoi": str(p.get("quoi") or ""),
         "technologies": [str(t) for t in (p.get("technologies") or [])]}
        for p in (propose.get("projets") or []) if p.get("nom")
    ]
    if projets:
        contenu["projects"] = (contenu.get("projects") or []) + projets

    chiffres = [
        f"{c.get('chiffre')} — {c.get('contexte')}"
        for c in (propose.get("chiffres") or []) if c.get("chiffre")
    ]
    if chiffres:
        contenu["chiffres_verifies"] = _sans_doublon(
            (contenu.get("chiffres_verifies") or []) + chiffres)

    citees = [str(t) for t in ((propose.get("technologies") or {}).get("citees") or [])]
    if citees:
        pile = dict(contenu.get("tech_stack") or {})
        # LE NIVEAU N'EST PAS DEDUIT. Un CV qui ecrit « Python » ne dit pas
        # « expert Python » : les technologies citees entrent dans un bloc
        # separe, et c'est la discussion qui les qualifie, si elle y arrive.
        pile["citees_cv"] = _sans_doublon((pile.get("citees_cv") or []) + citees)
        contenu["tech_stack"] = pile

    formation = propose.get("formation") or []
    if formation:
        education = dict(contenu.get("education") or {})
        education["parcours"] = (education.get("parcours") or []) + [
            {k: v for k, v in f.items() if k != "citation"} for f in formation]
        contenu["education"] = education

    langues = propose.get("langues") or []
    if langues:
        contenu["languages"] = {
            **(contenu.get("languages") or {}),
            **{str(l.get("langue", "")).lower(): str(l.get("niveau", ""))
               for l in langues if l.get("langue")},
        }

    certifs = propose.get("certifications") or []
    if certifs:
        obtenues = [str(c.get("intitule") or c) for c in certifs]
        bloc = dict(contenu.get("certifications") or {})
        bloc["obtenues"] = _sans_doublon((bloc.get("obtenues") or []) + obtenues)
        contenu["certifications"] = bloc

    # Ce que le modele n'a pas pu etayer devient un trou connu, pas une donnee.
    if refuses:
        contenu["known_gaps"] = _sans_doublon(
            (contenu.get("known_gaps") or [])
            + [f"non retrouvé dans le CV : {x}" for x in sorted(refuses)][:8])

    _profil.enregistrer({"contenu": contenu})
    ouvertes = ouvrir_questions(propose.get("a_confirmer") or [], sujet="depot")
    # Le depot est marque accepte : /profil peut le dire, et `etat()` ne
    # ramene plus a la relecture ce qui est deja range.
    _depot.accepter()
    avancer("discussion")
    return {"experiences": len(experiences), "projets": len(projets),
            "chiffres": len(chiffres), "questions": ouvertes}


def echecs_de_lecture(instant: dict) -> list[dict]:
    """Les lectures de CV qui ont echoue DANS LE DEPOT EN COURS.

    `instant` est `file.instantane()` : ce qui attend, ce qui tourne, et
    l'historique le plus recent d'abord. Chaque travail porte le `lot` de son
    depot (le numero du premier fichier du lot, voir `file.deposer_lot`). Le
    lot en cours est celui de ce qui attend ou tourne s'il y a quelque chose,
    sinon celui de la derniere lecture notee. Ne comptent que les echecs de CE
    lot ; un echec de generation n'est pas un echec de lecture ; un meme
    fichier ne se compte qu'une fois.

    POURQUOI LE LOT ET PAS « DEPUIS LA DERNIERE REUSSIE ». Deux histoires se
    ressemblaient et se confondaient : un scan corrige et redepose (l'ancien
    echec n'a plus rien a dire, et le montrer pendant que le bon fichier est
    lu faisait redeposer, donc lire et payer deux fois), et un lot de deux ou
    le scan echoue avant que le DOCX soit lu (l'echec doit rester visible,
    sinon la relecture s'ouvre sur un seul CV et rien ne dit que l'autre a
    ete perdu). Une entree sans `lot` est son propre lot.

    SANS CA, UN SCAN SANS TEXTE SE VOYAIT DOUZE MINUTES PLUS TARD : le script
    interrogeait « la file est-elle vide » et rien ne lui disait qu'elle
    s'etait videe sur un echec.
    """
    def _lot(entree: dict) -> int:
        return int(entree.get("lot") or entree.get("id") or 0)

    en_cours = [*(instant.get("attente") or []),
                *([instant["actif"]] if instant.get("actif") else [])]
    depots = [e for e in en_cours if e.get("type") == "depot"]
    recents = [e for e in (instant.get("recents") or []) if e.get("type") == "depot"]
    if depots:
        lot = _lot(depots[0])
    elif recents:
        lot = _lot(recents[0])
    else:
        return []
    echecs, vus = [], set()
    for entree in recents:
        if entree.get("ok"):
            continue
        if _lot(entree) != lot:
            continue
        fichier = str(entree.get("libelle") or "cv")
        if fichier in vus:
            continue
        vus.add(fichier)
        echecs.append({"fichier": fichier,
                       "motif": str(entree.get("erreur") or "lecture impossible")})
    return echecs


def _cle_lisible(nom: str) -> str:
    garde = "".join(c if c.isalnum() else "_" for c in nom.lower())
    return garde.strip("_")[:40] or "experience"


def _sans_doublon(valeurs: list) -> list:
    vus, sortie = set(), []
    for v in valeurs:
        cle = str(v).strip().lower()
        if cle and cle not in vus:
            vus.add(cle)
            sortie.append(v)
    return sortie


# ------------------------------------------------------------- 4. la discussion


def _colonne_006_refusee(exc: Exception) -> bool:
    """PostgREST nomme la colonne qu'il ne connait pas : « column question.tour
    does not exist » sur un select, « Could not find the 'tour' column of
    'question' » sur un insert. On reconnait l'une ou l'autre forme, pour
    l'une des trois colonnes de 006 — et rien d'autre : un reseau qui tousse
    n'est pas une migration absente."""
    texte = str(getattr(exc, "message", "") or exc)
    return any(f"question.{c}" in texte or f"'{c}'" in texte for c in COLONNES_006)


def ouvrir_questions(textes: list, sujet: str = "", tour: int | None = None,
                     log: Logger = print) -> int:
    """Range des questions ouvertes dans leur table. Rend le nombre ecrit.

    `textes` accepte des chaines, ou des dicts `{texte, pourquoi, exemple}`
    tels que le modele les rend. `tour` est le lot dont elles viennent ; les
    questions du depot n'en ont pas.
    """
    lignes = []
    for brut in textes:
        detail = brut if isinstance(brut, dict) else {"texte": brut}
        propre = str(detail.get("texte") or "").strip()
        if len(propre) < 8:
            continue
        ligne = {"utilisateur": espace.actuel(), "genre": "profil",
                 "texte": propre[:2000], "sujet": sujet or None}
        if tour is not None:
            ligne["tour"] = int(tour)
        for cle in ("pourquoi", "exemple"):
            if detail.get(cle):
                ligne[cle] = str(detail[cle])[:1000]
        lignes.append(ligne)
    if not lignes:
        return 0
    _inserer_questions(lignes, log)
    return len(lignes)


def _inserer_questions(lignes: list[dict], log: Logger = print) -> list[dict]:
    """Insere, et retombe sans les colonnes de 006 si la base les refuse.

    L'essai d'abord, le repli ensuite : on ne veut pas perdre `tour` et
    `pourquoi` sur une base qui les connait pour proteger une base qui ne les
    connait pas encore. Le repli laisse une ligne de journal, parce qu'une
    discussion sans tours est un souci d'exploitation qui doit se lire.
    """
    try:
        return espace.base().table("question").insert(lignes).execute().data or []
    except Exception as exc:                                   # noqa: BLE001
        if not _colonne_006_refusee(exc):
            raise
    log(SQL_006_ABSENTE)
    sans = [{k: v for k, v in l.items() if k not in COLONNES_006} for l in lignes]
    return espace.base().table("question").insert(sans).execute().data or []


def _lire_questions(fabriquer, colonnes: str) -> list[dict]:
    """Lit avec les colonnes de 006, et relit sans si la base les refuse.

    MEME MOTIF QUE `profile.FACULTATIVES` : un ecran ne devient pas blanc
    parce qu'un `alter table` attend. `fabriquer(colonnes)` rend la requete
    prete a executer ; les filtres sont les memes dans les deux essais.
    """
    avec = colonnes + ", " + ", ".join(COLONNES_006)
    try:
        lignes = fabriquer(avec).execute().data
    except Exception as exc:                                   # noqa: BLE001
        if not _colonne_006_refusee(exc):
            raise
        lignes = fabriquer(colonnes).execute().data
    return [dict(l) for l in (lignes or [])]


# Ce que chaque genre veut dire a l'ecran. `indetermine` est le genre des
# questions reprises : la classification d'origine n'etait pas conservee, et
# inventer retroactivement de quoi elles parlent serait pire que de le dire.
GENRES = {
    "profil": ("Sur ton parcours",
               "Ce qu'un CV ne dit pas et qu'aucun document ne remplacera."),
    "offre": ("Nées d'une offre",
              "Ce qui a manqué pour rédiger, relevé pendant une génération."),
    "indetermine": ("Reprises",
                    "Venues de l'ancien magasin, avant qu'on les classe."),
}


def questions_ouvertes(limite: int = 8, genre: str | None = "profil") -> list[dict]:
    """Les questions sans reponse. `genre=None` les rend toutes.

    L'ordre est le plus ancien d'abord : une question qui attend depuis trois
    mois passe avant celle de ce matin, sinon elle n'est jamais atteinte.
    Chaque ligne porte `pourquoi` : celui du modele, ou le generique du depot.
    """
    def fabriquer(colonnes):
        requete = espace.base().table("question").select(colonnes).is_("reponse", "null")
        if genre:
            requete = requete.eq("genre", genre)
        return requete.order("cree_le", desc=False).limit(limite)

    lignes = _lire_questions(fabriquer, "id, texte, sujet, genre, candidature, cree_le")
    for ligne in lignes:
        if not ligne.get("pourquoi") and ligne.get("sujet") == "depot":
            ligne["pourquoi"] = POURQUOI_DEPOT
    return lignes


def _titre_du_sujet(sujet: str, experiences: dict) -> str:
    """L'intertitre lisible d'un sujet. Aucun appel modele : le sujet est un
    texte libre du modele (« experience:concilium ») ou un mot du code
    (« depot », « libre », « relance:2 »), et on le traduit ici."""
    sujet = str(sujet or "")
    if sujet == "depot":
        return "Ce que ton CV laisse ouvert"
    if sujet == "libre":
        return "Ce que tu as ajouté toi-même"
    if sujet.startswith("relance:"):
        return "Ta réponse en appelle une autre"
    if sujet in ("", "entretien", "essai"):
        return "Sur ton parcours"
    _, _, reste = sujet.partition(":")
    mot = reste or sujet
    # « experience:concilium » designe une ligne du profil : on rend son
    # employeur et son intitule tels qu'ils y sont ecrits.
    for cle, exp in (experiences or {}).items():
        employeur = str(exp.get("employeur") or "").strip()
        if _cle_lisible(mot) in (cle, _cle_lisible(employeur)):
            intitule = str(exp.get("intitule") or "").strip()
            return f"{employeur} — {intitule}" if intitule else employeur
    lisible = mot.replace("_", " ").replace("-", " ").strip()
    return lisible[:1].upper() + lisible[1:] if lisible else "Sur ton parcours"


def _titres_des_offres(identifiants: list[str]) -> dict[str, str]:
    """« Nee de l'offre Sillage — SE EMEA », par candidature. Une seule lecture."""
    if not identifiants:
        return {}
    lignes = espace.base().table("candidature").select(
        "id, entreprise, intitule").in_("id", identifiants).execute().data or []
    titres = {}
    for l in lignes:
        entreprise = str(l.get("entreprise") or "").strip()
        intitule = str(l.get("intitule") or "").strip()
        quoi = " — ".join(x for x in (entreprise, intitule) if x)
        titres[str(l["id"])] = f"Née de l’offre {quoi}" if quoi else "Née d’une offre"
    return titres


def _sous_groupes(genre: str, ouvertes: list[dict]) -> list[dict]:
    """Les questions d'un genre, par sujet, dans l'ordre de premiere apparition.

    LES QUESTIONS DISENT DE QUOI ELLES PARLENT. Une liste plate se lit comme
    un formulaire ; « Concilium — assistant chef de projet » au-dessus de
    trois questions se lit comme quelqu'un qui a lu le CV et en parle.
    """
    if genre == "offre":
        titres = _titres_des_offres(sorted({str(q.get("candidature"))
                                            for q in ouvertes if q.get("candidature")}))

        def titre_de(q):
            return titres.get(str(q.get("candidature") or ""), "Née d’une offre")
    elif genre == "profil":
        experiences = (_profil.ligne().get("contenu") or {}).get("experience") or {}

        def titre_de(q):
            return _titre_du_sujet(q.get("sujet") or "", experiences)
    else:
        def titre_de(q):
            return ""
    sous: list[dict] = []
    for q in ouvertes:
        titre = titre_de(q)
        bloc = next((b for b in sous if b["titre"] == titre), None)
        if bloc is None:
            bloc = {"titre": titre, "questions": []}
            sous.append(bloc)
        bloc["questions"].append(q)
    return sous


def questions_par_genre(limite_par_genre: int = 12) -> list[dict]:
    """Les questions ouvertes, rangees par genre puis par sujet, pour l'ecran
    de profil. `questions` reste la liste plate du genre ; `sujets` la meme
    liste decoupee, avec un intertitre lisible par bloc."""
    groupes = []
    for genre, (titre, mot) in GENRES.items():
        ouvertes = questions_ouvertes(limite=limite_par_genre, genre=genre)
        if ouvertes:
            groupes.append({"genre": genre, "titre": titre, "mot": mot,
                            "questions": ouvertes,
                            "sujets": _sous_groupes(genre, ouvertes)})
    return groupes


def groupes_pour_le_parcours(limite: int = 12) -> list[dict]:
    """Le seul genre qui a sa place dans l'accueil : `profil`.

    MEME FORME QUE `questions_par_genre`, PARCE QUE C'EST LE MEME GABARIT.
    `_questions.html` boucle sur `groupes` ; la route du parcours lui passait
    une liste plate sous un autre nom, et le volet Discussion n'a jamais
    affiche une question. Les questions nees d'une offre restent sur Profil :
    un compte qui n'a encore vu aucune offre n'en a pas.
    """
    titre, mot = GENRES["profil"]
    ouvertes = questions_ouvertes(limite=limite, genre="profil")
    if not ouvertes:
        return []
    return [{"genre": "profil", "titre": titre, "mot": mot, "questions": ouvertes,
             "sujets": _sous_groupes("profil", ouvertes)}]


def combien_ouvertes() -> int:
    try:
        return espace.base().table("question").select(
            "id", count="exact").is_("reponse", "null").execute().count or 0
    except Exception:                                          # noqa: BLE001
        return 0


def combien_connues() -> int:
    """Toutes les questions du parcours, ouvertes, repondues ou passees.

    C'est ce nombre que le script du parcours lit avant d'appeler le modele
    tout seul : a zero, un ecran vide qui attend un clic ne dit pas qu'il
    attend un clic ; au-dessus, la personne a deja de quoi lire ou a deja
    repondu, et un appel modele non demande serait un appel paye pour rien.
    """
    try:
        return espace.base().table("question").select(
            "id", count="exact").eq("genre", "profil").execute().count or 0
    except Exception:                                          # noqa: BLE001
        return 0


def questions_repondues(limite: int = 40, genre: str | None = "profil") -> list[dict]:
    """`genre=None` rend les reponses de tous les genres.

    LE VERSEMENT LES PREND TOUTES. Une reponse donnee sur une question nee d'une
    offre enrichit le profil exactement autant qu'une autre : c'est la meme
    personne qui parle de la meme experience. Les filtrer par genre ici revenait
    a jeter les deux tiers de ce qu'on venait de demander.
    """
    return [l for l in _repondues_ou_passees(limite, genre) if l.get("reponse")]


def questions_passees(limite: int = 40, genre: str | None = "profil") -> list[dict]:
    """Les « je ne sais pas » : une reponse vide, une question fermee."""
    return [l for l in _repondues_ou_passees(limite, genre) if not l.get("reponse")]


def _repondues_ou_passees(limite: int, genre: str | None) -> list[dict]:
    def fabriquer(colonnes):
        requete = espace.base().table("question").select(colonnes).not_.is_("reponse", "null")
        if genre:
            requete = requete.eq("genre", genre)
        return requete.order("repondue_le", desc=True).limit(limite)

    return _lire_questions(fabriquer, "id, texte, reponse, genre, sujet, versee_le")


def repondre(identifiant: str, texte: str) -> None:
    """Ecrit la reponse, et REMET `versee_le` A NULL : une reponse qui change
    est une reponse a ranger de nouveau, y compris celle qu'on corrige apres
    un refus — sinon la correction n'aurait aucun effet."""
    propre = str(texte or "").strip()
    if len(propre) < 3:
        raise BienvenueError("cette réponse est trop courte pour dire quelque chose")
    rendu = espace.base().table("question").update({
        "reponse": propre[:4000], "repondue_le": _maintenant(), "versee_le": None,
    }).eq("id", identifiant).execute().data
    if not rendu:
        # Zero ligne touchee : l'identifiant n'existe pas, ou il est a quelqu'un
        # d'autre. Le RLS ne distingue pas les deux, et c'est voulu.
        raise BienvenueError("cette question n’existe pas")


def passer(identifiant: str) -> None:
    """« Je ne sais pas » est une reponse : elle ferme la question sans mentir.

    Sans ce geste, une question sans reponse revient a chaque tour, et la seule
    facon d'avancer est d'inventer quelque chose — exactement ce que tout le
    reste du systeme s'emploie a empecher.
    """
    espace.base().table("question").update({
        "reponse": "", "repondue_le": _maintenant(), "versee_le": _maintenant(),
    }).eq("id", identifiant).execute()


def ajouter_libre(texte: str, log: Logger = print) -> str:
    """La carte libre : ce que le CV ne dit pas et que la personne veut dire.

    Une ligne `question` deja repondue, sous un texte fixe et le sujet
    « libre ». Elle passe ensuite par le meme rangement, la meme citation, la
    meme verification que les autres : la regle anti-invention ne bouge pas,
    seul le declencheur change — ce n'est plus le modele qui a demande.
    Rend l'identifiant de la ligne.
    """
    propre = str(texte or "").strip()
    if len(propre) < 3:
        raise BienvenueError("écris au moins quelques mots")
    ligne = {"utilisateur": espace.actuel(), "genre": "profil", "sujet": "libre",
             "texte": TEXTE_LIBRE, "reponse": propre[:4000],
             "repondue_le": _maintenant()}
    creees = _inserer_questions([ligne], log)
    return str(creees[0]["id"]) if creees else ""


SYSTEME_QUESTIONS = """\
Tu prepares le profil professionnel de quelqu'un, en lui posant des questions.

TU NE SAIS RIEN QUE LE PROFIL NE DISE. Tu ne devines pas, tu ne completes pas, tu
n'affirmes rien. Ton seul acte est de demander.

Ce que tu cherches, dans cet ordre :

1. LES REALISATIONS DERRIERE LES INTITULES. Un profil dit « Data Analyst chez X,
   2023-2024 ». Il ne dit pas ce qui a ete construit, pour qui, avec quelle
   equipe, et ce que ca a change. C'est cette matiere qui permet d'evaluer une
   offre ; l'intitule seul n'en dit rien.
2. LES CHIFFRES VERIFIABLES. « J'ai ameliore le processus » ne vaut rien. « De
   trois jours a quatre heures, sur 200 dossiers par mois » vaut un CV entier.
   Demande le chiffre, le perimetre et la periode.
3. LE NIVEAU REEL SUR LES TECHNOLOGIES CITEES. Une technologie nommee dans un CV
   ne dit pas si la personne l'a utilisee une fois ou pendant deux ans.
4. CE QUI MANQUE POUR LA CIBLE ANNONCEE, s'il y en a une.

REGLES DE FORME :
- une question porte sur UN sujet. Une question double recoit une demi-reponse ;
- pas de question dont la reponse est deja dans le profil. Relis-le d'abord ;
- pas de question deja posee, meme reformulee — et une question marquee « sans
  reponse » a ete passee volontairement : ne la repose pas ;
- pas de question fermee : « as-tu utilise Python ? » ne rend rien ;
- `pourquoi` dit en une phrase ce que la reponse va changer. Une question dont on
  ne voit pas l'usage se repond mal, ou pas du tout ;
- `exemple` montre le NIVEAU DE DETAIL attendu, sur un cas invente et
  manifestement different de celui de la personne.

`suffisant` vaut true quand le profil porte, pour chaque experience, au moins une
realisation concrete et un element verifiable. Ne le mets pas a true pour etre
agreable : une conversation ecourtee coute un profil pauvre pendant des mois.
"""

SYSTEME_VERSEMENT = """\
Tu ranges des reponses d'entretien dans un profil professionnel.

LA REGLE UNIQUE : tu ne rends que ce que la REPONSE dit.

- chaque ajout porte une `citation` : un fragment EXACT de la reponse, recopie mot
  pour mot, d'au moins une douzaine de caracteres. Ne reformule pas la citation ;
- `question` porte l'identifiant de la question d'ou vient la reponse citee ;
- une information que tu ne peux pas citer n'existe pas. Ne la rends pas ;
- tu ne deduis pas. « J'ai utilise Python pendant deux ans » ne dit pas
  « expert Python ». « On a divise par trois » ne dit pas « -66% » si le chiffre
  de depart n'est pas donne ;
- `valeur` est redigee pour un CV : une phrase, un fait, pas un paragraphe.

`signale` porte ce que la reponse dit et que tu ne peux pas ranger : une
contradiction avec le profil. C'est utile, ce n'est pas un echec.

`relances` porte les questions que la reponse appelle : un gain sans chiffre, un
outil sans duree, un « on » sans equipe. Au plus trois, chacune avec le `repere`
de la reponse qui l'a provoquee et `pourquoi` en une phrase. Tu ne fais que
demander : la reponse repassera par la meme porte citee.
"""


def _noms_du_profil(contenu: dict) -> list[str]:
    """Ce qui, dans un texte, designe LE CAS DE LA PERSONNE : ses employeurs,
    les cles de ses experiences, ses technologies, ses projets."""
    noms: list[str] = []
    for cle, exp in (contenu.get("experience") or {}).items():
        noms += [str(cle), str((exp or {}).get("employeur") or "")]
        noms += [str(t) for t in ((exp or {}).get("technologies") or [])]
    pile = contenu.get("tech_stack") or {}
    noms += [str(t) for t in (pile.get("citees_cv") or []) + (pile.get("confirmees") or [])]
    noms += [str((p or {}).get("nom") or "") for p in (contenu.get("projects") or [])]
    return [n for n in noms if n.strip()]


def _exemple_sur_soi(exemple: str, contenu: dict) -> bool:
    """L'exemple nomme-t-il un employeur, une technologie, un projet de la
    personne ?

    LA CONSIGNE DEMANDE UN CAS INVENTE ET MANIFESTEMENT DIFFERENT, ET LE
    MODELE L'IGNORE : sur un vrai profil, il a rendu « J'ai pilote le
    parametrage et forme 15 caristes ; le taux d'erreur... » pour la question
    sur le WMS de l'employeur reel — une affirmation inventee SUR le cas de la
    personne, posee dans sa propre zone de reponse. Un placeholder n'entre
    jamais dans le profil, mais c'etait la seule phrase inventee de l'ecran.
    Une consigne n'est pas une garantie ; la garde est en Python.
    """
    mots = set(pour_comparer_mots(exemple))
    if not mots:
        return False
    for nom in _noms_du_profil(contenu):
        propres = [m for m in pour_comparer_mots(nom) if len(m) >= 2]
        if propres and all(m in mots for m in propres):
            return True
    return False


def _profil_pour_le_modele(ligne: dict | None = None) -> str:
    ligne = ligne if ligne is not None else _profil.ligne()
    contenu = _profil.filtrer(ligne.get("contenu") or {})
    cible = ligne.get("cible")
    morceaux = ["=== PROFIL ACTUEL ===",
                json.dumps(contenu, ensure_ascii=False, indent=1)]
    if cible:
        morceaux += ["", "=== CIBLE ANNONCEE ===",
                     json.dumps(cible, ensure_ascii=False, indent=1)]
    return "\n".join(morceaux)


def _tours_joues(deja: list[dict], log: Logger = print) -> tuple[int, bool]:
    """Le nombre de tours joues, et si la base sait compter.

    AVEC 006, un tour est un tour : `count(distinct tour)`. SANS 006, aucune
    ligne ne porte la cle `tour` (la relecture sans les colonnes l'a retiree)
    et on retombe sur l'ancien comptage par sujet — qui atteint le plafond des
    le premier appel, puisque chaque question du modele porte son propre sujet
    — en l'ecrivant dans le journal, parce que c'est exactement le defaut que
    006 corrige.
    """
    if not deja:
        return 0, True
    if any("tour" in q for q in deja):
        return len({int(q["tour"]) for q in deja if q.get("tour") is not None}), True
    log(SQL_006_ABSENTE + " (tours comptes par sujet)")
    return len({q.get("sujet") for q in deja if q.get("sujet")}), False


def _doublon(texte: str, connues: list[str]) -> bool:
    return any(_proches(texte, deja) for deja in connues)


def prochaines_questions(config: Config, on_usage=None, log: Logger = print) -> dict:
    """Demande au modele les questions suivantes, et les range.

    Les questions deja posees lui sont donnees pour qu'il ne les repose pas —
    y compris celles passees d'un « je ne sais pas », annotees : sans ca, la
    deuxieme passe redemandait la premiere, ce qui donne l'impression tres
    nette de parler a quelque chose qui n'ecoute pas. Et comme une consigne
    n'est pas une garantie, chaque question rendue est comparee EN PYTHON a
    celles qui existent (`fusion._proches`) : les doublons sont ecartes et
    comptes, pour que l'ecran puisse le dire.

    Rend `{questions, suffisant, reste_a_couvrir, fin, ecartees, tour}` ;
    `fin` vaut « assez de tours » quand c'est le plafond qui a refuse, et pas
    le modele — les deux fins ne se disent pas avec la meme phrase.
    """
    ouvertes = questions_ouvertes(limite=40)
    repondues = questions_repondues(limite=40)
    passees = questions_passees(limite=40)
    deja = ouvertes + repondues + passees
    tours, comptes = _tours_joues(deja, log)
    if tours >= MAX_TOURS:
        return {"questions": [], "suffisant": False, "reste_a_couvrir": [],
                "fin": "assez de tours", "ecartees": 0, "tour": tours}
    tour = tours + 1 if comptes else None

    def ligne_historique(q: dict) -> str:
        texte = f"- {q['texte']}"
        if q.get("reponse"):
            return texte + f"\n  réponse : {q['reponse'][:400]}"
        if q.get("reponse") == "":
            return texte + "\n  (sans réponse — ne pas reposer)"
        return texte
    historique = "\n".join(ligne_historique(q) for q in deja) or "(aucune)"

    profil = _profil.ligne()
    reponse = llm.call(
        config.engine, SYSTEME_QUESTIONS, _profil_pour_le_modele(profil),
        f"=== DEJA POSE ===\n{historique}\n\n"
        f"Pose au plus {QUESTIONS_SCHEMA['properties']['questions']['maxItems']} "
        f"questions nouvelles.",
        QUESTIONS_SCHEMA, config.model, config.api_key, config.oauth_token, on_usage,
    )
    if not isinstance(reponse, dict):
        raise BienvenueError("la préparation des questions n’a rien rendu d’exploitable")

    # LA MEME PROJECTION QUE L'INSERTION : texte, sujet, pourquoi, exemple.
    # `additionalProperties: false` n'est pas applique cote API (voir
    # `adapters/llm`), et le modele a rendu une cle « pourwhy » hors schema :
    # la route ne rend que ce que le schema permet, pas ce que le modele a
    # ecrit. Un `exemple` qui parle du cas de la personne est vide.
    contenu_actuel = profil.get("contenu") or {}
    connues = [str(q.get("texte") or "") for q in deja]
    posees, ecartees = [], 0
    for q in reponse.get("questions") or []:
        q = q if isinstance(q, dict) else {}
        texte = str(q.get("texte") or "").strip()
        if not texte:
            continue
        if _doublon(texte, connues):
            ecartees += 1
            continue
        connues.append(texte)
        exemple = str(q.get("exemple") or "").strip()
        if _exemple_sur_soi(exemple, contenu_actuel):
            exemple = ""
        posees.append({"texte": texte, "sujet": str(q.get("sujet") or "entretien"),
                       "pourquoi": str(q.get("pourquoi") or ""), "exemple": exemple})

    lignes = []
    for q in posees:
        ligne = {"utilisateur": espace.actuel(), "genre": "profil",
                 "texte": q["texte"][:2000], "sujet": q["sujet"][:200]}
        if tour is not None:
            ligne["tour"] = tour
        for cle in ("pourquoi", "exemple"):
            if q.get(cle):
                ligne[cle] = str(q[cle])[:1000]
        lignes.append(ligne)
    if lignes:
        _inserer_questions(lignes, log)
    return {"questions": posees, "suffisant": bool(reponse.get("suffisant")),
            "reste_a_couvrir": reponse.get("reste_a_couvrir") or [],
            "fin": "", "ecartees": ecartees, "tour": tour or 0}


# Ou un ajout est range, dit a la personne : « Chez Nexalis » pour une
# experience connue, le nom du bloc sinon.
LIBELLES_BLOCS = {
    "experience": "Atouts", "projects": "Projets", "chiffres_verifies": "Chiffres vérifiés",
    "atouts": "Atouts", "tech_stack": "Technologies confirmées",
    "certifications": "Certifications", "known_gaps": "Trous connus",
}


def _ou(ajout: dict, contenu: dict) -> str:
    bloc = str(ajout.get("bloc") or "")
    cle = _cle_lisible(str(ajout.get("cle") or ""))
    if bloc == "experience":
        exp = (contenu.get("experience") or {}).get(cle)
        if exp:
            return f"Chez {exp.get('employeur') or cle}"
    return LIBELLES_BLOCS.get(bloc, bloc)


def verser(config: Config, on_usage=None, log: Logger = print) -> dict:
    """Range les reponses non encore versees dans le profil.

    ON PROPOSE, ON VERIFIE, PUIS ON ECRIT. Le modele rend des ajouts cites ;
    `verifier_versement` cherche chaque citation dans la reponse d'ou elle est
    censee venir ; seuls les ajouts qui passent entrent dans le profil. Les
    autres sont rendus a l'appelant pour etre montres — un refus visible vaut
    mieux qu'un refus silencieux.

    Rend `ajoutes` comme une LISTE `{bloc, cle, valeur, citation, ou}` et
    `combien` : c'est la synthese « voila ce que j'ai retenu de toi », faite
    des entrees verifiees, sans phrase inventee. Un compte seul ne disait
    jamais CE qui etait entre.

    `versee_le` N'EST POSE QUE SUR LES QUESTIONS DONT TOUS LES AJOUTS SONT
    PASSES. Marquer versee une reponse dont un ajout a ete refuse fermait la
    carte : le conseil « reformule avec tes mots » n'avait plus aucun geste
    possible. Les autres restent a ranger, et l'ecran rouvre leur carte.

    Les `relances` du modele deviennent des questions ouvertes du tour
    courant, sous le sujet « relance:<repere> » : il ne fait que demander, la
    reponse repassera par cette meme porte.
    """
    en_attente = [q for q in questions_repondues(limite=40, genre=None)
                  if not q.get("versee_le") and str(q.get("reponse") or "").strip()]
    if not en_attente:
        return {"ajoutes": [], "combien": 0, "non_etayes": [], "signale": [],
                "relances": [], "relances_ecartees": 0}

    # UN REPERE COURT PAR REPONSE, ET C'EST LUI QUE LE MODELE CITE. Voir
    # `core/cv/entretien._ajout` : lui faire recopier un uuid de trente-six
    # caracteres produisait des refus sur des citations pourtant exactes.
    reperes = {str(i): q for i, q in enumerate(en_attente, start=1)}
    reponses = {repere: str(q["reponse"]) for repere, q in reperes.items()}
    bloc = "\n\n".join(
        f"[{repere}] QUESTION : {q['texte']}\nREPONSE : {q['reponse']}"
        for repere, q in reperes.items())

    # Les cles que le modele a le droit de nommer : celles qui existent. Le
    # schema est donc construit a chaque appel, pour ce profil-la.
    contenu_actuel = _profil.ligne().get("contenu") or {}
    cles = tuple(sorted((contenu_actuel.get("experience") or {}).keys()))

    propose = llm.call(
        config.engine, SYSTEME_VERSEMENT, _profil_pour_le_modele(),
        f"=== REPONSES A RANGER ===\n{bloc}\n\n"
        f"Les experiences existantes sont : {', '.join(cles) or '(aucune)'}. "
        f"`cle` ne peut designer que l'une d'elles, ou rester vide.",
        schema_versement(cles, tuple(reperes)), config.model, config.api_key,
        config.oauth_token, on_usage,
    )
    if not isinstance(propose, dict):
        raise BienvenueError("le rangement des réponses n’a rien rendu d’exploitable")

    non_etayes = verifier_versement(propose, reponses)
    gardes = etayes(propose, reponses)

    ligne = _profil.ligne()
    contenu = dict(ligne.get("contenu") or {})
    for ajout in gardes:
        contenu = _poser_ajout(contenu, ajout)
    if gardes:
        _profil.enregistrer({"contenu": contenu})

    # Le refus dit quelle question rouvrir : son identifiant, son texte et la
    # reponse telle qu'elle a ete donnee, pour la preremplir. `a_corriger`
    # distingue « cette phrase n'est pas dans ta reponse » (un geste possible)
    # d'une citation trop courte (un simple avis).
    for refus in non_etayes:
        q = reperes.get(refus.get("repere") or "")
        if q:
            refus.update({"question": str(q["id"]), "texte": q["texte"],
                          "reponse": str(q["reponse"])})
        refus["a_corriger"] = bool(q) and "pas dans ta réponse" in refus["motif"]
    # SEUL UN REFUS QUI LAISSE UN GESTE GARDE LA QUESTION A RANGER. Un refus
    # « citation trop courte » est un avis : aucune carte ne se rouvre. Le
    # compter ici laissait la question « a ranger » sans issue — chaque clic
    # sur « Ranger » la renvoyait au modele (un appel paye par clic), qui
    # rendait le meme avis, et les ajouts deja passes se reproposaient.
    a_reprendre = {refus["question"] for refus in non_etayes if refus.get("a_corriger")}

    # Les questions sont marquees versees meme quand rien n'a ete retenu : la
    # reponse a bien ete traitee, et la reposer ne donnerait pas mieux. SAUF
    # celles dont un ajout a ete refuse : elles restent a corriger.
    versees = [str(q["id"]) for q in en_attente if str(q["id"]) not in a_reprendre]
    if versees:
        espace.base().table("question").update({"versee_le": _maintenant()}).in_(
            "id", versees).execute()

    relances, relances_ecartees = _ranger_les_relances(
        propose.get("relances") or [], reperes, log)

    return {"ajoutes": [{"bloc": a.get("bloc"), "cle": a.get("cle") or "",
                         "valeur": a.get("valeur"), "citation": a.get("citation"),
                         "ou": _ou(a, contenu)} for a in gardes],
            "combien": len(gardes), "non_etayes": non_etayes,
            "signale": propose.get("signale") or [], "relances": relances,
            "relances_ecartees": relances_ecartees}


def _ranger_les_relances(brutes: list, reperes: dict,
                         log: Logger = print) -> tuple[list[dict], int]:
    """Les relances deviennent des questions ouvertes du tour courant.

    Meme dedoublonnage que les questions du modele : une relance qui repose
    une question deja en base n'est pas gardee — SAUF CONTRE LA QUESTION
    QU'ELLE RELANCE. Une relance reprend par construction les mots de la
    reponse floue qu'elle precise (« Quel resultat chiffre a eu ton role chez
    Nexalis ? » apres « Quel etait ton role chez Nexalis ? ») : comparee a
    son origine, elle etait un doublon a 100 % et partait sans etre dite,
    exactement dans le cas pour lequel les relances existent. Rend les
    relances gardees et le nombre d'ecartees, pour que l'ecran le dise.

    Sans 006, pas de tour : la relance est ouverte quand meme, c'est le
    comptage qui retombe.
    """
    if not brutes:
        return [], 0
    deja = (questions_ouvertes(limite=40) + questions_repondues(limite=40)
            + questions_passees(limite=40))
    tours, comptes = _tours_joues(deja, log)
    tour = max(tours, 1) if comptes else None
    connues = [str(q.get("texte") or "") for q in deja]
    gardees, ecartees = [], 0
    for r in brutes:
        texte = str((r or {}).get("texte") or "").strip()
        repere = str((r or {}).get("repere") or "")
        if len(texte) < 8 or repere not in reperes:
            continue
        origine = str(reperes[repere].get("texte") or "")
        if _doublon(texte, [t for t in connues if t != origine]):
            ecartees += 1
            continue
        connues.append(texte)
        ouvrir_questions([{"texte": texte, "pourquoi": (r or {}).get("pourquoi")}],
                         sujet=f"relance:{repere}", tour=tour, log=log)
        gardees.append({"texte": texte, "pourquoi": str((r or {}).get("pourquoi") or ""),
                        "repere": repere, "question": str(reperes[repere]["id"])})
    return gardees, ecartees


def _poser_ajout(contenu: dict, ajout: dict) -> dict:
    """Range un ajout verifie dans son bloc. Ne remplace jamais, ajoute."""
    bloc = str(ajout.get("bloc") or "")
    valeur = str(ajout.get("valeur") or "").strip()
    cle = _cle_lisible(str(ajout.get("cle") or ""))
    if not valeur:
        return contenu

    if bloc == "experience":
        experiences = dict(contenu.get("experience") or {})
        # ON NE CREE JAMAIS UNE EXPERIENCE ICI. Une cle inconnue voulait dire
        # « range ca chez un employeur qui n'existe pas » — c'est arrive, et le
        # profil a fini avec trois employeurs pour une seule experience. La
        # realisation est vraie et citee : on ne la jette pas, on la range dans
        # `atouts`, ou elle ne pretend appartenir a personne.
        if cle and cle in experiences:
            cible = dict(experiences[cle])
            cible["realisations"] = _sans_doublon(
                list(cible.get("realisations") or []) + [valeur])
            cible["source"] = "entretien"
            experiences[cle] = cible
            contenu["experience"] = experiences
            return contenu
        contenu["atouts"] = _sans_doublon(list(contenu.get("atouts") or []) + [valeur])
        return contenu

    if bloc == "tech_stack":
        pile = dict(contenu.get("tech_stack") or {})
        pile["confirmees"] = _sans_doublon(list(pile.get("confirmees") or []) + [valeur])
        contenu["tech_stack"] = pile
        return contenu

    if bloc == "certifications":
        certifs = dict(contenu.get("certifications") or {})
        certifs["obtenues"] = _sans_doublon(list(certifs.get("obtenues") or []) + [valeur])
        contenu["certifications"] = certifs
        return contenu

    if bloc == "projects":
        projets = list(contenu.get("projects") or [])
        # Le meme critere que `_sans_doublon` sur les listes plates : sans lui,
        # `projects` etait le seul bloc a recevoir un doublon a chaque
        # rangement d'une reponse deja rangee.
        if any(str(p.get("quoi") or "").strip().lower() == valeur.lower() for p in projets):
            return contenu
        contenu["projects"] = projets + [{"nom": ajout.get("cle") or valeur[:40], "quoi": valeur}]
        return contenu

    # Les blocs qui sont des listes plates.
    contenu[bloc] = _sans_doublon(list(contenu.get(bloc) or []) + [valeur])
    return contenu


# ------------------------------------------------------------------- 5. la cible


def poser_cible(champs: dict) -> None:
    """La cible de carriere, et les criteres qui la mesurent.

    LES POIDS TOTALISENT 100, ET LA BASE LE VERIFIE. Sans ca, deux utilisateurs
    ont des notes de trajectoire qui ne se comparent pas — un 70 chez l'un ne
    vaut pas un 70 chez l'autre, et le classement des offres ne veut plus rien
    dire. La contrainte vit dans le code ET dans le schema : une donnee qui
    n'est vraie que si l'application y pense n'est pas une donnee vraie.
    """
    from cvgen.core.cv.cible import DEFAUT, Cible, Critere

    role = str(champs.get("role") or "").strip()
    if not role:
        raise BienvenueError("dis quel poste tu vises : c’est lui qui note les offres")
    horizon = str(champs.get("horizon") or "deux ans").strip()

    criteres = champs.get("criteres")
    if criteres:
        try:
            objet = Cible(
                role=role, horizon=horizon,
                criteres=tuple(Critere(c["cle"], int(c["poids"]), c["quoi"],
                                       c.get("consigne", ""))
                               for c in criteres),
                condition_plafond=str(champs.get("condition_plafond") or ""),
                libelle_plafond=str(champs.get("libelle_plafond") or ""),
                plafond=int(champs.get("plafond") or 100),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise BienvenueError(str(exc)) from exc
    else:
        # Sans criteres explicites, on reprend ceux du defaut en changeant le
        # role vise. C'est honnete : ce sont des axes generiques de progression,
        # pas la trajectoire d'une personne en particulier.
        objet = Cible(role=role, horizon=horizon, criteres=DEFAUT.criteres,
                      condition_plafond=DEFAUT.condition_plafond,
                      libelle_plafond=DEFAUT.libelle_plafond, plafond=DEFAUT.plafond)

    donnees = {
        "role": objet.role, "horizon": objet.horizon,
        "criteres": [{"cle": c.cle, "poids": c.poids, "quoi": c.quoi,
                      "consigne": c.consigne} for c in objet.criteres],
        "condition_plafond": objet.condition_plafond,
        "libelle_plafond": objet.libelle_plafond,
        "plafond": objet.plafond,
    }

    ligne = _profil.ligne()
    contenu = dict(ligne.get("contenu") or {})
    veille = dict(contenu.get("veille") or {})
    titres = [str(t).strip() for t in (champs.get("titres") or []) if str(t).strip()]
    if titres:
        veille["titres_recherches"] = titres[:10]
    lieu = str(champs.get("lieu") or "").strip()
    if lieu:
        veille["lieux_acceptes"] = [lieu]
    if veille:
        contenu["veille"] = veille

    _profil.enregistrer({"cible": donnees, "contenu": contenu})
    # Depuis Profil, un compte fini reprend sa cible sans que la date de fin
    # du parcours ne soit reecrite.
    if not ligne.get("bienvenue_finie_le"):
        avancer("fini")


def cible_actuelle() -> dict:
    """La cible telle que l'ecran l'affiche : celle de la personne, ou le defaut.

    `defaut` dit a l'ecran que rien n'a encore ete choisi — les criteres
    affiches sont alors ceux du bareme generique, et il vaut mieux le dire que
    de les faire passer pour un choix.
    """
    from cvgen.core.cv.cible import DEFAUT, Cible

    ligne = _profil.ligne()
    objet = Cible.depuis(ligne.get("cible"))
    rendu = objet.en_dict()
    if objet is DEFAUT:
        rendu["defaut"] = True
    # Les intitules et le lieu de la veille vont avec la cible : c'est le meme
    # formulaire qui les pose, et le meme ecran qui les reprend.
    veille = (ligne.get("contenu") or {}).get("veille") or {}
    rendu["titres"] = [str(t) for t in (veille.get("titres_recherches") or [])]
    lieux = veille.get("lieux_acceptes") or []
    rendu["lieu"] = str(lieux[0]) if lieux else ""
    return rendu
