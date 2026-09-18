"""La discussion avec l'IA est un echange — sans que le modele ecrive jamais.

CE QUE CES TESTS PROUVENT. Un parcours fait a la main a montre que la discussion
s'arretait apres un seul appel (le compteur de tours comptait les sujets), que
les questions arrivaient nues (sans leur `pourquoi`), qu'un « je ne sais pas »
pouvait etre repose, que le rangement disait un compte et jamais CE qui etait
entre, qu'un refus ne se corrigeait pas, et que le modele ne pouvait pas
relancer. Chaque test ici tient une de ces promesses contre un faux modele :
`llm.call` est double, la base est la fausse Supabase qui applique le RLS, et
rien ne passe par le reseau.

LA REGLE QUI NE BOUGE PAS est verifiee au passage : le modele ne fait que
demander (schema de questions et relances sans champ pour affirmer), et chaque
ajout cite un fragment de la reponse designee, verifie en Python.

Meme socle que test_bienvenue : un compte `neuf` qui n'a rien fait.
"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import faux_supabase                                        # noqa: E402
from test_bienvenue import Parcours, _etape                 # noqa: E402

RACINE = Path(__file__).resolve().parent.parent
STATIC = RACINE / "cvgen" / "web" / "static"
GABARITS = RACINE / "cvgen" / "web" / "templates"

QUESTION_MODELE = {
    "texte": "Quel volume de données traitais-tu chaque semaine chez Nexalis ?",
    "sujet": "experience:nexalis",
    "pourquoi": "Un volume rend l’expérience comparable à ce qu’une offre demande.",
    "exemple": "Environ 2 millions de lignes par semaine, sur 40 magasins.",
}

REPONSE_MODELE = {"questions": [QUESTION_MODELE], "suffisant": False,
                  "reste_a_couvrir": ["les chiffres"]}


def _volet_discussion(page: str) -> str:
    return page.split('data-volet="discussion"')[1].split('data-volet="cible"')[0]


class Discussion(Parcours):
    """Le faux modele : il note ce qu'on lui envoie et rend ce qu'on lui dit."""

    def setUp(self):
        super().setUp()
        from cvgen.adapters import llm

        self.appels = []
        self.rendre = dict(REPONSE_MODELE)
        vrai = llm.call
        moi = self

        def faux(engine, system, sources, user, schema, model, api_key="",
                 oauth_token="", on_usage=None):
            moi.appels.append({"system": system, "user": user, "schema": schema})
            rendu = moi.rendre
            return rendu(user, schema) if callable(rendu) else rendu

        llm.call = faux
        self.addCleanup(lambda: setattr(llm, "call", vrai))

    # ------------------------------------------------------------ outils

    def _questions(self, compte=None):
        compte = compte or self.neuf
        return [q for q in self.base.tables["question"]
                if q["utilisateur"] == compte.utilisateur]

    def _repondre(self, ident, texte):
        r = self.vierge.post("/api/questions/repondre", json={"id": ident, "texte": texte})
        self.assertEqual(r.status_code, 200, r.text)

    def _suivantes(self):
        r = self.vierge.post("/api/questions/suivantes")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _verser(self):
        r = self.vierge.post("/api/questions/verser")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()


# ==================================================== A2.2 / A2.3 : les tours


class LesToursSontDesTours(Discussion):
    def test_deux_appels_de_suite_font_deux_appels_modele(self):
        """Le compteur comptait les sujets distincts : un seul appel (trois ou
        quatre questions a sujets differents, plus « depot ») atteignait le
        plafond, et le second etait refuse avec « le modele estime en savoir
        assez »."""
        self._question()                      # une question du depot, sujet « depot »
        premier = self._suivantes()
        self.assertEqual(premier["tour"], 1)
        self.assertEqual(premier["fin"], "")
        self.rendre = {"questions": [{"texte": "Combien de magasins couvrait ton reporting ?",
                                      "sujet": "chiffres:reporting", "pourquoi": "p"}],
                       "suffisant": False, "reste_a_couvrir": []}
        second = self._suivantes()
        self.assertEqual(len(self.appels), 2, "le second appel doit avoir lieu")
        self.assertEqual(second["tour"], 2)
        tours = sorted({q.get("tour") for q in self._questions() if q.get("tour")})
        self.assertEqual(tours, [1, 2], "chaque question porte le tour de son lot")

    def test_la_fin_vient_au_cinquieme_tour_et_se_distingue_de_l_avis_du_modele(self):
        """Deux fins distinctes : `suffisant` est l'avis du modele, `fin` est
        le plafond. Le plafond refuse SANS appeler le modele."""
        distinctes = ["Quelle taille avait ton équipe chez Nexalis ?",
                      "Combien de magasins couvrait le reporting hebdomadaire ?",
                      "Quel outil produisait les tableaux de bord ?",
                      "Quelle certification prépares-tu en ce moment ?"]
        for i, texte in enumerate(distinctes):
            self.rendre = {"questions": [{"texte": texte, "sujet": f"sujet{i}", "pourquoi": "p"}],
                           "suffisant": False, "reste_a_couvrir": []}
            rendu = self._suivantes()
            self.assertEqual(rendu["tour"], i + 1)
            self.assertEqual(rendu["ecartees"], 0)
        cinquieme = self._suivantes()
        self.assertEqual(cinquieme["fin"], "assez de tours")
        self.assertFalse(cinquieme["suffisant"], "le modele n'a rien estime : c'est le plafond")
        self.assertEqual(cinquieme["questions"], [])
        self.assertEqual(len(self.appels), 4)

    def test_les_questions_du_depot_ne_comptent_pas_comme_un_tour(self):
        self._question("Première question du dépôt sur Nexalis ?")
        self._question("Seconde question du dépôt sur la formation ?")
        self.assertEqual(self._suivantes()["tour"], 1)

    def test_le_script_distingue_les_deux_fins(self):
        source = (STATIC / "discussion.js").read_text(encoding="utf-8")
        self.assertIn('d.fin === "assez de tours"', source)
        self.assertIn("Quatre tours, c’est le maximum pour aujourd’hui", source)
        self.assertIn("pour chaque expérience, une réalisation et un chiffre", source)


# ============================================ A2.4 : plus d'appel non demande


class PasDAppelSansDemande(Discussion):
    def test_le_gabarit_dit_combien_de_questions_sont_connues(self):
        self._a_l_etape("discussion")
        self.assertRegex(self.vierge.get("/bienvenue").text,
                         r'id="parcours"[^>]*data-questions-connues="0"')
        ident = self._question()
        self.assertRegex(self.vierge.get("/bienvenue").text,
                         r'id="parcours"[^>]*data-questions-connues="1"')
        # Une question repondue reste connue : on ne rappelle pas le modele
        # parce que les cartes ouvertes ont disparu.
        self._repondre(ident, "De mars 2023 à août 2025, en CDI.")
        self.assertRegex(self.vierge.get("/bienvenue").text,
                         r'id="parcours"[^>]*data-questions-connues="1"')

    def test_le_script_n_appelle_que_si_rien_n_est_connu(self):
        source = (STATIC / "bienvenue.js").read_text(encoding="utf-8")
        self.assertIn('racine.dataset.questionsConnues === "0"', source)
        self.assertNotIn('!racine.querySelector(".repondue")', source)

    def test_les_reponses_deja_donnees_sont_rendues(self):
        """La variable `repondues` existait et n'etait pas utilisee : apres un
        rechargement, la personne ne voyait plus ce qu'elle avait dit."""
        ident = self._question()
        self._repondre(ident, "De mars 2023 à août 2025, en CDI.")
        self._a_l_etape("discussion")
        volet = _volet_discussion(self.vierge.get("/bienvenue").text)
        self.assertRegex(volet, r'class="repondue" data-question="' + ident + '"')
        self.assertIn("De mars 2023 à août 2025, en CDI.", volet)
        self.assertNotIn(f'class="demande" data-question="{ident}"', volet)


