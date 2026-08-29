"""La nouvelle interface : ce qui doit rester vrai apres la bascule.

Ces tests ecrivent dans un magasin temporaire. Ecrire dans le magasin reel puis
le restaurer parait anodin, mais le serveur tourne pendant les tests : une carte
deplacee dans l'interface au mauvais moment serait ecrasee par la restauration.
Un test ne doit jamais pouvoir detruire une donnee de travail.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class Interface(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from cvgen.app import applications as apps
        from cvgen.web import app as web

        self.apps = apps
        self.web = web
        self._vrai = apps.STORE
        self._tmp = tempfile.TemporaryDirectory()
        apps.STORE = Path(self._tmp.name) / "applications.json"

        apps.save([
            apps.Application(id="a", company="Marbre", job_title="Solutions Engineer",
                             source="france-travail", match_estimate=74,
                             trajectory_estimate=68, stage=apps.SPOTTED),
            apps.Application(id="b.pdf", company="Sillage", job_title="SE EMEA",
                             document_key="b.pdf", source="greenhouse",
                             match_score=92, trajectory_score=84, stage=apps.APPLIED),
            apps.Application(id="c", company="Orvault", stage=apps.REJECTED),
            apps.Application(id="d", company="Ecartee", stage=apps.SPOTTED, archived=True),
        ])
        self.client = TestClient(web.app)
        self.jeton = web.config.token

    def tearDown(self):
        self.apps.STORE = self._vrai
        self._tmp.cleanup()

    # ------------------------------------------------------------- l'acces

    def test_sans_jeton_rien(self):
        """Le serveur n'ecoute que sur 127.0.0.1, mais un onglet ouvert sur la
        machine ne doit pas suffire a lire les candidatures."""
        self.assertEqual(self.client.get("/suivre").status_code, 401)
        self.assertEqual(self.client.post("/api/etape", json={"cles": ["a"], "etape": "postulee"}).status_code, 401)

    def test_le_jeton_ne_reste_pas_dans_l_url(self):
        """L'ancienne interface le remettait dans chaque lien, ce qui le faisait
        apparaitre dans l'historique du navigateur a chaque navigation."""
        r = self.client.get("/suivre", params={"token": self.jeton})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(self.jeton, r.text)
        self.assertIn("qandi_token", r.cookies)

    # ------------------------------------------------------------ le tableau

    def test_refusee_et_ecartee_quittent_le_tableau(self):
        """Une pile qui ne fait que grossir ne merite pas un quart de la largeur.
        Et ecarter n'est pas se faire refuser : les deux sortent, pas au meme titre."""
        r = self.client.get("/suivre", params={"token": self.jeton})
        self.assertIn("Marbre", r.text)
        self.assertIn("Sillage", r.text)
        self.assertNotIn("Orvault", r.text)    # refusee : hors tableau, mais comptee
        self.assertNotIn("Ecartee", r.text)    # archivee : hors de tout
        self.assertIn("1 refusée de côté", r.text)

    def test_une_estimation_ne_se_lit_pas_comme_une_note(self):
        """Les deux etaient confondues dans un seul champ. La difference est
        pourtant verifiable : sans document, la note est une pre-evaluation."""
        r = self.client.get("/suivre", params={"token": self.jeton})
        self.assertIn("≈74", r.text, "l'estimation doit porter son tilde")
        self.assertIn(">92<", r.text, "un vrai score s'affiche nu")
        self.assertNotIn("≈92", r.text)

    def test_la_source_arrive_jusqu_a_la_carte(self):
        """Elle etait perdue a la frontiere de la projection."""
        r = self.client.get("/suivre", params={"token": self.jeton})
        self.assertIn(">FT<", r.text)
        self.assertIn(">GH<", r.text)

    def test_chaque_carte_porte_une_date(self):
        """Trois jours et trois mois se ressemblaient : la carte n'affichait
        ni generated_at ni stage_at."""
        r = self.client.get("/suivre", params={"token": self.jeton})
        self.assertIn("carte__meta", r.text)

    # -------------------------------------------------------------- agir

    def test_deplacer(self):
        r = self.client.post("/api/etape", params={"token": self.jeton},
                             json={"cles": ["a"], "etape": "entretien"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual({a.id: a.stage for a in self.apps.load()}["a"], "entretien")

    def test_une_etape_inventee_est_refusee(self):
        r = self.client.post("/api/etape", params={"token": self.jeton},
                             json={"cles": ["a"], "etape": "youpi"})
        self.assertEqual(r.status_code, 400)

    def test_ecarter_archive_au_lieu_de_refuser(self):
        self.client.post("/api/ecarter", params={"token": self.jeton}, json={"cles": ["a"]})
        a = {x.id: x for x in self.apps.load()}["a"]
        self.assertTrue(a.archived)
        self.assertNotEqual(a.stage, self.apps.REJECTED)

    # ----------------------------------------------------------- la traversee

    def test_le_pdf_ne_sort_pas_de_out(self):
        """Le parametre vient d'une URL. Sans les trois verifications de
        resolve_pdf, un '../..' donnerait a lire n'importe quel fichier."""
        for mauvais in ("../../etc/passwd", "..\\..\\windows\\system32\\config",
                        "", "pas-un-pdf.txt"):
            with self.subTest(cle=mauvais):
                r = self.client.get("/fichier", params={"token": self.jeton, "cle": mauvais})
                self.assertEqual(r.status_code, 404)


    # ------------------------------------------------------- les autres ecrans

    def test_les_quatre_ecrans_repondent(self):
        for chemin in ("/accueil", "/trouver", "/reglages"):
            with self.subTest(ecran=chemin):
                r = self.client.get(chemin, params={"token": self.jeton})
                self.assertEqual(r.status_code, 200, chemin)

    def test_a_faire_ne_liste_pas_de_zero(self):
        """« Une liste de zeros n'est pas une liste de taches. » Le magasin de
        test n'a aucun CV pret : la ligne ne doit pas apparaitre."""
        r = self.client.get("/accueil", params={"token": self.jeton})
        self.assertNotIn("CV prêts, pas encore envoyés", r.text)

    def test_le_debrief_existe_et_repond_404_sinon(self):
        r = self.client.get("/debrief/b.pdf", params={"token": self.jeton})
        self.assertEqual(r.status_code, 200)
        self.assertIn("Sillage", r.text)
        self.assertEqual(
            self.client.get("/debrief/inconnue", params={"token": self.jeton}).status_code,
            404)

    def test_le_debrief_ne_montre_aucun_cout(self):
        """En SaaS l'utilisateur ne pose pas sa cle d'API : ce cout est celui de
        l'operateur, pas le sien. Il n'a rien a faire dans le produit."""
        import re
        r = self.client.get("/debrief/b.pdf", params={"token": self.jeton})
        # Une devise, pas le raccourci $ du JavaScript : un montant est un
        # nombre suivi d'un symbole.
        montant = re.search(r"\d[\d\s.,]*\s*[$€]", r.text)
        self.assertIsNone(montant, f"montant trouvé : {montant.group(0) if montant else ''}")
        for mot in ("coût", "Coût", "dépense", "facturé"):
            self.assertNotIn(mot, r.text, f"« {mot} » ne doit pas figurer")

    def test_le_jeton_reste_masque_dans_les_reglages(self):
        """Cet onglet finit ouvert pendant un partage d'ecran."""
        r = self.client.get("/reglages", params={"token": self.jeton})
        self.assertNotIn(self.jeton, r.text)
        self.assertIn("•", r.text)

    # -------------------------------------------------------- faire entrer

    def test_le_seuil_de_200_caracteres_dit_ce_qui_manque(self):
        """Le bouton restait desactive sans jamais expliquer pourquoi."""
        r = self.client.post("/api/generer", params={"token": self.jeton},
                             json={"texte": "trop court"})
        self.assertEqual(r.status_code, 422)
        self.assertIn("190 caractères", r.json()["detail"])

    def test_linkedin_est_refuse_avant_tout_appel_reseau(self):
        """Ses conditions interdisent la lecture automatisee. Le refus doit
        partir du code, sans qu'une seule requete soit emise."""
        r = self.client.post("/api/veille/ajouter", params={"token": self.jeton},
                             json={"url": "https://www.linkedin.com/jobs/view/123456"})
        self.assertEqual(r.status_code, 422)
        self.assertIn("linkedin", r.json()["detail"].lower())

    # ------------------------------------------------------- ce que pousse l'extension

    def _file_vierge(self):
        """La file est un singleton de module : un test qui empile doit rendre
        l'objet dans l'etat ou il l'a trouve, sinon le suivant compte faux."""
        from cvgen.web.file import file
        avant = (list(file.attente), file.compteur)

        def rendre():
            with file.verrou:
                file.attente = avant[0]
                file.compteur = avant[1]
            while not file.jobs.empty():
                file.jobs.get_nowait()
                file.jobs.task_done()

        self.addCleanup(rendre)
        return file

    def test_le_jeton_passe_aussi_par_un_entete(self):
        """Sans cette troisieme voie l'extension ne peut pas s'authentifier du
        tout : le cookie est en samesite=lax, donc absent d'un POST venu de
        chrome-extension://, et mettre le secret dans l'URL l'ecrirait dans les
        journaux a chaque capture."""
        file = self._file_vierge()
        r = self.client.post("/api/generer",
                             headers={"X-Qandi-Jeton": self.jeton},
                             json={"texte": "o" * 240, "url": "https://x.test/1"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["en_file"], 1)

    def test_un_entete_faux_est_refuse(self):
        r = self.client.post("/api/generer",
                             headers={"X-Qandi-Jeton": "pas-le-bon"},
                             json={"texte": "o" * 240})
        self.assertEqual(r.status_code, 401)

    def test_le_titre_de_la_page_remplace_l_url_dans_la_file(self):
        """La file affichait « https://boards.greenhouse.io/... » la ou
        l'extension connait « Solutions Engineer, EMEA »."""
        file = self._file_vierge()
        self.client.post("/api/generer", params={"token": self.jeton},
                         json={"texte": "o" * 240, "url": "https://x.test/2",
                               "titre": "Solutions Engineer, EMEA",
                               "provenance": "jsonld"})
        libelles = [a["libelle"] for a in file.instantane()["attente"]]
        self.assertIn("Solutions Engineer, EMEA", libelles)
        self.assertNotIn("https://x.test/2", libelles)

    def test_le_collage_sans_titre_garde_l_ancien_comportement(self):
        """Le collage ne connait pas le titre : la file doit continuer de
        retomber sur l'URL plutot que d'afficher une ligne vide."""
        file = self._file_vierge()
        self.client.post("/api/generer", params={"token": self.jeton},
                         json={"texte": "o" * 240, "url": "https://x.test/3"})
        self.assertIn("https://x.test/3",
                      [a["libelle"] for a in file.instantane()["attente"]])

    def test_un_jeton_non_ascii_rend_401_et_pas_500(self):
        """compare_digest refuse un str non-ASCII et leve TypeError. La valeur
        comparee venant de la requete, « ?token=é » faisait sortir le TypeError
        de la dependance : 500 la ou un 401 etait du, declenchable en boucle par
        n'importe quelle page tierce. Et le code de statut devenait un oracle —
        500 disait « non ASCII », 401 disait « ASCII mais faux »."""
        for source in ("url", "cookie", "entete"):
            with self.subTest(source=source):
                if source == "url":
                    r = self.client.get("/suivre", params={"token": "café"})
                elif source == "cookie":
                    # En-tete Cookie brut : ni httpx ni un navigateur n'encodent
                    # un accent dans un cookie, mais un client hostile n'a pas
                    # cette politesse.
                    r = self.client.get(
                        "/suivre",
                        headers={"Cookie": "qandi_token=café".encode("latin-1")})
                else:
                    r = self.client.get(
                        "/suivre",
                        headers={"X-Qandi-Jeton": "café".encode("latin-1")})
                self.assertEqual(r.status_code, 401, r.text)

    def test_le_bon_jeton_passe_par_les_trois_sources(self):
        for appel in (
            lambda: self.client.get("/suivre", params={"token": self.jeton}),
            lambda: self.client.get("/suivre", cookies={"qandi_token": self.jeton}),
            lambda: self.client.get("/suivre", headers={"X-Qandi-Jeton": self.jeton}),
        ):
            self.assertEqual(appel().status_code, 200)

    # ------------------------------------------------- la liaison de l'extension

    def test_la_cle_ne_se_donne_qu_a_une_meme_origine(self):
        """Un cookie ignore le port, et samesite raisonne en SITE : 127.0.0.1:3000
        et 127.0.0.1:8766 sont le meme site. N'importe quel autre outil local
        pouvait donc poster ici avec le cookie attache. Sec-Fetch-Site vaut
        « same-origin » port compris, et une page ne peut pas le falsifier."""
        for entete, attendu in (({}, 403),
                                ({"Sec-Fetch-Site": "same-site"}, 403),
                                ({"Sec-Fetch-Site": "cross-site"}, 403),
                                ({"Sec-Fetch-Site": "same-origin"}, 200)):
            with self.subTest(entete=entete):
                r = self.client.post("/api/extension/cle",
                                     params={"token": self.jeton}, headers=entete)
                self.assertEqual(r.status_code, attendu)

    def test_la_cle_reste_derriere_le_jeton(self):
        r = self.client.post("/api/extension/cle",
                             headers={"Sec-Fetch-Site": "same-origin"})
        self.assertEqual(r.status_code, 401)

    def test_un_navigateur_sans_jeton_lit_une_phrase_pas_du_json(self):
        """Les trois boutons « Ouvrir Qandi » de l'extension tombaient sur
        {"detail":"jeton invalide"} affiche brut."""
        r = self.client.get("/suivre", headers={"accept": "text/html"})
        self.assertEqual(r.status_code, 401)
        self.assertIn("text/html", r.headers["content-type"])
        self.assertIn("clé", r.text)
        self.assertNotIn(self.jeton, r.text)

    def test_un_client_json_garde_son_json(self):
        r = self.client.get("/api/etat")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["detail"], "jeton invalide")


if __name__ == "__main__":
    unittest.main()
