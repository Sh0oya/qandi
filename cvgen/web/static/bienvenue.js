/* Le parcours de premiere connexion.

   UNE SEULE PAGE, CINQ VOLETS. Pas de navigation entre cinq URL : un
   rechargement au milieu d'un formulaire perd ce qui vient d'etre tape, et le
   bouton Precedent du navigateur repose des questions deja repondues. L'etape
   vit en base — fermer l'onglet ne recommence rien — mais l'affichage, lui, ne
   quitte jamais la page.

   AUCUN <form> QUI POSTE. Meme raison : un formulaire natif recharge, et la
   reponse du serveur (« il manque ton nom ») arriverait sur une page vide. */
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

  /* ------------------------------------------------------------ 2. le CV */

  var champFichier = document.getElementById("cv-fichier");
  var nomFichier = document.getElementById("cv-nom");
  var attente = document.getElementById("cv-attente");
  var etapeLecture = document.getElementById("cv-etape");
  var sondage = null;

  if (champFichier) {
    champFichier.addEventListener("change", function () {
      var f = champFichier.files && champFichier.files[0];
      if (nomFichier) nomFichier.textContent = f ? f.name : "";
      var b = racine.querySelector('[data-agir="deposer"]');
      if (b) b.disabled = !f;
    });
  }

  function deposer(bouton) {
    var f = champFichier && champFichier.files && champFichier.files[0];
    if (!f) return;
    var corps = new FormData();
    corps.append("fichier", f);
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

  /* La lecture prend de trente a quatre-vingts secondes. On interroge plutot
     que de tenir la requete ouverte : un proxy coupe a soixante secondes, et la
     personne verrait une page qui charge puis une erreur sans explication. */
  function suivreLaLecture() {
    if (sondage) clearInterval(sondage);
    var debut = Date.now();
    sondage = setInterval(function () {
      fetch("/api/bienvenue/lecture").then(function (r) { return r.json(); })
        .then(function (d) {
          if (etapeLecture && d.etape) etapeLecture.textContent = d.etape;
          if (d.pret && !d.en_cours) {
            clearInterval(sondage);
            // Le volet de relecture est rendu par le serveur : on recharge pour
            // l'obtenir, en disant ou reprendre.
            location.href = "/bienvenue#relecture";
            location.reload();
          } else if (Date.now() - debut > 5 * 60 * 1000) {
            clearInterval(sondage);
            dire("la lecture prend anormalement longtemps — recharge la page pour voir où elle en est");
          }
        }).catch(function () { /* une secousse reseau n'arrete pas le sondage */ });
    }, 3000);
  }

  /* ------------------------------------------------------ 4. la discussion */

  var echange = document.getElementById("echange");
  var qAttente = document.getElementById("q-attente");

  function repondre(bloc, texte) {
    var id = bloc.dataset.question;
    var boutons = bloc.querySelectorAll("button");
    for (var i = 0; i < boutons.length; i++) boutons[i].disabled = true;

    envoyer("/api/bienvenue/repondre", { id: id, texte: texte })
      .then(function () {
        var vue = document.createElement("div");
        vue.className = "repondue";
        var q = document.createElement("p");
        q.className = "repondue__q";
        q.textContent = bloc.querySelector(".demande__texte").textContent;
        vue.appendChild(q);
        if (texte) {
          var r = document.createElement("p");
          r.className = "repondue__r";
          r.textContent = texte;
          vue.appendChild(r);
        }
        bloc.replaceWith(vue);
        if (!echange.querySelector(".demande")) {
          dire("Toutes les questions sont traitées. « D’autres questions » pour continuer, ou « J’ai fini ».", false);
        }
      })
      .catch(function (e) {
        dire(e.message);
        for (var j = 0; j < boutons.length; j++) boutons[j].disabled = false;
      });
  }

  function poserQuestion(q) {
    var bloc = document.createElement("div");
    bloc.className = "demande";
    bloc.dataset.question = q.id || "";

    var texte = document.createElement("p");
    texte.className = "demande__texte";
    texte.textContent = q.texte;
    bloc.appendChild(texte);

    if (q.pourquoi) {
      var p = document.createElement("p");
      p.className = "demande__pourquoi";
      p.textContent = q.pourquoi;
      bloc.appendChild(p);
    }
    if (q.exemple) {
      var ex = document.createElement("p");
      ex.className = "demande__exemple";
      ex.textContent = "Exemple de niveau de détail : " + q.exemple;
      bloc.appendChild(ex);
    }

    var zone = document.createElement("textarea");
    zone.rows = 4;
    zone.setAttribute("aria-label", "Ta réponse");
    bloc.appendChild(zone);

    var actions = document.createElement("div");
    actions.className = "demande__actions";
    var ok = document.createElement("button");
    ok.type = "button"; ok.className = "btn btn--plein";
    ok.dataset.agir = "repondre"; ok.textContent = "Répondre";
    var passe = document.createElement("button");
    passe.type = "button"; passe.className = "parcours__sauter";
    passe.dataset.agir = "passer"; passe.textContent = "Je ne sais pas";
    actions.appendChild(ok); actions.appendChild(passe);
    bloc.appendChild(actions);

    echange.appendChild(bloc);
  }

  function demanderDesQuestions(bouton) {
    if (bouton) bouton.disabled = true;
    if (qAttente) qAttente.hidden = false;
    dire("");
    envoyer("/api/bienvenue/questions")
      .then(function (d) {
        // LES QUESTIONS RENDUES PAR LE SERVEUR N'ONT PAS D'IDENTIFIANT : il est
        // attribue a l'insertion. On recharge donc pour les recuperer avec le
        // leur, plutot que d'inventer une correspondance cote client qui se
        // desynchroniserait au premier double clic.
        if ((d.questions || []).length) {
          location.reload();
          return;
        }
        dire(d.suffisant
          ? "Le modèle estime en savoir assez. Tu peux terminer cette étape."
          : "Pas de nouvelle question pour l’instant.", false);
      })
      .catch(function (e) { dire(e.message); })
      .finally(function () {
        if (qAttente) qAttente.hidden = true;
        if (bouton) bouton.disabled = false;
      });
  }

  function finirDiscussion(bouton) {
    bouton.disabled = true;
    if (qAttente) { qAttente.hidden = false; }
    var mot = document.getElementById("q-etape");
    if (mot) mot.textContent = "rangement de tes réponses dans ton profil…";

    envoyer("/api/bienvenue/verser")
      .then(function (d) {
        montrerLeVersement(d);
        return aller("cible");
      })
      .catch(function (e) {
        dire(e.message);
        bouton.disabled = false;
      })
      .finally(function () { if (qAttente) qAttente.hidden = true; });
  }

  /* Ce qui n'a pas pu etre etaye s'affiche, il ne disparait pas. Un refus
     silencieux laisse croire que tout est entre. */
  function montrerLeVersement(d) {
    var zone = document.getElementById("verse");
    if (!zone || !d) return;
    zone.innerHTML = "";
    if (!(d.non_etayes || []).length) return;
    var bloc = document.createElement("div");
    bloc.className = "refus";
    var p = document.createElement("p");
    p.innerHTML = "<strong>" + d.non_etayes.length +
      " élément(s) n’ont pas rejoint ton profil</strong> : leur citation ne se retrouve pas dans ta réponse.";
    bloc.appendChild(p);
    var ul = document.createElement("ul");
    d.non_etayes.slice(0, 6).forEach(function (x) {
      var li = document.createElement("li");
      li.textContent = x;
      ul.appendChild(li);
    });
    bloc.appendChild(ul);
    zone.appendChild(bloc);
  }

  /* ------------------------------------------------------------ 5. la cible */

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
    if (quoi === "repondre") {
      var bloc = b.closest(".demande");
      var zone = bloc.querySelector("textarea");
      if (!zone.value.trim()) { zone.focus(); return dire("écris quelque chose, ou clique « Je ne sais pas »"); }
      return repondre(bloc, zone.value.trim());
    }
    if (quoi === "passer") return repondre(b.closest(".demande"), "");
    if (quoi === "plus-de-questions") return demanderDesQuestions(b);
    if (quoi === "finir-discussion") return finirDiscussion(b);
    if (quoi === "sauter-discussion") return aller("cible");
    if (quoi === "cible") return poserCible(b, false);
    if (quoi === "sauter-cible") return poserCible(b, true);
  });

  /* Si on arrive sur l'etape discussion sans aucune question ouverte, on en
     demande tout de suite : un ecran vide qui attend un clic ne dit pas qu'il
     attend un clic. */
  if (racine.dataset.etape === "discussion" && echange &&
      !echange.querySelector(".demande") && !echange.querySelector(".repondue")) {
    demanderDesQuestions(null);
  }
})();