# ====================================== A2.5 : pourquoi et exemple visibles


class PourquoiEtExemple(Discussion):
    def test_pourquoi_et_exemple_sont_ecrits_puis_rendus(self):
        self._suivantes()
        ligne = self._questions()[0]
        self.assertEqual(ligne["pourquoi"], QUESTION_MODELE["pourquoi"])
        self.assertEqual(ligne["exemple"], QUESTION_MODELE["exemple"])
        self.assertEqual(ligne["tour"], 1)

        self._a_l_etape("discussion")
        volet = _volet_discussion(self.vierge.get("/bienvenue").text)
        self.assertIn(f'data-question="{ligne["id"]}"', volet)
        self.assertRegex(volet, r'class="demande__pourquoi">' + re.escape(QUESTION_MODELE["pourquoi"]))
        # « Pour quelqu'un d'autre » : la phrase du modele ne se lit jamais
        # comme un fait sur soi.
        self.assertIn('placeholder="Par exemple, pour quelqu’un d’autre : ' + QUESTION_MODELE["exemple"], volet)

    def test_un_exemple_qui_parle_du_cas_de_la_personne_n_est_pas_garde(self):
        """La consigne demande un cas invente et manifestement different ; sur
        un vrai profil, le modele a rendu une affirmation inventee SUR
        l'employeur reel, dans la zone de reponse de la personne. Une consigne
        n'est pas une garantie : la garde est en Python."""
        self._profil_fini(self.neuf, contenu={
            "profile": {}, "experience": {"nexalis": {"employeur": "Nexalis",
                                                      "intitule": "Data analyst"}},
            "tech_stack": {"citees_cv": ["Power BI"]}})
        self.rendre = {"questions": [
            {"texte": "Quel volume de données traitais-tu chaque semaine ?",
             "sujet": "experience:nexalis", "pourquoi": "p",
             "exemple": "Chez Nexalis, j’ai traité 2 millions de lignes par semaine."},
            {"texte": "Quel outil produisait les tableaux de bord ?",
             "sujet": "outils", "pourquoi": "p",
             "exemple": "Des tableaux de bord Power BI rafraîchis chaque nuit."},
            {"texte": "Combien de magasins couvrait ton reporting ?",
             "sujet": "chiffres", "pourquoi": "p",
             "exemple": "Une quarantaine de points de vente, sur deux régions."},
        ], "suffisant": False, "reste_a_couvrir": []}
        rendu = self._suivantes()
        exemples = {q["texte"]: q["exemple"] for q in rendu["questions"]}
        self.assertEqual(exemples["Quel volume de données traitais-tu chaque semaine ?"], "")
        self.assertEqual(exemples["Quel outil produisait les tableaux de bord ?"], "")
        self.assertEqual(exemples["Combien de magasins couvrait ton reporting ?"],
                         "Une quarantaine de points de vente, sur deux régions.")
        en_base = {q["texte"]: q.get("exemple") for q in self._questions()}
        self.assertFalse(en_base["Quel volume de données traitais-tu chaque semaine ?"])
        self.assertFalse(en_base["Quel outil produisait les tableaux de bord ?"])
        self.assertTrue(en_base["Combien de magasins couvrait ton reporting ?"])
        self._a_l_etape("discussion")
        volet = _volet_discussion(self.vierge.get("/bienvenue").text)
        self.assertNotIn("Chez Nexalis, j’ai traité", volet)
        self.assertNotIn("Power BI rafraîchis", volet)

    def test_une_question_du_depot_a_un_pourquoi_generique(self):
        from cvgen.app import bienvenue

        self._question()
        self._a_l_etape("discussion")
        self.assertIn(bienvenue.POURQUOI_DEPOT, _volet_discussion(self.vierge.get("/bienvenue").text))

    def test_la_route_ne_rend_que_des_questions(self):
        """Le schema de questions n'a aucun champ qui affirme, et la route ne
        rend rien de plus que ce que le schema permet — MEME QUAND LE MODELE
        ECRIT A COTE. `additionalProperties: false` n'est pas applique cote
        API, et un vrai appel a rendu une cle « pourwhy » : la projection est
        en Python. `exemple` reste facultatif : vide quand il n'existe pas."""
        from cvgen.core.cv.entretien import QUESTIONS_SCHEMA

        permis = set(QUESTIONS_SCHEMA["properties"]["questions"]["items"]["properties"])
        self.assertEqual(permis, {"texte", "sujet", "pourquoi", "exemple"})
        self.rendre = {"questions": [
            {"texte": "Quel outil produisait les tableaux de bord ?", "sujet": "outils",
             "pourquoi": "p", "pourwhy": "une cle hors schema", "valeur": "affirmation"}],
            "suffisant": False, "reste_a_couvrir": []}
        questions = self._suivantes()["questions"]
        self.assertEqual(len(questions), 1)
        self.assertEqual(set(questions[0]), permis)
        self.assertEqual(questions[0]["exemple"], "")
        self.assertNotIn("valeur", self._questions()[0])


