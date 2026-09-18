/* Le parcours de premiere connexion.

   UNE SEULE PAGE, CINQ VOLETS. Pas de navigation entre cinq URL : un
   rechargement au milieu d'un formulaire perd ce qui vient d'etre tape, et le
   bouton Precedent du navigateur repose des questions deja repondues. L'etape
   vit en base — fermer l'onglet ne recommence rien — mais l'affichage, lui, ne
   quitte jamais la page.

   AUCUN <form> QUI POSTE. Meme raison : un formulaire natif recharge, et la
   reponse du serveur (« il manque ton nom ») arriverait sur une page vide.

   La discussion n'est pas ici : elle vit dans `discussion.js`, parce qu'elle
   vit aussi dans la page Profil. Les questions ne s'arretent pas au premier
   jour — chaque generation en produit deux ou trois. */
(function () {
  "use strict";

  var racine = document.getElementById("parcours");
  if (!racine) return;

  var souci = document.getElementById("souci");
  var ETAPES = ["identite", "cv", "relecture", "discussion", "cible", "fini"];
  var HORS_LIGNE = "Qandi ne répond pas — vérifie ta connexion et réessaie";

  function dire(texte, echec) {
    if (!souci) return;
    souci.hidden = !texte;
    souci.textContent = texte || "";
    souci.style.background = echec === false ? "var(--avocat-pale)" : "var(--terre-pale)";
    if (texte) souci.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }

  /* « Failed to fetch » est le message du navigateur, pas une phrase pour la
     personne : il veut dire que le serveur n'a pas repondu du tout. */
  function lisible(e) {
    return (e && e.message && !/failed to fetch|networkerror|load failed/i.test(e.message))
      ? e.message : HORS_LIGNE;
  }

  function envoyer(url, corps) {
    return fetch(url, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(corps || {})
    }).then(window.Atelier.sur401)       // session morte : retour a l'entree
      .then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok) throw new Error(d.detail || ("le serveur a répondu " + r.status));
        return d;
      });
    }).catch(function (e) { throw new Error(lisible(e)); });
  }

  var socleQuestions = racine.querySelector("[data-discussion]");
  var discussion = socleQuestions
    ? new window.Qandi.Discussion(socleQuestions, { dire: dire })
    : null;

  /* --------------------------------------------------------- les volets */

  function montrer(etape) {
    racine.dataset.etape = etape;
    var volets = racine.querySelectorAll("[data-volet]");
    for (var i = 0; i < volets.length; i++) {
      volets[i].dataset.ouvert = volets[i].dataset.volet === etape ? "oui" : "non";
    }
    var indice = ETAPES.indexOf(etape);
    var pas = racine.querySelectorAll(".chemin__pas");
    for (var j = 0; j < pas.length; j++) {
      pas[j].dataset.etat = j < indice ? "faite" : (j === indice ? "ici" : "reste");
      // Une etape franchie se rouvre d'un clic ; les autres non.
      var vers = pas[j].querySelector(".chemin__vers");
      if (vers) vers.disabled = !(j < indice);
    }
    dire("");
    // Le focus part sur le titre du volet : sans ca, un lecteur d'ecran reste
    // sur le bouton qui vient de disparaitre et n'annonce jamais l'etape suivante.
    var titre = racine.querySelector('[data-volet="' + etape + '"] h1');
    if (titre) { titre.setAttribute("tabindex", "-1"); titre.focus({ preventScroll: true }); }
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function aller(etape) {
    return envoyer("/api/bienvenue/etape", { etape: etape })
      .then(function () { montrer(etape); })
      .catch(function (e) { dire(e.message); });
  }

  montrer(racine.dataset.etape || "identite");

  /* ------------------------------------------------------ 1. l'identite */

  function valeur(id) {
    var el = document.getElementById(id);
    return el ? el.value.trim() : "";
  }

  function poserIdentite(bouton) {
    var liens = valeur("liens").split(/[\s,]+/).filter(Boolean);
    bouton.disabled = true;
    envoyer("/api/bienvenue/identite", {
      nom: valeur("nom"), titre: valeur("titre"),
      localisation: valeur("localisation"), courriel: valeur("courriel"),
      telephone: valeur("telephone"), liens: liens
    }).then(function () { montrer("cv"); })
      .catch(function (e) { dire(e.message); })
      .finally(function () { bouton.disabled = false; });
  }

  /* --------------------------------------------------------- 2. les CV */

  var champFichier = document.getElementById("cv-fichier");
  var nomFichier = document.getElementById("cv-nom");
  var zoneDepot = document.getElementById("zone-depot");
  var attente = document.getElementById("cv-attente");
  var etapeLecture = document.getElementById("cv-etape");
  var LECTURE = "lecture de ton CV — entre trente secondes et deux minutes";
  var sondage = null;

  function choisis() {
    return (champFichier && champFichier.files) ? Array.prototype.slice.call(champFichier.files) : [];
  }

  /* Pendant la lecture, rien d'autre ne se clique sur ce volet : « Je n'ai
     pas de CV » sauterait la relecture d'un CV qu'on est en train de lire, et
     « Lire mon CV » le ferait lire deux fois. */
  function boutonsDuDepot(actifs) {
    var noms = ["deposer", "sauter-cv", "choisir"];
    for (var i = 0; i < noms.length; i++) {
      var b = racine.querySelector('[data-agir="' + noms[i] + '"]');
      if (!b) continue;
      b.disabled = !actifs || (noms[i] === "deposer" && !choisis().length);
    }
  }

  function montrerLAttente(texte) {
    if (attente) attente.hidden = !texte;
    if (texte && etapeLecture) etapeLecture.textContent = texte;
  }

  if (champFichier) {
    champFichier.addEventListener("change", function () {
      var f = choisis();
      if (nomFichier) {
        nomFichier.textContent = f.length
          ? (f.length === 1 ? f[0].name : f.length + " fichiers : " +
             f.map(function (x) { return x.name; }).join(", "))
          : "";
      }
      var b = racine.querySelector('[data-agir="deposer"]');
      if (b) {
        b.disabled = !f.length;
        b.textContent = f.length > 1 ? "Lire mes " + f.length + " CV" : "Lire mon CV";
      }
    });
  }

  function deposer(bouton) {
    var f = choisis();
    if (!f.length) return;
    var corps = new FormData();
    // MEME NOM DE CHAMP POUR CHAQUE FICHIER : c'est ainsi qu'un multipart porte
    // une liste, et c'est ce que FastAPI attend derriere `list[UploadFile]`.
    f.forEach(function (x) { corps.append("fichier", x); });
    bouton.disabled = true;
    dire("");

    fetch("/api/profil/deposer", { method: "POST", body: corps })
      .then(window.Atelier.sur401)
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok) throw new Error(d.detail || ("le serveur a répondu " + r.status));
          return d;
        });
      })
      .then(function () {
        boutonsDuDepot(false);
        montrerLAttente(LECTURE);
        suivreLaLecture();
      })
      .catch(function (e) { dire(lisible(e)); bouton.disabled = false; });
  }

  /* Chaque lecture prend de trente a quatre-vingts secondes, et il peut y en
     avoir dix. On interroge plutot que de tenir la requete ouverte : un proxy
     coupe a soixante secondes, et la personne verrait une page qui charge puis
     une erreur sans explication.

     ON ATTEND QUE LA FILE SOIT VIDE, pas que la premiere lecture finisse. Poser
     les questions apres le premier CV d'un lot de dix, c'est les poser sur un
     dixieme du parcours — et les reposer ensuite sur les neuf autres.

     UN ECHEC SE DIT TOUT DE SUITE. Sans ca, un scan sans texte laissait
     « lecture en cours… » douze minutes, puis « recharge la page ». Le
     serveur rend `echecs` (ceux du lot en cours) ; on l'affiche en terre avec
     le nom du fichier et le motif. Mais ON NE REND LA MAIN QUE QUAND LA FILE
     EST VIDE : tant qu'un autre CV du lot est lu, les boutons restent fermes
     (« Lire mon CV » relirait ce qui est en cours, « Je n'ai pas de CV »
     sauterait sa relecture) et le sondage continue. File vide et quelque
     chose a relire : on recharge, le gabarit redit l'echec a cote de la
     relecture. File vide et rien a relire : on rend les boutons. */
  function phraseDEchec(echecs) {
    var lignes = echecs.map(function (x) { return x.fichier + " : " + x.motif; });
    return (echecs.length > 1 ? "Ces CV n’ont pas pu être lus — " : "Ce CV n’a pas pu être lu — ")
           + lignes.join(" ; ");
  }

  function suivreLaLecture() {
    if (sondage) clearInterval(sondage);
    var debut = Date.now();
    var dejaDit = "";
    sondage = setInterval(function () {
      fetch("/api/bienvenue/lecture").then(window.Atelier.sur401)
        .then(function (r) { return r.json(); })
        .then(function (d) {
          var echecs = d.echecs || [];
          if (echecs.length && !d.en_cours) {
            clearInterval(sondage);
            if (d.pret) { location.reload(); return; }
            montrerLAttente("");
            boutonsDuDepot(true);
            dire(phraseDEchec(echecs) + ". Corrige le fichier et redépose-le.");
            return;
          }
          if (echecs.length) {
            // Dit une fois : `dire` fait defiler jusqu'au message, et le
            // sondage repasse toutes les trois secondes.
            var texte = phraseDEchec(echecs) + ". Les autres continuent d’être lus.";
            if (texte !== dejaDit) { dire(texte); dejaDit = texte; }
          }
          if (etapeLecture) {
            var mot = d.restants > 1
              ? d.restants + " CV en attente de lecture — entre trente secondes et deux minutes chacun"
              : LECTURE;
            if (d.etape) mot += " · " + d.etape;
            if (d.occupee && !d.etape) mot = "quelqu’un d’autre passe avant toi — ton CV est lu juste après";
            etapeLecture.textContent = mot;
          }
          if (d.pret && !d.en_cours) {
            clearInterval(sondage);
            // Le serveur promeut « cv » en « relecture » quand la lecture est
            // finie : recharger ouvre le bon volet.
            location.reload();
          } else if (Date.now() - debut > 12 * 60 * 1000) {
            clearInterval(sondage);
            dire("la lecture prend anormalement longtemps — recharge la page pour voir où elle en est");
          }
        }).catch(function () { /* une secousse reseau n'arrete pas le sondage */ });
    }, 3000);
  }

  /* On revient sur le volet CV pendant qu'une lecture tourne (onglet ferme et
     rouvert) : le gabarit le dit, on reprend le sondage la ou il en etait. */
  if (racine.dataset.etape === "cv" && zoneDepot && zoneDepot.dataset.lecture === "oui") {
    boutonsDuDepot(false);
    montrerLAttente("Ton CV est en cours de lecture, tu n’as rien à refaire — " +
                    "entre trente secondes et deux minutes");
    suivreLaLecture();
  }

  /* --------------------------------------------------------- 5. la cible */

  function poserCible(bouton) {
    bouton.disabled = true;
    envoyer("/api/bienvenue/cible", {
      role: valeur("role"),
      horizon: valeur("horizon") || "deux ans",
      lieu: valeur("lieu"),
      titres: valeur("titres").split(",").map(function (t) { return t.trim(); }).filter(Boolean)
    }).then(function () { montrer("fini"); })
      .catch(function (e) { dire(e.message); })
      .finally(function () { bouton.disabled = false; });
  }

  /* --------------------------------------------------------- les gestes */

  racine.addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-agir]");
    if (!b) return;
    var quoi = b.dataset.agir;

    if (quoi === "identite") return poserIdentite(b);
    if (quoi === "choisir") return champFichier && champFichier.click();
    if (quoi === "deposer") return deposer(b);
    if (quoi === "sauter-cv") return aller("discussion");
    if (quoi === "retour-cv") return aller("cv");
    // Revenir en arriere ne perd rien : les champs sont preremplis depuis le
    // profil, et l'etape se reecrit en base.
    if (quoi === "revenir") return aller(b.dataset.etape);
    if (quoi === "accepter") {
      b.disabled = true;
      return envoyer("/api/bienvenue/accepter")
        .then(function () { location.reload(); })
        .catch(function (e) { dire(e.message); b.disabled = false; });
    }
    if (quoi === "plus-de-questions") return discussion && discussion.demander(b);
    if (quoi === "sauter-discussion") return aller("cible");
    if (quoi === "finir-discussion") {
      if (!discussion) return aller("cible");
      // Rien de neuf depuis le dernier rangement (une reponse refusee, pas
      // corrigee) : « continuer » continue, sans rappeler le modele sur la
      // meme reponse. La reponse reste a ranger, et Profil la montre.
      if (discussion.rienDeNeuf()) return aller("cible");
      b.disabled = true;
      return discussion.verser(b)
        .then(function (d) {
          // Un refus a corriger ou une relance : on reste sur ce volet, et
          // on recharge pour que les nouvelles cartes viennent du serveur
          // (le compte rendu, lui, survit dans sessionStorage). Sinon la
          // carte rouverte et la question relancee seraient sous un volet
          // qu'on vient de quitter.
          if (discussion.aReprendre(d)) { location.reload(); return; }
          return aller("cible");
        })
        .catch(function () { b.disabled = false; });
    }
    if (quoi === "cible") return poserCible(b);
    // « Je preciserai plus tard » N'ECRIT AUCUNE CIBLE : le parcours se
    // termine, `profile.cible()` rend le bareme generique tout seul.
    if (quoi === "sauter-cible") return aller("fini");
  });

  /* Si on arrive sur l'etape discussion sans AUCUNE question connue — ni
     ouverte, ni repondue, ni passee : c'est le serveur qui le dit — on en
     demande tout de suite : un ecran vide qui attend un clic ne dit pas
     qu'il attend un clic. Une fois par chargement, et jamais quand il y a
     deja de quoi lire : chaque appel non demande etait un appel paye. */
  if (racine.dataset.etape === "discussion" && discussion &&
      racine.dataset.questionsConnues === "0") {
    discussion.demander(null);
  }
})();
