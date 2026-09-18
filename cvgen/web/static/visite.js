/* La visite guidee des quatre espaces, une seule fois.

   ELLE NE S'ADRESSE PAS AUX BOUTONS, ELLE S'ADRESSE AUX ESPACES. Un tour qui
   dit « ici tu cliques » vieillit au premier changement d'interface et n'apprend
   rien : la personne saura trouver le bouton. Ce qu'elle ne devinera pas, c'est
   pourquoi il n'y a que quatre onglets, pourquoi le profil est derriere son
   adresse, et pourquoi une offre repérée n'est pas encore une candidature.

   TROIS CHOSES QU'ELLE NE FAIT PAS :
   - elle ne bloque rien. La croix, Echap et un clic hors du cadre la ferment,
     et elle ne revient pas ;
   - elle ne deplace pas la page. Une visite qui fait defiler pendant qu'on lit
     donne le mal de mer, et l'en-tete est deja visible ;
   - elle ne se rejoue pas. « Vu » part au serveur des le premier pas, pas a la
     fin : quelqu'un qui ferme au deuxieme ecran a fait son choix.

   ET ELLE FINIT PAR UN GESTE : le dernier pas n'explique rien, il ouvre
   Trouver. Une visite qui se termine sur « C'est parti » sans rien proposer
   laisse la personne devant un ecran vide. */
