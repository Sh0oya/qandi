"""Un import qui n'existe plus doit tomber au test, pas a l'usage.

CE TEST EXISTE A CAUSE D'UN VRAI DEFAUT. `PROFILE_JSON`, `CORPUS_TXT` et
`OUT_DIR` ont quitte `settings.py` en devenant des fonctions par locataire.
Toutes les references ont ete corrigees — sauf une, `from cvgen.settings import
CORPUS_TXT`, ecrite **a l'interieur** de `cmd_doctor`.

Un import local ne s'evalue qu'a l'appel. Importer le module ne le voit pas, la
suite de tests ne le voit pas, et `python -m cvgen doctor` levait `ImportError`
avant d'afficher sa premiere ligne — c'est-a-dire que la commande censee dire ce
qui ne va pas etait la seule a ne plus fonctionner.

La regle : tout nom importe depuis un module du paquet doit exister dans ce
module, que l'import soit en tete de fichier ou au fond d'une fonction.
"""
import ast
import importlib
import sys
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

PAQUET = RACINE / "cvgen"

# Modules dont l'import a un cout ou un effet de bord au chargement : on verifie
# quand meme leurs noms, mais en important le module cible, pas l'importateur.
IGNORES = {"__pycache__"}


def modules_du_paquet():
    return sorted(p for p in PAQUET.rglob("*.py")
                  if not (set(p.parts) & IGNORES))


class ImportsResolus(unittest.TestCase):
    def test_chaque_nom_importe_existe(self):
        manquants = []
        for chemin in modules_du_paquet():
            arbre = ast.parse(chemin.read_text(encoding="utf-8"), str(chemin))
            for noeud in ast.walk(arbre):
                if not isinstance(noeud, ast.ImportFrom) or not noeud.module:
                    continue
                if not noeud.module.startswith("cvgen"):
                    continue
                if noeud.level:          # import relatif : resolu par le paquet
                    continue
                try:
                    cible = importlib.import_module(noeud.module)
                except ImportError as exc:                     # pragma: no cover
                    manquants.append(f"{chemin.name} : {noeud.module} ({exc})")
                    continue
                for alias in noeud.names:
                    if alias.name == "*":
                        continue
                    if not hasattr(cible, alias.name):
                        manquants.append(
                            f"{chemin.relative_to(RACINE)}:{noeud.lineno} — "
                            f"{noeud.module} n'expose pas « {alias.name} »")
        self.assertEqual(manquants, [], "\n" + "\n".join(manquants))

    def test_chaque_module_s_importe(self):
        """L'import de tete, lui, se verifie en important."""
        for chemin in modules_du_paquet():
            if chemin.name == "__main__.py":
                continue          # son import execute le CLI sous certains lanceurs
            nom = ".".join(chemin.relative_to(RACINE).with_suffix("").parts)
            with self.subTest(module=nom):
                importlib.import_module(nom)


if __name__ == "__main__":
    unittest.main()
