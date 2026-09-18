"""La regle d'architecture, verifiee plutot que documentee.

`core/` est le metier pur : il doit rester testable sans base ni disque, executable
dans un conteneur, et reutilisable pour plusieurs utilisateurs. Un seul import de trop
suffit a le reperdre — un module qui lit un chemin derive de `__file__` refait du
repertoire d'installation la frontiere de tenant, ce qui etait exactement le blocage
de la version precedente.

Ce test est ce qui empeche la structure de se re-melanger dans six mois.
"""
import ast
import sys
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

CORE = RACINE / "cvgen" / "core"

# Couches que le noyau ne doit jamais connaitre.
COUCHES_INTERDITES = {
    # `app` et `settings` manquaient — et c'est precisement par la que le noyau
    # allait chercher le profil d'un utilisateur unique.
    "app", "settings",
    "adapters", "web", "worker", "server", "webui", "config", "llm", "mailer",
    "obsidian", "scout", "pipeline", "sources", "connectors", "review", "ingest",
}

# Modules d'entree-sortie. Le noyau recoit des donnees et rend des donnees ; il ne va
# pas les chercher lui-meme.
#
# `pathlib` est volontairement absent de cette liste, et c'est un arbitrage assume
# plutot qu'un oubli. fpdf2 2.8 n'accepte qu'un *chemin* pour `add_font` : ni octets,
# ni objet fichier — verifie contre l'API. Le noyau recoit donc des chemins deja
# resolus par `adapters/fonts.py`. Ce que la regle protege reellement reste intact :
# le noyau ne decide pas ou vivent les ressources, ne lit ni configuration ni
# environnement, et ne fait pas de reseau. Recevoir un chemin qu'on vous tend n'est
# pas aller le chercher.
STDLIB_INTERDITE = {
    "os", "urllib", "socket", "subprocess", "shutil", "tempfile",
    "sqlite3", "http", "smtplib", "requests", "httpx", "anthropic",
}

APPELS_INTERDITS = {"open"}


def modules_du_noyau():
    return sorted(p for p in CORE.rglob("*.py") if "__pycache__" not in p.parts)


class NoyauPur(unittest.TestCase):
    def test_le_noyau_existe(self):
        self.assertTrue(modules_du_noyau(), "cvgen/core/ est vide")

    def test_aucun_import_des_couches_externes(self):
        for chemin in modules_du_noyau():
            arbre = ast.parse(chemin.read_text(encoding="utf-8"), str(chemin))
            for noeud in ast.walk(arbre):
                noms = []
                if isinstance(noeud, ast.Import):
                    noms = [a.name for a in noeud.names]
                elif isinstance(noeud, ast.ImportFrom):
                    # `from .rules import x` est interne au noyau : level>0 sans module
                    # nomme, ou module deja sous core/.
                    noms = [noeud.module or ""]
                for nom in noms:
                    # ON REGARDE TOUS LES SEGMENTS, PAS SEULEMENT LE PREMIER.
                    # `from cvgen.app import profile` passait : sa racine est
                    # « cvgen », qui n'est evidemment pas dans la liste. Le noyau
                    # est donc reste des mois avec un import paresseux vers app/,
                    # au seul endroit qui rendait le multi-locataire impossible.
                    segments = set(nom.split("."))
                    interdits = segments & COUCHES_INTERDITES
                    with self.subTest(module=chemin.name, importe=nom):
                        self.assertEqual(
                            interdits, set(),
                            f"{chemin.name} importe '{nom}' : le noyau ne doit rien "
                            f"savoir des couches externes",
                        )

    def test_aucune_entree_sortie(self):
        for chemin in modules_du_noyau():
            arbre = ast.parse(chemin.read_text(encoding="utf-8"), str(chemin))
            for noeud in ast.walk(arbre):
                if isinstance(noeud, (ast.Import, ast.ImportFrom)):
                    noms = ([a.name for a in noeud.names] if isinstance(noeud, ast.Import)
                            else [noeud.module or ""])
                    for nom in noms:
                        with self.subTest(module=chemin.name, importe=nom):
                            self.assertNotIn(
                                nom.split(".")[0], STDLIB_INTERDITE,
                                f"{chemin.name} importe '{nom}' : le noyau ne fait "
                                f"aucune entree-sortie",
                            )
                if isinstance(noeud, ast.Call) and isinstance(noeud.func, ast.Name):
                    with self.subTest(module=chemin.name, appel=noeud.func.id):
                        self.assertNotIn(noeud.func.id, APPELS_INTERDITS,
                                         f"{chemin.name} appelle {noeud.func.id}()")

    def test_le_noyau_s_importe_seul(self):
        """Import a froid, sans que le reste du paquet soit charge : c'est la preuve
        qu'il n'a pas de dependance cachee vers la configuration globale."""
        import subprocess

        r = subprocess.run(
            [sys.executable, "-c",
             "import sys; sys.path.insert(0, r'%s'); from cvgen.core import rules; "
             "print(len(rules.SCOPES))" % RACINE],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(r.returncode, 0, r.stderr)




class ModeleDeConfiguration(unittest.TestCase):
    """`.env.example` est un fichier partage, `.env` ne l'est pas. Une valeur reelle
    posee dans le modele part avec le depot. Le cas s'est produit : des identifiants
    France Travail y ont sejourne, et rien dans le `.gitignore` ne les protegeait."""

    MODELE = RACINE / ".env.example"
    # Ce qui a le droit d'avoir une valeur : des reglages, jamais un secret ni une
    # donnee personnelle.
    AUTORISEES = {"CVGEN_ENGINE", "CVGEN_MODEL", "CVGEN_PORT", "CVGEN_MAIL",
                  "SMTP_HOST", "SMTP_PORT",
                  # Le plafond mensuel : un reglage, pas un secret.
                  "QANDI_GENERATIONS_PAR_MOIS",
                  # L'adresse publique du site : un reglage aussi, et elle est
                  # publique par definition. Le contact, lui, n'y est pas : une
                  # adresse courriel est une donnee personnelle.
                  "QANDI_URL"}

    def test_aucune_valeur_non_autorisee(self):
        if not self.MODELE.exists():
            self.skipTest(".env.example absent")
        for ligne in self.MODELE.read_text(encoding="utf-8").splitlines():
            m = __import__("re").match(r"^([A-Z_]+)=(.*)$", ligne.strip())
            if not m:
                continue
            cle, valeur = m.group(1), m.group(2).strip()
            if valeur and cle not in self.AUTORISEES:
                self.fail(f"{cle} porte une valeur dans .env.example : "
                          f"les secrets et donnees personnelles vont dans .env")

    def test_env_reel_ignore_par_git(self):
        ignore = (RACINE / ".gitignore")
        if not ignore.exists():
            self.skipTest(".gitignore absent")
        lignes = {l.strip() for l in ignore.read_text(encoding="utf-8").splitlines()}
        self.assertIn(".env", lignes, ".env doit rester hors du depot")

if __name__ == "__main__":
    unittest.main()
