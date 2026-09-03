"""Ce que la generation et la pre-evaluation ENVOIENT au modele.

Les tests du noyau prouvent que `systeme()` et `schema_cv()` savent composer
pour une cible. Ils ne prouvent pas que `generate()` les appelle avec la bonne
— c'est precisement l'oubli qui a duree des mois : le noyau etait pret, la
couche application passait toujours les constantes.

On intercepte donc l'appel modele lui-meme. Une sonde remplace `llm.call`,
retient ce qu'elle recoit, et leve : la generation s'arrete la, avant le rendu
du PDF, sans depenser un centime. Ce qu'on verifie est ce qui est parti — le
schema, la consigne, la personne — pas ce qui serait revenu.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from faux_supabase import FausseBase                    # noqa: E402

from cvgen.core.cv.cible import Critere, Cible          # noqa: E402

PRODUIT = Cible(
    role="Product Manager", horizon="trois ans",
    criteres=(Critere("impact_produit", 60, "decisions produit"),
              Critere("exposition_clients", 40, "contact utilisateurs")),
)

PROFIL = {
    "profile": {"nom": "Camille Durand", "contact": "camille@exemple.test",
                "localisation": "Paris", "positionnement": "Product"},
    "experience": {"acme": {"employeur": "Acme", "intitule": "PM",
                            "realisations": ["Lancement d'une offre"]}},
}

OFFRE = "Product Manager senior. " * 30


class Sonde(RuntimeError):
    """Levee par la fausse `llm.call` : elle porte ce qu'elle a recu."""

    def __init__(self, **recu) -> None:
        super().__init__("sonde")
        self.recu = recu


class LaCibleEstDansL_Appel(unittest.TestCase):
    MOI = "11111111-1111-4111-8111-111111111111"

    def setUp(self):
        from cvgen.adapters import llm
        from cvgen.app import espace

        self.base = FausseBase()
        self.base.poser("profil", {
            "utilisateur": self.MOI, "contenu": PROFIL, "corpus": "",
            "cible": PRODUIT.en_dict(), "garde_fous": []})
        self._ctx = espace.sous(self.MOI, self.base.client(self.MOI))
        self._ctx.__enter__()
        self.addCleanup(lambda: self._ctx.__exit__(None, None, None))

        vrai = llm.call

        def sonde(engine, system, sources_block, user, schema, model,
                  api_key="", oauth_token="", on_usage=None):
            raise Sonde(system=system, sources=sources_block, user=user, schema=schema)

        llm.call = sonde
        self.addCleanup(lambda: setattr(llm, "call", vrai))

    def _config(self):
        from cvgen.web.app import config

        # `engine="api"` : le repli cli->api de `_ask` ne s'applique pas, la
        # sonde leve une fois et c'est fini.
        return type(config)(**{**config.__dict__, "engine": "api", "mail_enabled": False})

    def test_generate_envoie_la_cible_de_la_personne(self):
        from cvgen.app.generate import generate

        with self.assertRaises(Sonde) as pris:
            generate(OFFRE, "https://exemple.test/pm", self._config(), lambda m: None)
        recu = pris.exception.recu

        trajectoire = recu["schema"]["properties"]["trajectory"]["properties"]
        self.assertIn("impact_produit", trajectoire, "le schema est celui de la cible")
        self.assertNotIn("contact_client_externe", trajectoire)
        self.assertIn("Product Manager", recu["system"], "la consigne nomme le role vise")
        self.assertIn("Camille Durand", recu["system"], "et la personne")
        self.assertNotIn("Mathieu", recu["system"])
        self.assertNotIn("Forward Deployed", recu["system"])

    def test_evaluate_aussi(self):
        from cvgen.app.prescore import evaluate

        with self.assertRaises(Sonde) as pris:
            evaluate(OFFRE, self._config())
        recu = pris.exception.recu

        trajectoire = recu["schema"]["properties"]["trajectory"]["properties"]
        self.assertIn("exposition_clients", trajectoire)
        self.assertNotIn("signal_marche", trajectoire)
        self.assertIn("Product Manager", recu["system"])
        self.assertNotIn("Mathieu", recu["system"])

    def test_sans_cible_en_base_c_est_le_bareme_d_avant(self):
        """Le compte qui n'a rien choisi est note comme avant — a l'identique."""
        from cvgen.app.generate import generate

        profil = next(p for p in self.base.tables["profil"] if p["utilisateur"] == self.MOI)
        profil["cible"] = None
        with self.assertRaises(Sonde) as pris:
            generate(OFFRE, "", self._config(), lambda m: None)
        trajectoire = pris.exception.recu["schema"]["properties"]["trajectory"]["properties"]
        self.assertIn("contact_client_externe", trajectoire)
        self.assertNotIn("impact_produit", trajectoire)


if __name__ == "__main__":
    unittest.main()
