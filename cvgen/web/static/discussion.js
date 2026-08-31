/* Repondre aux questions, ou qu'elles s'affichent.

   UN SEUL SCRIPT POUR DEUX ECRANS. Le meme bloc vit dans le parcours de
   bienvenue et dans la page Profil : le geste est le meme, le versement est le
   meme, et en avoir deux copies reviendrait a n'en corriger qu'une le jour ou
   le geste change.

   Il s'accroche a tout element portant `data-discussion` et ne connait rien de
   la page autour. */
(function (global) {
  "use strict";

  function repondreAu(url, corps) {
    return fetch(url, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(corps || {})
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok) throw new Error(d.detail || ("le serveur a répondu " + r.status));
        return d;
      });
    });
  }

  /* Le compte rendu survit au rechargement. La page de profil se recharge apres
     un versement — le profil a change, et un ecran qui affirme sans avoir relu
     ment tot ou tard. Le compte rendu partait avec, or c'est justement le
     message qu'il ne faut pas rater : un refus qu'on ne voit pas laisse croire
     que tout est entre. */
  var MEMOIRE = "qandi-versement";

  function retenir(d) {
    try { sessionStorage.setItem(MEMOIRE, JSON.stringify(d)); } catch (e) { /* rien */ }
  }

  function relire() {
    try {
      var brut = sessionStorage.getItem(MEMOIRE);
      return brut ? JSON.parse(brut) : null;
    } catch (e) { return null; }
  }

  function oublier() {
    try { sessionStorage.removeItem(MEMOIRE); } catch (e) { /* rien */ }
  }

  function Discussion(socle, options) {
    options = options || {};
    this.socle = socle;
    this.dire = options.dire || function () {};
    this.attente = socle.querySelector("[data-attente]");
    this.mot = socle.querySelector("[data-attente-mot]");
    this.zoneVerse = socle.querySelector("[data-verse]");
    this.brancher();
    var garde = relire();
    if (garde) this.montrerLeVersement(garde, true);
  }

  Discussion.prototype.patienter = function (texte) {
    if (!this.attente) return;
    this.attente.hidden = !texte;
    if (texte && this.mot) this.mot.textContent = texte;
  };

  Discussion.prototype.brancher = function () {
    var moi = this;
    this.socle.addEventListener("click", function (ev) {
      var b = ev.target.closest("[data-agir]");
      if (!b || !moi.socle.contains(b)) return;
      var bloc = b.closest(".demande");
      if (!bloc) return;
      if (b.dataset.agir === "repondre") {
        var zone = bloc.querySelector("textarea");
        if (!zone.value.trim()) {
          zone.focus();
          return moi.dire("écris quelque chose, ou clique « Je ne sais pas »");
        }
        return moi.repondre(bloc, zone.value.trim());
      }
      if (b.dataset.agir === "passer") return moi.repondre(bloc, "");
    });
  };

  Discussion.prototype.repondre = function (bloc, texte) {
    var moi = this;
    var boutons = bloc.querySelectorAll("button");
    for (var i = 0; i < boutons.length; i++) boutons[i].disabled = true;

    return repondreAu("/api/questions/repondre",
                      { id: bloc.dataset.question, texte: texte })
      .then(function () {
        var vue = document.createElement("div");
        vue.className = "repondue";
        var q = document.createElement("p");
        q.className = "repondue__q";
        q.textContent = bloc.querySelector(".demande__texte").textContent;
        vue.appendChild(q);
        if (texte) {
          var r = document.createElement("p");
          r.className = "repondue__r";
          r.textContent = texte;
          vue.appendChild(r);
        }
        bloc.replaceWith(vue);
        moi.dire("");
        // UNE REPONSE ECRITE EST QUELQUE CHOSE A RANGER, un « je ne sais pas »
        // non : il ferme la question sans rien apporter au profil. L'evenement
        // laisse l'ecran d'accueil et la page de profil reagir chacun a sa
        // facon, sans que ce module connaisse leurs boutons.
        if (texte) {
          moi.socle.dispatchEvent(new CustomEvent("qandi:reponse", {
            bubbles: true, detail: { question: bloc.dataset.question }
          }));
        }
      })
      .catch(function (e) {
        moi.dire(e.message);
        for (var j = 0; j < boutons.length; j++) boutons[j].disabled = false;
      });
  };

  Discussion.prototype.restantes = function () {
    return this.socle.querySelectorAll(".demande").length;
  };

  /* Le modele pose de nouvelles questions. On recharge apres coup : les
     questions rendues par le serveur n'ont pas encore d'identifiant — il est
     attribue a l'insertion — et en inventer un cote client se desynchroniserait
     au premier double clic. */
  Discussion.prototype.demander = function (bouton) {
    var moi = this;
    if (bouton) bouton.disabled = true;
    this.patienter("le modèle relit ton profil…");
    this.dire("");

    return repondreAu("/api/questions/suivantes")
      .then(function (d) {
        if ((d.questions || []).length) {
          location.reload();
          return;
        }
        moi.dire(d.suffisant
          ? "Le modèle estime en savoir assez sur ton parcours."
          : "Pas de nouvelle question pour l’instant.", false);
      })
      .catch(function (e) { moi.dire(e.message); })
      .finally(function () {
        moi.patienter("");
        if (bouton) bouton.disabled = false;
      });
  };

  /* Ce qui n'a pas pu etre etaye s'affiche, il ne disparait pas. Un refus
     silencieux laisse croire que tout est entre. */
  Discussion.prototype.verser = function (bouton) {
    var moi = this;
    if (bouton) bouton.disabled = true;
    this.patienter("rangement de tes réponses dans ton profil…");

    return repondreAu("/api/questions/verser")
      .then(function (d) {
        moi.montrerLeVersement(d);
        return d;
      })
      .catch(function (e) { moi.dire(e.message); throw e; })
      .finally(function () {
        moi.patienter("");
        if (bouton) bouton.disabled = false;
      });
  };

  /* Un avis fermable. AUCUNE MINUTERIE : ce n'est pas une notification de
     succes, c'est une liste de choses a corriger. Elle part quand la personne
     l'a lue, pas quand un compteur le decide. */
  function avis(genre, titre, lignes) {
    var bloc = document.createElement("div");
    bloc.className = "avis avis--" + genre;
    bloc.setAttribute("role", "status");

    var corps = document.createElement("div");
    corps.className = "avis__corps";
    var p = document.createElement("p");
    p.className = "avis__titre";
    p.textContent = titre;
    corps.appendChild(p);

    if ((lignes || []).length) {
      var ul = document.createElement("ul");
      lignes.slice(0, 8).forEach(function (x) {
        var li = document.createElement("li");
        li.textContent = x;
        ul.appendChild(li);
      });
      corps.appendChild(ul);
    }

    var croix = document.createElement("button");
    croix.type = "button";
    croix.className = "avis__fermer";
    croix.setAttribute("aria-label", "Masquer ce message");
    croix.textContent = "×";
    croix.addEventListener("click", function () {
      bloc.remove();
      oublier();
    });

    bloc.appendChild(corps);
    bloc.appendChild(croix);
    return bloc;
  }

  Discussion.prototype.montrerLeVersement = function (d, restitue) {
    if (!this.zoneVerse || !d) return;
    this.zoneVerse.innerHTML = "";
    if (!restitue) retenir(d);

    var refuses = d.non_etayes || [];
    if (d.ajoutes) {
      this.zoneVerse.appendChild(avis(
        "ok",
        d.ajoutes + " élément(s) ont rejoint ton profil" +
          (refuses.length ? "." : ", tout a été retenu."),
        []));
    }
    if (refuses.length) {
      this.zoneVerse.appendChild(avis(
        "refus",
        refuses.length + " élément(s) n’ont PAS rejoint ton profil : leur citation " +
          "ne se retrouve pas dans ta réponse. Reformule en reprenant tes mots, " +
          "ou laisse-les de côté.",
        refuses));
    }
    if ((d.signale || []).length) {
      this.zoneVerse.appendChild(avis(
        "note", "Le modèle signale ce qu’il n’a pas pu ranger :", d.signale));
    }
    if (!d.ajoutes && !refuses.length && !(d.signale || []).length) oublier();
  };

  global.Qandi = global.Qandi || {};
  global.Qandi.Discussion = Discussion;
})(window);
