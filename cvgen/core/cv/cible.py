"""La cible de carriere : ou la personne veut etre, et ce qui l'en rapproche.

CE MODULE EXISTE PARCE QUE LA CIBLE ETAIT ECRITE DANS LE CODE. Le prompt de
pre-evaluation demandait litteralement « ce poste le rapproche-t-il d'un poste de
Forward Deployed Engineer dans DEUX ANS ? », le bareme de trajectoire portait les
criteres d'une seule personne, et un commentaire du contrat disait « critere zero
de Mathieu ». C'etait juste tant qu'il y avait un utilisateur.

Des qu'il y en a deux, ca devient faux pour le second : il serait note contre la
trajectoire de quelqu'un d'autre. La cible est donc une DONNEE du profil, pas une
constante du programme — et c'est ce qui rend le multi-locataire possible, pas une
fonctionnalite qu'on ajouterait apres.

PUR : aucune lecture de fichier, aucun reseau. Le profil apporte la cible, ce
module ne fait que la decrire et la valider.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Critere:
    """Un axe de progression, et ce qu'il vaut."""

    cle: str        # la cle attendue dans la reponse du modele
    poids: int      # son maximum
    quoi: str       # ce qu'on mesure, en une ligne — sert au detail affiche
    consigne: str = ""   # ce qu'on dit au modele. Vide = on reprend `quoi`.

    def dire(self) -> str:
        return self.consigne or self.quoi


@dataclass(frozen=True)
class Cible:
    """Ou la personne veut etre, et a quelle echeance."""

    role: str
    horizon: str
    criteres: tuple[Critere, ...]
    # Un plafond conditionnel : si le poste coche `condition`, la note ne depasse
    # pas `plafond`. Chez Mathieu c'est « aucun client externe ».
    condition_plafond: str = ""
    libelle_plafond: str = ""
    plafond: int = 100

    def __post_init__(self) -> None:
        total = sum(c.poids for c in self.criteres)
        if total != 100:
            raise ValueError(
                f"les poids d'une cible doivent totaliser 100, pas {total} — "
                "sinon deux utilisateurs ont des notes qui ne se comparent pas"
            )
        cles = [c.cle for c in self.criteres]
        if len(set(cles)) != len(cles):
            raise ValueError("deux criteres portent la meme cle")

    def bareme(self) -> list[tuple[str, int, str]]:
        """La forme attendue par compute_trajectory."""
        return [(c.cle, c.poids, c.quoi) for c in self.criteres]

    def proprietes_schema(self) -> dict:
        """Les proprietes JSON Schema de l'objet `trajectory`."""
        props: dict = {c.cle: {"type": "integer"} for c in self.criteres}
        if self.condition_plafond:
            props[self.condition_plafond] = {"type": "boolean"}
        props["rationale"] = {"type": "string"}
        props["apports"] = {"type": "array", "items": {"type": "string"}}
        props["impasses"] = {"type": "array", "items": {"type": "string"}}
        return props

    # ------------------------------------------------------------ aller-retour

    def en_dict(self) -> dict:
        """La forme stockee dans `profil.cible`, et rendue a l'interface."""
        return {
            "role": self.role, "horizon": self.horizon,
            "criteres": [{"cle": c.cle, "poids": c.poids, "quoi": c.quoi,
                          "consigne": c.consigne} for c in self.criteres],
            "condition_plafond": self.condition_plafond,
            "libelle_plafond": self.libelle_plafond,
            "plafond": self.plafond,
        }

    @classmethod
    def depuis(cls, donnees: dict | None) -> "Cible":
        """Reconstruit une cible depuis `profil.cible`. Sans donnees : le defaut.

        Une cible mal formee leve, comme a la construction : c'est la base qui
        garantit la somme des poids, mais une ligne ecrite avant la contrainte,
        ou par un script, ne doit pas produire des notes incomparables en
        silence. Mieux vaut un ecran qui dit « ta cible est invalide » qu'un
        classement faux.
        """
        if not donnees or not donnees.get("criteres"):
            return DEFAUT
        criteres = tuple(
            Critere(str(c["cle"]), int(c["poids"]), str(c.get("quoi") or c["cle"]),
                    str(c.get("consigne") or ""))
            for c in donnees["criteres"]
        )
        return cls(
            role=str(donnees.get("role") or DEFAUT.role),
            horizon=str(donnees.get("horizon") or DEFAUT.horizon),
            criteres=criteres,
            condition_plafond=str(donnees.get("condition_plafond") or ""),
            libelle_plafond=str(donnees.get("libelle_plafond") or ""),
            plafond=int(donnees.get("plafond") or 100),
        )

    def consigne(self) -> str:
        """Le paragraphe de trajectoire du prompt, redige depuis les criteres.

        C'est ce texte qui remplace « Forward Deployed Engineer dans DEUX ANS »
        et les cinq criteres ecrits en dur. Il est compose ici, dans le noyau,
        pour qu'il n'existe qu'un seul endroit ou une cible devient une phrase —
        la generation et la pre-evaluation en recevaient deux versions qui
        avaient deja diverge.
        """
        lignes = [
            f"Ce poste rapproche-t-il la personne d'un poste de {self.role} dans "
            f"{self.horizon} ? Un poste peut mal correspondre aujourd'hui et etre un "
            "excellent tremplin. L'inverse est vrai aussi, et c'est le piege : un "
            "poste ou elle excelle tout de suite mais qui ne construit rien de neuf.",
            "",
            "Ne juge pas ce qu'elle sait deja faire. Juge ce que ce poste lui ferait "
            "ACQUERIR, au regard de ce qui lui manque pour cette cible.",
            "",
            "Remplis `trajectory`, sans calculer de total :",
        ]
        for c in self.criteres:
            lignes.append(f"- `{c.cle}` sur {c.poids} : {c.dire()}.")
        if self.condition_plafond:
            lignes.append(
                f"- `{self.condition_plafond}` : true UNIQUEMENT si "
                f"{self.libelle_plafond or 'la condition est litteralement remplie'}."
            )
        lignes += [
            "- `rationale` : deux phrases, ce que ce poste construit et ce qu'il coute.",
            "- `apports` : 2 a 4 elements precis que ce poste lui ferait acquerir et qui "
            "lui manquent aujourd'hui. Concret, pas de generalite sur la montee en "
            "competences.",
            "- `impasses` : 1 a 3 elements que ce poste ne lui apportera PAS et qu'elle "
            "devra chercher ailleurs.",
        ]
        return "\n".join(lignes)

    def cles_requises(self) -> list[str]:
        """Tout est requis, y compris `apports` et `impasses`.

        Ce n'est pas un exces de zele : un champ facultatif est un champ que le
        modele omet quand il n'a rien a dire, et c'est precisement dans ces
        cas-la qu'on veut l'entendre. `missing_info`, laisse facultatif ailleurs
        dans le contrat, n'est produit par aucune des 47 candidatures sans CV —
        la lecon a coute assez cher pour ne pas la repeter ici.
        """
        requis = [c.cle for c in self.criteres]
        if self.condition_plafond:
            requis.append(self.condition_plafond)
        return requis + ["rationale", "apports", "impasses"]


