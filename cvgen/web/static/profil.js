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

  /* --------------------------------------------- qui tu es, ou tu veux aller

     Les deux panneaux postent sur les routes du parcours, sans recharger : un
     retour dit que c'est enregistre, un echec reste jusqu'a ce qu'on le ferme.
     Le parcours promettait « tout se reprend depuis Profil » : c'est ici. */

  function valeur(id) {
    var el = document.getElementById(id);
    return el ? el.value.trim() : "";
  }

  function retour(texte, echec) {
    if (window.Atelier && window.Atelier.retour) {
      window.Atelier.retour(texte, { echec: !!echec });
    } else {
      dire(texte, !echec ? false : true);
    }
  }

  function enregistrer(bouton, url, corps, merci) {
    bouton.disabled = true;
    fetch(url, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(corps)
    }).then(window.Atelier.sur401)       // session morte : retour a l'entree
      .then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok) throw new Error(d.detail || ("le serveur a répondu " + r.status));
        return d;
      });
    }).then(function () { retour(merci); })
      .catch(function (e) {
        var mot = /failed to fetch|networkerror|load failed/i.test(e.message || "")
          ? "Qandi ne répond pas — vérifie ta connexion et réessaie" : e.message;
        retour(mot, true);
      })
      .finally(function () { bouton.disabled = false; });
  }

  document.addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-agir]");
    if (!b) return;
    if (b.dataset.agir === "identite") {
      return enregistrer(b, "/api/bienvenue/identite", {
        nom: valeur("nom"), titre: valeur("titre"),
        localisation: valeur("localisation"), courriel: valeur("courriel"),
        telephone: valeur("telephone"),
        liens: valeur("liens").split(/[\s,]+/).filter(Boolean)
      }, "Identité enregistrée");
    }
    if (b.dataset.agir === "cible") {
      return enregistrer(b, "/api/bienvenue/cible", {
        role: valeur("role"),
        horizon: valeur("horizon") || "deux ans",
        lieu: valeur("lieu"),
        titres: valeur("titres").split(",").map(function (t) { return t.trim(); }).filter(Boolean)
      }, "Cible enregistrée — les prochaines offres sont notées contre elle");
    }
    if (b.dataset.agir === "plus-de-questions") return discussion.demander(b);
    if (b.dataset.agir === "verser") {
      return discussion.verser(b).then(function (d) {
        // Rien n'a ete envoye (une reponse refusee, pas corrigee) : le
        // script l'a dit, et le profil n'a pas change.
        if (!d) return;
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
