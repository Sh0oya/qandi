/* Supprimer son compte, depuis Reglages.

   PAS DE confirm() NATIF. La confirmation est le mot de passe retape, et le
   bouton dort tant que le champ est vide : on ne peut pas supprimer un compte
   par un clic parti trop vite. Le serveur revalide tout — le mot de passe, la
   provenance de la requete, la file — ce script ne fait que porter la
   reponse.

   En succes, la page de connexion prend le relais avec un mot d'au revoir ; en
   echec, l'avis reste jusqu'a ce qu'on le ferme, et le champ se vide : un mot
   de passe faux ne se corrige pas, il se retape. */
(function () {
  "use strict";

  var champ = document.getElementById("compte-mdp");
  var bouton = document.getElementById("compte-supprimer");
  var retour = document.getElementById("compte-retour");
  if (!champ || !bouton || !retour) return;

  function reveiller() { bouton.disabled = !champ.value; }
  champ.addEventListener("input", reveiller);
  reveiller();

  // Entree dans le champ vaut le clic : c'est un formulaire sans <form>, pour
  // qu'un rechargement n'emporte pas l'avis.
  champ.addEventListener("keydown", function (ev) {
    if (ev.key === "Enter" && !bouton.disabled) { ev.preventDefault(); supprimer(); }
  });
  bouton.addEventListener("click", supprimer);

  function supprimer() {
    var motdepasse = champ.value;
    if (!motdepasse) return;
    var mot = bouton.textContent;
    bouton.disabled = true;
    bouton.textContent = "…";
    retour.innerHTML = "";

    fetch("/api/compte/supprimer", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ motdepasse: motdepasse })
    })
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok) throw new Error(d.detail || ("le serveur a répondu " + r.status));
          return d;
        });
      })
      .then(function () {
        location.assign("/entrer?parti=1");
      })
      .catch(function (e) {
        champ.value = "";
        bouton.textContent = mot;
        bouton.disabled = true;
        retour.appendChild(window.Atelier.avis("refus", e.message, []));
        champ.focus();
      });
  }
})();