# Le defaut REPRODUIT EXACTEMENT le bareme qui existait en dur, poids, libelles et
# plafond compris. Un profil sans cible se comporte donc comme avant : c'est ce
# qui rend cette extraction verifiable — les notes des 105 candidatures deja
# calculees restent les memes.
DEFAUT = Cible(
    role="Forward Deployed Engineer",
    horizon="deux ans",
    criteres=(
        Critere("contact_client_externe", 25,
                "cycle client externe complet, cadrage a adoption",
                "cycle client externe complet, du cadrage a l'adoption"),
        Critere("profondeur_technique", 25,
                "code de production ecrit et debugge, pas seulement configure",
                "code de production ecrit et debugge. Le no-code et le "
                "parametrage plafonnent a 8"),
        Critere("exposition_ia_appliquee", 20,
                "LLM et agents en production, evaluation incluse",
                "LLM et agents en production, evaluation incluse. Un poste qui "
                "dit « IA » sans en construire vaut 5"),
        Critere("echelle_et_complexite", 15,
                "comptes grands ou environnements complexes",
                "grands comptes, environnements complexes, contraintes de "
                "securite ou de volume"),
        Critere("signal_marche", 15,
                "ce que le poste vaudra sur un CV dans deux ans",
                "ce que cette ligne vaudra sur un CV dans deux ans"),
    ),
    condition_plafond="role_interne",
    libelle_plafond="role sans client externe, critere numero un",
    plafond=45,
)
