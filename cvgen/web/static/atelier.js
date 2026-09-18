/* =============================================================================
   Le comportement de L'atelier.

   Le glisser est en evenements de pointeur et non en drag-and-drop HTML5 :
   c'est le seul moyen d'avoir l'inclinaison qui suit la vitesse, et ca marche
   au doigt. Le menu « Déplacer » reste le chemin garanti au clavier.
   ========================================================================== */
(function () {
  "use strict";

  var SOBRE = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };

  var LIBELLE = { reperee: "Repérée", postulee: "Postulée", entretien: "Entretien",
                  offre: "Offre", refusee: "Refusée" };

  /* ------------------------------------------------------------ le theme */

  var bouton = $("#theme");
  if (bouton) {
    bouton.addEventListener("click", function () {
      var suivant = document.documentElement.dataset.theme === "sombre" ? "clair" : "sombre";
      document.documentElement.dataset.theme = suivant;
      try { localStorage.setItem("qandi-theme", suivant); } catch (e) { /* navigation privee */ }
      retour(suivant === "sombre" ? "Thème sombre" : "Thème clair");
    });
  }

  /* ----------------------------------------------------------- les retours

     Un succes s'efface apres quatre secondes. Un echec reste jusqu'a ce qu'on
     le ferme : il porte une action, pas seulement une nouvelle. Et deux
     retours consecutifs s'empilent au lieu de se tronquer. */

  function retour(texte, options) {
    options = options || {};
    var zone = $("#retours");
    if (!zone) return null;

    var el = document.createElement("div");
    el.className = "retour" + (options.echec ? " retour--echec" : "");
    if (!SOBRE) el.classList.add("surgit");

    var point = document.createElement("span");
    point.className = "retour__point";
    var mot = document.createElement("span");
    mot.textContent = texte;
    el.appendChild(point);
    el.appendChild(mot);

    if (options.action) {
      var b = document.createElement("button");
      b.type = "button";
      b.textContent = options.action;
      b.addEventListener("click", function () {
        el.remove();
        if (options.surAction) options.surAction();
      });
      el.appendChild(b);
    }
    zone.appendChild(el);

    if (!options.echec) {
      setTimeout(function () { el.remove(); }, options.duree || 4000);
    }
    return el;
  }

  /* ---------------------------------------------------------------- l'avis

     Un compte rendu fermable. AUCUNE MINUTERIE : ce n'est pas une notification
     de succes, c'est une liste de choses a corriger. Elle part quand la
     personne l'a lue, pas quand un compteur le decide.

     UN SEUL CONSTRUCTEUR, ICI. Il vivait dans discussion.js, que Reglages ne
     charge pas ; la suppression de compte en avait besoin. La classe `.avis`
     est dans la feuille commune, son constructeur est dans le script commun.
     `options.surFermer` laisse l'appelant ranger ce qu'il a a ranger quand la
     croix est cliquee (discussion.js oublie son compte rendu memorise). */

  function avis(genre, titre, lignes, options) {
    options = options || {};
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
      // Une ligne est un texte, ou un element deja construit : le compte
      // rendu du rangement met une citation sous chaque ajout, ce qu'une
      // chaine ne porte pas.
      lignes.slice(0, 12).forEach(function (x) {
        var li = document.createElement("li");
        if (x && typeof x === "object" && x.nodeType) li.appendChild(x);
        else li.textContent = x;
        ul.appendChild(li);
      });
      corps.appendChild(ul);
    }

    var croix = document.createElement("button");
    croix.type = "button";
    croix.className = "avis__fermer";
    croix.setAttribute("aria-label", "Masquer ce message");
    croix.textContent = "\u00d7";
    croix.addEventListener("click", function () {
      bloc.remove();
      if (options.surFermer) options.surFermer();
    });

    bloc.appendChild(corps);
    bloc.appendChild(croix);
    return bloc;
  }

  /* ------------------------------------------------------ la session morte

     UN SEUL ENDROIT QUI TRAITE UN 401. La session tombe apres trente jours,
     ou quand on est sorti depuis un autre appareil ; au milieu d'une action,
     la personne lisait « Deplacement refuse — le serveur a repondu 401 » et
     restait sur une page morte. Chaque script passe sa reponse ici avant de
     la lire : un 401 renvoie a l'entree, avec la raison, et coupe la chaine.
     Le chemin d'origine ne part pas dans l'URL — une redirection qui le
     transporte est une redirection ouverte des qu'on oublie de la valider. */

  function sur401(r) {
    if (r && r.status === 401) {
      window.location.assign("/entrer?raison=expiree");
      throw new Error("ta session a expiré — retour à l’entrée");
    }
    return r;
  }

  window.Atelier = window.Atelier || {};
  window.Atelier.avis = avis;
  // Le retour aussi : la page Profil enregistre l'identite et la cible sans
  // recharger, et un succes qui ne se dit nulle part ressemble a rien.
  window.Atelier.retour = retour;
  window.Atelier.sur401 = sur401;

  /* ------------------------------------------------------------- le reseau

     Une erreur reseau ne se rend jamais comme un vide : elle porte son code,
     dit que les donnees sont intactes, et propose de reessayer. */

  function envoyer(url, corps) {
    return fetch(url, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(corps)
    }).then(sur401).then(function (r) {
      if (!r.ok) throw new Error("le serveur a répondu " + r.status);
      return r.json();
    });
  }

  /* ------------------------------------------------------ le compteur roule

     Un chiffre ne clignote pas, il defile : on voit qu'il a change et dans
     quel sens. Seul un chiffre QUI CHANGE roule. */

  function rouler(el, valeur) {
    if (!el) return;
    var avant = el.textContent.trim();
    if (avant === String(valeur)) return;
    el.textContent = valeur;
    if (SOBRE) return;
    el.animate(
      [{ transform: "translateY(" + (Number(valeur) > Number(avant) ? "8px" : "-8px") + ")", opacity: 0 },
       { transform: "translateY(0)", opacity: 1 }],
      { duration: 260, easing: "cubic-bezier(.2,1.15,.3,1)" }
    );
  }

  function rafraichirComptes() {
    $$(".colonne").forEach(function (col) {
      var n = $$(".carte", col).length;
      rouler($(".colonne__compte", col), n);
      var vide = $(".vide", col);
      if (n > 0 && vide) vide.remove();
    });
  }

  /* ------------------------------------------------------ deplacer une carte */

  function deplacer(cle, etape, carte, colonneOrigine) {
    var etapeAvant = colonneOrigine ? colonneOrigine.dataset.etape : null;
    return envoyer("/api/etape", { cles: [cle], etape: etape })
      .then(function () {
        rafraichirComptes();
        var nom = carte ? ($(".carte__entreprise", carte) || {}).textContent : "La candidature";
        retour(nom + " → " + LIBELLE[etape], {
          action: etapeAvant ? "Annuler" : null,
          duree: 10000,
          surAction: function () {
            var corps = $(".colonne__corps", colonneOrigine);
            if (corps && carte) { corps.insertBefore(carte, corps.firstChild); poser(carte); }
            envoyer("/api/etape", { cles: [cle], etape: etapeAvant })
              .then(rafraichirComptes)
              .catch(function (e) { retour("Annulation impossible — " + e.message, { echec: true }); });
          }
        });
      })
      .catch(function (e) {
        // On remet la carte ou elle etait : l'ecran ne doit jamais montrer un
        // etat que le serveur n'a pas accepte.
        if (carte && colonneOrigine) {
          $(".colonne__corps", colonneOrigine).appendChild(carte);
          rafraichirComptes();
        }
        retour("Déplacement refusé — " + e.message + ". Tes données sont intactes.", { echec: true });
      });
  }

  function poser(carte) {
    if (SOBRE) return;
    carte.classList.remove("carte--posee");
    void carte.offsetWidth;           // force le redemarrage de l'animation
    carte.classList.add("carte--posee");
    // ET ON LA RETIRE QUAND C'EST FINI. L'animation est en `both` : sans ce
    // nettoyage la classe reste a vie, la carte garde une transform figee, et
    // toute copie qu'on en ferait plus tard herite d'une animation qui ecrase
    // le style en ligne. Une animation qui se termine doit rendre l'element
    // qu'elle a emprunte.
    carte.addEventListener("animationend", function retirer(ev) {
      if (ev.animationName !== "poser") return;
      carte.classList.remove("carte--posee");
      carte.removeEventListener("animationend", retirer);
    });
  }

  /* --------------------------------------------------------- le menu, garanti

     Le deplacement n'est jamais reserve au glisser : ce menu fait le meme
     trajet, avec le meme ressort, a la souris comme au clavier comme au doigt. */

  var menuOuvert = null;

  function fermerMenu() {
    if (!menuOuvert) return;
    var m = menuOuvert;
    menuOuvert = null;
    m.panneau.hidden = true;
    m.panneau.style.left = m.panneau.style.top = "";
    m.menu.appendChild(m.panneau);      // il retourne dans sa carte
    m.bouton.setAttribute("aria-expanded", "false");
  }

  function ouvrirMenu(menu) {
    fermerMenu();
    var bouton = $(".menu__bouton", menu);
    var panneau = $(".menu__panneau", menu);

    // On le sort de la carte avant de le mesurer, sinon la colonne le rogne.
    document.body.appendChild(panneau);
    panneau.hidden = false;

    var r = bouton.getBoundingClientRect();
    var h = panneau.offsetHeight, l = panneau.offsetWidth;
    var vers = (r.top - h - 8 < 8) ? "bas" : "haut";
    panneau.dataset.vers = vers;
    panneau.style.left = Math.max(12, Math.min(r.right - l, window.innerWidth - l - 12)) + "px";
    panneau.style.top = (vers === "bas" ? r.bottom + 8 : r.top - h - 8) + "px";

    bouton.setAttribute("aria-expanded", "true");
    menuOuvert = { menu: menu, bouton: bouton, panneau: panneau };

    if (!SOBRE) {
      panneau.animate(
        [{ opacity: 0, transform: "translateY(" + (panneau.dataset.vers === "bas" ? "-8px" : "8px") + ") scale(.96)" },
         { opacity: 1, transform: "translateY(0) scale(1)" }],
        { duration: 220, easing: "cubic-bezier(.2,1.32,.3,1)" }
      );
    }
    var premier = $(".menu__item", panneau);
    if (premier) premier.focus();
  }

  $$(".menu").forEach(function (menu) {
    var bouton = $(".menu__bouton", menu);
    var panneau = $(".menu__panneau", menu);

    bouton.addEventListener("click", function (ev) {
      ev.stopPropagation();
      if (menuOuvert && menuOuvert.menu === menu) fermerMenu();
      else ouvrirMenu(menu);
    });

    panneau.addEventListener("click", function (ev) { ev.stopPropagation(); });

    $$(".menu__item", panneau).forEach(function (item) {
      item.addEventListener("click", function () {
        var carte = item.closest(".carte");
        var origine = carte.closest(".colonne");
        var etape = item.dataset.etape;
        fermerMenu();
        bouton.focus();
        if (origine.dataset.etape === etape) return;

        var cible = $('.colonne[data-etape="' + etape + '"]');
        if (cible) {
          $(".colonne__corps", cible).insertBefore(carte, $(".colonne__corps", cible).firstChild);
          poser(carte);
        } else {
          // « Refusee » n'a pas de colonne : la carte quitte le tableau.
          carte.remove();
        }
        rafraichirComptes();
        deplacer(item.dataset.cle, etape, cible ? carte : null, origine);
      });
    });

    panneau.addEventListener("keydown", function (ev) {
      var items = $$(".menu__item", panneau);
      var i = items.indexOf(document.activeElement);
      if (ev.key === "ArrowDown") { ev.preventDefault(); items[(i + 1) % items.length].focus(); }
      if (ev.key === "ArrowUp") { ev.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
      if (ev.key === "Escape") { ev.preventDefault(); fermerMenu(); bouton.focus(); }
      if (ev.key === "Tab") fermerMenu();
    });
  });

  document.addEventListener("click", fermerMenu);
  window.addEventListener("resize", fermerMenu);
  document.addEventListener("scroll", fermerMenu, true);
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && menuOuvert) { menuOuvert.bouton.focus(); fermerMenu(); }
  });

  /* ---------------------------------------------------------------- ecarter */

  $$("[data-ecarter]").forEach(function (b) {
    b.addEventListener("click", function () {
      var carte = b.closest(".carte");
      var origine = carte.closest(".colonne");
      var suivant = carte.nextSibling;
      carte.remove();
      rafraichirComptes();
      envoyer("/api/ecarter", { cles: [b.dataset.ecarter] })
        .then(function () {
          retour(b.dataset.nom + " écartée", {
            action: "Annuler", duree: 10000,
            surAction: function () {
              // Ecarter n'est pas refuser : on la remet a son etape, pas ailleurs.
              $(".colonne__corps", origine).insertBefore(carte, suivant);
              poser(carte); rafraichirComptes();
              envoyer("/api/etape", { cles: [b.dataset.ecarter], etape: origine.dataset.etape })
                .catch(function (e) { retour("Annulation impossible — " + e.message, { echec: true }); });
            }
          });
        })
        .catch(function (e) {
          $(".colonne__corps", origine).insertBefore(carte, suivant);
          rafraichirComptes();
          retour("Impossible d’écarter — " + e.message, { echec: true });
        });
    });
  });

  /* -------------------------------------------------------------- le glisser

     Elle se tasse, decolle, balance en suivant sa vitesse, puis retombe sur son
     ressort. C'est le seul moment ou l'interface a le droit de rebondir. */

  var vol = null;

  function debutVol(carte, ev) {
    var r = carte.getBoundingClientRect();
    var clone = carte.cloneNode(true);

    // LE CLONE NE DOIT HERITER D'AUCUNE ANIMATION.
    //
    // `poser()` laisse `.carte--posee` sur la carte, et son animation est en
    // `both` : la classe ne part jamais. cloneNode la recopiait donc sur le
    // clone, ou l'animation redemarrait — et une animation CSS l'emporte sur le
    // style en ligne. Le `transform: translate(x,y)` du glisser etait ecrase a
    // chaque image par la keyframe, et le clone restait colle a son
    // `left:0;top:0`, c'est-a-dire dans le coin haut-gauche de la page.
    //
    // Ca ne se voyait que sur une carte DEJA deplacee, puisqu'elle seule porte
    // la classe. D'ou un premier glisser normal et un second casse.
    clone.classList.remove("carte--posee", "carte--fantome");
    clone.classList.add("carte--vol");   // la feuille y coupe toute animation

    clone.style.cssText +=
      "position:fixed;left:0;top:0;margin:0;z-index:70;pointer-events:none;" +
      "width:" + r.width + "px;box-shadow:0 8px 16px rgba(47,50,42,.10),0 26px 50px rgba(47,50,42,.18);";
    document.body.appendChild(clone);
    carte.classList.add("carte--fantome");
    vol = {
      carte: carte, clone: clone, origine: carte.closest(".colonne"),
      dx: ev.clientX - r.left, dy: ev.clientY - r.top,
      x: ev.clientX, xPrec: ev.clientX, inclinaison: 0
    };
    bouger(ev);
  }

  function bouger(ev) {
    if (!vol) return;
    var vitesse = ev.clientX - vol.xPrec;
    vol.xPrec = ev.clientX;
    // L'inclinaison suit la vitesse horizontale avec un temps de retard, comme
    // une feuille tenue a deux doigts.
    var vise = Math.max(-2.6, Math.min(2.6, vitesse * 0.36));
    vol.inclinaison += (vise - vol.inclinaison) * 0.22;
    vol.clone.style.transform =
      "translate(" + (ev.clientX - vol.dx) + "px," + (ev.clientY - vol.dy) + "px)" +
      " rotate(" + (SOBRE ? 0 : vol.inclinaison.toFixed(2)) + "deg) scale(" + (SOBRE ? 1 : 1.04) + ")";

    var sous = document.elementFromPoint(ev.clientX, ev.clientY);
    var col = sous && sous.closest ? sous.closest(".colonne") : null;
    $$(".colonne").forEach(function (c) { c.classList.toggle("colonne--visee", c === col); });
  }

  function finVol(ev) {
    if (!vol) return;
    var v = vol; vol = null;
    v.clone.remove();
    v.carte.classList.remove("carte--fantome");
    $$(".colonne").forEach(function (c) { c.classList.remove("colonne--visee"); });

    var sous = document.elementFromPoint(ev.clientX, ev.clientY);
    var cible = sous && sous.closest ? sous.closest(".colonne") : null;
    if (!cible || cible === v.origine) return;

    $(".colonne__corps", cible).insertBefore(v.carte, $(".colonne__corps", cible).firstChild);
    poser(v.carte);
    var sel = $(".deplacer select", v.carte);
    if (sel) sel.value = cible.dataset.etape;
    deplacer(v.carte.dataset.cle, cible.dataset.etape, v.carte, v.origine);
  }

  $$(".carte").forEach(function (carte) {
    carte.addEventListener("pointerdown", function (ev) {
      if (ev.button !== 0) return;
      if (ev.target.closest("button, a, select, label, .menu")) return;   // les actions restent cliquables
      var depart = { x: ev.clientX, y: ev.clientY };
      var id = ev.pointerId;

      function surMouvement(e) {
        if (e.pointerId !== id) return;
        if (!vol) {
          if (Math.abs(e.clientX - depart.x) + Math.abs(e.clientY - depart.y) < 5) return;
          carte.setPointerCapture(id);
          debutVol(carte, e);
          return;
        }
        e.preventDefault();
        bouger(e);
      }
      function surFin(e) {
        if (e.pointerId !== id) return;
        document.removeEventListener("pointermove", surMouvement);
        document.removeEventListener("pointerup", surFin);
        document.removeEventListener("pointercancel", surFin);
        var glisse = !!vol;
        finVol(e);
        // Un clic sur le titre, sans glisser, ouvre le debrief. Ce n'est pas un
        // <a> : un lien empecherait de saisir la carte par son titre.
        if (!glisse && ev.target.closest(".carte__titre")) {
          window.location.href = "/debrief/" + encodeURIComponent(carte.dataset.cle);
        }
      }
      document.addEventListener("pointermove", surMouvement);
      document.addEventListener("pointerup", surFin);
      document.addEventListener("pointercancel", surFin);
    });
  });

  /* ---------------------------------------------------------------- filtrer */

  var champ = $("#chercher");
  var filtres = { texte: "", sansCv: false, prets: false };

  function appliquer() {
    var vues = 0;
    $$(".carte").forEach(function (c) {
      var aDoc = !$(".etiquette--a-rediger", c);
      var ok = (!filtres.texte || c.dataset.cherche.indexOf(filtres.texte) !== -1)
            && (!filtres.sansCv || !aDoc)
            && (!filtres.prets || aDoc);
      c.hidden = !ok;
      if (ok) vues++;
    });
    var d = $("#decompte");
    if (d) d.textContent = vues + (vues > 1 ? " candidatures" : " candidature")
                         + (filtres.texte || filtres.sansCv || filtres.prets ? " affichées" : "");
  }

  if (champ) {
    champ.addEventListener("input", function () {
      filtres.texte = champ.value.trim().toLowerCase();
      appliquer();
    });
  }
  [["#f-sans-cv", "sansCv"], ["#f-prets", "prets"]].forEach(function (paire) {
    var b = $(paire[0]);
    if (!b) return;
    b.addEventListener("click", function () {
      filtres[paire[1]] = !filtres[paire[1]];
      b.setAttribute("aria-pressed", String(filtres[paire[1]]));
      if (paire[1] === "sansCv" && filtres.sansCv) { filtres.prets = false; $("#f-prets").setAttribute("aria-pressed", "false"); }
      if (paire[1] === "prets" && filtres.prets) { filtres.sansCv = false; $("#f-sans-cv").setAttribute("aria-pressed", "false"); }
      appliquer();
    });
  });
})();