(function () {
  "use strict";

  var socle = document.getElementById("visite");
  if (!socle) return;

  var PAS = [
    {
      vise: '.onglets a[href="/accueil"]',
      titre: "Accueil",
      mot: "Ce qui attend une décision, et rien d’autre. Pas de compteur à zéro, " +
           "pas de graphique décoratif : si cet écran est vide, tu n’as rien à faire."
    },
    {
      vise: '.onglets a[href="/trouver"]',
      titre: "Trouver",
      mot: "Trois portes vers la même chose : lancer une veille, coller une offre, " +
           "ou envoyer un lien. Chaque offre est pré-évaluée avant que tu ne " +
           "dépenses une rédaction dessus."
    },
    {
      vise: '.onglets a[href="/suivre"]',
      titre: "Suivre",
      mot: "Le tableau, de « repérée » à « offre ». Une offre repérée n’est pas " +
           "encore une candidature — c’est pour ça qu’elle peut vivre ici sans CV."
    },
    {
      vise: '.onglets a[href="/reglages"]',
      titre: "Réglages",
      mot: "Tes anciens CV, l’extension Chrome, le seuil de relance. Ce qui règle " +
           "l’outil, pas ce qui te décrit."
    },
    {
      vise: ".compte-actuel",
      repli: ".entete__droite",
      titre: "Profil",
      mot: "Derrière ton adresse, en haut à droite — « Profil » sur téléphone : " +
           "qui tu es, où tu veux aller, ce que ton CV dit. C’est ici que reviennent " +
           "les questions après chaque CV."
    },
    {
      vise: '.onglets a[href="/trouver"]',
      titre: "Colle ta première offre",
      mot: "Le premier CV prend une à six minutes. Une offre que tu as déjà repérée " +
           "suffit pour commencer.",
      action: { texte: "Coller une offre", href: "/trouver" }
    }
  ];

  var indice = 0;
  var cadre = null;
  var halo = null;
  var annonce = false;

  function marquerVue() {
    if (annonce) return;
    annonce = true;
    fetch("/api/bienvenue/visite", { method: "POST" })
      .then(window.Atelier.sur401)
      .catch(function () { /* sans effet */ });
  }

  function fermer() {
    marquerVue();
    if (cadre) cadre.remove();
    if (halo) halo.remove();
    var anciennes = document.querySelectorAll(".visite__cible");
    for (var i = 0; i < anciennes.length; i++) anciennes[i].classList.remove("visite__cible");
    document.removeEventListener("keydown", auClavier);
    cadre = halo = null;
  }

  function auClavier(ev) {
    if (ev.key === "Escape") fermer();
    else if (ev.key === "ArrowRight" || ev.key === "Enter") suivant();
  }

  function suivant() {
    indice += 1;
    if (indice >= PAS.length) return fermer();
    dessiner();
  }

  /* Une cible cachee n'est pas une cible : sous 900 px l'adresse disparait,
     sur telephone la file est masquee. Le cadre prend alors le repli, ou le
     centre de l'ecran — jamais le vide devant lequel il se posait. */
  function visible(el) {
    if (!el || el.hidden) return false;
    var r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  function cibleDe(pas) {
    var el = document.querySelector(pas.vise);
    if (visible(el)) return el;
    el = pas.repli ? document.querySelector(pas.repli) : null;
    return visible(el) ? el : null;
  }

  function dessiner() {
    var pas = PAS[indice];
    var cible = cibleDe(pas);

    if (!cadre) {
      halo = document.createElement("div");
      halo.className = "visite__voile";
      halo.addEventListener("click", fermer);
      document.body.appendChild(halo);

      cadre = document.createElement("div");
      cadre.className = "visite";
      cadre.setAttribute("role", "dialog");
      cadre.setAttribute("aria-modal", "false");
      cadre.setAttribute("aria-label", "Visite guidée");
      document.body.appendChild(cadre);
      document.addEventListener("keydown", auClavier);
    }

    cadre.innerHTML = "";

    var haut = document.createElement("div");
    haut.className = "visite__haut";
    var compte = document.createElement("span");
    compte.className = "visite__compte mono";
    compte.textContent = (indice + 1) + " / " + PAS.length;
    var croix = document.createElement("button");
    croix.type = "button";
    croix.className = "visite__croix";
    croix.setAttribute("aria-label", "Fermer la visite");
    croix.textContent = "×";
    croix.addEventListener("click", fermer);
    haut.appendChild(compte);
    haut.appendChild(croix);

    var titre = document.createElement("h2");
    titre.className = "visite__titre";
    titre.textContent = pas.titre;

    var mot = document.createElement("p");
    mot.className = "visite__mot";
    mot.textContent = pas.mot;

    var bas = document.createElement("div");
    bas.className = "visite__bas";
    var passer = document.createElement("button");
    passer.type = "button";
    passer.className = "visite__passer";
    passer.textContent = indice === PAS.length - 1 ? "Plus tard" : "Passer";
    passer.addEventListener("click", fermer);
    var ok;
    if (pas.action) {
      // Le dernier pas est un lien, pas un bouton : il emmene quelque part.
      ok = document.createElement("a");
      ok.className = "btn btn--plein";
      ok.href = pas.action.href;
      ok.textContent = pas.action.texte;
      ok.addEventListener("click", marquerVue);
    } else {
      ok = document.createElement("button");
      ok.type = "button";
      ok.className = "btn btn--plein";
      ok.textContent = "Suivant";
      ok.addEventListener("click", suivant);
    }
    bas.appendChild(passer);
    bas.appendChild(ok);

    cadre.appendChild(haut);
    cadre.appendChild(titre);
    cadre.appendChild(mot);
    cadre.appendChild(bas);

    placer(cadre, cible);
    ok.focus({ preventScroll: true });
  }

  /* Le cadre se pose SOUS la cible, et se recale s'il sortirait de l'ecran.
     Sans ce recalage, le dernier pas — cale a droite de l'en-tete — dépassait
     du bord droit sur un ecran etroit, et sa moitie devenait illisible. */
  function placer(el, cible) {
    var marge = 14;
    // 380 RENDUS, marge interieure comprise : la feuille pose `border-box`.
    var large = Math.min(380, window.innerWidth - 2 * marge);
    el.style.width = large + "px";

    var anciennes = document.querySelectorAll(".visite__cible");
    for (var i = 0; i < anciennes.length; i++) {
      if (anciennes[i] !== cible) anciennes[i].classList.remove("visite__cible");
    }

    if (!cible) {
      el.style.left = Math.round((window.innerWidth - large) / 2) + "px";
      el.style.top = "96px";
      el.dataset.vise = "non";
      return;
    }

    var r = cible.getBoundingClientRect();
    cible.classList.add("visite__cible");

    var gauche = r.left + r.width / 2 - large / 2;
    gauche = Math.max(marge, Math.min(gauche, window.innerWidth - large - marge));
    el.style.left = Math.round(gauche) + "px";
    el.style.top = Math.round(r.bottom + 12) + "px";
    el.dataset.vise = "oui";
  }

  window.addEventListener("resize", function () {
    if (cadre) dessiner();
  });

  dessiner();
})();
