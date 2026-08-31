"""L'entite unique du suivi, et sa traduction vers la table.

Ce qui est verifie ici est ce qui justifiait l'unification : une candidature peut
exister sans document, une offre reconnue enrichit une candidature au lieu de la
dupliquer, et un abandon volontaire ne devient pas un refus d'employeur.

S'y ajoute ce que le passage en base a introduit : les champs du modele sont en
anglais, les colonnes en francais, et la traduction vit a un seul endroit. Un
nom qui ne correspond pas ne se voit pas a l'ecriture — Postgres refuse la
colonne au milieu d'une passe, sur une offre au hasard.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from faux_supabase import FausseBase, RefusRLS            # noqa: E402

MOI = "11111111-1111-4111-8111-111111111111"
AUTRE = "22222222-2222-4222-8222-222222222222"


class Modele(unittest.TestCase):
    def test_candidature_sans_document(self):
        """Le cas que l'ancien modele ne savait pas representer : une piste reperee,
        pas encore redigee. Elle vivait dans .scout.json, invisible du suivi."""
        from cvgen.app.applications import SPOTTED, Application

        a = Application(id="offre-1", company="Acme", job_title="SE")
        self.assertFalse(a.has_document)
        self.assertEqual(a.stage, SPOTTED)
        self.assertIn("has_document", a.as_dict())

    def test_document_implique_candidature(self):
        from cvgen.app.applications import Application

        a = Application(id="x", document_key="uid/uuid.pdf")
        self.assertTrue(a.has_document)

    def test_archive_et_refus_sont_distincts(self):
        """Abandonner une piste et se faire refuser sont deux faits differents.
        L'ancien modele les confondait, ce qui ecrivait une histoire fausse."""
        from cvgen.app.applications import REJECTED, Application

        abandon = Application(id="a", archived=True)
        refus = Application(id="b", stage=REJECTED)
        self.assertTrue(abandon.archived)
        self.assertNotEqual(abandon.stage, REJECTED)
        self.assertFalse(refus.archived)


class Projection(unittest.TestCase):
    def test_score_retombe_sur_l_estimation(self):
        """Sans CV, on affiche la pre-evaluation plutot que rien. Les confondre
        serait faux ; ne rien montrer, inutile."""
        from cvgen.app.applications import Application
        from cvgen.app.tracking import _to_entry

        e = _to_entry(Application(id="x", match_estimate=71))
        self.assertEqual(e.score, 71)
        self.assertFalse(e.has_document)

        e2 = _to_entry(Application(id="y", match_estimate=71, match_score=64,
                                   document_key="d.pdf"))
        self.assertEqual(e2.score, 64, "le score du CV prime sur l'estimation")


