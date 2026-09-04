/**
 * Qandi Capture — la fenetre.
 *
 * Elle lit la page et MONTRE ce qu'elle a lu ; elle n'envoie rien elle-meme. Un
 * popup est detruit des que l'utilisateur clique ailleurs, et un fetch lance
 * depuis ce document part avec lui. L'envoi est donc confie au service worker,
 * qui survit, et la fenetre se contente de lui passer l'ordre.
 *
 * Elle ne construit aucun etat en JavaScript : les neuf vues sont dans
 * popup.html et [data-etat] en montre une. Un etat qui n'existe que dans une
 * chaine de caracteres finit toujours par diverger de sa feuille de style.
 */

import { BLOQUES, decider, domaineBloque } from "./garde.js";
import { PROVENANCE, lirePage } from "./lecture.js";

const $ = (s) => document.querySelector(s);
const popup = $(".popup");

const TITRE = {
  lecture:    "Lecture de la page",
  offre:      "Offre repérée",
  envoyee:    "Envoyée",
  bloque:     "Capture impossible ici",
  panne:      "Qandi ne répond pas",
  courte:     "Trop peu de texte",
  impossible: "Rien à capturer",
  absent:     "Bienvenue",
  plafond:    "Plafond du mois atteint",
};

function montrer(etat, note) {
  popup.dataset.etat = etat;
  $(".tete__titre").textContent = TITRE[etat] || "";
  $(".tete__note").textContent = note || "";

  // display:none detruit le focus sans le reposer : au clavier, la touche
  // suivante partait dans le vide. On le remet sur l'action de la vue montree.
  const action = document.querySelector(`.vue--${etat} .btn:not([disabled])`);
  if (action) action.focus({ preventScroll: true });
}

/**
 * La pastille ronde des sources, la meme que sur les cartes du tableau. On la
 * derive de l'hote : l'extension ne connait pas le registre du serveur, et deux
 * lettres se lisent mieux qu'un domaine tronque.
 */
const SOURCES = [
  [/greenhouse\./, "GH", "greenhouse"],
  [/lever\.co/, "LV", "lever"],
  [/welcometothejungle\./, "WJ", "welcome to the jungle"],
  [/myworkdayjobs\.|workday\./, "WD", "workday"],
  [/ashbyhq\./, "AS", "ashby"],
  [/smartrecruiters\./, "SR", "smartrecruiters"],
  [/teamtailor\./, "TT", "teamtailor"],
  [/francetravail\.|pole-emploi\./, "FT", "france travail"],
];

function source(url) {
  let hote = "";
  try { hote = new URL(url).hostname.replace(/^www\./, ""); } catch (e) { /* rien */ }
  for (const [motif, tag, nom] of SOURCES) {
    if (motif.test(hote)) return { tag, nom };
  }
  return { tag: (hote.slice(0, 2) || "··").toUpperCase(), nom: hote || "site direct" };
}

const nombre = (n) => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, " ");

// ------------------------------------------------------------ l'ouverture

async function ongletQandi() {
  const { port } = await chrome.storage.local.get({ port: 8765 });
  return `http://127.0.0.1:${port}/`;
}

async function ouvrirQandi() {
  chrome.tabs.create({ url: await ongletQandi() });
  window.close();
}

// -------------------------------------------------------------- la lecture

let lu = null;      // ce que la page a rendu
let onglet = null;

