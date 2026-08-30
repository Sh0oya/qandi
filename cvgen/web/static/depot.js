/* Le depot de CV, depuis Reglages.

   Aucun formulaire natif : un <form> qui poste rechargerait la page et ferait
   perdre le retour. On envoie en FormData et on affiche la reponse sur place. */
(function () {
  "use strict";

  var champ = document.getElementById("cv-fichier");
  var bouton = document.getElementById("cv-deposer");
  var nom = document.getElementById("cv-nom");
  var zone = document.getElementById("cv-retour");
  if (!champ || !bouton) return;

  function dire(texte, echec) {
    zone.innerHTML = "";
    var el = document.createElement("div");
    el.className = "retour" + (echec ? " retour--echec" : "");
    el.setAttribute("role", "status");
    el.textContent = texte;
    zone.appendChild(el);
  }

  champ.addEventListener("change", function () {
    var f = champ.files && champ.files[0];
    nom.textContent = f ? f.name : "";
    bouton.disabled = !f;
    zone.innerHTML = "";
  });

  bouton.addEventListener("click", function () {
    var f = champ.files && champ.files[0];
    if (!f) return;
    var mot = bouton.textContent;
    bouton.disabled = true;
    bouton.textContent = "Lecture…";

    var corps = new FormData();
    corps.append("fichier", f);

    fetch("/api/profil/deposer", { method: "POST", body: corps })
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok) throw new Error(d.detail || ("le serveur a répondu " + r.status));
          return d;
        });
      })
      .then(function (d) {
        dire(d.message + " — " + d.signes + " signes lus. La lecture prend une minute environ ; "
             + "elle apparaîtra sur la page Profil.");
      })
      .catch(function (e) { dire(e.message, true); })
      .finally(function () {
        bouton.disabled = false;
        bouton.textContent = mot;
      });
  });
})();