class Traduction(unittest.TestCase):
    """Modele en anglais, colonnes en francais : la charniere doit tenir."""

    def test_chaque_champ_du_modele_a_une_colonne_ou_une_raison(self):
        """Un champ ajoute au modele et oublie dans la table se perd en silence
        a l'ecriture, et revient vide a la lecture."""
        from cvgen.app.applications import Application, _VERS_BASE

        champs = set(Application.__dataclass_fields__)
        # `id` est la cle, `missing_info` vit dans la table `question` : une
        # question a un genre, une reponse et une date, ce qu'un tableau de
        # chaines ne portait pas.
        attendus = champs - {"id", "missing_info"}
        self.assertEqual(attendus, set(_VERS_BASE),
                         "un champ du modele n'a pas de colonne")

    def test_aucune_colonne_n_est_ecrite_deux_fois(self):
        from cvgen.app.applications import _VERS_BASE

        colonnes = list(_VERS_BASE.values())
        self.assertEqual(len(colonnes), len(set(colonnes)))

    def test_l_aller_retour_ne_perd_rien(self):
        from cvgen.app.applications import Application, depuis_base, vers_base

        avant = Application(
            id="abc", company="Acme", job_title="SE", location="Paris",
            url="https://exemple.test/1", source="greenhouse", posted="2026-08-01",
            relevance=77, reasons=["titre"], match_estimate=71,
            trajectory_estimate=64, verdict="oui", apports=["a"], impasses=["b"],
            match_score=88, trajectory_score=80, angle="produit", pages=1,
            matched_keywords=["python"], missing_requirements=["kubernetes"],
            cover_letter="bonjour", trims=["ligne"], stage="postulee",
            stage_at="2026-08-20T10:00:00", archived=False)
        apres = depuis_base({**vers_base(avant), "id": "abc"})
        for champ in Application.__dataclass_fields__:
            if champ == "missing_info":
                continue
            with self.subTest(champ=champ):
                self.assertEqual(getattr(apres, champ), getattr(avant, champ))

    def test_la_chaine_vide_devient_null_la_ou_la_contrainte_l_exige(self):
        """`url_absolue` exige `^https?://` ou NULL, `document_cle_non_vide`
        refuse '', et une date vide n'est pas une date. `""` est la valeur par
        defaut naturelle d'un dataclass : c'est elle qu'il faut convertir, pas
        la contrainte qu'il faut assouplir."""
        from cvgen.app.applications import Application, vers_base

        ligne = vers_base(Application(id=""))
        for colonne in ("url", "publiee_le", "genere_le", "etape_le", "document_cle"):
            with self.subTest(colonne=colonne):
                self.assertIsNone(ligne[colonne])

    def test_une_langue_inventee_retombe_sur_le_francais(self):
        """La contrainte n'accepte que fr ou en. Une valeur folle ferait echouer
        l'insertion apres la generation, donc apres avoir paye l'appel."""
        from cvgen.app.applications import Application, vers_base

        self.assertEqual(vers_base(Application(id="", language="klingon"))["langue"], "fr")


class SurLaBase(unittest.TestCase):
    """Le magasin, contre une base qui applique le RLS."""

    def setUp(self):
        from cvgen.app import espace

        self.espace = espace
        self.base = FausseBase()
        self._contexte = espace.sous(MOI, self.base.client(MOI))
        self._contexte.__enter__()
        self.addCleanup(lambda: self._contexte.__exit__(None, None, None))

    def _poser(self, utilisateur, **champs):
        ligne = {"utilisateur": utilisateur, "ecartee": False, "etape": "reperee",
                 "entreprise": "", "document_cle": None}
        ligne.update(champs)
        return self.base.poser("candidature", ligne)

    def test_load_ne_rend_que_les_siennes(self):
        """Il n'y a aucune clause `where utilisateur = ...` dans `load()`, et
        c'est voulu : c'est la politique qui filtre. Ce test verifie qu'on ne
        s'est pas remis a filtrer en Python — ce qui marcherait, jusqu'au jour
        ou on l'oublierait quelque part."""
        from cvgen.app import applications as apps

        self._poser(MOI, entreprise="A moi")
        self._poser(AUTRE, entreprise="Pas a moi")
        self.assertEqual([a.company for a in apps.load()], ["A moi"])

    def test_ecrire_pour_un_autre_est_refuse(self):
        from cvgen.app import applications as apps

        with self.espace.sous(AUTRE, self.base.client(MOI)):
            with self.assertRaises(RefusRLS):
                apps.upsert(apps.Application(id="", company="Usurpee"))

    def test_l_identifiant_vient_de_la_base(self):
        """Les anciennes cles contenaient le nom de la personne
        (`CV_prenom_nom_entreprise.pdf`) et voyageaient dans les URL."""
        from cvgen.app import applications as apps

        creee = apps.upsert(apps.Application(id="", company="Acme"))
        self.assertTrue(creee.id)
        self.assertNotIn("acme", creee.id.lower())
        self.assertRegex(creee.id, r"^[0-9a-f-]{36}$")

    def test_counts_ne_compte_que_les_siennes(self):
        """`counts()` etait l'un des cinq points sans controle de propriete."""
        from cvgen.app import applications as apps

        self._poser(MOI, etape="reperee")
        self._poser(MOI, etape="postulee")
        self._poser(AUTRE, etape="reperee")
        self._poser(MOI, etape="reperee", ecartee=True)
        c = apps.counts()
        self.assertEqual(c["total"], 2)
        self.assertEqual(c["reperee"], 1)
        self.assertEqual(c["postulee"], 1)

    def test_a_rediger_et_a_envoyer_se_distinguent_par_le_document(self):
        from cvgen.app import applications as apps

        self._poser(MOI, etape="reperee")
        self._poser(MOI, etape="reperee", document_cle=f"{MOI}/x.pdf")
        c = apps.counts()
        self.assertEqual(c["a_rediger"], 1)
        self.assertEqual(c["a_envoyer"], 1)

    def test_deplacer_la_ligne_d_un_autre_ne_change_rien(self):
        from cvgen.app import applications as apps

        sienne = self._poser(AUTRE, entreprise="Chez l'autre")
        rendu = apps.set_stage([sienne["id"]], "offre")
        self.assertEqual(rendu["changed"], 0)
        self.assertEqual(sienne["etape"], "reperee")

    def test_last_run_ne_ment_plus(self):
        """L'ancienne version rendait `saved_at`, l'horodatage de la derniere
        ecriture QUELCONQUE : deplacer une carte rajeunissait le dernier scan."""
        from cvgen.app import applications as apps

        ligne = self._poser(MOI, entreprise="A", cree_le="2026-01-01T00:00:00+00:00")
        avant = apps.last_run()
        apps.set_stage([ligne["id"]], "postulee")
        self.assertEqual(apps.last_run(), avant)