# ================================================ A2.6 : pas de redite


class JeNeSaisPasNEstPlusRepose(Discussion):
    def test_une_question_passee_rendue_par_le_modele_n_est_pas_inseree(self):
        """« Je ne sais pas » ecrit `reponse = ''` ; la question sortait de
        l'historique donne au modele, qui pouvait la reposer mot pour mot."""
        ident = self._question("Sur quelle période exactement as-tu travaillé chez Nexalis ?")
        self._repondre(ident, "")            # je ne sais pas
        self.rendre = {"questions": [{"texte": "Sur quelle période as-tu travaillé chez Nexalis ?",
                                      "sujet": "depot", "pourquoi": "p"}],
                       "suffisant": False, "reste_a_couvrir": []}
        rendu = self._suivantes()
        self.assertEqual(rendu["ecartees"], 1)
        self.assertEqual(rendu["questions"], [])
        self.assertEqual(len(self._questions()), 1, "zero insertion")
        # Et le modele a ete prevenu : la question passee est dans l'historique, annotee.
        self.assertIn("Sur quelle période exactement", self.appels[0]["user"])
        self.assertIn("(sans réponse — ne pas reposer)", self.appels[0]["user"])

    def test_une_question_deja_ouverte_n_est_pas_doublee(self):
        self._question("Quel volume de données traitais-tu chaque semaine chez Nexalis ?")
        rendu = self._suivantes()
        self.assertEqual(rendu["ecartees"], 1)
        self.assertEqual(len(self._questions()), 1)

    def test_le_script_dit_les_ecartees(self):
        source = (STATIC / "discussion.js").read_text(encoding="utf-8")
        self.assertIn("ressemblait à une déjà posée", source)


