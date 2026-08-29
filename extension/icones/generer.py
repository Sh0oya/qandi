"""Fabrique le jeu d'icones de l'extension.

PROVISOIRE, ET ASSUME COMME TEL. Mathieu fournira un vrai logo ; en attendant
l'icone reprend le seul signe qui existe deja, le wordmark « Qand-i » ou le i
porte l'avocat. Reduit a une icone de barre d'outils, ca donne un Q creme sur
l'encre sombre, plus le point de l'i en avocat.

Le script est garde dans le depot pour que les quatre tailles restent
reproductibles le jour ou le vrai logo arrive : on remplace le trace, pas la
tuyauterie.

    python extension/icones/generer.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# Les jetons de L'atelier, theme clair. L'encre sombre tient sur une barre
# d'outils claire COMME sur une barre sombre : c'est la seule teinte du systeme
# dont on n'a pas a connaitre le fond.
SOMBRE = (46, 55, 44, 255)      # --sombre  #2E372C
CREME  = (253, 250, 240, 255)   # --carte   #FDFAF0
AVOCAT = (143, 174, 116, 255)   # --avocat  #8FAE74

TAILLES = (16, 32, 48, 128)
ICI = Path(__file__).parent

# Georgia est deja la police de repli declaree derriere Newsreader dans
# atelier.css : l'icone ne s'ecarte donc pas du systeme, elle en utilise le
# second choix.
POLICES = ["georgiab.ttf", "georgia.ttf", "timesbd.ttf", "seguisb.ttf"]


def police(taille: int) -> ImageFont.FreeTypeFont:
    for nom in POLICES:
        try:
            return ImageFont.truetype(nom, taille)
        except OSError:
            continue
    return ImageFont.load_default()


def dessiner(cote: int) -> Image.Image:
    """On trace a 8x puis on reduit : le seul antialiasing fiable a 16 px."""
    ech = 8
    n = cote * ech
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # La tuile. Rayon a 26 % : arrondi franc, sans devenir un cercle.
    d.rounded_rectangle([0, 0, n - 1, n - 1], radius=int(n * 0.26), fill=SOMBRE)

    f = police(int(n * 0.66))
    x0, y0, x1, y1 = d.textbbox((0, 0), "Q", font=f)
    # Le Q de Georgia a une queue qui descend sous la ligne de base ; on centre
    # sur la boite reelle du glyphe, pas sur la boite de la police, sinon il
    # remonte visiblement dans la tuile.
    d.text(((n - (x1 - x0)) / 2 - x0, (n - (y1 - y0)) / 2 - y0 - n * 0.02),
           "Q", font=f, fill=CREME)

    # Le point de l'i, seul rappel de couleur. En bas a droite, la ou la queue
    # du Q laisse la place.
    r = n * 0.085
    cx, cy = n * 0.74, n * 0.735
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=AVOCAT)

    return img.resize((cote, cote), Image.LANCZOS)


def main() -> None:
    for cote in TAILLES:
        chemin = ICI / f"qandi-{cote}.png"
        dessiner(cote).save(chemin, "PNG", optimize=True)
        print(f"  {chemin.name}  {chemin.stat().st_size} o")


if __name__ == "__main__":
    main()
