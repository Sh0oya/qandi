/* La cle d'extension, depuis Reglages.

   Elle ne se relit jamais : le serveur n'en garde qu'une empreinte SHA-256.
   Cette page est donc le seul endroit et le seul moment ou la valeur existe en
   clair — d'ou le bloc qui la montre, et le fait qu'un rechargement la perde.

   AUCUN <form>. Un formulaire natif rechargerait la page, et la cle emise
   disparaitrait avant d'avoir ete copiee. */
(function () {
  "use strict";

  var etat = document.getElementById("cle-etat");
  var neuve = document.getElementById("cle-neuve");
  var valeur = document.getElementById("cle-valeur");
  var note = document.getElementById("cle-note");
  if (!etat || !neuve) return;

  function poser(texte, echec) {
    if (!note) return;
    note.textContent = texte;
    note.style.color = echec ? "var(--terre-fonce)" : "";
  }

  // Un 401 est traite en UN endroit, atelier.js : la session est morte,
  // on retourne a l'entree avec la raison. Rien a lire ici.
  function repondre(r) {
    window.Atelier.sur401(r);
    return r.json().catch(function () { return {}; }).then(function (d) {
      if (!r.ok) throw new Error(d.detail || ("le serveur a répondu " + r.status));
      return d;
    });
  }

  function refaire(bouton) {
    var mot = bouton.textContent;
    bouton.disabled = true;
    bouton.textContent = "…";
    fetch("/api/extension/cle", { method: "POST" })
      .then(repondre)
      .then(function (d) {
        valeur.textContent = d.cle;
        neuve.classList.remove("hors-vue");
        poser("Copie-la maintenant : elle ne s’affichera plus. "
              + "Options de l’extension → Clé Qandi.");
        var revoquer = document.getElementById("cle-revoquer");
        if (revoquer) revoquer.hidden = false;
      })
      .catch(function (e) { poser(e.message, true); })
      .finally(function () {
        bouton.disabled = false;
        bouton.textContent = mot === "…" ? "Refaire" : mot;
      });
  }

  etat.addEventListener("click", function (ev) {
    var b = ev.target.closest("button");
    if (!b) return;
    if (b.id === "cle-refaire") { refaire(b); return; }
    if (b.id === "cle-revoquer") {
      b.disabled = true;
      fetch("/api/extension/revoquer", { method: "POST" })
        .then(repondre)
        .then(function () {
          neuve.classList.add("hors-vue");
          valeur.textContent = "";
          poser("Clé révoquée. L’extension ne peut plus rien mettre en file.");
          b.remove();
        })
        .catch(function (e) { poser(e.message, true); b.disabled = false; });
    }
  });

  var copier = document.getElementById("cle-copier");
  if (copier) {
    copier.addEventListener("click", function () {
      var texte = valeur.textContent || "";
      if (!texte) return;
      // `navigator.clipboard` n'existe pas hors contexte securise : en HTTP sur
      // 127.0.0.1 il est la, mais sur une IP de reseau local il ne l'est pas.
      // Le repli selectionne le texte pour que la copie reste possible a la main.
      var fini = function () { copier.textContent = "Copié"; };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(texte).then(fini, function () {
          window.getSelection().selectAllChildren(valeur);
        });
      } else {
        window.getSelection().selectAllChildren(valeur);
      }
    });
  }
})();
