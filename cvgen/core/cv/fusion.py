"""Fusionner plusieurs lectures de CV en une seule proposition.

DIX CV DISENT LA MEME CHOSE DIX FOIS, ET PAS TOUT A FAIT PAREIL. Une personne
qui candidate depuis deux ans a dix versions de son CV : la meme experience y
est ecrite dix fois, avec dix formulations, et le meme trou y produit dix
questions differentes. Les lire un par un donne donc :

    - dix fois « Assistant chef de projet — Concilium », en dix nuances ;
    - dix questions qui demandent la meme chose avec d'autres mots ;
    - et, pour la personne, l'impression tres nette de parler a quelque chose
      qui n'a rien retenu du CV precedent.

Ce module fait le rapprochement AVANT que le modele ne reprenne la parole. Trois
consequences, et la troisieme est la vraie :

    1. une experience vue dans huit CV sur dix n'est plus huit lignes, c'est une
       ligne — avec ses huit sources ;
    2. les formulations se cumulent au lieu de se remplacer : c'est un reservoir
       de tournures deja utilisees, exactement ce que le corpus apporte ;
    3. **une information confirmee par plusieurs documents vaut plus qu'une
       information vue une fois.** Le compte de sources est garde, il n'est pas
       decoratif : c'est un signal que rien d'autre ne donne.

PUR : aucun appel modele, aucune lecture de fichier. On rapproche des chaines,
et on le fait avec une regle qu'on peut lire et tester.
"""
from __future__ import annotations

from cvgen.core.text import pour_comparer

# Deux questions se ressemblent quand elles partagent cette part de leurs mots
# utiles. 0,6 est un arbitrage : au-dessus on garde des doublons evidents, en
# dessous on fusionne « quelle techno chez X » et « quelle techno chez Y ».
PROXIMITE = 0.6

# Mots qui ne portent aucun sens distinctif dans une question de CV. Sans cette
# liste, « quelle est la duree de ton stage » et « quelle est la taille de ton
# equipe » partagent quatre mots sur six et passent pour la meme question.
VIDES = {
    "le", "la", "les", "un", "une", "des", "du", "de", "d", "et", "ou", "a", "au",
    "aux", "en", "dans", "sur", "pour", "par", "avec", "sans", "que", "qui", "quoi",
    "quel", "quelle", "quels", "quelles", "est", "es", "sont", "as", "ai", "avez",
    "ton", "ta", "tes", "votre", "vos", "son", "sa", "ses", "ce", "cette", "ces",
    "tu", "vous", "il", "elle", "on", "je", "combien", "comment", "pourquoi",
    "peux", "peut", "pouvez", "quelle", "etait", "ete", "plus", "moins", "y",
}


def _cle(*morceaux: str) -> str:
    """La cle de rapprochement de deux elements. Vide = pas rapprochable."""
    return "|".join(pour_comparer(m) for m in morceaux if m)


def _mots(texte: str) -> set[str]:
    bruts = pour_comparer_mots(texte)
    return {m for m in bruts if m not in VIDES and len(m) > 2}


def pour_comparer_mots(texte: str) -> list[str]:
    """Les mots d'un texte, reduits comme `pour_comparer` reduit une chaine."""
    sortie, courant = [], []
    for caractere in str(texte or ""):
        if caractere.isalnum():
            courant.append(caractere)
        elif courant:
            sortie.append(pour_comparer("".join(courant)))
            courant = []
    if courant:
        sortie.append(pour_comparer("".join(courant)))
    return [m for m in sortie if m]


def _proches(a: str, b: str) -> bool:
    ma, mb = _mots(a), _mots(b)
    if not ma or not mb:
        return False
    commun = len(ma & mb)
    return commun / min(len(ma), len(mb)) >= PROXIMITE


def meme_experience(a: dict, b: dict) -> bool:
    """Deux lignes de CV designent-elles le meme poste ?

    LES DEUX CONDITIONS SONT SEPAREES, ET C'EST TOUT L'INTERET. Rapprocher sur
    la concatenation employeur+intitule ferait fusionner « Acme — Data Analyst »
    et « Globex — Data Analyst » : deux mots communs sur trois, au-dessus du
    seuil, deux employeurs qui n'en font plus qu'un.

    L'employeur accepte la containment parce que les CV l'ecrivent court ou long
    selon la place : « Freelance » et « Consultant Freelance » sont le meme, ce
    qui s'est produit sur trois vrais documents.
    """
    ea, eb = _mots(a.get("employeur") or ""), _mots(b.get("employeur") or "")
    if not ea or not eb:
        return False
    if not (ea <= eb or eb <= ea or _proches(str(a.get("employeur")), str(b.get("employeur")))):
        return False
    ia, ib = str(a.get("intitule") or ""), str(b.get("intitule") or "")
    if not _mots(ia) or not _mots(ib):
        # Sans intitule des deux cotes, l'employeur seul ne suffit pas a
        # affirmer que c'est le meme poste : on prefere deux lignes a une
        # fusion fausse.
        return _mots(ia) == _mots(ib)
    return _proches(ia, ib)


