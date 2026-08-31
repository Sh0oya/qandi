"""Ecrire un JSON sans jamais pouvoir le perdre.

Ces garanties vivaient dans `applications.py`, ou elles ont ete ecrites apres un
incident : un octet de travers effacait 105 candidatures en silence. Les
candidatures sont maintenant en base — mais la veille et les propositions de
depot sont toujours des fichiers, et elles meritent exactement les memes
garanties. Les supprimer avec le magasin aurait ete jeter la lecon avec le cas.

Trois choses, chacune payee :

1. **Un fichier illisible leve.** Il ne se lit pas comme vide. Un magasin abime
   etait rattrape et rendu comme « rien », et la premiere ecriture qui suivait
   gravait ce vide par-dessus les donnees. Un fichier qui refuse de s'ouvrir est
   reparable ; un fichier qui s'ouvre vide ne l'est pas.
2. **L'ecriture est atomique.** `write_text` tronque PUIS ecrit : un plantage
   dans cet intervalle laisse un JSON coupe au milieu. On ecrit a cote, on
   remplace d'un coup — `os.replace` est atomique sur Windows comme sur POSIX.
3. **Une copie de la version precedente.** Le remplacement atomique protege de
   la troncature, pas d'une erreur de logique qui ecrirait des donnees fausses.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
from pathlib import Path

SUFFIXE_COPIE = ".precedent"

# Le cycle lire-modifier-ecrire n'est pas atomique, et les routes FastAPI sont
# declarees en `def` : Starlette les execute dans un pool de threads, donc en
# parallele. Un verrou par chemin, parce qu'un verrou global ferait attendre le
# locataire B pendant que A ecrit.
_verrous: dict[str, threading.RLock] = {}
_registre = threading.Lock()


class MagasinIllisible(RuntimeError):
    """Le fichier existe mais ne se lit pas. On refuse de continuer."""


def verrou(chemin: Path) -> threading.RLock:
    cle = str(chemin.resolve() if chemin.is_absolute() else chemin)
    with _registre:
        if cle not in _verrous:
            _verrous[cle] = threading.RLock()
        return _verrous[cle]


def lire(chemin: Path, defaut: dict | list | None = None):
    """Lit un JSON, ou rend `defaut` si le fichier n'existe pas encore.

    L'absence et l'illisibilite ne sont pas la meme chose : la premiere est un
    debut normal, la seconde est un incident.
    """
    if not chemin.exists():
        return {} if defaut is None else defaut
    try:
        brut = chemin.read_text(encoding="utf-8")
    except OSError as exc:
        raise MagasinIllisible(f"{chemin} est illisible : {exc}") from exc
    try:
        return json.loads(brut)
    except json.JSONDecodeError as exc:
        raise MagasinIllisible(
            f"{chemin} n'est pas un JSON valide (ligne {exc.lineno}). "
            f"Une copie de la version precedente existe peut-etre sous "
            f"{chemin.name}{SUFFIXE_COPIE}. Rien n'a ete ecrit."
        ) from exc


def ecrire(chemin: Path, donnees: dict | list) -> None:
    charge = json.dumps(donnees, ensure_ascii=False, indent=1)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with verrou(chemin):
        if chemin.exists():
            try:
                shutil.copy2(chemin, chemin.with_name(chemin.name + SUFFIXE_COPIE))
            except OSError:
                pass          # une copie ratee ne doit pas empecher l'ecriture
        provisoire = chemin.with_name(chemin.name + ".en-cours")
        provisoire.write_text(charge, encoding="utf-8")
        os.replace(provisoire, chemin)