# ====================================== A2.7 / A2.8 : le rangement dit et se corrige


class LeRangement(Discussion):
    REPONSE = ("Chez Nexalis j’ai construit le reporting des ruptures de stock : le délai "
               "est passé de deux jours à trois heures sur 42 magasins.")

    def _profil_avec_nexalis(self):
        self._profil_fini(self.neuf, contenu={
            "profile": {"nom": "Camille"},
            "experience": {"nexalis": {"employeur": "Nexalis", "intitule": "Data analyst",
                                       "realisations": []}}})

    def test_ajoutes_est_une_liste_avec_la_citation(self):
        self._profil_avec_nexalis()
        ident = self._question()
        self._repondre(ident, self.REPONSE)
        self.rendre = {"ajouts": [{"bloc": "experience", "cle": "nexalis",
                                   "valeur": "Reporting des ruptures de stock : deux jours → trois heures",
                                   "citation": "le délai est passé de deux jours à trois heures",
                                   "question": "1"}],
                       "signale": [], "relances": []}
        verse = self._verser()
        self.assertEqual(verse["combien"], 1)
        self.assertEqual(len(verse["ajoutes"]), 1)
        ajout = verse["ajoutes"][0]
        self.assertEqual(ajout["citation"], "le délai est passé de deux jours à trois heures")
        self.assertEqual(ajout["ou"], "Chez Nexalis")
        self.assertEqual(ajout["bloc"], "experience")
        self.assertIn("Reporting des ruptures", ajout["valeur"])
        self.assertEqual(self._ligne()["contenu"]["experience"]["nexalis"]["realisations"],
                         ["Reporting des ruptures de stock : deux jours → trois heures"])
        self.assertTrue(self._questions()[0]["versee_le"])

    def test_le_script_montre_chaque_ajout_avec_sa_citation(self):
        source = (STATIC / "discussion.js").read_text(encoding="utf-8")
        self.assertIn('cite.className = "lu__cite"', source)
        self.assertIn("ajoutes.map(ligneAjout)", source)
        # La citation a la meme forme sur les deux pages : la classe vit dans
        # la feuille commune, plus dans le <style> du parcours.
        commun = (STATIC / "mise-en-page.css").read_text(encoding="utf-8")
        self.assertIn(".lu__cite {", commun)
        self.assertNotIn(".lu__cite {", (GABARITS / "bienvenue.html").read_text(encoding="utf-8"))

    def test_un_refus_laisse_la_question_non_versee_et_se_dit_structure(self):
        """La question etait marquee versee meme quand son ajout etait refuse :
        « reformule avec tes mots » n'avait plus aucun champ ou s'appliquer."""
        self._profil_avec_nexalis()
        bonne = self._question("Sur quelle période as-tu travaillé chez Nexalis ?")
        inventee = self._question("Quel est ton niveau sur Kubernetes ?")
        self._repondre(bonne, self.REPONSE)
        self._repondre(inventee, "Je l’ai vu une fois en formation, sans l’utiliser.")
        self.rendre = {"ajouts": [
            {"bloc": "experience", "cle": "nexalis",
             "valeur": "Reporting des ruptures de stock",
             "citation": "le délai est passé de deux jours à trois heures", "question": "1"},
            {"bloc": "tech_stack", "cle": "",
             "valeur": "Expert Kubernetes depuis cinq ans",
             "citation": "expert Kubernetes depuis cinq ans", "question": "2"},
        ], "signale": [], "relances": []}
        verse = self._verser()

        self.assertEqual(verse["combien"], 1)
        self.assertEqual(len(verse["non_etayes"]), 1)
        refus = verse["non_etayes"][0]
        self.assertEqual(refus["valeur"], "Expert Kubernetes depuis cinq ans")
        self.assertIn("pas dans ta réponse", refus["motif"])
        self.assertEqual(refus["repere"], "2")
        self.assertEqual(refus["question"], inventee)
        self.assertEqual(refus["reponse"], "Je l’ai vu une fois en formation, sans l’utiliser.")
        self.assertTrue(refus["a_corriger"])

        par_id = {q["id"]: q for q in self._questions()}
        self.assertTrue(par_id[bonne]["versee_le"], "tous ses ajouts sont passes")
        self.assertIsNone(par_id[inventee].get("versee_le"), "un ajout refuse : elle reste a corriger")
        self.assertNotIn("Expert Kubernetes depuis cinq ans",
                         (self._ligne()["contenu"].get("tech_stack") or {}).get("confirmees", []))

    def test_une_citation_trop_courte_est_un_avis_pas_une_carte_a_rouvrir(self):
        """Un avis, donc la question est VERSEE. La laisser a ranger sans
        carte rouverte, c'etait « Ranger 1 reponse » a jamais : un appel
        modele par clic, pour le meme avis."""
        ident = self._question()
        self._repondre(ident, self.REPONSE)
        self.rendre = {"ajouts": [{"bloc": "atouts", "cle": "", "valeur": "Nexalis",
                                   "citation": "Nexalis", "question": "1"}],
                       "signale": [], "relances": []}
        verse = self._verser()
        refus = verse["non_etayes"][0]
        self.assertIn("trop courte", refus["motif"])
        self.assertFalse(refus["a_corriger"])
        self.assertTrue(self._questions()[0]["versee_le"], "un avis ne laisse rien a ranger")
        self.assertNotIn("Nexalis", (self._ligne().get("contenu") or {}).get("atouts") or [])
        # Le second rangement n'a rien a envoyer : un seul appel modele.
        self.assertEqual(self._verser()["combien"], 0)
        self.assertEqual(len(self.appels), 1)
        self.assertEqual(self.vierge.get("/profil").text.count('class="repondue"'), 0)

    def test_deux_rangements_de_la_meme_reponse_ne_doublent_pas_un_projet(self):
        """`projects` etait le seul bloc sans dedoublonnage : chaque rangement
        d'une reponse deja rangee y ajoutait la meme ligne."""
        self._profil_fini(self.neuf, contenu={
            "profile": {}, "projects": [{"nom": "Reporting des ruptures de stock",
                                         "quoi": "Reporting des ruptures de stock"}]})
        ident = self._question()
        self._repondre(ident, self.REPONSE)
        self.rendre = {"ajouts": [{"bloc": "projects", "cle": "",
                                   "valeur": "Reporting des ruptures de stock",
                                   "citation": "le reporting des ruptures de stock",
                                   "question": "1"}],
                       "signale": [], "relances": []}
        self._verser()
        self.assertEqual(len(self._ligne()["contenu"]["projects"]), 1)

    def test_profil_rend_les_reponses_qui_attendent(self):
        """Sur /profil, une reponse refusee n'avait aucune existence hors du
        stockage de session : « Ranger 1 reponse » sans dire laquelle, et la
        carte rouverte par le script ne trouvait rien a remplacer."""
        ident = self._question()
        self._repondre(ident, self.REPONSE)
        page = self.vierge.get("/profil").text
        self.assertIn(f'class="repondue" data-question="{ident}"', page)
        self.assertIn("Chez Nexalis j’ai construit le reporting", page)
        self.assertIn('data-attente="1"', page)

    def test_le_script_ne_rappelle_pas_le_modele_sans_geste_nouveau(self):
        """Une reponse refusee, pas corrigee : « Ranger » la renvoyait telle
        quelle au modele a chaque clic, qui refusait a nouveau."""
        source = (STATIC / "discussion.js").read_text(encoding="utf-8")
        self.assertIn("Discussion.prototype.rienDeNeuf", source)
        self.assertRegex(source, r"if \(this\.rienDeNeuf\(\)\) \{\s*this\.dire\(SANS_CHANGEMENT\);")
        self.assertIn("Ta réponse n’a pas changé depuis le dernier rangement", source)
        self.assertIn("if (discussion.rienDeNeuf()) return aller(\"cible\");",
                      (STATIC / "bienvenue.js").read_text(encoding="utf-8"))

    def test_repondre_remet_versee_le_a_null(self):
        ident = self._question()
        self._repondre(ident, self.REPONSE)
        self.rendre = {"ajouts": [], "signale": [], "relances": []}
        self._verser()
        self.assertTrue(self._questions()[0]["versee_le"])
        self._repondre(ident, "Deux ans et cinq mois, de mars 2023 à août 2025.")
        self.assertIsNone(self._questions()[0]["versee_le"])

    def test_le_script_rouvre_la_carte_avec_l_ancienne_reponse(self):
        source = (STATIC / "discussion.js").read_text(encoding="utf-8")
        self.assertIn("Discussion.prototype.rouvrir", source)
        self.assertIn("zone.value = refus.reponse", source)
        self.assertIn("mais cette phrase n’est pas dans ta réponse. Si c’est vrai, écris-le avec tes mots.", source)
        self.assertIn('mot.className = "demande__refus"', source)
        self.assertIn(".demande__refus", (STATIC / "mise-en-page.css").read_text(encoding="utf-8"))


