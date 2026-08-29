"""Resolution des polices : la seule couche qui sait ou elles vivent sur la machine.

Cette recherche etait dans le renderer, avec des chemins `C:\\Windows\\Fonts` en dur.
Sur un conteneur Linux les deux familles echouaient, `_load_fonts` rendait False, et
**tous les tenants basculaient silencieusement sur Helvetica latin-1** — qui decompose
les accents et supprime ce qu'il ne sait pas encoder. Un CV francais y perdait ses
accents sans qu'aucune erreur ne soit levee.

L'ordre compte : Arial d'abord, choisie parce qu'elle est la plus proche de la police
du modele de reference et qu'elle s'extrait sans surprise.
"""
from __future__ import annotations

import os
from pathlib import Path

# Familles cherchees, dans l'ordre de preference. Chaque style doit etre present :
# une famille incomplete est ignoree plutot que melangee avec une autre.
FAMILLES = [
    ("Arial", {"": "arial.ttf", "B": "arialbd.ttf", "I": "ariali.ttf", "BI": "arialbi.ttf"}),
    ("Liberation Sans", {"": "LiberationSans-Regular.ttf", "B": "LiberationSans-Bold.ttf",
                         "I": "LiberationSans-Italic.ttf", "BI": "LiberationSans-BoldItalic.ttf"}),
    ("DejaVu Sans", {"": "DejaVuSans.ttf", "B": "DejaVuSans-Bold.ttf",
                     "I": "DejaVuSans-Oblique.ttf", "BI": "DejaVuSans-BoldOblique.ttf"}),
    ("Calibri", {"": "calibri.ttf", "B": "calibrib.ttf", "I": "calibrii.ttf",
                 "BI": "calibriz.ttf"}),
]

# Repertoires fouilles, du plus specifique au plus general. `CVGEN_FONTS_DIR` permet
# d'embarquer les polices dans une image sans dependre du systeme hote.
def _repertoires() -> list[Path]:
    dirs = []
    depuis_env = os.getenv("CVGEN_FONTS_DIR", "").strip()
    if depuis_env:
        dirs.append(Path(depuis_env))
    dirs.append(Path(__file__).resolve().parent.parent / "assets" / "fonts")
    dirs += [
        Path(r"C:\Windows\Fonts"),
        Path("/usr/share/fonts/truetype/liberation"),
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/usr/share/fonts"),
        Path("/Library/Fonts"),
        Path.home() / ".local/share/fonts",
    ]
    return [d for d in dirs if d.exists()]


def resolve() -> list:
    """Rend les familles completes disponibles, sous la forme attendue par le noyau.

    Une liste vide n'est pas une erreur ici : le renderer sait retomber sur une police
    de base. Mais `doctor` doit la signaler, parce que ce repli degrade les accents.
    """
    trouvees = []
    repertoires = _repertoires()
    for nom, fichiers in FAMILLES:
        chemins = {}
        for style, fichier in fichiers.items():
            for repertoire in repertoires:
                candidat = repertoire / fichier
                if candidat.exists():
                    chemins[style] = str(candidat)
                    break
        if len(chemins) == len(fichiers):
            trouvees.append((nom, chemins))
    return trouvees


def status() -> str:
    familles = resolve()
    if not familles:
        return ("aucune police complete trouvee : repli sur Helvetica latin-1, "
                "les accents seront degrades. Pose des .ttf dans cvgen/assets/fonts/ "
                "ou renseigne CVGEN_FONTS_DIR")
    return f"{familles[0][0]} ({len(familles)} famille(s) disponible(s))"