function peindreOffre() {
  const s = source(lu.url);
  const titre = lu.poste || lu.titre || "Offre sans titre";
  const meta = [lu.entreprise, lu.lieu].filter(Boolean).join("  ·  ");

  for (const [cible, valeur] of [
    ["[data-rond]", s.tag], ["[data-source]", s.nom],
    ["[data-titre]", titre], ["[data-meta]", meta],
    ["[data-rond-2]", s.tag], ["[data-source-2]", s.nom],
    ["[data-titre-2]", titre], ["[data-meta-2]", meta],
  ]) {
    const el = $(cible);
    if (el) el.textContent = valeur;
  }

  const p = PROVENANCE[lu.provenance] || PROVENANCE.page;
  const bloc = $("[data-provenance]");
  bloc.className = `provenance provenance--${p.ton}`;
  $("[data-provenance-signe]").textContent = p.signe;
  $("[data-provenance-titre]").textContent = p.titre;
  $("[data-provenance-dit]").textContent = p.dit;

  // Le bouton dit ce qui va se passer. Sur une capture douteuse il le dit
  // autrement, parce que ce n'est pas le meme geste.
  // Il a pu etre desactive par un envoi precedent ; « Relire la page » doit le
  // rendre au repos, sinon il reste grise pour toujours.
  const capturer = $("[data-capturer]");
  capturer.disabled = false;
  capturer.textContent =
    lu.provenance === "page" ? "Capturer quand même" : "Capturer cette offre";
  $("[data-raccourci]").textContent =
    lu.provenance === "page"
      ? "Sélectionner le texte à la main donne un meilleur CV."
      : "ou Ctrl ⇧ U sans ouvrir cette fenêtre";

  montrer("offre", `${nombre(lu.texte.trim().length)} signes`);
}

async function lire() {
  // ON NE REUTILISE PAS LE VERDICT DE L'OUVERTURE. Il portait sur l'URL figee au
  // moment ou la fenetre s'est ouverte ; « Relire la page » peut etre clique
  // plusieurs minutes plus tard, et l'onglet a pu naviguer entre-temps. Sans ce
  // rappel, ce bouton injectait sur LinkedIn.
  const { cle } = await chrome.storage.local.get({ cle: "" });
  let frais;
  try {
    frais = await chrome.tabs.get(onglet.id);
  } catch (e) {
    montrer("impossible", "");
    return;
  }
  const verdict = decider(frais.url || "", cle);
  if (verdict.etat !== "lire") { appliquer(verdict); return; }

  montrer("lecture", "");
  let injecte;
  try {
    // L'octroi activeTab vise l'onglet actif AU MOMENT du geste, et ouvrir le
    // popup EST ce geste. Mais il est revoque si la page navigue ailleurs
    // pendant que la fenetre est ouverte : l'echec est normal, pas anormal.
    [injecte] = await chrome.scripting.executeScript({
      target: { tabId: onglet.id },
      func: lirePage,
      args: [BLOQUES],
    });
  } catch (erreur) {
    montrer("impossible", "");
    $(".vue--impossible .dit").textContent =
      "La page n’a pas pu être lue. Recharge-la, puis rouvre cette fenêtre.";
    return;
  }
  lu = injecte && injecte.result;
  if (!lu) {
    // null = la page s'est refusee elle-meme depuis l'interieur. Le cas se
    // produit quand l'onglet a navigue vers un domaine bloque entre le verdict
    // et l'injection.
    // On relit l'onglet plutot que de deviner : si la navigation tardive est
    // bien la cause, l'URL le dit maintenant.
    const apres = await chrome.tabs.get(onglet.id).catch(() => frais);
    const tardif = domaineBloque((apres && apres.url) || "");
    appliquer(tardif ? { etat: "bloque", domaine: tardif } : { etat: "impossible" });
    return;
  }

  if (lu.texte.trim().length < 200) {
    montrer("courte", `${nombre(lu.texte.trim().length)} signes`);
    return;
  }
  peindreOffre();
}

// -------------------------------------------------------------- les gestes

