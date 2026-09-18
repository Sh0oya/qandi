/* Mon compte, depuis Reglages : changer de mot de passe, changer d'adresse,
   supprimer le compte.

   PAS DE confirm() NATIF. La confirmation est le mot de passe retape, et
   chaque bouton dort tant que ses champs sont vides : on ne peut ni supprimer
   un compte ni changer un mot de passe par un clic parti trop vite. Le
   serveur revalide tout — le mot de passe, la provenance de la requete, la
   file — ce script ne fait que porter la reponse.

   AUCUN <form> : un formulaire natif rechargerait la page et emporterait
   l'avis. En succes, la suppression envoie a la page de connexion avec un mot
   d'au revoir ; les deux autres gestes disent ce qui s'est passe sur place.
   En echec, l'avis reste jusqu'a ce qu'on le ferme, et le mot de passe se
   vide : un mot de passe faux ne se corrige pas, il se retape. */
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };

  /* Le socle des trois gestes : un POST JSON, le 401 traite en un seul
     endroit (atelier.js), le detail du refus rendu tel quel. */
  function poster(url, corps) {
    return fetch(url, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(corps)
    })
      .then(window.Atelier.sur401)
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok) throw new Error(d.detail || ("le serveur a répondu " + r.status));
          return d;
        });
      });
  }

  /* Un geste : des champs, un bouton, une zone de retour. Le bouton se
     reveille quand tous les champs sont remplis ; Entree dans un champ vaut le
     clic. `agir(valeurs)` rend la promesse du POST ; `apres(d)` dit le succes. */
  function geste(ids, boutonId, retourId, agir, apres) {
    var champs = ids.map($);
    var bouton = $(boutonId);
    var retour = $(retourId);
    if (champs.some(function (c) { return !c; }) || !bouton || !retour) return;

    function reveiller() {
      bouton.disabled = champs.some(function (c) { return !c.value; });
    }
    champs.forEach(function (c) {
      c.addEventListener("input", reveiller);
      c.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter" && !bouton.disabled) { ev.preventDefault(); lancer(); }
      });
    });
    reveiller();
    bouton.addEventListener("click", lancer);

    function lancer() {
      if (bouton.disabled) return;
      var mot = bouton.textContent;
      bouton.disabled = true;
      bouton.textContent = "…";
      retour.innerHTML = "";
      agir(champs.map(function (c) { return c.value; }))
        .then(function (d) {
          champs.forEach(function (c) { c.value = ""; });
          bouton.textContent = mot;
          reveiller();
          apres(d, retour);
        })
        .catch(function (e) {
          // Les mots de passe se vident, jamais l'adresse tapee : elle, on
          // la corrige.
          champs.forEach(function (c) { if (c.type === "password") c.value = ""; });
          bouton.textContent = mot;
          reveiller();
          retour.appendChild(window.Atelier.avis("refus", e.message, []));
          champs[0].focus();
        });
    }
  }

  /* ------------------------------------------------- changer de mot de passe */

  geste(["mdp-actuel", "mdp-nouveau"], "mdp-changer", "mdp-retour",
    function (v) { return poster("/api/compte/mot-de-passe", { actuel: v[0], nouveau: v[1] }); },
    function (d, retour) {
      retour.appendChild(window.Atelier.avis("ok",
        "Mot de passe changé. Tes autres sessions sont fermées ; celle-ci continue.", []));
    });

  /* ------------------------------------------------------- changer d'adresse */

  geste(["courriel-nouveau", "courriel-mdp"], "courriel-changer", "courriel-retour",
    function (v) { return poster("/api/compte/courriel", { nouveau: v[0], actuel: v[1] }); },
    function (d, retour) {
      // La meme phrase que l'adresse soit libre ou non : le serveur ne le
      // dit pas, le script non plus.
      retour.appendChild(window.Atelier.avis("note",
        "Si cette adresse est libre, un courriel de confirmation y est parti. " +
        "Ton adresse ne change qu’une fois le lien ouvert.", []));
    });

  /* ------------------------------------------------------- supprimer le compte */

  geste(["compte-mdp"], "compte-supprimer", "compte-retour",
    function (v) { return poster("/api/compte/supprimer", { motdepasse: v[0] }); },
    function () { location.assign("/entrer?parti=1"); });
})();
