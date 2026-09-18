"""Un gabarit ne doit pas utiliser une classe que sa page ne peut pas voir.

CE TEST EXISTE A CAUSE D'UN VRAI DEFAUT. `.panneau__corps` — la marge interieure
d'un panneau — etait definie dans le <style> local de reglages.html. La page Profil
reutilisait `.panneau`, heritait donc d'un corps SANS marge, et son texte collait
aux bords. Rien dans le code ne le signalait : la classe existait, simplement pas
la ou on la lisait.

La regle est donc : toute classe posee dans un gabarit doit etre definie soit dans
les feuilles communes, soit dans le <style> de ce gabarit-la. Une primitive qui
sert a deux pages appartient a la feuille commune.
"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

WEB = Path(__file__).resolve().parent.parent / "cvgen" / "web"
GABARITS = WEB / "templates"
FEUILLES = WEB / "static"

# Classes posees par le JavaScript ou par un gabarit parent, jamais ecrites dans
# un attribut class= : elles n'ont pas a etre trouvees par ce test.
POSEES_AILLEURS = {
    "carte--posee", "carte--vol", "carte--fantome", "colonne--visee",
    "surgit", "retour", "retour--echec", "retour__point", "panne", "panne__point",
    "menu__panneau", "indetermine",
    # La visite guidee et le parcours de bienvenue construisent leurs blocs en
    # JavaScript : leurs classes sont dans la feuille, jamais dans un class=.
    "visite", "visite__voile", "visite__haut", "visite__compte", "visite__croix",
    "visite__titre", "visite__mot", "visite__bas", "visite__passer", "visite__cible",
    "repondue", "repondue__q", "repondue__r",
    "avis", "avis--ok", "avis--refus", "avis--note", "avis__corps",
    "avis__titre", "avis__fermer",
}


def _classes_utilisees(source: str) -> set[str]:
    """Les classes ecrites en dur dans un attribut class=.

    On ignore tout attribut contenant une expression Jinja : sa valeur depend des
    donnees, et le test ne peut pas la connaitre sans rendre le gabarit.
    """
    trouvees: set[str] = set()
    for valeur in re.findall(r'class="([^"]*)"', source):
        if "{{" in valeur or "{%" in valeur:
            # On garde quand meme les morceaux litteraux autour de l'expression.
            valeur = re.sub(r"\{\{.*?\}\}|\{%.*?%\}", " ", valeur)
        # « pastille-etape--{{ teinte }} » laisse « pastille-etape-- » une fois
        # l'expression retiree : un fragment, pas une classe.
        trouvees.update(m for m in valeur.split() if m and not m.endswith("-"))
    return trouvees


def _classes_definies(css: str) -> set[str]:
    """Toute classe qui apparait dans un selecteur, meme composee."""
    return set(re.findall(r"\.([A-Za-z_][\w-]*)", css))


class Vocabulaire(unittest.TestCase):
    def setUp(self):
        self.commun = set()
        for feuille in sorted(FEUILLES.glob("*.css")):
            self.commun |= _classes_definies(feuille.read_text(encoding="utf-8"))

    def test_aucune_classe_n_est_invisible_depuis_sa_page(self):
        manquantes: dict[str, set[str]] = {}
        for gabarit in sorted(GABARITS.glob("*.html")):
            source = gabarit.read_text(encoding="utf-8")
            locales = set()
            for bloc in re.findall(r"<style[^>]*>(.*?)</style>", source, re.S):
                locales |= _classes_definies(bloc)

            # Un gabarit qui etend un parent voit aussi le <style> de ce
            # parent — base.html pour l'application, chantier.html pour les
            # pages de texte. Le parent est LU dans le `extends`, pas suppose :
            # une page qui etend chantier.html ne voit pas base.html.
            parent = re.search(r'{%\s*extends\s+"([^"]+)"\s*%}', source)
            if parent:
                base = (GABARITS / parent.group(1)).read_text(encoding="utf-8")
                for bloc in re.findall(r"<style[^>]*>(.*?)</style>", base, re.S):
                    locales |= _classes_definies(bloc)

            orphelines = (_classes_utilisees(source)
                          - self.commun - locales - POSEES_AILLEURS)
            if orphelines:
                manquantes[gabarit.name] = orphelines

        self.assertEqual(
            manquantes, {},
            "\n\nCes classes sont posees dans un gabarit sans etre definies ni dans "
            "les feuilles communes ni dans le <style> de la page. Si la classe existe "
            "ailleurs, c'est qu'elle est page-locale : remonte-la dans "
            "mise-en-page.css.\n" + "\n".join(
                f"  {f} : {sorted(c)}" for f, c in sorted(manquantes.items())))

    def test_une_primitive_partagee_n_est_pas_page_locale(self):
        """Le defaut exact qui a motive ce fichier : `.panneau__corps` sert a
        plusieurs pages, donc elle ne peut pas vivre dans le <style> d'une seule."""
        commun = "\n".join(f.read_text(encoding="utf-8") for f in FEUILLES.glob("*.css"))
        pages = [g for g in GABARITS.glob("*.html")
                 if 'class="panneau__corps"' in g.read_text(encoding="utf-8")]
        self.assertGreater(len(pages), 1, "si une seule page l'utilise, ce test ne dit rien")
        self.assertIn(".panneau__corps", commun)


if __name__ == "__main__":
    unittest.main()
