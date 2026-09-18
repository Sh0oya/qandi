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
    }).then(global.Atelier.sur401)       // session morte : retour a l'entree
      .then(function (r) {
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
  /* Une phrase a dire apres le rechargement qui suit de nouvelles questions :
     « une question ressemblait a une deja posee » se perdait avec la page. */
  var A_DIRE = "qandi-a-dire";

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

  function noterADire(texte) {
    try { sessionStorage.setItem(A_DIRE, texte); } catch (e) { /* rien */ }
  }

  function reprendreADire() {
    try {
      var texte = sessionStorage.getItem(A_DIRE);
      if (texte) sessionStorage.removeItem(A_DIRE);
      return texte || "";
    } catch (e) { return ""; }
  }

  /* Les deux appels restent synchrones — la file viendra si un proxy coupe —
     mais la phrase dit la duree : une attente sans horizon se prend pour une
     panne. */
  var ATTENTE_QUESTIONS = "le modèle relit ton profil — une minute environ";
  var ATTENTE_RANGEMENT = "rangement de tes réponses — une minute environ";

  function Discussion(socle, options) {
    options = options || {};
    this.socle = socle;
    this.dire = options.dire || function () {};
    this.attente = socle.querySelector("[data-attente]");
    this.mot = socle.querySelector("[data-attente-mot]");
    this.zoneVerse = socle.querySelector("[data-verse]");
    /* Les gestes faits depuis le chargement (une reponse, un « je ne sais
       pas », un ajout libre) : c'est ce qui dit si un nouveau rangement a
       quelque chose de neuf a ranger. */
    this.gestes = 0;
    this.brancher();
    var garde = relire();
    // UN COMPTE RENDU QUI NE SE RELIT PAS S'OUBLIE, IL NE TUE PAS LA PAGE.
    // Sans atelier.js charge, `avis()` levait ici, dans le constructeur, et
    // tout le script du parcours mourait avec : page blanche sous la barre,
    // a chaque rechargement, tant que sessionStorage gardait la memoire.
    if (garde) {
      try { this.montrerLeVersement(garde, true); }
      catch (e) { oublier(); }
    }
    var aDire = reprendreADire();
    if (aDire) this.dire(aDire, false);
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
      if (b.dataset.agir === "libre") return moi.ajouterLibre(bloc);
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

  /* La carte « repondue » : ce que la personne a dit, sous la question. Elle
     porte l'identifiant, pour qu'un refus puisse la rouvrir a sa place. */
  function carteRepondue(id, question, reponse) {
    var vue = document.createElement("div");
    vue.className = "repondue";
    vue.dataset.question = id;
    var q = document.createElement("p");
    q.className = "repondue__q";
    q.textContent = question;
    vue.appendChild(q);
    if (reponse) {
      var r = document.createElement("p");
      r.className = "repondue__r";
      r.textContent = reponse;
      vue.appendChild(r);
    }
    return vue;
  }

  Discussion.prototype.repondre = function (bloc, texte) {
    var moi = this;
    var boutons = bloc.querySelectorAll("button");
    for (var i = 0; i < boutons.length; i++) boutons[i].disabled = true;

    return repondreAu("/api/questions/repondre",
                      { id: bloc.dataset.question, texte: texte })
      .then(function () {
        var question = bloc.querySelector(".demande__texte").textContent;
        bloc.replaceWith(carteRepondue(bloc.dataset.question, question, texte));
        moi.gestes += 1;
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

  /* La carte libre : ce que le CV ne dit pas et que la personne veut dire. Le
     serveur en fait une question deja repondue ; la carte reste, videe, pour
     la prochaine chose a ajouter. */
  Discussion.prototype.ajouterLibre = function (bloc) {
    var moi = this;
    var zone = bloc.querySelector("textarea");
    var texte = (zone.value || "").trim();
    if (!texte) { zone.focus(); return moi.dire("écris ce que tu veux ajouter"); }
    var bouton = bloc.querySelector("[data-agir=libre]");
    if (bouton) bouton.disabled = true;

    return repondreAu("/api/questions/libre", { texte: texte })
      .then(function (d) {
        bloc.parentNode.insertBefore(carteRepondue(d.id, d.texte, texte), bloc);
        zone.value = "";
        moi.gestes += 1;
        moi.dire("");
        moi.socle.dispatchEvent(new CustomEvent("qandi:reponse", {
          bubbles: true, detail: { question: d.id }
        }));
      })
      .catch(function (e) { moi.dire(e.message); })
      .finally(function () { if (bouton) bouton.disabled = false; });
  };

  /* Les questions qui attendent une reponse : la carte libre n'en est pas une. */
  Discussion.prototype.restantes = function () {
    return this.socle.querySelectorAll(".demande:not(.demande--libre)").length;
  };

  /* Le modele pose de nouvelles questions. On recharge apres coup : les
     questions rendues par le serveur n'ont pas encore d'identifiant — il est
     attribue a l'insertion — et en inventer un cote client se desynchroniserait
     au premier double clic.

     DEUX FINS DISTINCTES. `suffisant` est l'avis du modele ; `fin` est le
     plafond de tours, qui a refuse avant de l'appeler. Les confondre faisait
     dire « le modele estime en savoir assez » a un compteur. */
  Discussion.prototype.demander = function (bouton) {
    var moi = this;
    if (bouton) bouton.disabled = true;
    this.patienter(ATTENTE_QUESTIONS);
    this.dire("");

    return repondreAu("/api/questions/suivantes")
      .then(function (d) {
        var ecartees = d.ecartees || 0;
        var phraseEcartees = ecartees
          ? (ecartees === 1
             ? "1 question ressemblait à une déjà posée ; elle n’a pas été gardée."
             : ecartees + " questions ressemblaient à des questions déjà posées ; elles n’ont pas été gardées.")
          : "";
        if ((d.questions || []).length) {
          if (phraseEcartees) noterADire(phraseEcartees);
          location.reload();
          return;
        }
        if (d.fin === "assez de tours") {
          moi.dire("Quatre tours, c’est le maximum pour aujourd’hui. Chaque CV rédigé en soulèvera d’autres.", false);
        } else if (d.suffisant) {
          moi.dire("Le modèle estime avoir, pour chaque expérience, une réalisation et un chiffre.", false);
        } else {
          moi.dire(phraseEcartees || "Pas de nouvelle question pour l’instant.", false);
        }
      })
      .catch(function (e) { moi.dire(e.message); })
      .finally(function () {
        moi.patienter("");
        if (bouton) bouton.disabled = false;
      });
  };

  /* Ce qui n'a pas pu etre etaye s'affiche, il ne disparait pas. Un refus
     silencieux laisse croire que tout est entre. */
  var SANS_CHANGEMENT = "Ta réponse n’a pas changé depuis le dernier rangement : " +
    "corrige-la avec tes mots, ou clique « Je ne sais pas ».";

  Discussion.prototype.verser = function (bouton) {
    var moi = this;
    // PAS D'APPEL SANS RIEN DE NEUF. Une reponse refusee reste a ranger tant
    // qu'elle n'a pas change ; la renvoyer telle quelle au modele, c'est un
    // appel paye pour le meme refus, a chaque clic, sans issue.
    if (this.rienDeNeuf()) {
      this.dire(SANS_CHANGEMENT);
      return Promise.resolve(null);
    }
    if (bouton) bouton.disabled = true;
    this.patienter(ATTENTE_RANGEMENT);

    return repondreAu("/api/questions/verser")
      .then(function (d) {
        moi.gestes = 0;
        moi.montrerLeVersement(d);
        return d;
      })
      .catch(function (e) { moi.dire(e.message); throw e; })
      .finally(function () {
        moi.patienter("");
        if (bouton) bouton.disabled = false;
      });
  };

  /* Le compte rendu laisse-t-il quelque chose a faire ici : une carte
     rouverte, une relance ? Le parcours reste alors sur ce volet. */
  Discussion.prototype.aReprendre = function (d) {
    if (!d) return false;
    return aCorriger(d) || (d.relances || []).length > 0;
  };

  function aCorriger(d) {
    var refus = (d && d.non_etayes) || [];
    for (var i = 0; i < refus.length; i++) if (refus[i] && refus[i].a_corriger) return true;
    return false;
  }

  /* Rien de neuf a ranger : le dernier compte rendu a laisse une reponse a
     corriger, et aucun geste n'a ete fait depuis le chargement. */
  Discussion.prototype.rienDeNeuf = function () {
    return this.gestes === 0 && aCorriger(relire());
  };

  /* L'avis fermable est construit par atelier.js (window.Atelier.avis), le
     script commun charge par base.html avant celui-ci : un seul constructeur
     pour la page Profil, le parcours de bienvenue et Reglages. Ici, fermer
     l'avis oublie aussi le compte rendu memorise. */
  function avis(genre, titre, lignes) {
    return global.Atelier.avis(genre, titre, lignes, { surFermer: oublier });
  }

  /* Une ligne du compte rendu : « Chez Nexalis — Reduction du temps
     d'integration » puis la citation, en italique, comme dans la relecture.
     C'est la synthese « voila ce que j'ai retenu de toi » : les entrees
     verifiees, mot pour mot, et rien d'autre. */
  function ligneAjout(a) {
    var ligne = document.createElement("span");
    var quoi = document.createElement("span");
    quoi.className = "lu__quoi";
    quoi.textContent = (a.ou ? a.ou + " — " : "") + (a.valeur || "");
    ligne.appendChild(quoi);
    if (a.citation) {
      var cite = document.createElement("span");
      cite.className = "lu__cite";
      cite.textContent = "« " + a.citation + " »";
      ligne.appendChild(cite);
    }
    return ligne;
  }

  function ligneRefus(r) {
    if (typeof r === "string") return r;
    return (r.valeur || "") + " — " + (r.motif || "");
  }

  Discussion.prototype.montrerLeVersement = function (d, restitue) {
    if (!this.zoneVerse || !d) return;
    this.zoneVerse.innerHTML = "";
    if (!restitue) retenir(d);

    var ajoutes = Array.isArray(d.ajoutes) ? d.ajoutes : [];
    var combien = typeof d.combien === "number" ? d.combien : ajoutes.length;
    var refuses = d.non_etayes || [];
    var relances = d.relances || [];
    if (combien) {
      this.zoneVerse.appendChild(avis(
        "ok",
        combien + " élément(s) ont rejoint ton profil" +
          (refuses.length ? "." : ", tout a été retenu."),
        ajoutes.map(ligneAjout)));
    }
    if (refuses.length) {
      this.zoneVerse.appendChild(avis(
        "refus",
        refuses.length + " élément(s) n’ont PAS rejoint ton profil : leur citation " +
          "ne se retrouve pas dans ta réponse. Reformule en reprenant tes mots, " +
          "ou laisse-les de côté.",
        refuses.map(ligneRefus)));
      for (var i = 0; i < refuses.length; i++) {
        if (refuses[i] && refuses[i].a_corriger) this.rouvrir(refuses[i], restitue);
      }
    }
    if (relances.length) {
      this.zoneVerse.appendChild(avis(
        "note", "Ta réponse en appelle une autre :",
        relances.map(function (r) { return r.texte; })));
    }
    // Une relance ecartee se dit, comme une question ecartee : jetee en
    // silence, elle laissait croire que le modele n'avait rien demande.
    var relancesEcartees = d.relances_ecartees || 0;
    if (relancesEcartees) {
      this.zoneVerse.appendChild(avis(
        "note",
        relancesEcartees === 1
          ? "1 relance ressemblait à une question déjà posée ; elle n’a pas été gardée."
          : relancesEcartees + " relances ressemblaient à des questions déjà posées ; elles n’ont pas été gardées.",
        []));
    }
    if ((d.signale || []).length) {
      this.zoneVerse.appendChild(avis(
        "note", "Le modèle signale ce qu’il n’a pas pu ranger :", d.signale));
    }
    if (!combien && !refuses.length && !relances.length && !relancesEcartees &&
        !(d.signale || []).length) oublier();
  };

  /* UN REFUS SE CORRIGE. La carte de la question revient, avec l'ancienne
     reponse preremplie et, en terre au-dessus du champ, ce que le modele a
     compris et pourquoi ce n'est pas entre. Sans ce geste, « reformule avec
     tes mots » etait un conseil sans endroit ou l'appliquer.

     Au rechargement (`restitue`), la carte ne se rouvre pas si la reponse
     visible n'est plus celle du refus : la personne a deja corrige. */
  Discussion.prototype.rouvrir = function (refus, restitue) {
    if (!refus.question) return;
    var existante = this.socle.querySelector('[data-question="' + refus.question + '"]');
    if (existante && existante.classList.contains("demande")) return;
    if (existante && restitue) {
      var visible = existante.querySelector(".repondue__r");
      if (visible && visible.textContent !== (refus.reponse || "")) return;
    }

    var carte = document.createElement("div");
    carte.className = "demande";
    carte.dataset.question = refus.question;
    var texte = document.createElement("p");
    texte.className = "demande__texte";
    texte.textContent = refus.texte || "";
    carte.appendChild(texte);
    var mot = document.createElement("p");
    mot.className = "demande__refus";
    mot.textContent = "Le modèle a compris « " + (refus.valeur || "") +
      " », mais cette phrase n’est pas dans ta réponse. Si c’est vrai, écris-le avec tes mots.";
    carte.appendChild(mot);
    var zone = document.createElement("textarea");
    zone.rows = 3;
    zone.setAttribute("aria-label", "Ta réponse");
    zone.value = refus.reponse || "";
    carte.appendChild(zone);
    var actions = document.createElement("div");
    actions.className = "demande__actions";
    var repondre = document.createElement("button");
    repondre.type = "button";
    repondre.className = "btn btn--plein";
    repondre.dataset.agir = "repondre";
    repondre.textContent = "Répondre";
    var passer = document.createElement("button");
    passer.type = "button";
    passer.className = "discret";
    passer.dataset.agir = "passer";
    passer.textContent = "Je ne sais pas";
    actions.appendChild(repondre);
    actions.appendChild(passer);
    carte.appendChild(actions);

    if (existante) existante.replaceWith(carte);
    else if (this.attente) this.socle.insertBefore(carte, this.attente);
    else this.socle.appendChild(carte);
  };

  global.Qandi = global.Qandi || {};
  global.Qandi.Discussion = Discussion;
})(window);