def dedoublonner_questions(questions: list[str]) -> list[str]:
    """Garde une question par sujet, la plus precise.

    C'EST LE POINT DE DEPART DE TOUT LE MODULE. Dix CV produisent dix fois
    « Quelle etait la duree de ta mission chez Concilium ? », ecrit dix facons.
    Un dedoublonnage exact n'en retire aucune : les 97 questions heritees de la
    base sont 96 formulations distinctes.

    On compare les mots porteurs, sans la ponctuation, la casse, les accents ni
    les mots-outils. Et on garde la formulation la PLUS LONGUE de chaque groupe :
    entre « Combien de temps chez Concilium ? » et « Quelle etait la duree exacte
    de ta mission chez Concilium, en mois ? », la seconde appelle une meilleure
    reponse.
    """
    gardees: list[str] = []
    for brute in questions:
        question = str(brute or "").strip()
        if len(question) < 8:
            continue
        for i, deja in enumerate(gardees):
            if _proches(question, deja):
                if len(question) > len(deja):
                    gardees[i] = question
                break
        else:
            gardees.append(question)
    return gardees


def _fusionner_listes(existant: list, ajout: list) -> list:
    """Concatene sans doublon, en gardant l'ordre d'apparition."""
    vus = {pour_comparer(str(x)) for x in existant}
    sortie = list(existant)
    for element in ajout:
        cle = pour_comparer(str(element))
        if cle and cle not in vus:
            vus.add(cle)
            sortie.append(element)
    return sortie


def _fusionner_experience(cible: dict, source: dict, fichier: str) -> dict:
    """Une meme experience vue deux fois : on cumule, on ne remplace pas."""
    fusion = dict(cible)
    # Les dates les plus precises gagnent : « mars 2024 » bat « 2024 ».
    for champ in ("debut", "fin", "lieu", "intitule"):
        neuf, vieux = str(source.get(champ) or ""), str(fusion.get(champ) or "")
        if len(neuf) > len(vieux):
            fusion[champ] = neuf
    fusion["realisations"] = _fusionner_listes(
        fusion.get("realisations") or [], source.get("realisations") or [])
    fusion["technologies"] = _fusionner_listes(
        fusion.get("technologies") or [], source.get("technologies") or [])
    fusion["sources"] = _fusionner_listes(fusion.get("sources") or [], [fichier])
    return fusion


def fusionner(lectures: list[dict]) -> dict:
    """Rapproche plusieurs propositions de depot en une seule.

    `lectures` est une liste de `{"fichier": ..., "propose": {...}}`, la plus
    ancienne d'abord. L'ordre compte : a information egale, c'est la premiere
    formulation qui reste, et les suivantes s'ajoutent autour.
    """
    fusion: dict = {
        "identite": {}, "experiences": [], "projets": [], "formation": [],
        "langues": [], "certifications": [], "technologies": {"citees": []},
        "chiffres": [], "a_confirmer": [], "illisible": [], "non_etaye": [],
        "fichiers": [],
    }
    index_projet: dict[str, int] = {}
    questions: list[str] = []

    for lecture in lectures:
        propose = lecture.get("propose") or {}
        fichier = str(lecture.get("fichier") or "")
        if not isinstance(propose, dict):
            continue
        fusion["fichiers"].append(fichier)

        # L'identite : on complete les trous, on n'ecrase pas ce qui est deja la.
        for cle, valeur in (propose.get("identite") or {}).items():
            if valeur and not fusion["identite"].get(cle):
                fusion["identite"][cle] = valeur

        for exp in propose.get("experiences") or []:
            if not isinstance(exp, dict):
                continue
            if not _cle(str(exp.get("employeur") or ""), str(exp.get("intitule") or "")):
                continue
            # Comparaison a toutes les experiences deja retenues, pas une
            # recherche par cle : la cle exacte separait « Freelance » et
            # « Consultant Freelance ». Le cout est quadratique sur douze
            # elements au maximum — c'est-a-dire nul.
            trouve = next((i for i, deja in enumerate(fusion["experiences"])
                           if meme_experience(deja, exp)), None)
            if trouve is not None:
                fusion["experiences"][trouve] = _fusionner_experience(
                    fusion["experiences"][trouve], exp, fichier)
            else:
                fusion["experiences"].append({**exp, "sources": [fichier]})

        for projet in propose.get("projets") or []:
            if not isinstance(projet, dict):
                continue
            cle = _cle(str(projet.get("nom") or ""))
            if not cle:
                continue
            if cle in index_projet:
                i = index_projet[cle]
                fusion["projets"][i]["technologies"] = _fusionner_listes(
                    fusion["projets"][i].get("technologies") or [],
                    projet.get("technologies") or [])
                fusion["projets"][i]["sources"] = _fusionner_listes(
                    fusion["projets"][i].get("sources") or [], [fichier])
            else:
                index_projet[cle] = len(fusion["projets"])
                fusion["projets"].append({**projet, "sources": [fichier]})

        for champ in ("formation", "langues", "certifications", "chiffres"):
            fusion[champ] = _fusionner_listes(fusion[champ], propose.get(champ) or [])

        fusion["technologies"]["citees"] = _fusionner_listes(
            fusion["technologies"]["citees"],
            (propose.get("technologies") or {}).get("citees") or [])

        questions += [str(q) for q in (propose.get("a_confirmer") or [])]
        fusion["illisible"] = _fusionner_listes(
            fusion["illisible"], propose.get("illisible") or [])
        fusion["non_etaye"] = _fusionner_listes(
            fusion["non_etaye"], propose.get("non_etaye") or [])

    fusion["a_confirmer"] = dedoublonner_questions(questions)
    fusion["questions_avant_fusion"] = len(questions)
    return fusion
