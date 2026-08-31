/* La page Profil : répondre aux questions, et ranger les réponses.

   Toute la mécanique vit dans `discussion.js`, partagée avec le parcours de
   bienvenue. Ici il ne reste que les deux boutons de bas de panneau et
   l'endroit où le retour s'affiche. */
(function () {
  "use strict";

  var socle = document.querySelector("[data-discussion]");
  if (!socle || !window.Qandi || !window.Qandi.Discussion) return;

  var panneau = socle.closest(".panneau__corps") || socle.parentElement;

  /* Le retour n'a pas de zone reservee sur cette page : on la fabrique une
     fois, en tete du panneau, plutot que de la poser en dur dans le gabarit
     pour qu'elle reste vide dans 99 % des cas. */
  var mot = document.createElement("p");
  mot.className = "souci";
  mot.setAttribute("role", "alert");
  mot.hidden = true;
  panneau.insertBefore(mot, panneau.firstChild);

  function dire(texte, echec) {
    mot.hidden = !texte;
    mot.textContent = texte || "";
    mot.style.background = echec === false ? "var(--avocat-pale)" : "var(--terre-pale)";
  }

  var discussion = new window.Qandi.Discussion(socle, { dire: dire });

  /* Le bouton « Ranger » portait le compte rendu par le serveur AU CHARGEMENT.
     Sur un profil a jour il vaut zero : le bouton naissait desactive, et
     repondre a trois questions ne le reveillait pas. La seule facon de ranger
     etait de recharger la page — ce que personne ne devine. */
  var ranger = document.querySelector('[data-agir="verser"]');
  var enAttente = parseInt((ranger && ranger.dataset.attente) || "0", 10) || 0;

  function rafraichirRanger() {
    if (!ranger) return;
    ranger.disabled = enAttente === 0;
    ranger.textContent = enAttente
      ? "Ranger " + enAttente + " réponse" + (enAttente > 1 ? "s" : "") + " dans mon profil"
      : "Rien à ranger pour l’instant";
  }
  rafraichirRanger();

  document.addEventListener("qandi:reponse", function () {
    enAttente += 1;
    rafraichirRanger();
  });

  document.addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-agir]");
    if (!b) return;
    if (b.dataset.agir === "plus-de-questions") return discussion.demander(b);
    if (b.dataset.agir === "verser") {
      return discussion.verser(b).then(function () {
        enAttente = 0;
        // Le profil a change : on le relit plutot que de deviner ce qui s'y
        // trouve maintenant. Un ecran qui affirme sans avoir relu ment tot ou
        // tard, et c'est precisement ce que cet outil combat.
        //
        // Le compte rendu, lui, survit au rechargement : il vit dans
        // `sessionStorage` et ne s'efface que sur la croix. Il partait avec la
        // page, c'est-a-dire avant d'avoir ete lu — et c'est justement le
        // message qu'il ne faut pas rater.
        setTimeout(function () { location.reload(); }, 2500);
      }).catch(function () { /* le message est deja affiche */ });
    }
  });
})();
