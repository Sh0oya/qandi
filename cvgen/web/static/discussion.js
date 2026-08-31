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

  function Discussion(socle, options) {
    options = options || {};
    this.socle = socle;
    this.dire = options.dire || function () {};
    this.attente = socle.querySelector("[data-attente]");
    this.mot = socle.querySelector("[data-attente-mot]");
    this.zoneVerse = socle.querySelector("[data-verse]");
    this.brancher();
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

  Discussion.prototype.montrerLeVersement = function (d) {
    if (!this.zoneVerse || !d) return;
    this.zoneVerse.innerHTML = "";

    if (d.ajoutes) {
      var ok = document.createElement("p");
      ok.className = "verse__ok";
      ok.textContent = d.ajoutes + " élément(s) ont rejoint ton profil.";
      this.zoneVerse.appendChild(ok);
    }
    if (!(d.non_etayes || []).length) return;

    var bloc = document.createElement("div");
    bloc.className = "refus";
    var p = document.createElement("p");
    p.innerHTML = "<strong>" + d.non_etayes.length +
      " élément(s) n’ont pas rejoint ton profil</strong> : leur citation ne se retrouve pas dans ta réponse.";
    bloc.appendChild(p);
    var ul = document.createElement("ul");
    d.non_etayes.slice(0, 6).forEach(function (x) {
      var li = document.createElement("li");
      li.textContent = x;
      ul.appendChild(li);
    });
    bloc.appendChild(ul);
    this.zoneVerse.appendChild(bloc);
  };

  global.Qandi = global.Qandi || {};
  global.Qandi.Discussion = Discussion;
})(window);