# ================================================ A2.9 : le modele relance


class LesRelances(Discussion):
    def test_une_relance_devient_une_question_ouverte(self):
        # Un tour du modele d'abord : la relance doit rejoindre CE tour, pas
        # en ouvrir un de plus — sinon trois rangements epuisent le plafond.
        self._suivantes()
        ident = self._question()
        self._repondre(ident, "On a beaucoup gagné en temps sur le reporting hebdomadaire.")
        self.rendre = {"ajouts": [], "signale": [],
                       "relances": [{"texte": "Combien de temps le reporting prenait-il avant, et après ?",
                                     "pourquoi": "Un gain sans chiffre ne se prouve pas.",
                                     "repere": "1"}]}
        verse = self._verser()
        self.assertEqual(len(verse["relances"]), 1)
        self.assertEqual(verse["relances"][0]["question"], ident)

        ouvertes = [q for q in self._questions()
                    if q.get("reponse") is None and str(q.get("sujet") or "").startswith("relance:")]
        self.assertEqual(len(ouvertes), 1)
        relance = ouvertes[0]
        self.assertEqual(relance["texte"], "Combien de temps le reporting prenait-il avant, et après ?")
        self.assertEqual(relance["sujet"], "relance:1")
        self.assertEqual(relance["pourquoi"], "Un gain sans chiffre ne se prouve pas.")
        self.assertEqual(relance["tour"], 1, "le tour courant, pas un tour de plus")
        self.assertEqual(max(q.get("tour") or 0 for q in self._questions()), 1)

        self._a_l_etape("discussion")
        volet = _volet_discussion(self.vierge.get("/bienvenue").text)
        self.assertIn(f'data-question="{relance["id"]}"', volet)
        self.assertIn("Ta réponse en appelle une autre", volet)

    def test_une_relance_qui_repose_une_question_connue_est_ecartee_et_dite(self):
        """Le doublon se mesure contre les AUTRES questions : ici une question
        ouverte, que la relance repose presque mot pour mot."""
        self._question("Sur quelle période exactement as-tu travaillé chez Nexalis ?")
        ident = self._question("Quel était ton rôle chez Nexalis ?")
        self._repondre(ident, "J’étais data analyst, avec pas mal de responsabilités.")
        self.rendre = {"ajouts": [], "signale": [],
                       "relances": [{"texte": "Sur quelle période as-tu travaillé chez Nexalis ?",
                                     "pourquoi": "p", "repere": "1"}]}
        verse = self._verser()
        self.assertEqual(verse["relances"], [])
        self.assertEqual(verse["relances_ecartees"], 1)
        self.assertEqual(len(self._questions()), 2)
        self.assertIn("relance ressemblait à une question déjà posée",
                      (STATIC / "discussion.js").read_text(encoding="utf-8"))

    def test_une_relance_qui_partage_les_mots_de_sa_question_d_origine_est_gardee(self):
        """Une relance reprend par construction le vocabulaire de la reponse
        floue qu'elle precise. Comparee a sa propre question d'origine, elle
        etait un doublon a 100 % (« chez », « Nexalis », « role ») et partait
        sans etre dite — exactement le cas pour lequel les relances existent."""
        ident = self._question("Quel était ton rôle chez Nexalis ?")
        self._repondre(ident, "J’étais data analyst, avec pas mal de responsabilités.")
        self.rendre = {"ajouts": [], "signale": [],
                       "relances": [{"texte": "Quel résultat chiffré a eu ton rôle chez Nexalis ?",
                                     "pourquoi": "Un rôle sans résultat ne se compare pas.",
                                     "repere": "1"}]}
        verse = self._verser()
        self.assertEqual(len(verse["relances"]), 1)
        self.assertEqual(verse["relances_ecartees"], 0)
        ouvertes = [q for q in self._questions() if q.get("reponse") is None]
        self.assertEqual([q["texte"] for q in ouvertes],
                         ["Quel résultat chiffré a eu ton rôle chez Nexalis ?"])
        self.assertEqual(ouvertes[0]["sujet"], "relance:1")

    def test_une_relance_ne_peut_pas_affirmer(self):
        """Le schema de versement envoye au modele : les relances n'ont ni
        valeur ni reponse, et `signale` reste une liste de notes."""
        ident = self._question()
        self._repondre(ident, "Une réponse assez longue pour être rangée.")
        self.rendre = {"ajouts": [], "signale": [], "relances": []}
        self._verser()
        schema = self.appels[0]["schema"]
        relance = schema["properties"]["relances"]["items"]
        self.assertEqual(set(relance["properties"]), {"texte", "pourquoi", "repere"})
        self.assertEqual(relance["properties"]["repere"]["enum"], ["1"])


