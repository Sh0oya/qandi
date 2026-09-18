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

from cvgen.adapters import llm
from cvgen.app import depot as _depot
from cvgen.app import espace
from cvgen.app import profile as _profil
from cvgen.core.cv.entretien import (QUESTIONS_SCHEMA, etayes, schema_versement,
                                     verifier_versement)
from cvgen.settings import Config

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


def ouvrir_questions(textes: list[str], sujet: str = "") -> int:
    """Range des questions ouvertes dans leur table. Rend le nombre ecrit."""
    lignes = []
    for texte in textes:
        propre = str(texte or "").strip()
        if len(propre) < 8:
            continue
        lignes.append({"utilisateur": espace.actuel(), "genre": "profil",
                       "texte": propre[:2000], "sujet": sujet or None})
    if not lignes:
        return 0
    espace.base().table("question").insert(lignes).execute()
    return len(lignes)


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
    """
    requete = espace.base().table("question").select(
        "id, texte, sujet, genre, candidature, cree_le").is_("reponse", "null")
    if genre:
        requete = requete.eq("genre", genre)
    lignes = requete.order("cree_le", desc=False).limit(limite).execute().data
    return [dict(l) for l in (lignes or [])]


def questions_par_genre(limite_par_genre: int = 12) -> list[dict]:
    """Les questions ouvertes, rangees par genre, pour l'ecran de profil."""
    groupes = []
    for genre, (titre, mot) in GENRES.items():
        ouvertes = questions_ouvertes(limite=limite_par_genre, genre=genre)
        if ouvertes:
            groupes.append({"genre": genre, "titre": titre, "mot": mot,
                            "questions": ouvertes})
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
    return [{"genre": "profil", "titre": titre, "mot": mot, "questions": ouvertes}]


def combien_ouvertes() -> int:
    try:
        return espace.base().table("question").select(
            "id", count="exact").is_("reponse", "null").execute().count or 0
    except Exception:                                          # noqa: BLE001
        return 0


def questions_repondues(limite: int = 40, genre: str | None = "profil") -> list[dict]:
    """`genre=None` rend les reponses de tous les genres.

    LE VERSEMENT LES PREND TOUTES. Une reponse donnee sur une question nee d'une
    offre enrichit le profil exactement autant qu'une autre : c'est la meme
    personne qui parle de la meme experience. Les filtrer par genre ici revenait
    a jeter les deux tiers de ce qu'on venait de demander.
    """
    requete = espace.base().table("question").select(
        "id, texte, reponse, genre, versee_le").not_.is_("reponse", "null")
    if genre:
        requete = requete.eq("genre", genre)
    lignes = requete.order("repondue_le", desc=True).limit(limite).execute().data
    return [dict(l) for l in (lignes or []) if l.get("reponse")]


def repondre(identifiant: str, texte: str) -> None:
    propre = str(texte or "").strip()
    if len(propre) < 3:
        raise BienvenueError("cette réponse est trop courte pour dire quelque chose")
    rendu = espace.base().table("question").update({
        "reponse": propre[:4000], "repondue_le": _maintenant(),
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
contradiction avec le profil, une information qui appelle une question de plus.
C'est utile, ce n'est pas un echec.
"""


def _profil_pour_le_modele() -> str:
    ligne = _profil.ligne()
    contenu = _profil.filtrer(ligne.get("contenu") or {})
    cible = ligne.get("cible")
    morceaux = ["=== PROFIL ACTUEL ===",
                json.dumps(contenu, ensure_ascii=False, indent=1)]
    if cible:
        morceaux += ["", "=== CIBLE ANNONCEE ===",
                     json.dumps(cible, ensure_ascii=False, indent=1)]
    return "\n".join(morceaux)


def prochaines_questions(config: Config, on_usage=None) -> dict:
    """Demande au modele les questions suivantes, et les range.

    Les questions deja posees lui sont donnees pour qu'il ne les repose pas :
    sans ca, la deuxieme passe redemande la premiere, ce qui donne l'impression
    tres nette de parler a quelque chose qui n'ecoute pas.
    """
    deja = questions_ouvertes(limite=40) + questions_repondues(limite=40)
    tours = len({q.get("sujet") for q in deja if q.get("sujet")})
    if tours >= MAX_TOURS:
        return {"questions": [], "suffisant": True,
                "reste_a_couvrir": [], "fin": "assez de tours"}

    historique = "\n".join(
        f"- {q['texte']}" + (f"\n  réponse : {q['reponse'][:400]}" if q.get("reponse") else "")
        for q in deja) or "(aucune)"

    reponse = llm.call(
        config.engine, SYSTEME_QUESTIONS, _profil_pour_le_modele(),
        f"=== DEJA POSE ===\n{historique}\n\n"
        f"Pose au plus {QUESTIONS_SCHEMA['properties']['questions']['maxItems']} "
        f"questions nouvelles.",
        QUESTIONS_SCHEMA, config.model, config.api_key, config.oauth_token, on_usage,
    )
    if not isinstance(reponse, dict):
        raise BienvenueError("la préparation des questions n’a rien rendu d’exploitable")

    posees = [q for q in (reponse.get("questions") or []) if q.get("texte")]
    lignes = [{"utilisateur": espace.actuel(), "genre": "profil",
               "texte": str(q["texte"])[:2000],
               "sujet": str(q.get("sujet") or "entretien")[:200]}
              for q in posees]
    if lignes:
        espace.base().table("question").insert(lignes).execute()
    return {"questions": posees, "suffisant": bool(reponse.get("suffisant")),
            "reste_a_couvrir": reponse.get("reste_a_couvrir") or []}


def verser(config: Config, on_usage=None) -> dict:
    """Range les reponses non encore versees dans le profil.

    ON PROPOSE, ON VERIFIE, PUIS ON ECRIT. Le modele rend des ajouts cites ;
    `verifier_versement` cherche chaque citation dans la reponse d'ou elle est
    censee venir ; seuls les ajouts qui passent entrent dans le profil. Les
    autres sont rendus a l'appelant pour etre montres — un refus visible vaut
    mieux qu'un refus silencieux.
    """
    en_attente = [q for q in questions_repondues(limite=40, genre=None)
                  if not q.get("versee_le") and str(q.get("reponse") or "").strip()]
    if not en_attente:
        return {"ajoutes": 0, "non_etayes": [], "signale": []}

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

    # Les questions sont marquees versees meme quand rien n'a ete retenu : la
    # reponse a bien ete traitee, et la reposer ne donnerait pas mieux.
    espace.base().table("question").update({"versee_le": _maintenant()}).in_(
        "id", [str(q["id"]) for q in en_attente]).execute()

    return {"ajoutes": len(gardes), "non_etayes": non_etayes,
            "signale": propose.get("signale") or []}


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
        contenu["projects"] = list(contenu.get("projects") or []) + [
            {"nom": ajout.get("cle") or valeur[:40], "quoi": valeur}]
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
