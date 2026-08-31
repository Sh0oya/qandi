"""Le worker : ce qui s'execute quand personne ne regarde.

CE FICHIER EXISTE A CAUSE DE TROIS CORRECTIFS QUI N'ONT JAMAIS ETE APPLIQUES.
Ils avaient ete poses par un script dont les échappements ont été mangés :
`str.replace` n'a rien trouvé, n'a rien dit, et le worker est resté sans
contexte de locataire. Deux cents tests passaient. La lecture d'un CV échouait
sur « aucun locataire dans le contexte », et on ne l'a su qu'en la lançant à la
main sur un vrai serveur.

Le heredoc n'était que l'occasion. La cause est qu'aucun test n'entrait ici :
tout ce qui vit dans un thread de fond était hors de portée de la suite, donc
libre de pourrir en silence.

On n'appelle jamais le modèle : `generate` et `depot.analyser` sont remplacés
par des sondes qui rapportent le contexte qu'elles ont vu. Ce qu'on vérifie
n'est pas ce que le modèle rend, c'est **sous quelle identité le travail
s'exécute** — et ça, ça se teste sans dépenser un centime.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from faux_comptes import FauxComptes                    # noqa: E402
from faux_supabase import FausseBase                    # noqa: E402

ALICE = "11111111-1111-4111-8111-111111111111"


class Worker(unittest.TestCase):
    def setUp(self):
        from cvgen.app import espace
        from cvgen.web import file as fichier
        from cvgen.web.app import config

        self.espace = espace
        self.module = fichier
        self._tmp = tempfile.TemporaryDirectory()
        self._vraies = espace.DONNEES
        espace.DONNEES = Path(self._tmp.name)
        self.addCleanup(lambda: setattr(espace, "DONNEES", self._vraies))
        self.addCleanup(self._tmp.cleanup)

        self.base = FausseBase()
        self.comptes = FauxComptes(config, self.base)
        self.alice = self.comptes.inscrire("alice@exemple.test", "motdepasse-alice")

        self.file = fichier.File()
        self.file.brancher(self.comptes)
        self.config = config

    def _executer(self, job):
        """Fait tourner UN travail, dans le thread du test."""
        self.file.ajouter(job)
        vrai = self.file.jobs.get_nowait()
        self.file._executer(vrai, self.config)
        return vrai

    # ------------------------------------------------ le contexte est pose

    def test_le_travail_s_execute_sous_son_locataire(self):
        """`contextvars` ne traverse pas un `threading.Thread` : la valeur posee
        par la requete HTTP n'existe pas dans le thread du worker. Sans le
        `with espace.sous(...)`, tout ce que le travail lit leve."""
        vus = {}

        def sonde(texte, url, config, log=None):
            vus["locataire"] = self.espace.actuel()
            vus["a_une_base"] = self.espace.base() is not None
            vus["espace"] = self.espace.racine()
            return {"result": {"company": "Acme", "job_title": "SE", "match_score": 80},
                    "mail": "", "pdf": "", "debrief": ""}

        self.module.generate = sonde
        self._executer({"texte": "o" * 240, "url": "https://x.test/1",
                        "titre": "Une offre", "utilisateur": self.alice.utilisateur})

        self.assertEqual(vus.get("locataire"), self.alice.utilisateur)
        self.assertTrue(vus.get("a_une_base"),
                        "le worker doit porter le client de la personne, pas rien")
        self.assertTrue(str(vus.get("espace", "")).endswith(self.alice.utilisateur))

    def test_l_arborescence_du_locataire_est_prete(self):
        """Un travail qui ecrit dans un dossier absent echoue au dernier moment,
        apres avoir paye l'appel modele."""
        chemins = {}

        def sonde(texte, url, config, log=None):
            chemins["travaux"] = self.espace.sortie().exists()
            chemins["depots"] = self.espace.depots().exists()
            return {"result": {"company": "A", "job_title": "B", "match_score": 1},
                    "mail": "", "pdf": "", "debrief": ""}

        self.module.generate = sonde
        self._executer({"texte": "o" * 240, "utilisateur": self.alice.utilisateur,
                        "titre": "x"})
        self.assertTrue(chemins.get("travaux"))
        self.assertTrue(chemins.get("depots"))

    def test_le_contexte_est_rendu_apres_le_travail(self):
        """Dans un pool de threads, un contexte laisse en place est un contexte
        que le travail SUIVANT hérite — donc les données d'un autre."""
        self.module.generate = lambda *a, **k: {
            "result": {"company": "A", "job_title": "B", "match_score": 1},
            "mail": "", "pdf": "", "debrief": ""}
        self._executer({"texte": "o" * 240, "utilisateur": self.alice.utilisateur,
                        "titre": "x"})
        self.assertFalse(self.espace.pose(),
                         "le locataire ne doit pas survivre au travail")

    # --------------------------------------------------- sans session, refus

    def test_sans_session_vivante_le_travail_echoue_avec_une_phrase(self):
        """Le worker emprunte la session de la personne plutot que la cle de
        service : sous BYPASSRLS, le `load()` qui rapproche une generation d'une
        offre par son URL rendrait les candidatures de tout le monde."""
        appele = []
        self.module.generate = lambda *a, **k: appele.append(1)

        self.comptes.sortir(self.alice.id)
        self._executer({"texte": "o" * 240, "utilisateur": self.alice.utilisateur,
                        "titre": "Une offre"})

        self.assertEqual(appele, [], "rien ne doit tourner sans identite")
        recents = self.file.instantane(self.alice.utilisateur)["recents"]
        self.assertEqual(len(recents), 1)
        self.assertFalse(recents[0]["ok"])
        self.assertIn("ouvre Qandi", recents[0]["erreur"])

    def test_un_travail_qui_leve_ne_tue_pas_le_worker(self):
        """S'il levait, le serveur continuerait d'accepter des jobs et n'en
        traiterait plus aucun, en silence."""
        def explose(*a, **k):
            raise RuntimeError("le modèle a refusé\nligne suivante ignorée")

        self.module.generate = explose
        self._executer({"texte": "o" * 240, "utilisateur": self.alice.utilisateur,
                        "titre": "Une offre"})
        recents = self.file.instantane(self.alice.utilisateur)["recents"]
        self.assertFalse(recents[0]["ok"])
        self.assertEqual(recents[0]["erreur"], "le modèle a refusé",
                         "seule la première ligne s’affiche")
        self.assertIsNone(self.file.instantane(self.alice.utilisateur)["actif"])

    # ------------------------------------------------------------- le depot

    def test_un_depot_ne_passe_pas_par_generate(self):
        """Sans ce test de type, `generate()` etait appele sur tout ce qui
        sortait de la file, et un depot echouait en silence — range dans
        l'historique comme une generation ratee."""
        vus = {}
        self.module.generate = lambda *a, **k: vus.setdefault("generate", True)

        from cvgen.app import depot as lecture
        vrai_analyser, vrai_enregistrer = lecture.analyser, lecture.enregistrer

        def analyser(texte, config, on_usage=None):
            vus["locataire"] = self.espace.actuel()
            return {"identite": {"nom": "Camille"}, "experiences": [], "projets": [],
                    "a_confirmer": ["Une question"], "illisible": [], "non_etaye": [],
                    "technologies": {"citees": []}}

        lecture.analyser = analyser
        self.addCleanup(lambda: setattr(lecture, "analyser", vrai_analyser))
        self.addCleanup(lambda: setattr(lecture, "enregistrer", vrai_enregistrer))

        ok, message = self.file.deposer("un CV", "cv.pdf", self.alice.utilisateur)
        self.assertTrue(ok, message)
        vrai = self.file.jobs.get_nowait()
        self.file._executer(vrai, self.config)

        self.assertNotIn("generate", vus, "un depot n'est pas une generation")
        self.assertEqual(vus.get("locataire"), self.alice.utilisateur)
        recents = self.file.instantane(self.alice.utilisateur)["recents"]
        self.assertTrue(recents[0]["ok"])
        self.assertIn("CV lu", recents[0]["resume"])

    def test_la_proposition_est_ecrite_dans_l_espace_du_locataire(self):
        from cvgen.app import depot as lecture

        vrai = lecture.analyser
        lecture.analyser = lambda *a, **k: {
            "identite": {"nom": "Camille"}, "experiences": [], "projets": [],
            "a_confirmer": [], "illisible": [], "non_etaye": [],
            "technologies": {"citees": []}}
        self.addCleanup(lambda: setattr(lecture, "analyser", vrai))

        self.file.deposer("un CV", "cv.pdf", self.alice.utilisateur)
        self.file._executer(self.file.jobs.get_nowait(), self.config)

        depots = self.espace.depots(self.alice.utilisateur)
        self.assertTrue(list(depots.glob("*.json")),
                        "la proposition doit atterrir chez son propriétaire")


if __name__ == "__main__":
    unittest.main()
