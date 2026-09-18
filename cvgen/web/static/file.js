/* =============================================================================
   La file, dans le bandeau d'en-tete.

   C'est un ETAT, pas une destination : elle vit dans l'en-tete de toutes les
   pages et l'application ne change plus d'onglet toute seule apres une mise en
   file.

   Deux defauts de l'ancienne interface sont corriges ici :
     - le sondage tournait toutes les deux secondes pour toujours, meme sur un
       serveur mort et meme dans un onglet en arriere-plan ;
     - un serveur injoignable n'etait signale que par une pastille masquee sous
       820 px, donc invisible sur telephone.
   ========================================================================== */
(function () {
  "use strict";

  var $ = function (s, r) { return (r || document).querySelector(s); };

  var bandeau = $("#file");
  if (!bandeau) return;

  var libelle = $(".file__libelle", bandeau);
  var temps = $(".file__temps", bandeau);

  var attente = 2000;          // le pas normal
  var MAX = 60000;             // le recul plafonne a une minute
  var minuteur = null;
  var panne = null;

  function planifier(delai) {
    clearTimeout(minuteur);
    minuteur = setTimeout(sonder, delai);
  }

  function signalerPanne(secondes) {
    if (!panne) {
      panne = document.createElement("div");
      panne.className = "panne";
      panne.setAttribute("role", "alert");
      document.body.appendChild(panne);
    }
    panne.innerHTML = "";
    var p = document.createElement("span");
    p.className = "panne__point";
    var t = document.createElement("div");
    t.innerHTML = "<b>Serveur injoignable</b><br>" +
      "<span class='doux'>Affichage figé. Nouvelle tentative dans " +
      Math.round(secondes) + " s — l’intervalle double à chaque échec.</span>";
    var b = document.createElement("button");
    b.type = "button";
    b.className = "btn btn--contour";
    b.textContent = "Réessayer maintenant";
    b.addEventListener("click", function () { attente = 2000; sonder(); });
    panne.appendChild(p); panne.appendChild(t); panne.appendChild(b);
  }

  function finPanne() {
    if (panne) { panne.remove(); panne = null; }
  }

  function peindre(etat) {
    var actif = etat.actif;
    var enAttente = (etat.attente || []).length;

    if (!actif && !enAttente) { bandeau.hidden = true; return; }
    bandeau.hidden = false;

    if (actif) {
      libelle.textContent = actif.libelle;
      temps.textContent = actif.ecoule + (enAttente ? "  ·  +" + enAttente : "");
      // Pas de pastille qui pulse : « ca harcele ». Le chrono qui tourne dit
      // deja que ca travaille, et il dit en plus depuis combien de temps.
    } else {
      libelle.textContent = enAttente + (enAttente > 1 ? " en attente" : " en attente");
      temps.textContent = "";
    }
  }

  function sonder() {
    if (document.hidden) { planifier(4000); return; }   // rien a peindre, on lache la main
    fetch("/api/file", { headers: { accept: "application/json" } })
      // Un 401 ici veut dire que la session est morte pendant qu'on
      // regardait la page : atelier.js renvoie a l'entree, pas une panne.
      .then(window.Atelier.sur401)
      .then(function (r) {
        if (!r.ok) throw new Error(r.status);
        return r.json();
      })
      .then(function (etat) {
        finPanne();
        attente = 2000;
        peindre(etat);
        planifier(attente);
      })
      .catch(function () {
        attente = Math.min(attente * 2, MAX);
        signalerPanne(attente / 1000);
        planifier(attente);
      });
  }

  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) { attente = 2000; sonder(); }
  });

  sonder();
})();
