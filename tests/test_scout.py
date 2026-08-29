"""Tests du filtre de veille.

`unittest` plutot que pytest : le projet tient sur quatre dependances et n'en gagne
pas une cinquieme pour lancer des tests.

    python -m unittest discover tests
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cvgen.app.watch import DEFAULT_VEILLE, Offer, _same_job, judge  # noqa: E402


def offre(titre="Solutions Engineer", entreprise="Acme", lieu="Paris, France", **kw):
    return Offer(id=kw.pop("id", "x"), source="test", title=titre, company=entreprise,
                 location=lieu, url="", **kw)


class FiltreZone(unittest.TestCase):
    """Le filtre geographique est devenu indispensable avec les boards ATS : ils
    rendent le catalogue mondial de l'entreprise, la ou une recherche portait avant
    un parametre de lieu. Sans lui, 139 offres sur 143 sont hors de portee."""

    def garde(self, lieu):
        return judge(offre(lieu=lieu), DEFAULT_VEILLE)[0]

    def test_france_et_remote_acceptes(self):
        for lieu in ("Paris, France", "Paris", "Lyon", "Remote", "Remote - EMEA",
                     "Hybride, Ile-de-France"):
            with self.subTest(lieu=lieu):
                self.assertTrue(self.garde(lieu))

    def test_lieu_vide_accepte(self):
        # Une inconnue n'est pas un refus : beaucoup d'annonces omettent le lieu.
        self.assertTrue(self.garde(""))

    def test_hors_zone_rejete(self):
        for lieu in ("London, United Kingdom", "Tokyo, Japan", "Singapore",
                     "Seoul, South Korea"):
            with self.subTest(lieu=lieu):
                self.assertFalse(self.garde(lieu))

    def test_remote_ancre_hors_zone_rejete(self):
        # Le piege : ces libelles contiennent 'remote' et passeraient la liste
        # d'acceptation. L'exclusion doit donc etre testee en premier.
        for lieu in ("Remote, US", "Seattle, WA, Remote-US",
                     "Remote in the US, Remote in Canada"):
            with self.subTest(lieu=lieu):
                self.assertFalse(self.garde(lieu))


class FiltreTitre(unittest.TestCase):
    def test_bornes_de_mots(self):
        """'chine' ne doit pas matcher 'machine', 'apprenti' pas 'apprentissage'."""
        self.assertTrue(judge(offre(titre="Machine Learning Solutions Engineer"),
                              DEFAULT_VEILLE)[0])

    def test_stage_et_seniorite_rejetes(self):
        for titre in ("Solutions Engineer Intern", "Senior Solutions Engineer",
                      "Lead Solutions Engineer", "Solutions Engineer (Sr.)",
                      "Solutions Engineer en alternance"):
            with self.subTest(titre=titre):
                self.assertFalse(judge(offre(titre=titre), DEFAULT_VEILLE)[0])

    def test_entreprise_exclue(self):
        self.assertFalse(judge(offre(entreprise="Thales"), DEFAULT_VEILLE)[0])

    def test_sia_ne_matche_pas_asia_pacific(self):
        """Bornes de mots cote entreprise : 'Sia' ne doit pas attraper 'Asia'."""
        self.assertTrue(judge(offre(entreprise="Asia Pacific Labs"), DEFAULT_VEILLE)[0])


class Dedoublonnage(unittest.TestCase):
    def test_meme_poste_republie(self):
        a = offre(titre="Forward Deployed Engineer (Sante)", entreprise="Acme")
        b = offre(titre="Forward Deployed Engineer (FDE) - Full Remote - Sante / IA",
                  entreprise="Acme")
        self.assertTrue(_same_job(a, b))

    def test_lieux_differents_ne_sont_pas_doublons(self):
        """Le lieu fait partie de l'identite du poste. Sans ce test, le catalogue
        d'un ATS fait disparaitre le poste parisien derriere son homonyme a Seoul."""
        a = offre(titre="Forward Deployed Software Engineer", lieu="Seoul, South Korea")
        b = offre(titre="Forward Deployed Software Engineer", lieu="Paris, France")
        self.assertFalse(_same_job(a, b))

    def test_entreprises_differentes(self):
        a = offre(titre="Solutions Engineer", entreprise="Acme")
        b = offre(titre="Solutions Engineer", entreprise="Globex")
        self.assertFalse(_same_job(a, b))


class SourcesPull(unittest.TestCase):
    def test_extension_et_collage_hors_du_registre(self):
        """Un connecteur enregistre est un connecteur qu'une tache planifiee finira
        par appeler. L'extension et le collage sont des sources push : les inscrire
        ici rendrait possible d'aller interroger un site qui ne l'autorise pas."""
        from cvgen.adapters import offers as connectors

        kinds = {s.kind for s in connectors.build_sources({})}
        self.assertNotIn("extension", kinds)
        self.assertNotIn("paste", kinds)
        self.assertNotIn("linkedin", kinds)


class LienLinkedIn(unittest.TestCase):
    def test_ajout_par_lien_linkedin_refuse(self):
        """Le serveur ne lit jamais LinkedIn, meme sur un lien fourni a la main."""
        from cvgen.app.watch import ScoutError, from_url

        for url in ("https://www.linkedin.com/jobs/view/123456789",
                    "https://fr.linkedin.com/jobs/view/abc-123456789",
                    # Les trois formes qui passaient : le test portait sur
                    # netloc, qui conserve le port et le userinfo.
                    "https://linkedin.com:443/jobs/view/1",
                    "https://user@linkedin.com/jobs/view/1",
                    "https://linkedin.com./jobs/view/1"):
            with self.subTest(url=url):
                with self.assertRaises(ScoutError) as ctx:
                    from_url(url)
                self.assertIn("colle", str(ctx.exception).lower())

    def test_domaine_ressemblant_non_bloque(self):
        """Test sur le domaine enregistrable : un hote qui contient 'linkedin' sans
        etre LinkedIn ne doit pas heriter du refus."""
        from cvgen.app.watch import ScoutError, from_url

        with self.assertRaises(ScoutError) as ctx:
            from_url("https://mylinkedinhelper.example/jobs/1")
        self.assertNotIn("colle", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()