# ================================================ A2.10 : la carte libre


class LaCarteLibre(Discussion):
    def test_la_carte_cree_une_ligne_repondue_que_verser_range(self):
        from cvgen.app import bienvenue

        r = self.vierge.post("/api/questions/libre",
                             json={"texte": "J’ai fait une alternance de deux ans chez Nexalis "
                                            "sur le reporting des ventes."})
        self.assertEqual(r.status_code, 200, r.text)
        ligne = self._questions()[0]
        self.assertEqual(r.json()["id"], ligne["id"])
        self.assertEqual(ligne["sujet"], "libre")
        self.assertEqual(ligne["texte"], bienvenue.TEXTE_LIBRE)
        self.assertEqual(ligne["genre"], "profil")
        self.assertIn("alternance de deux ans", ligne["reponse"])
        self.assertIsNone(ligne.get("versee_le"))

        self.rendre = {"ajouts": [{"bloc": "atouts", "cle": "",
                                   "valeur": "Alternance de deux ans chez Nexalis",
                                   "citation": "alternance de deux ans chez Nexalis",
                                   "question": "1"}],
                       "signale": [], "relances": []}
        verse = self._verser()
        self.assertEqual(verse["combien"], 1)
        self.assertIn("Alternance de deux ans chez Nexalis", self._ligne()["contenu"]["atouts"])
        self.assertTrue(self._questions()[0]["versee_le"])

    def test_une_carte_vide_est_refusee(self):
        self.assertEqual(self.vierge.post("/api/questions/libre", json={"texte": " "}).status_code, 422)
        self.assertEqual(self._questions(), [])

    def test_la_carte_est_sur_les_deux_ecrans(self):
        self._a_l_etape("discussion")
        volet = _volet_discussion(self.vierge.get("/bienvenue").text)
        self.assertIn("Quelque chose que ton CV ne dit pas et que tu veux ajouter", volet)
        self.assertIn('data-agir="libre"', volet)
        profil = self.client.get("/profil").text
        self.assertIn("Quelque chose que ton CV ne dit pas et que tu veux ajouter", profil)
        self.assertIn('data-agir="libre"', profil)
        # Sans question, Profil garde son socle, son mot et sa carte.
        self.assertIn("Tu as répondu à tout ce qui attendait", profil)

    def test_la_carte_libre_n_est_pas_une_question_qui_attend(self):
        source = (STATIC / "discussion.js").read_text(encoding="utf-8")
        self.assertIn('".demande:not(.demande--libre)"', source)


