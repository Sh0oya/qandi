"""Garde-fous de contenu : des donnees, plus des constantes de module.

Avant, ces regles etaient ~260 lignes de listes noires codees en dur dans `schema.py`,
qui encodaient la biographie d'une personne. C'etait le principal obstacle au
multi-tenant : deux utilisateurs auraient partage les interdits du premier.

Le point de bascule tient en une observation : **le profil declarait deja ces regles**,
en langage naturel, et les constantes Python en etaient un doublon maintenu a la main.
`education.faux_a_ne_jamais_affirmer` est mot pour mot la liste noire des diplomes ;
`certifications.regle` decrit exactement la logique du controle de certifications. On
derive donc les regles du profil au lieu de les redire ailleurs, ce qui supprime la
duplication *et* rend le moteur agnostique de la personne.

Deux choses ne sont pas negociables et sont testees :

1. **Les bornes de mots.** `chine` est un sous-mot de `machine`, `apprenti` de
   `apprentissage`. Un test de sous-chaine brute est faux dans les deux sens : il
   bloquerait toute offre parlant de machine learning, et laisserait passer `chinois`
   qui ne contient pas `chine`.
2. **La recomposition semantique.** Une puce est stockee en `lead` + `text`. Les tester
   isolement laisse passer `lead: e-Enfance / 3018` + `text: administration Salesforce`,
   ou chaque moitie est innocente et l'ensemble ne l'est pas.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterator

# Portees possibles d'une regle, de la plus large a la plus etroite.
PAYLOAD = "tout"        # toute la reponse du modele, justifications comprises
DOCUMENT = "document"   # ce qu'un recruteur lira : CV + lettre
CV = "cv"               # le CV seul
LETTER = "lettre"       # la lettre seule
CERTIFS = "certifications"  # la seule liste des certifications du CV
SCOPES = (PAYLOAD, DOCUMENT, CV, LETTER, CERTIFS)


@dataclass(frozen=True)
class Rule:
    """Un interdit, exprime comme une donnee.

    `kind` gouverne l'interpretation de `target` :

    - `terme`        : sous-chaine simple, comparee sur le texte normalise
    - `mot`          : terme a bornes de mots (le cas courant, et le plus sur)
    - `motif`        : expression reguliere fournie telle quelle
    - `association`  : `target` et `obj` ne doivent pas cohabiter, sauf si `unless`
                       apparait dans la meme unite de sens
    - `qualifiant`   : si `target` apparait, il doit etre suivi de `qualifier`
    """

    kind: str
    target: str
    reason: str
    scope: str = DOCUMENT
    obj: str = ""
    unless: str = ""
    qualifier: str = ""

    def label(self) -> str:
        return f"{self.target} — {self.reason}"


class Violation(ValueError):
    """Une regle enfreinte. Le message doit permettre de localiser la phrase fautive."""


# --------------------------------------------------------------------- normalisation


def fold(text: str) -> str:
    """Minuscules sans accents. 'Hermès' et 'Hermes' doivent se comparer."""
    text = unicodedata.normalize("NFD", str(text or "").lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def has_word(haystack: str, needle: str) -> bool:
    """Bornes de mots, sur du texte deja normalise.

    Les bornes ne sont pas `\\b` : elles excluent lettres et chiffres de part et
    d'autre, ce qui attrape `(Sr.)` ou `Remote-US` la ou `\\b` echouerait sur la
    ponctuation collee.
    """
    needle = needle.strip()
    if not needle:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", haystack) is not None


def _walk(node: Any) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def semantic_fragments(cv: dict, letter: str = "") -> list[str]:
    """Decoupe en unites de sens, pas en chaines brutes.

    On recompose ce qu'un lecteur verrait sur une seule ligne : `lead` et `text` d'une
    puce redeviennent une phrase, un poste redevient 'role chez employeur'. C'est ce
    qui permet a une regle d'association de voir ce que deux champs separes cachent.
    """
    out: list[str] = []
    for experience in cv.get("experiences") or []:
        if not isinstance(experience, dict):
            continue
        entete = " ".join(str(experience.get(k) or "")
                          for k in ("role", "employer", "descriptor"))
        if entete.strip():
            out.append(entete)
        for block in experience.get("blocks") or []:
            if not isinstance(block, dict):
                continue
            heading = str(block.get("heading") or "")
            for bullet in block.get("bullets") or []:
                if isinstance(bullet, dict):
                    ligne = f"{bullet.get('lead') or ''} {bullet.get('text') or ''}"
                else:
                    ligne = str(bullet)
                out.append(f"{entete} {heading} {ligne}")
    for cle in ("headline", "profile", "specialties", "availability"):
        valeur = cv.get(cle)
        if isinstance(valeur, str) and valeur.strip():
            out.append(valeur)
    for cle in ("projects", "education", "skills"):
        for item in cv.get(cle) or []:
            out.append(" ".join(_walk(item)))
    for cle in ("languages", "certifications"):
        out.extend(str(x) for x in (cv.get(cle) or []) if isinstance(x, str))
    if letter:
        out.append(letter)
    return [f for f in out if f.strip()]


# --------------------------------------------------------------------- moteur


def _textes(cv: dict, letter: str, scope: str, payload: dict | None = None) -> list[str]:
    if scope == CERTIFS:
        # Une regle de qualifiant ne vaut que la ou la certification est *declaree*.
        # Sur tout le document, elle exigerait « (en cours) » jusque dans une phrase
        # de la lettre qui dit deja « je prepare », ce qui est un faux positif.
        return [str(c) for c in (cv.get("certifications") or []) if isinstance(c, str)]
    if scope == CV:
        return semantic_fragments(cv, "")
    if scope == LETTER:
        return [letter] if letter else []
    if scope == PAYLOAD and payload is not None:
        # Justifications comprises : le modele ne doit pas nommer un interdit meme
        # pour expliquer qu'il l'a evite.
        return [t for t in _walk(payload) if t.strip()]
    return semantic_fragments(cv, letter)


def check(cv: dict, letter: str, rules: list[Rule],
          payload: dict | None = None) -> list[str]:
    """Rend la liste des violations, vide si tout passe.

    On rend une liste plutot que de lever a la premiere : le prompt de reprise est
    bien plus efficace quand il annonce tout ce qui cloche d'un coup, plutot que de
    faire decouvrir les erreurs une par une sur trois tentatives payantes.
    """
    violations: list[str] = []
    for rule in rules:
        fragments = _textes(cv, letter, rule.scope, payload)
        cible = fold(rule.target)

        if rule.kind == "association":
            # Semantique volontairement differente des autres regles : on rassemble
            # d'abord TOUS les fragments qui citent le sujet, on les joint, puis on
            # cherche l'objet dans ce bloc. Tester fragment par fragment produirait
            # des faux positifs, l'en-tete d'une experience etant recompose devant
            # chacune de ses puces : un client nomme dans l'en-tete se retrouverait
            # colle a une puce sans rapport. Verifie contre 55 traces reelles.
            bloc = " ".join(fold(f) for f in fragments if has_word(fold(f), cible))
            if bloc and has_word(bloc, fold(rule.obj)):
                if not (rule.unless and re.search(rule.unless, bloc, re.I)):
                    violations.append(f"{rule.reason} : « {bloc.strip()[:150]} »")
            continue

        for fragment in fragments:
            brut = fold(fragment)
            touche = False

            if rule.kind == "terme":
                touche = cible in brut
            elif rule.kind == "mot":
                touche = has_word(brut, cible)
            elif rule.kind == "motif":
                touche = re.search(rule.target, brut, re.I) is not None
            elif rule.kind == "qualifiant":
                if cible in brut:
                    touche = fold(rule.qualifier) not in brut

            if touche:
                violations.append(f"{rule.reason} : « {fragment.strip()[:150]} »")
                break                      # une occurrence suffit a signaler la regle
    return violations


# --------------------------------------------------------------------- derivation


def _certification_key(text: str) -> str:
    """Empreinte courte d'une certification, pour comparer des libelles differents.

    'Projet Voltaire, orthographe..., score 649' et 'Projet Voltaire (649/1000)'
    designent la meme chose. On ne garde que les lettres du debut, avant toute
    parenthese, ce qui suffit a les rapprocher sans confondre deux certifications.
    """
    text = str(text or "").split("(")[0]
    return "".join(c for c in fold(text) if c.isalpha())[:14]


def derive(profile: dict) -> list[Rule]:
    """Construit les regles depuis les declarations du profil lui-meme.

    C'est ici que le multi-tenant se joue : rien de ce qui suit ne nomme une personne.
    Chaque regle sort d'une cle que le profil porte deja, et un profil different
    produit mecaniquement d'autres regles.
    """
    rules: list[Rule] = []
    certifications = profile.get("certifications") or {}

    # `education.faux_a_ne_jamais_affirmer` n'est deliberement PAS derive.
    # Ses entrees sont des phrases descriptives — « double diplome Grenoble Ecole de
    # Management » — et non des termes recherchables : les prendre pour des sous-chaines
    # ne matcherait jamais « Double diplome GEM ». Elles servent au modele, via le
    # prompt, ou elles sont exactement a leur place. L'application, elle, exige des
    # termes explicites, declares dans `garde_fous`. Deriver une interdiction d'une
    # prose donnerait l'illusion d'un controle sans le controle.

    # 1. Certifications : jamais inventees, et 'en cours' toujours qualifie.
    #    Ces deux listes-la sont structurellement fiables : ce sont des libelles.
    for prevue in certifications.get("a_planifier_non_obtenues") or []:
        rules.append(Rule(kind="terme", target=str(prevue).split("(")[0].strip(),
                          scope=DOCUMENT,
                          reason=f"certification non obtenue : {prevue}"))
    for encours in certifications.get("en_cours") or []:
        libelle = str(encours).split("(")[0].strip()
        rules.append(Rule(kind="qualifiant", target=libelle, scope=CERTIFS,
                          qualifier="(en cours)",
                          reason=f"« {libelle} » est en cours, la mention doit le dire"))

    # 2. Garde-fous propres au tenant, declares tels quels. C'est la cle qui accueille
    #    ce qu'aucune autre partie du profil ne peut exprimer : sujets a taire,
    #    associations trompeuses, vocabulaire banni.
    for brut in profile.get("garde_fous") or []:
        if not isinstance(brut, dict) or not brut.get("target"):
            continue
        rules.append(Rule(
            kind=str(brut.get("kind") or "mot"),
            target=str(brut["target"]),
            reason=str(brut.get("reason") or "regle du profil"),
            scope=str(brut.get("scope") or DOCUMENT),
            obj=str(brut.get("obj") or ""),
            unless=str(brut.get("unless") or ""),
            qualifier=str(brut.get("qualifier") or ""),
        ))

    return rules


def known_certifications(profile: dict) -> set[str]:
    """Empreintes des certifications que le profil autorise a citer."""
    certifications = profile.get("certifications") or {}
    connues: set[str] = set()
    for cle in ("obtenues", "en_cours"):
        for item in certifications.get(cle) or []:
            empreinte = _certification_key(item)
            if empreinte:
                connues.add(empreinte)
    return connues
