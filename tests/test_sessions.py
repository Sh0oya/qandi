"""Les sessions survivent au serveur, et deux serveurs se voient.

CE QUE CES TESTS PROUVENT, ET COMMENT. Le dictionnaire des sessions est devenu
une table (`supabase/004_sessions.sql`), lue avec la cle de service. Ici, deux
`FauxComptes` branches sur la MEME fausse base jouent deux instances du
serveur : ce que A ecrit, B doit le voir a la requete suivante — une entree,
une sortie, un jeton renouvele. La logique testee est le vrai code de
`cvgen/app/comptes.py` ; seul l'appel reseau du renouvellement (`_rafraichir`)
est double, et il compte ses appels.

POURQUOI COMPTER LES APPELS. Le jeton de rafraichissement de Supabase ne
s'utilise qu'une fois : rejoue plus de dix secondes apres sa rotation, il tue
toute la famille, et la personne est deconnectee une heure plus tard sans
cause visible. « B renouvelle sans appeler Supabase quand A l'a deja fait »
n'est donc pas une optimisation : c'est la difference entre une session qui
tient et une session qui tombe.
"""
import contextlib
import dataclasses
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from faux_comptes import FauxComptes                    # noqa: E402
from faux_supabase import FausseBase, RefusRLS          # noqa: E402
from postgrest.exceptions import APIError               # noqa: E402

from cvgen.app.comptes import (Comptes, DUREE_SESSION, MagasinMemoire,   # noqa: E402
                               Session, _epoch, _iso, _table_absente)
from cvgen.app.espace import HorsLocataire              # noqa: E402

UN_JOUR = 24 * 3600