# =================================== A2.11 : les questions disent leur sujet


class LesIntertitres(Discussion):
    def test_une_question_nee_d_une_offre_dit_laquelle(self):
        from cvgen.app import espace

        marbre = self.a_alice[0]
        with self._dans(self.alice):
            espace.base().table("question").insert({
                "utilisateur": self.alice.utilisateur, "genre": "offre",
                "candidature": marbre["id"], "sujet": "generation",
                "texte": "Quel volume de clients suivais-tu ?"}).execute()
        page = self.client.get("/profil").text
        self.assertRegex(page, r'class="questions__sujet">Née de l’offre Marbre — Solutions Engineer<')

    def test_une_question_sur_une_experience_porte_l_employeur(self):
        self._profil_fini(self.neuf, contenu={
            "profile": {}, "experience": {"nexalis": {"employeur": "Nexalis",
                                                      "intitule": "Data analyst"}}})
        self._suivantes()                     # sujet « experience:nexalis »
        page = self.vierge.get("/profil").text
        self.assertRegex(page, r'class="questions__sujet">Nexalis — Data analyst<')
        # Dans le parcours aussi, compact ou pas : le sujet se lit.
        self._a_l_etape("discussion")
        self.assertIn("Nexalis — Data analyst", _volet_discussion(self.vierge.get("/bienvenue").text))

    def test_aucun_appel_modele_pour_les_intertitres(self):
        self._question()
        self.client.get("/profil")
        self.vierge.get("/profil")
        self.assertEqual(self.appels, [])


