/* =============================================================================
   Le comportement de l'ecran Trouver.

   Sept crochets etaient poses dans le gabarit et aucun n'etait cable : les
   boutons de cet ecran ne faisaient rien. C'est ce fichier qui les relie.

   Regle qui tient tout : l'application NE CHANGE PAS d'onglet apres une mise en
   file. La file est un etat, elle vit dans le bandeau de l'en-tete.
   ========================================================================== */
(function () {
  "use strict";

  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };

  /* -------------------------------------------------------------- retours

     Reutilise la zone #retours de la coquille. Un succes s'efface, un echec
     reste : il porte une action et pas seulement une nouvelle. */

  function retour(texte, echec) {
    var zone = $("#retours");
    if (!zone) return;
    var el = document.createElement("div");
    el.className = "retour" + (echec ? " retour--echec" : "") + " surgit";
    var point = document.createElement("span");
    point.className = "retour__point";
    var mot = document.createElement("span");
    mot.textContent = texte;
    el.appendChild(point); el.appendChild(mot);
    if (echec) {
      var f = document.createElement("button");
      f.type = "button"; f.textContent = "Fermer";
      f.addEventListener("click", function () { el.remove(); });
      el.appendChild(f);
    } else {
      setTimeout(function () { el.remove(); }, 4000);
    }
    zone.appendChild(el);
  }

  /* Le message d'erreur du serveur porte le geste de remplacement — pour
     LinkedIn, c'est la marche a suivre exacte. Il doit arriver tel quel. */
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
    });
  }

  /* Un bouton qui attend le reseau revient au repos DANS TOUS LES CAS, pas
     seulement au succes : l'ancienne interface laissait « lecture... » mort. */
  function occuper(bouton, pendant) {
    var mot = bouton.textContent;
    bouton.disabled = true;
    bouton.setAttribute("aria-busy", "true");
    bouton.textContent = pendant;
    return function () {
      bouton.disabled = false;
      bouton.removeAttribute("aria-busy");
      bouton.textContent = mot;
    };
  }

  /* ------------------------------------------------------------ la veille */

  var lancer = $("[data-veille]");
  if (lancer) {
    lancer.addEventListener("click", function () {
      var rendre = occuper(lancer, "Veille lancée…");
      envoyer("/api/veille/lancer")
        .then(function () {
          retour("Veille lancée — elle tourne en fond, deux minutes environ.");
          setTimeout(function () { window.location.reload(); }, 90000);
        })
        .catch(function (e) { retour(e.message, true); })
        .finally(rendre);
    });
  }

  var evaluer = $("[data-evaluer]");
  if (evaluer) {
    evaluer.addEventListener("click", function () {
      var rendre = occuper(evaluer, "Évaluation lancée…");
      envoyer("/api/veille/evaluer")
        .then(function (d) { retour(d.message || "Évaluation lancée."); })
        // « un CV est en cours, relance l'évaluation après » arrive ici :
        // c'est une information, pas une panne, mais elle doit se voir.
        .catch(function (e) { retour(e.message, true); })
        .finally(rendre);
    });
  }

  /* --------------------------------------------------------- par le lien */

  var ajouter = $("[data-ajouter-lien]");
  var champLien = $("#lien-offre");
  if (ajouter && champLien) {
    var poser = function () {
      var url = champLien.value.trim();
      if (!url) { champLien.focus(); return; }
      var rendre = occuper(ajouter, "Lecture…");
      envoyer("/api/veille/ajouter", { url: url })
        .then(function (d) {
          champLien.value = "";
          retour((d.ajoutee && d.ajoutee.company ? d.ajoutee.company : "L’offre") + " ajoutée.");
          setTimeout(function () { window.location.reload(); }, 900);
        })
        .catch(function (e) { retour(e.message, true); })
        .finally(rendre);
    };
    ajouter.addEventListener("click", poser);
    champLien.addEventListener("keydown", function (e) {
      if (e.key === "Enter") { e.preventDefault(); poser(); }
    });
  }

  /* ------------------------------------------------------- par le collage */

  var coller = $("[data-coller]");
  var zone = $("#texte-offre");
  if (coller && zone) {
    coller.addEventListener("click", function () {
      var rendre = occuper(coller, "Mise en file…");
      envoyer("/api/generer", { texte: zone.value, url: "" })
        .then(function () {
          zone.value = "";
          // Pas de changement d'onglet : le bandeau de l'en-tete montre la file.
          retour("En file. Le suivi est dans le bandeau, en haut.");
        })
        // Le seuil de 200 caracteres revient avec ce qui manque exactement.
        .catch(function (e) { retour(e.message, true); })
        .finally(rendre);
    });
  }

  /* ------------------------------------------------------------- le tri */

  var liste = $("#offres");
  $$("[data-tri]").forEach(function (bouton) {
    bouton.addEventListener("click", function () {
      $$("[data-tri]").forEach(function (b) { b.setAttribute("aria-pressed", "false"); });
      bouton.setAttribute("aria-pressed", "true");
      if (!liste) return;

      var cle = bouton.dataset.tri;
      var cartes = $$("[data-offre]", liste);
      cartes.sort(function (a, b) {
        var x = parseInt(a.dataset[cle] || "", 10);
        var y = parseInt(b.dataset[cle] || "", 10);
        // Une offre non notee va a la fin, jamais traitee comme un zero.
        if (isNaN(x) && isNaN(y)) return 0;
        if (isNaN(x)) return 1;
        if (isNaN(y)) return -1;
        return y - x;
      });
      cartes.forEach(function (c) { liste.appendChild(c); });
    });
  });

  /* --------------------------------------------------- rediger, ecarter */

  $$("[data-rediger]").forEach(function (bouton) {
    bouton.addEventListener("click", function () {
      var rendre = occuper(bouton, "Mise en file…");
      envoyer("/api/generer-offre", { id: bouton.dataset.rediger })
        .then(function () { retour("En file. Le suivi est dans le bandeau, en haut."); })
        .catch(function (e) { retour(e.message, true); })
        .finally(rendre);
    });
  });

  $$("[data-ecarter-offre]").forEach(function (bouton) {
    bouton.addEventListener("click", function () {
      var carte = bouton.closest("[data-offre]") || bouton.closest("article");
      var voisin = carte ? carte.nextSibling : null;
      var parent = carte ? carte.parentNode : null;
      if (carte) carte.remove();

      envoyer("/api/veille/ecarter", { cles: [bouton.dataset.ecarterOffre] })
        .then(function () { retour("Offre écartée. Elle sort de la veille, sans être refusée."); })
        .catch(function (e) {
          // L'ecran ne doit jamais montrer un etat que le serveur a refuse.
          if (parent && carte) parent.insertBefore(carte, voisin);
          retour(e.message, true);
        });
    });
  });
})();