class DeuxInstances(unittest.TestCase):
    """A et B : deux serveurs sur la meme base. Alice et Bob entrent sur A."""

    def setUp(self):
        from cvgen.app import espace
        from cvgen.web import app as web
        from cvgen.web.file import file as travail

        self.web, self.espace, self.travail = web, espace, travail
        self._tmp = tempfile.TemporaryDirectory()
        self._vraies_donnees = espace.DONNEES
        espace.DONNEES = Path(self._tmp.name)
        self._vrais_comptes = web.comptes

        self.base = FausseBase()
        self.A = FauxComptes(web.config, self.base)
        self.B = FauxComptes(web.config, self.base)
        self.alice = self.A.inscrire("alice@exemple.test", "motdepasse-alice")
        self.bob = self.A.inscrire("bob@exemple.test", "motdepasse-bob")

    def tearDown(self):
        self.web.comptes = self._vrais_comptes
        self.travail.brancher(self._vrais_comptes)
        self.espace.DONNEES = self._vraies_donnees
        self._tmp.cleanup()

    # ------------------------------------------------------------ outils

    def _brancher(self, comptes):
        """Fait de `comptes` l'instance qui sert le HTTP : un redemarrage."""
        self.web.comptes = comptes
        self.travail.brancher(comptes)

    def _ligne(self, session) -> dict | None:
        return next((l for l in self.base.tables["session"]
                     if l["empreinte"] == session.empreinte), None)

    def _lignes_de(self, session) -> list[dict]:
        return [l for l in self.base.tables["session"]
                if l["utilisateur"] == session.utilisateur]

    def _bientot_expiree(self, session) -> None:
        self._ligne(session)["expire_a"] = _iso(time.time() + 60)

    # ---------------------------------------------------------- 1. redemarrage

    def test_1_un_redemarrage_ne_deconnecte_personne(self):
        """L'instance B n'a jamais vu Alice entrer. Elle la retrouve quand
        meme, par la ligne — et le worker aussi, pour une capture d'extension
        arrivee apres le redemarrage."""
        from fastapi.testclient import TestClient

        self._brancher(self.B)
        reprise = self.B.reprendre(self.alice.id)
        self.assertIsNotNone(reprise)
        self.assertEqual(reprise.utilisateur, self.alice.utilisateur)
        self.assertEqual(reprise.courriel, "alice@exemple.test")
        self.assertEqual(reprise.jeton, self.alice.jeton)
        self.assertIsNotNone(self.B.client_vivant(self.alice.utilisateur))

        client = TestClient(self.web.app)
        client.cookies.set(self.web.COOKIE, self.alice.id)
        self.assertEqual(client.get("/api/etat").status_code, 200)

    # ------------------------------------------------ 2. revocation croisee

    def test_2_une_sortie_sur_une_instance_se_voit_sur_l_autre(self):
        """B a la session en cache — c'est le cas difficile. Un cache qui
        ferait foi garderait Alice connectee sur B apres sa sortie sur A."""
        self.assertIsNotNone(self.B.reprendre(self.alice.id))       # cache chaud
        self.A.sortir(self.alice.id)
        self.assertIsNone(self.B.reprendre(self.alice.id))
        self.assertIsNone(self._ligne(self.alice))
        # Bob, lui, n'a rien demande.
        self.assertIsNotNone(self.B.reprendre(self.bob.id))

    # -------------------------------------------------- 3. rotation croisee

    def test_3_un_renouvellement_fait_ailleurs_est_adopte_sans_appel(self):
        sA = self.A.reprendre(self.alice.id)
        sB = self.B.reprendre(self.alice.id)
        ancien_jeton, ancien_rafraichir = sA.jeton, sA.rafraichir
        self._bientot_expiree(self.alice)

        sA = self.A.reprendre(self.alice.id)
        self.assertEqual(self.A.rafraichis, 1)
        self.assertNotEqual(sA.jeton, ancien_jeton)
        self.assertEqual(self._ligne(self.alice)["jeton"], sA.jeton)

        sB2 = self.B.reprendre(self.alice.id)
        self.assertEqual(self.B.rafraichis, 0, "B n'a rien a demander a Supabase")
        self.assertIs(sB2, sB, "le meme objet, adopte, pas un doublon")
        self.assertEqual(sB.jeton, sA.jeton)
        self.assertIsNone(sB._client, "le client portait l'ancien jeton dans son en-tete")

        # LA COURSE FINE. Un thread de B a lu la ligne AVANT le renouvellement
        # de A et entre dans `_renouveler` apres : la relecture sous verrou
        # doit lui epargner l'appel — le jeton qu'il presenterait est consomme.
        sB.jeton, sB.rafraichir, sB.expire_a = ancien_jeton, ancien_rafraichir, time.time() + 60
        self.assertTrue(self.B._renouveler(sB))
        self.assertEqual(self.B.rafraichis, 0)
        self.assertEqual(sB.jeton, sA.jeton)

    def test_3b_une_famille_morte_ferme_la_session_et_efface_la_ligne(self):
        """Supabase refuse le jeton, et la ligne porte encore celui qu'on a
        presente : personne d'autre n'a renouvele. La famille est morte, la
        personne se reconnecte — et la ligne ne reste pas a porter un JWT."""
        self.B._rafraichir = lambda rafraichir: None
        self._bientot_expiree(self.alice)
        self.assertIsNone(self.B.reprendre(self.alice.id))
        self.assertIsNone(self._ligne(self.alice))
        self.assertIsNotNone(self._ligne(self.bob))

    def test_3c_une_course_perdue_adopte_le_jeton_du_gagnant(self):
        """Supabase refuse le jeton de B parce que A vient de le consommer :
        la ligne porte le jeton de A. Ce n'est pas une deconnexion."""
        ligne = self._ligne(self.alice)

        def refuse_mais_a_a_gagne(rafraichir):
            ligne.update(jeton="jwt-de-A", rafraichir="refresh-de-A",
                         expire_a=_iso(time.time() + 3600))
            return None

        self.B._rafraichir = refuse_mais_a_a_gagne
        self._bientot_expiree(self.alice)
        session = self.B.reprendre(self.alice.id)
        self.assertIsNotNone(session)
        self.assertEqual(session.jeton, "jwt-de-A")
        self.assertEqual(session.rafraichir, "refresh-de-A")
        self.assertIsNotNone(self._ligne(self.alice))

    def test_3d_deux_renouvellements_simultanes_ne_font_qu_un_appel(self):
        """Deux threads du meme processus, la meme session, le meme instant :
        un seul doit parler a Supabase. Le second attend, puis constate."""
        session = self.B.reprendre(self.alice.id)
        self._bientot_expiree(self.alice)
        session.expire_a = time.time() + 60
        vrai = self.B._rafraichir

        def lent(rafraichir):
            time.sleep(0.2)
            return vrai(rafraichir)

        self.B._rafraichir = lent
        depart = threading.Barrier(2)
        resultats = []

        def renouveler():
            depart.wait()
            resultats.append(self.B._renouveler(session))

        fils = [threading.Thread(target=renouveler) for _ in range(2)]
        for f in fils:
            f.start()
        for f in fils:
            f.join()

        self.assertEqual(resultats, [True, True])
        self.assertEqual(self.B.rafraichis, 1)
        self.assertEqual(self._ligne(self.alice)["jeton"], session.jeton)

    def test_3f_deux_instances_simultanees_ne_font_qu_un_appel(self):
        """LE CAS QUE LE VERROU PAR SESSION NE COUVRE PAS : A et B sont deux
        processus, chacun avec son cache chaud et son verrou a lui. Seule la
        reservation en base (compare-and-set sur `renouvele_depuis`) les
        depart ; le perdant attend, relit, et adopte le jeton du gagnant. Le
        test 3d, lui, serialise deux threads du MEME processus sur le verrou :
        il ne fait jamais jouer la reservation."""
        sA = self.A.reprendre(self.alice.id)
        sB = self.B.reprendre(self.alice.id)
        self.assertIsNot(sA, sB, "deux caches, deux objets")
        ancien_jeton = sA.jeton
        self._bientot_expiree(self.alice)
        sA.expire_a = sB.expire_a = time.time() + 60
        for instance in (self.A, self.B):
            vrai = instance._rafraichir

            def lent(rafraichir, vrai=vrai):
                time.sleep(0.3)
                return vrai(rafraichir)

            instance._rafraichir = lent

        depart = threading.Barrier(2)
        resultats = []

        def renouveler(instance, session):
            depart.wait()
            resultats.append(instance._renouveler(session))

        fils = [threading.Thread(target=renouveler, args=(self.A, sA)),
                threading.Thread(target=renouveler, args=(self.B, sB))]
        for f in fils:
            f.start()
        for f in fils:
            f.join()

        self.assertEqual(resultats, [True, True])
        self.assertEqual(self.A.rafraichis + self.B.rafraichis, 1,
                         "un seul des deux a parle a Supabase")
        ligne = self._ligne(self.alice)
        self.assertNotEqual(ligne["jeton"], ancien_jeton)
        self.assertEqual(sA.jeton, ligne["jeton"])
        self.assertEqual(sB.jeton, ligne["jeton"], "le perdant a adopte, pas rejoue")
        self.assertEqual(sA.rafraichir, sB.rafraichir)
        self.assertIsNone(ligne["renouvele_depuis"], "la reservation est levee")

    def test_3g_une_ecriture_ratee_est_rejouee_et_l_objet_porte_deja_le_jeton_neuf(self):
        """Supabase a repondu, le jeton presente est CONSOMME — et PostgREST
        rate l'ecriture. Sans nouvel essai, la ligne garderait un jeton mort
        que le renouvellement suivant rejouerait ; sans l'objet pose d'abord,
        cette requete-ci partirait avec le jeton perime."""
        session = self.B.reprendre(self.alice.id)
        self._bientot_expiree(self.alice)
        vrai_ope = self.B._ope
        rates = []

        def rate_une_fois(nom, *args):
            if nom == "renouveler" and not rates:
                rates.append(nom)
                raise RuntimeError("connection reset by peer")
            return vrai_ope(nom, *args)

        self.B._ope = rate_une_fois
        session = self.B.reprendre(self.alice.id)
        self.assertIsNotNone(session)
        self.assertEqual(rates, ["renouveler"], "l'ecriture a rate une fois")
        self.assertEqual(self.B.rafraichis, 1, "et Supabase n'a pas ete rappele")
        ligne = self._ligne(self.alice)
        self.assertNotEqual(session.jeton, self.alice.jeton)
        self.assertEqual(ligne["jeton"], session.jeton, "le second essai a ecrit")
        self.assertIsNone(ligne["renouvele_depuis"])

        # Et si l'ecriture rate DEUX fois : l'erreur remonte (une base muette
        # doit se voir), mais l'objet porte le jeton neuf, pas celui que
        # Supabase vient de bruler.
        jeton_avant = session.jeton
        self._bientot_expiree(self.alice)

        def rate_toujours(nom, *args):
            if nom == "renouveler":
                raise RuntimeError("connection reset by peer")
            return vrai_ope(nom, *args)

        self.B._ope = rate_toujours
        with self.assertRaises(RuntimeError):
            self.B.reprendre(self.alice.id)
        self.assertEqual(self.B.rafraichis, 2)
        self.assertNotEqual(session.jeton, jeton_avant, "l'objet est pose avant l'ecriture")

    def test_3h_une_coupure_vers_gotrue_remonte_sans_laisser_la_reservation(self):
        """`_rafraichir` ne traduit que les refus ; une coupure reseau leve.
        Elle doit lever SANS laisser `renouvele_depuis` pose : sinon, pendant
        soixante secondes, chaque requete sur cette session, sur toute
        instance, attendrait cinq secondes le gagnant qui n'ecrira jamais."""
        self.B.reprendre(self.alice.id)
        self._bientot_expiree(self.alice)

        def coupure(rafraichir):
            raise RuntimeError("connection reset by peer")

        self.B._rafraichir = coupure
        with self.assertRaises(RuntimeError):
            self.B.reprendre(self.alice.id)
        ligne = self._ligne(self.alice)
        self.assertIsNotNone(ligne, "ce n'est pas une deconnexion")
        self.assertEqual(ligne["rafraichir"], self.alice.rafraichir)
        self.assertIsNone(ligne["renouvele_depuis"], "la reservation est levee")
        # La preuve par A : il renouvelle tout de suite, sans attendre personne.
        debut = time.monotonic()
        sA = self.A.reprendre(self.alice.id)
        self.assertEqual(self.A.rafraichis, 1)
        self.assertLess(time.monotonic() - debut, 1.0, "A n'a pas attendu un gagnant fantome")
        self.assertEqual(self._ligne(self.alice)["jeton"], sA.jeton)

    def test_3e_un_jeton_plus_recent_n_est_jamais_ecrase(self):
        """B a reserve, appelle Supabase — et pendant l'appel, quelqu'un a
        ecrit un jeton plus recent (une reservation jugee abandonnee). L'ecriture
        de B est conditionnelle : elle echoue, et B adopte au lieu d'ecraser."""
        session = self.B.reprendre(self.alice.id)
        ligne = self._ligne(self.alice)
        vrai = self.B._rafraichir

        def pendant_l_appel_quelqu_un_ecrit(rafraichir):
            ligne.update(jeton="jwt-plus-recent", rafraichir="refresh-plus-recent",
                         expire_a=_iso(time.time() + 3600), renouvele_depuis=None)
            return vrai(rafraichir)

        self.B._rafraichir = pendant_l_appel_quelqu_un_ecrit
        self._bientot_expiree(self.alice)
        session = self.B.reprendre(self.alice.id)
        self.assertEqual(self.B.rafraichis, 1)
        self.assertEqual(ligne["jeton"], "jwt-plus-recent", "la ligne plus recente reste")
        self.assertEqual(session.jeton, "jwt-plus-recent", "et B l'adopte")

    # ------------------------------------------------------- 4. fermer_tout

    def test_4_fermer_tout_ne_touche_que_les_siennes(self):
        """Sous BYPASSRLS, un delete sans filtre valide viderait la table de
        tout le monde : c'est LE geste que ce test surveille."""
        deuxieme = self.A.entrer("alice@exemple.test", "motdepasse-alice")
        self.assertEqual(len(self._lignes_de(self.alice)), 2)
        self.assertIsNotNone(self.B.reprendre(self.bob.id))          # cache chaud sur B

        self.A.fermer_tout(self.alice.utilisateur)

        self.assertEqual(self._lignes_de(self.alice), [])
        self.assertIsNone(self.A.reprendre(self.alice.id))
        self.assertIsNone(self.B.reprendre(deuxieme.id))
        self.assertIsNotNone(self.A.reprendre(self.bob.id), "Bob n'a rien demande")
        self.assertIsNotNone(self.B.reprendre(self.bob.id))
        self.assertIsNotNone(self.B.client_vivant(self.bob.utilisateur))

        avant = len(self.base.tables["session"])
        with self.assertRaises(HorsLocataire):
            self.A.fermer_tout("")
        with self.assertRaises(HorsLocataire):
            self.A.fermer_tout("pas-un-uuid")
        self.assertEqual(len(self.base.tables["session"]), avant, "rien n'a ete efface")

    # ---------------------------------------------------------- 5. inactivite

    def test_5_une_session_inactive_tombe_et_sa_ligne_avec(self):
        """C'est le controle de `reprendre` qui est teste, PAS la purge : B n'a
        jamais servi, et sa premiere operation serait la purge horaire, qui
        effacerait la ligne avant meme la lecture — le test serait vert avec
        le controle retire. En production, entre deux purges, une session
        inactive presentee a une instance deja purgee ne tient qu'a lui."""
        self.B._derniere_purge = time.time()                   # la purge est passee
        self._ligne(self.alice)["vue_le"] = _iso(time.time() - DUREE_SESSION - UN_JOUR)
        self.assertIsNone(self.B.reprendre(self.alice.id))
        self.assertIsNone(self._ligne(self.alice), "la ligne ne reste pas a porter un JWT")
        self.assertIn(("delete", "session", "service"), self.base.requetes,
                      "c'est `fermer` qui l'a otee")
        self.assertIsNotNone(self.B.reprendre(self.bob.id))

    def test_5b_vue_le_est_reecrit_apres_cinq_minutes_et_pas_avant(self):
        """« Inactivite » veut dire depuis la derniere requete, pas depuis
        l'entree : sans `toucher`, une session mourrait trente jours apres
        l'entree quelle que soit l'activite. Et pas a chaque requete non plus :
        une ecriture par requete doublerait le trafic vers la base."""
        self.B._derniere_purge = time.time()
        self._ligne(self.alice)["vue_le"] = _iso(time.time() - 10 * 60)
        self.base.requetes.clear()
        session = self.B.reprendre(self.alice.id)
        self.assertIsNotNone(session)
        self.assertIn(("update", "session", "service"), self.base.requetes)
        vue_le = _epoch(self._ligne(self.alice)["vue_le"])
        self.assertLess(abs(time.time() - vue_le), 5.0, "vue_le vient d'etre reecrit")
        self.assertLess(abs(session.vue_le - vue_le), 5.0)

        self._ligne(self.alice)["vue_le"] = _iso(time.time() - 2 * 60)
        self.base.requetes.clear()
        self.assertIsNotNone(self.B.reprendre(self.alice.id))
        self.assertNotIn(("update", "session", "service"), self.base.requetes,
                         "a deux minutes, rien ne part : la paresse")

    # ------------------------------------------------ 6. le jeton reste ici

    def test_6_le_navigateur_ne_recoit_jamais_le_jeton(self):
        """Le meme test que dans test_web, refait ici parce que la ligne est
        un endroit de plus ou le jeton vit : elle ne doit porter ni le cookie
        ni rien qui permette de le refaire."""
        from fastapi.testclient import TestClient

        self._brancher(self.B)
        client = TestClient(self.web.app)
        client.cookies.set(self.web.COOKIE, self.alice.id)
        r = client.get("/reglages")
        self.assertEqual(r.status_code, 200)
        entetes = " ".join(f"{c}: {v}" for c, v in r.headers.items())
        for secret in (self.alice.jeton, self.alice.rafraichir, self.alice.id):
            self.assertNotIn(secret, r.text)
            self.assertNotIn(secret, entetes)
        # La ligne porte l'empreinte, jamais l'identifiant du cookie.
        self.assertNotIn(self.alice.id, json.dumps(self.base.tables["session"]))
        self.assertEqual(self._ligne(self.alice)["empreinte"], self.alice.empreinte)
        # Et comme le magasin est en base, Reglages ne s'en plaint pas.
        self.assertNotIn("vivent en mémoire", r.text)

    # ------------------------------------------------------------- 7. repli

    def test_7_sans_la_table_on_retombe_en_memoire_en_le_disant(self):
        """PostgREST rend PGRST205 pour une table hors de son cache de schema,
        pas « relation does not exist ». Le repli doit reconnaitre CE code."""
        del self.base.tables["session"]
        erreurs = io.StringIO()
        with contextlib.redirect_stderr(erreurs):
            comptes = FauxComptes(self.web.config, self.base)
            session = comptes.inscrire("carole@exemple.test", "motdepasse-carole")
            self.assertIs(comptes.reprendre(session.id), session)
        self.assertFalse(comptes.persistant())
        self.assertIn("004_sessions.sql", erreurs.getvalue())
        self.assertIsNotNone(comptes.client_vivant(session.utilisateur))

        # Et Reglages le dit A L'EXPLOITANT — teste ici par la POSITIVE :
        # test_6 ne verifie que l'absence de la phrase quand le magasin est en
        # base. Un abonne, lui, ne voit pas cette note : elle ne lui sert a
        # rien (test_ecrans le tient).
        from fastapi.testclient import TestClient

        self._brancher(comptes)
        client = TestClient(self.web.app)
        client.cookies.set(self.web.COOKIE, session.id)
        avant = self.web.config.exploitant
        self.web.config.exploitant = True
        try:
            r = client.get("/reglages")
        finally:
            self.web.config.exploitant = avant
        self.assertEqual(r.status_code, 200)
        self.assertIn("vivent en mémoire", r.text)
        self.assertIn("004_sessions.sql", r.text)

        comptes.sortir(session.id)
        self.assertIsNone(comptes.reprendre(session.id))

    def test_7b_sans_cle_de_service_on_retombe_en_memoire_en_le_disant(self):
        sans_cle = dataclasses.replace(self.web.config, supabase_cle_service="")
        erreurs = io.StringIO()
        with contextlib.redirect_stderr(erreurs):
            comptes = Comptes(sans_cle)
            session = Session(id="cookie-de-test", utilisateur=self.alice.utilisateur,
                              courriel="alice@exemple.test", jeton="j", rafraichir="r",
                              expire_a=time.time() + 3600, vue_le=time.time())
            comptes._enregistrer(session)
            self.assertIs(comptes.reprendre("cookie-de-test"), session)
        self.assertFalse(comptes.persistant())
        self.assertIsInstance(comptes._magasin, MagasinMemoire)
        self.assertIn("SUPABASE_SERVICE_KEY", erreurs.getvalue())
        self.assertEqual(len(self._lignes_de(self.alice)), 1,
                         "rien n'est parti vers la base : Alice n'y a que sa ligne d'entree")

    def test_7c_toute_autre_erreur_remonte(self):
        """Un repli qui avalerait une base muette serait un repli qu'on ne
        voit pas : seule la table absente declenche la bascule.

        TOUTES les operations sont muettes, la purge comprise : c'est elle la
        premiere operation de `reprendre`. Si elle reussissait, le magasin
        serait confirme avant l'erreur, et la discrimination de
        `_table_absente` ne serait jamais exercee — un repli sur n'importe
        quelle erreur laisserait ce test vert."""
        class BaseMuette:
            def __getattr__(self, nom):
                def muette(*args):
                    raise RuntimeError("connection refused")
                return muette

        muette = BaseMuette()
        comptes = Comptes(self.web.config, magasin=muette)
        with self.assertRaises(RuntimeError):
            comptes.reprendre("n-importe-quoi")
        self.assertIs(comptes._magasin, muette, "aucune bascule sur une autre erreur")
        self.assertFalse(comptes._magasin_confirme, "et rien n'a ete confirme")
        # La seconde fois, la purge est passee : c'est `lire` qui est muet.
        with self.assertRaises(RuntimeError):
            comptes.reprendre("n-importe-quoi")
        self.assertIs(comptes._magasin, muette)

    def test_7d_la_table_absente_bascule_aussi_hors_de_la_purge(self):
        """Dans test_7, la premiere operation est la purge horaire. Ici elle
        est deja passee : c'est `ecrire` qui recoit PGRST205."""
        del self.base.tables["session"]
        comptes = FauxComptes(self.web.config, self.base)
        comptes._derniere_purge = time.time()
        with contextlib.redirect_stderr(io.StringIO()):
            session = comptes.inscrire("carole@exemple.test", "motdepasse-carole")
        self.assertFalse(comptes.persistant())
        self.assertIs(comptes.reprendre(session.id), session)

    def test_7e_une_colonne_absente_n_est_pas_une_table_absente(self):
        """PGRST204 (colonne absente) parle aussi de « schema cache » et de
        « session » : une 004 appliquee a moitie ne doit pas basculer toutes
        les sessions en memoire en disant « applique 004 »."""
        self.assertTrue(_table_absente(APIError({
            "code": "PGRST205", "hint": None, "details": None,
            "message": "Could not find the table 'public.session' in the schema cache"})))
        self.assertFalse(_table_absente(APIError({
            "code": "PGRST204", "hint": None, "details": None,
            "message": "Could not find the 'renouvele_depuis' column of 'session' "
                       "in the schema cache"})))
        self.assertFalse(_table_absente(RuntimeError("schema cache : session")))
        self.assertFalse(_table_absente(RuntimeError("connection refused")))

    # ------------------------------------------------------ 8. session_de

    def test_8_session_de_rend_la_plus_recemment_vue(self):
        """C'est celle que l'extension emprunte : la plus recente, pas la
        premiere venue du dictionnaire."""
        deuxieme = self.A.entrer("alice@exemple.test", "motdepasse-alice")
        self._ligne(self.alice)["vue_le"] = _iso(time.time() - 120)
        self._ligne(deuxieme)["vue_le"] = _iso(time.time() - 60)
        self.assertEqual(self.B.session_de(self.alice.utilisateur).empreinte,
                         deuxieme.empreinte)
        self._ligne(self.alice)["vue_le"] = _iso(time.time() - 30)
        self.assertEqual(self.B.session_de(self.alice.utilisateur).empreinte,
                         self.alice.empreinte)
        self.assertIsNone(self.B.session_de(
            "00000000-0000-4000-8000-000000000000"))
        # Sous la cle de service, un uid mal forme ne part pas vers la base :
        # un 500 (type uuid) la ou « personne » est la reponse.
        self.base.requetes.clear()
        self.assertIsNone(self.B.session_de("pas-un-uuid"))
        self.assertIsNone(self.B.session_de(""))
        self.assertEqual(self.base.requetes, [], "aucune requete n'est partie")

    # ------------------------------------------- 9. aucune politique = rien

    def test_9_un_client_de_personne_ne_lit_rien_dans_session(self):
        """La table n'a aucune politique et `revoke all` pour anon et
        authenticated : le double doit etre AUSSI ferme que la base, sinon un
        `session_de` ecrit avec le client de la personne passerait ici et
        rendrait vide en production."""
        self.assertTrue(self._lignes_de(self.alice), "la ligne existe bien")
        client = self.base.client(self.alice.utilisateur)
        self.assertEqual(client.table("session").select("*").execute().data, [])
        self.assertEqual(client.table("session").select("*").eq(
            "utilisateur", self.alice.utilisateur).execute().data, [])
        with self.assertRaises(RefusRLS):
            client.table("session").delete().eq(
                "utilisateur", self.alice.utilisateur).execute()
        with self.assertRaises(RefusRLS):
            client.table("session").update({"jeton": "x"}).eq(
                "utilisateur", self.alice.utilisateur).execute()
        self.assertTrue(self._lignes_de(self.alice), "et elle est intacte")
        # Le client de service, lui, la voit : c'est lui que le magasin porte.
        self.assertEqual(len(self.base.service().table("session").select("*").execute().data),
                         len(self.base.tables["session"]))

    # ---------------------------------------------------------- 10. purge

    def test_10_purger_retire_les_lignes_mortes_et_laisse_les_autres(self):
        """Une ligne dont le cookie a disparu n'est plus jamais presentee :
        sans purge, elle porterait un JWT et un jeton de rafraichissement —
        qui, par defaut chez Supabase, n'expire jamais."""
        self._ligne(self.alice)["vue_le"] = _iso(time.time() - DUREE_SESSION - UN_JOUR)
        self._ligne(self.bob)["vue_le"] = _iso(time.time() - DUREE_SESSION + UN_JOUR)
        self.B.purger()
        self.assertIsNone(self._ligne(self.alice))
        self.assertIsNotNone(self._ligne(self.bob))
        self.assertIsNotNone(self.B.reprendre(self.bob.id))

    def test_10b_purger_balaie_aussi_le_cache_local(self):
        """Un objet `Session` en cache porte un JWT et un jeton de
        rafraichissement ; il ne sortait du dictionnaire que si son empreinte
        etait presentee de nouveau. Une sortie faite sur l'autre instance, ou
        un cookie expire, y laissait un fantome pour toujours."""
        vieux = time.time() - DUREE_SESSION - UN_JOUR
        sA = self.B.reprendre(self.alice.id)
        sBob = self.B.reprendre(self.bob.id)
        self.B._verrou_de(self.alice.empreinte)
        self.assertIn(self.alice.empreinte, self.B._sessions)
        # Trente et un jours passent sans que le cookie d'Alice revienne sur B.
        self._ligne(self.alice)["vue_le"] = _iso(vieux)
        sA.vue_le = vieux

        self.B.purger()

        self.assertNotIn(self.alice.empreinte, self.B._sessions)
        self.assertNotIn(self.alice.empreinte, self.B._renouvellements)
        self.assertIs(self.B._sessions.get(self.bob.empreinte), sBob, "Bob reste")


if __name__ == "__main__":
    unittest.main()
