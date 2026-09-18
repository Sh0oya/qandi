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

  function choisis() {
    return (champ.files) ? Array.prototype.slice.call(champ.files) : [];
  }

  champ.addEventListener("change", function () {
    var f = choisis();
    nom.textContent = f.length
      ? (f.length === 1 ? f[0].name : f.length + " fichiers : " +
         f.map(function (x) { return x.name; }).join(", "))
      : "";
    bouton.disabled = !f.length;
    bouton.textContent = f.length > 1 ? "Lire ces " + f.length + " CV" : "Lire ce CV";
    zone.innerHTML = "";
  });

  bouton.addEventListener("click", function () {
    var f = choisis();
    if (!f.length) return;
    var mot = bouton.textContent;
    bouton.disabled = true;
    bouton.textContent = "Lecture…";

    var corps = new FormData();
    // MEME NOM DE CHAMP POUR CHAQUE FICHIER : c'est ainsi qu'un multipart porte
    // une liste, et c'est ce que FastAPI attend derriere `list[UploadFile]`.
    f.forEach(function (x) { corps.append("fichier", x); });

    fetch("/api/profil/deposer", { method: "POST", body: corps })
      .then(window.Atelier.sur401)       // session morte : retour a l'entree
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          if (!r.ok) throw new Error(d.detail || ("le serveur a répondu " + r.status));
          return d;
        });
      })
      .then(function (d) {
        dire(d.message + " — " + d.signes + " signes lus, " + d.deposes + " CV sur "
             + d.maximum + ". Compte une minute par document ; le résultat "
             + "apparaîtra sur la page Profil.");
      })
      .catch(function (e) { dire(e.message, true); })
      .finally(function () {
        bouton.disabled = false;
        bouton.textContent = mot;
      });
  });
})();
