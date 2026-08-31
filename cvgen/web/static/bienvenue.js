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

  function dire(texte, echec) {
    if (!souci) return;
    souci.hidden = !texte;
    souci.textContent = texte || "";
    souci.style.background = echec === false ? "var(--avocat-pale)" : "var(--terre-pale)";
    if (texte) souci.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }

  function envoyer(url, corps) {
    return fetch(url, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(corps || {})
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok) throw new Error(d.detail || ("le serveur a répondu " + r.status));
        return d;
      });
    });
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
  var attente = document.getElementById("cv-attente");
  var etapeLecture = document.getElementById("cv-etape");
  var sondage = null;

  function choisis() {
    return (champFichier && champFichier.files) ? Array.prototype.slice.call(champFichier.files) : [];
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
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok) throw new Error(d.detail || ("le serveur a répondu " + r.status));
          return d;
        });
      })
      .then(function () {
        if (attente) attente.hidden = false;
        suivreLaLecture();
      })
      .catch(function (e) { dire(e.message); bouton.disabled = false; });
  }

  /* Chaque lecture prend de trente a quatre-vingts secondes, et il peut y en
     avoir dix. On interroge plutot que de tenir la requete ouverte : un proxy
     coupe a soixante secondes, et la personne verrait une page qui charge puis
     une erreur sans explication.

     ON ATTEND QUE LA FILE SOIT VIDE, pas que la premiere lecture finisse. Poser
     les questions apres le premier CV d'un lot de dix, c'est les poser sur un
     dixieme du parcours — et les reposer ensuite sur les neuf autres. */
  function suivreLaLecture() {
    if (sondage) clearInterval(sondage);
    var debut = Date.now();
    sondage = setInterval(function () {
      fetch("/api/bienvenue/lecture").then(function (r) { return r.json(); })
        .then(function (d) {
          if (etapeLecture) {
            etapeLecture.textContent = d.restants > 1
              ? d.restants + " CV en attente de lecture… " + (d.etape || "")
              : (d.etape || "lecture en cours…");
          }
          if (d.pret && !d.en_cours) {
            clearInterval(sondage);
            location.reload();
          } else if (Date.now() - debut > 12 * 60 * 1000) {
            clearInterval(sondage);
            dire("la lecture prend anormalement longtemps — recharge la page pour voir où elle en est");
          }
        }).catch(function () { /* une secousse reseau n'arrete pas le sondage */ });
    }, 3000);
  }

  /* --------------------------------------------------------- 5. la cible */

  function poserCible(bouton, parDefaut) {
    bouton.disabled = true;
    envoyer("/api/bienvenue/cible", {
      role: parDefaut ? (valeur("role") || "Poste visé") : valeur("role"),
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
      b.disabled = true;
      return discussion.verser(b)
        .then(function () { return aller("cible"); })
        .catch(function () { b.disabled = false; });
    }
    if (quoi === "cible") return poserCible(b, false);
    if (quoi === "sauter-cible") return poserCible(b, true);
  });

  /* Si on arrive sur l'etape discussion sans aucune question ouverte, on en
     demande tout de suite : un ecran vide qui attend un clic ne dit pas qu'il
     attend un clic. */
  if (racine.dataset.etape === "discussion" && discussion &&
      !discussion.restantes() && !racine.querySelector(".repondue")) {
    discussion.demander(null);
  }
})();