class VeilleVersMagasinUnique(SurLaBase):
    """Un scan ne doit jamais effacer ce qui a ete acquis. La pertinence et la
    fraicheur viennent de la source et se rafraichissent ; la pre-evaluation,
    l'etape et le document ont ete payes ou decides, ils se preservent."""

    def _offre(self, **kw):
        from cvgen.app.watch import Offer

        base = dict(id="t1", source="test", title="Solutions Engineer",
                    company="Acme", location="Paris, France",
                    url="https://exemple.test/1", posted="2026-08-01",
                    score=77, reasons=["titre"])
        base.update(kw)
        return Offer(**base)

    def test_offre_neuve_devient_candidature(self):
        from cvgen.app import applications as apps
        from cvgen.app import watch

        watch.save([self._offre()])
        toutes = apps.load()
        self.assertEqual(len(toutes), 1)
        self.assertEqual(toutes[0].company, "Acme")
        self.assertFalse(toutes[0].has_document, "une piste n'a pas encore de CV")

    def test_rescan_rafraichit_sans_effacer(self):
        from cvgen.app import applications as apps
        from cvgen.app import watch

        watch.save([self._offre()])
        cible = apps.load()[0]
        apps.mettre_a_jour(cible.id, {"match_estime": 67, "etape": "postulee"})

        watch.save([self._offre(score=42, reasons=["nouveau scan"])])
        apres = apps.load()
        self.assertEqual(len(apres), 1, "le rescan ne doit pas dupliquer")
        self.assertEqual(apres[0].relevance, 42, "la pertinence vient de la source")
        self.assertEqual(apres[0].match_estimate, 67, "l'evaluation payee se preserve")
        self.assertEqual(apres[0].stage, "postulee", "l'etape decidee se preserve")

    def test_rescan_n_ecrase_pas_un_document(self):
        from cvgen.app import applications as apps
        from cvgen.app import watch

        self._poser(MOI, entreprise="Acme", url="https://exemple.test/1",
                    document_cle=f"{MOI}/deja.pdf")
        watch.save([self._offre()])
        toutes = apps.load()
        self.assertEqual(len(toutes), 1,
                         "l'offre rejoint la candidature, ne la double pas")
        self.assertEqual(toutes[0].document_key, f"{MOI}/deja.pdf")

    def test_ignorer_archive_au_lieu_de_refuser(self):
        """Ecarter une piste n'est pas se faire refuser : l'ancien modele
        confondait les deux, ce qui ecrivait une histoire fausse."""
        from cvgen.app import applications as apps
        from cvgen.app import watch

        watch.save([self._offre()])
        oid = apps.load()[0].id
        watch.set_status([oid], "ignore")
        a = apps.load()[0]
        self.assertTrue(a.archived)
        self.assertNotEqual(a.stage, "refusee")

    def test_separation_repose_sur_un_fait(self):
        """`load()` ne s'appuie pas sur un statut a maintenir a la main mais sur
        la presence d'un document, qui est verifiable."""
        from cvgen.app import watch

        self._poser(MOI, entreprise="Sans CV")
        self._poser(MOI, entreprise="Avec CV", document_cle=f"{MOI}/b.pdf")
        d = watch.load()
        self.assertEqual([o["company"] for o in d["offers"]], ["Sans CV"])
        self.assertEqual([o["company"] for o in d["applied"]], ["Avec CV"])

    def test_la_pre_evaluation_ecrit_dans_les_bonnes_colonnes(self):
        """`update()` recevait des noms de champs Python et les posait dans un
        `update` SQL. La base repond « column match_estimate does not exist » —
        au milieu d'une passe, donc sur une offre au hasard."""
        from cvgen.app import applications as apps
        from cvgen.app import watch

        watch.save([self._offre()])
        oid = apps.load()[0].id
        watch.update(oid, {"match_estimate": 81, "trajectory_estimate": 70,
                           "verdict": "solide", "apports": ["x"], "impasses": []})
        a = apps.load()[0]
        self.assertEqual(a.match_estimate, 81)
        self.assertEqual(a.trajectory_estimate, 70)
        self.assertEqual(a.verdict, "solide")


