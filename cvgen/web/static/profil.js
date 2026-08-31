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

  document.addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-agir]");
    if (!b) return;
    if (b.dataset.agir === "plus-de-questions") return discussion.demander(b);
    if (b.dataset.agir === "verser") {
      return discussion.verser(b).then(function () {
        // Le profil a change : on le relit plutot que de deviner ce qui s'y
        // trouve maintenant. Un ecran qui affirme sans avoir relu ment tot ou
        // tard, et c'est precisement ce que cet outil combat.
        setTimeout(function () { location.reload(); }, 2500);
      }).catch(function () { /* le message est deja affiche */ });
    }
  });
})();