# ======================================== A2.12 : l'attente dit la duree


class LAttenteEstHonnete(unittest.TestCase):
    def test_les_deux_phrases_disent_la_duree(self):
        source = (STATIC / "discussion.js").read_text(encoding="utf-8")
        self.assertIn("le modèle relit ton profil — une minute environ", source)
        self.assertIn("rangement de tes réponses — une minute environ", source)


# ============================================ A2.1 : 006 peut attendre


class Sans006(Discussion):
    """La migration n'est pas appliquee : tout marche, et le journal le dit."""

    def setUp(self):
        super().setUp()
        vrai_select = faux_supabase.FausseRequete.select
        vrai_execute = faux_supabase.FausseRequete.execute

        def refus(colonne, verbe):
            if verbe == "select":
                message = f"column question.{colonne} does not exist"
                code = "42703"
            else:
                message = f"Could not find the '{colonne}' column of 'question' in the schema cache"
                code = "PGRST204"
            return faux_supabase.APIError({"code": code, "message": message,
                                           "hint": None, "details": None})

        def select_sans_006(requete, *colonnes, count=None):
            if requete._table == "question":
                for c in ("tour", "pourquoi", "exemple"):
                    if any(re.search(rf"\b{c}\b", str(col)) for col in colonnes):
                        raise refus(c, "select")
            return vrai_select(requete, *colonnes, count=count)

        def execute_sans_006(requete):
            if requete._table == "question" and requete._verbe == "insert":
                charges = requete._charge if isinstance(requete._charge, list) else [requete._charge]
                for ligne in charges:
                    for c in ("tour", "pourquoi", "exemple"):
                        if c in ligne:
                            raise refus(c, "insert")
            return vrai_execute(requete)

        faux_supabase.FausseRequete.select = select_sans_006
        faux_supabase.FausseRequete.execute = execute_sans_006
        self.addCleanup(lambda: setattr(faux_supabase.FausseRequete, "select", vrai_select))
        self.addCleanup(lambda: setattr(faux_supabase.FausseRequete, "execute", vrai_execute))
        self.journal = []

    def test_les_questions_se_posent_et_le_journal_le_dit(self):
        from cvgen.app import bienvenue

        self._question()
        with self._dans():
            rendu = bienvenue.prochaines_questions(self.web.config, log=self.journal.append)
        self.assertEqual(len(rendu["questions"]), 1)
        self.assertEqual(rendu["fin"], "")
        lignes = self._questions()
        self.assertEqual(len(lignes), 2)
        self.assertNotIn("tour", lignes[1])
        self.assertNotIn("pourquoi", lignes[1])
        self.assertTrue(any("006_entretien.sql" in l for l in self.journal), self.journal)

    def test_le_compte_des_tours_retombe_sur_les_sujets_en_le_disant(self):
        from cvgen.app import bienvenue

        for i in range(4):
            self._question(f"Question du dépôt numéro {i} ?")
            self.base.tables["question"][-1]["sujet"] = f"sujet{i}"
        with self._dans():
            rendu = bienvenue.prochaines_questions(self.web.config, log=self.journal.append)
        self.assertEqual(rendu["fin"], "assez de tours")
        self.assertEqual(self.appels, [])
        self.assertTrue(any("tours comptes par sujet" in l for l in self.journal), self.journal)

    def test_l_ecran_et_le_rangement_tiennent(self):
        ident = self._question()
        self._a_l_etape("discussion")
        page = self.vierge.get("/bienvenue").text
        self.assertEqual(_etape(page), "discussion")
        self.assertIn(f'data-question="{ident}"', page)
        self._repondre(ident, "De mars 2023 à août 2025, sur 42 magasins.")
        self.rendre = {"ajouts": [{"bloc": "atouts", "cle": "", "valeur": "42 magasins",
                                   "citation": "sur 42 magasins", "question": "1"}],
                       "signale": [],
                       "relances": [{"texte": "Quel outil produisait ce reporting ?",
                                     "pourquoi": "p", "repere": "1"}]}
        verse = self._verser()
        self.assertEqual(verse["combien"], 1)
        self.assertEqual(len(verse["relances"]), 1)
        self.assertEqual(self.vierge.get("/profil").status_code, 200)


if __name__ == "__main__":
    unittest.main()