class Documents(SurLaBase):
    def test_la_cle_de_stockage_est_sous_le_prefixe_du_locataire(self):
        from cvgen.app import tracking

        cle = tracking.televerser("abc-123", b"%PDF", "pdf")
        self.assertEqual(cle, f"{MOI}/abc-123.pdf")

    def test_on_ne_televerse_pas_sous_le_prefixe_d_un_autre(self):
        """La politique `objet_du_locataire` compare le premier segment a
        auth.uid() et refuse aussi les sauts de repertoire."""
        from cvgen.app import tracking

        with self.espace.sous(AUTRE, self.base.client(MOI)):
            with self.assertRaises(RefusRLS):
                tracking.televerser("abc", b"%PDF", "pdf")

    def test_le_document_se_demande_par_identifiant_pas_par_chemin(self):
        from cvgen.app import tracking

        ligne = self._poser(MOI, entreprise="Acme", intitule="SE",
                            document_cle=f"{MOI}/doc.pdf")
        self.base.objets[f"documents/{MOI}/doc.pdf"] = b"%PDF ok"
        octets, nom = tracking.document(ligne["id"])
        self.assertEqual(octets, b"%PDF ok")
        self.assertIn("Acme", nom)
        self.assertNotIn(MOI, nom, "l'identifiant de locataire ne voyage pas dans le nom")

    def test_un_identifiant_qui_n_est_pas_a_soi_ne_rend_rien(self):
        from cvgen.app import tracking

        ligne = self._poser(AUTRE, entreprise="Chez l'autre",
                            document_cle=f"{AUTRE}/doc.pdf")
        self.base.objets[f"documents/{AUTRE}/doc.pdf"] = b"%PDF secret"
        self.assertIsNone(tracking.document(ligne["id"]))


if __name__ == "__main__":
    unittest.main()