function cabler() {
  $("[data-capturer]").addEventListener("click", async (ev) => {
    const bouton = ev.currentTarget;
    bouton.disabled = true;
    bouton.textContent = "Envoi…";
    // On attend la reponse parce que la fenetre est encore ouverte a cet
    // instant ; mais le worker finit son travail meme si elle se ferme avant.
    const etat = await chrome.runtime.sendMessage({
      quoi: "capturer", charge: lu, tabId: onglet.id,
    }).catch(() => null);
    appliquer(etat || { etat: "panne" });
  });

  $("[data-reessayer]").addEventListener("click", async (ev) => {
    // ev.currentTarget vaut null des qu'on a franchi un await : le navigateur le
    // remet a zero a la fin de la propagation. On garde l'element AVANT.
    const bouton = ev.currentTarget;
    bouton.disabled = true;
    bouton.textContent = "Nouvel essai…";
    const bilan = await chrome.runtime.sendMessage({ quoi: "drainer" }).catch(() => null);
    if (bilan && bilan.envoyees) {
      montrer("envoyee", `${bilan.envoyees} repartie(s)`);
      $("[data-carte]").hidden = true;
    } else {
      bouton.disabled = false;
      bouton.textContent = "Réessayer";
    }
  });

  $("[data-relire]").addEventListener("click", lire);
  $("[data-ouvrir]").addEventListener("click", ouvrirQandi);
  $("[data-ouvrir-2]").addEventListener("click", ouvrirQandi);
  $("[data-ouvrir-3]").addEventListener("click", ouvrirQandi);
  $("[data-ouvrir-coller]").addEventListener("click", ouvrirQandi);
  $("[data-connecter]").addEventListener("click", () => {
    chrome.runtime.openOptionsPage();
    window.close();
  });
}

function appliquer(etat) {
  if (!etat) return;
  if (etat.etat === "envoyee") {
    // Une reprise de file n'a aucune offre a montrer : la carte resterait vide,
    // avec un titre et une entreprise absents.
    const reprise = Boolean(etat.reprise);
    $("[data-carte]").hidden = reprise;
    montrer("envoyee", reprise
      ? `${etat.reprise} repartie(s)`
      : (etat.rang ? `${etat.rang}ᵉ dans la file` : ""));
    return;
  }
  if (etat.etat === "courte") {
    montrer("courte", etat.signes ? `${nombre(etat.signes)} signes` : "");
    if (etat.motif) $(".vue--courte .dit").textContent = etat.motif;
    return;
  }
  if (etat.etat === "panne") {
    montrer("panne", "");
    $("[data-prochaine]").textContent = etat.garde
      ? "Nouvelle tentative automatique dans 30 s"
      : "";
    if (!etat.garde) {
      $(".vue--panne .dit").textContent =
        "La capture n’a pas pu être gardée : la file locale est pleine.";
    }
    return;
  }
  if (etat.etat === "plafond") {
    // Le motif vient du serveur : il porte le plafond et la date ou le
    // compteur repart. Pas de « Relire la page » ici — la page n'y est pour rien.
    $("[data-plafond-dit]").textContent = etat.motif || "Le plafond du mois est atteint.";
    montrer("plafond", "");
    return;
  }
  if (etat.etat === "absent") { montrer("absent", ""); return; }
  if (etat.etat === "impossible") { montrer("impossible", ""); return; }
  if (etat.etat === "bloque") {
    $("[data-domaine]").textContent = etat.domaine || "ce site";
    montrer("bloque", etat.domaine || "");
  }
}

// ------------------------------------------------------------- l'ouverture

async function demarrer() {
  cabler();

  // lastFocusedWindow, pas currentWindow : depuis un popup, « la fenetre
  // courante » est ambigue et la documentation ne garantit son repli que pour
  // les service workers.
  [onglet] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!onglet || !onglet.id) { montrer("impossible", ""); return; }

  const { cle } = await chrome.storage.local.get({ cle: "" });

  // L'ordre des refus vit dans garde.js, pas ici : il etait applique des deux
  // cotes, donc verifiable d'aucun.
  const verdict = decider(onglet.url || "", cle);
  if (verdict.etat !== "lire") { appliquer(verdict); return; }

  // Un drainage en attente se voit avant tout le reste : une capture gardee
  // depuis hier merite d'etre annoncee avant d'en proposer une nouvelle.
  const { file = [] } = await chrome.storage.local.get({ file: [] });
  if (file.length) {
    montrer("panne", `${file.length} en attente`);
    $("[data-prochaine]").textContent = "Nouvelle tentative automatique dans 30 s";
    chrome.runtime.sendMessage({ quoi: "drainer" }).then(appliquer).catch(() => {});
    return;
  }

  lire();
}

// Le worker peut finir un drainage pendant que la fenetre est ouverte.
chrome.storage.onChanged.addListener((change, zone) => {
  if (zone === "local" && change.dernier) appliquer(change.dernier.newValue);
});

document.addEventListener("DOMContentLoaded", demarrer);
