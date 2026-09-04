/**
 * Qandi Capture — le service worker.
 *
 * Il ne lit plus la page a la place de l'utilisateur : c'est le popup qui lit et
 * qui montre. Le worker ne garde que ce qui doit SURVIVRE a la fermeture du
 * popup — l'envoi au serveur, la file de reprise, et le badge.
 *
 * POURQUOI CE PARTAGE. Un popup est detruit des que l'utilisateur clique
 * ailleurs, et ses promesses en vol partent avec lui. Un envoi lance depuis le
 * popup se perdrait donc a chaque fois que quelqu'un capture puis change
 * d'onglet — c'est-a-dire tout le temps. Le popup poste un ordre et n'attend pas
 * la reponse ; le worker ecrit son avancement dans chrome.storage.local ; le
 * popup, s'il est encore la, l'apprend par chrome.storage.onChanged.
 *
 * CE QUI A DISPARU. chrome.action.onClicked. Des qu'un default_popup est declare,
 * l'evenement ne se declenche PLUS JAMAIS (« This event will not fire if the
 * action has a popup »). Le laisser en place « au cas ou » donnerait l'illusion
 * d'un chemin vivant : il est retire, pas commente.
 */

import { BLOQUES, decider, domaineBloque } from "./garde.js";
import { lirePage } from "./lecture.js";

const DEFAUTS = { port: 8765, cle: "" };

/** Le seuil du serveur, repete ici pour ne pas faire un aller-retour inutile. */
const MINIMUM = 200;

export async function reglages() {
  return await chrome.storage.local.get(DEFAUTS);
}

// ----------------------------------------------------------------- le badge

/**
 * Les teintes viennent du systeme, pas de nulle part. L'ancienne extension
 * portait #2563eb, #16a34a, #dc2626 et #b45309 — quatre couleurs qui
 * n'appartenaient a aucune palette du produit.
 */
const TEINTE = {
  avance:  "#456135",   // avocat fonce  — la capture est partie
  travail: "#316F6A",   // turquoise     — ca lit
  attente: "#8A6220",   // moutarde      — il manque quelque chose
  refus:   "#94583F",   // terre         — refuse, ou injoignable
};

function badge(texte, teinte, tabId) {
  const cible = tabId ? { tabId } : {};
  chrome.action.setBadgeBackgroundColor({ color: teinte, ...cible });
  chrome.action.setBadgeText({ text: texte, ...cible });
  if (texte) {
    setTimeout(() => chrome.action.setBadgeText({ text: "", ...cible }), 4000);
  }
}

// -------------------------------------------------------------- la memoire

/**
 * Une cle par capture, plus un petit index.
 *
 * Ranger la file comme UN seul tableau sous UNE seule cle obligerait a
 * reserialiser tout le tableau a chaque ajout, et deux ecritures qui se croisent
 * en perdraient une. L'index ne porte que des identifiants, il reste minuscule.
 */
const INDEX = "file";

async function enFile(charge) {
  const id = `capture:${Date.now()}:${Math.random().toString(36).slice(2, 8)}`;
  const { [INDEX]: index = [] } = await chrome.storage.local.get(INDEX);
  try {
    await chrome.storage.local.set({ [id]: charge, [INDEX]: [...index, id] });
  } catch (e) {
    // Le quota de 10 Mo est atteint. Sans ce test la capture disparaitrait en
    // silence, ce qui est exactement ce que la file etait censee empecher.
    await dire({ etat: "panne", raison: "la file locale est pleine" });
    return null;
  }
  return id;
}

async function retirer(id) {
  const { [INDEX]: index = [] } = await chrome.storage.local.get(INDEX);
  await chrome.storage.local.remove(id);
  await chrome.storage.local.set({ [INDEX]: index.filter((x) => x !== id) });
}

/**
 * Ce que le popup lit a sa reouverture, et ecoute pendant qu'il est ouvert.
 *
 * NE LEVE JAMAIS. C'est une notification, pas une operation : si elle echoue, le
 * chemin qui l'appelait doit continuer et rendre son etat. Elle levait, et le
 * cas ou ca comptait vraiment etait le pire — quota plein, enFile rattrape,
 * appelle dire(), qui reecrit dans le meme magasin plein et relance. capturer()
 * levait alors au lieu de rendre « panne », et la fenetre n'affichait rien.
 */
async function dire(etat) {
  try {
    await chrome.storage.local.set({ dernier: { ...etat, quand: Date.now() } });
  } catch (e) { /* magasin plein ou indisponible : l'etat est rendu a l'appelant */ }
}

// ---------------------------------------------------------------- l'envoi

/**
 * Poste sur /api/generer — la meme route que le collage. L'extension ne fait
 * rien d'autre que remettre le texte d'une offre : elle n'est pas une source de
 * veille et n'a rien a faire dans le registre des sources.
 *
 * Aucune negociation CORS n'est necessaire : une page ou un worker d'extension
 * qui detient la permission d'hote contourne CORS. C'est pour cela que
 * host_permissions vise explicitement http://127.0.0.1/*.
 */
async function envoyer(charge, port, cle) {
  const reponse = await fetch(`http://127.0.0.1:${port}/api/generer`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Qandi-Cle": cle },
    body: JSON.stringify({
      texte: charge.texte,
      url: charge.url,
      titre: charge.titre,
      provenance: charge.provenance,
    }),
  });
  if (!reponse.ok) {
    let motif = `le serveur a répondu ${reponse.status}`;
    if (reponse.status === 401 || reponse.status === 403) {
      const refus = new Error("la clé n’est plus acceptée par Qandi");
      refus.refuse = true;
      refus.cle = true;      // ce n'est pas la charge qui est en cause
      throw refus;
    }
    // 409 : la cle est bonne, mais personne n'est connecte cote serveur. Le
    // travail de fond emprunte la session de la personne plutot que la cle de
    // service — sans quoi une generation pourrait se rattacher a l'offre d'un
    // autre compte. La capture RESTE donc en file : elle partira au prochain
    // reveil, une fois Qandi ouvert. C'est le seul refus qu'on ne jette pas.
    if (reponse.status === 409) {
      const attente = new Error("ouvre Qandi dans un onglet : la capture attend");
      attente.refuse = false;
      throw attente;
    }
    try {
      const corps = await reponse.json();
      if (corps && corps.detail) motif = corps.detail;
    } catch (e) { /* pas de JSON, on garde le code */ }
    // 402 : le plafond du mois. Ni « attends » (409, on rejouerait jusqu'a la
    // fin du mois), ni « cle refusee » (401/403), ni « trop peu de texte » :
    // la page n'y est pour rien, et la relire n'y changerait rien. La phrase
    // du serveur porte le plafond et la date ou le compteur repart.
    if (reponse.status === 402) {
      const plafond = new Error(motif);
      plafond.refuse = true;    // la charge est jetee, pas remise en file
      plafond.plafond = true;
      throw plafond;
    }
    const erreur = new Error(motif);
    erreur.refuse = true;   // le serveur a parle : ne pas remettre en file
    throw erreur;
  }
  return await reponse.json();
}

/**
 * Le chemin complet d'une capture. Rend un etat, jamais une exception : c'est
 * cet etat que le popup affiche.
 */
export async function capturer(charge, tabId) {
  // LA DERNIERE PORTE AVANT LE RESEAU. capturer() ne regardait pas charge.url :
  // tout ce qui atteignait le worker partait. Une charge lue avant une
  // navigation, ou fabriquee par un chemin qu'on n'a pas prevu, doit mourir ici
  // et pas au serveur.
  const refuse = domaineBloque(charge && charge.url);
  if (refuse) {
    const etat = { etat: "bloque", domaine: refuse };
    await dire(etat);
    badge("STOP", TEINTE.refus, tabId);
    return etat;
  }

  const { port, cle } = await reglages();
  if (!cle) {
    await dire({ etat: "absent" });
    badge("!", TEINTE.attente, tabId);
    return { etat: "absent" };
  }

  if ((charge.texte || "").trim().length < MINIMUM) {
    const etat = { etat: "courte", signes: (charge.texte || "").trim().length };
    await dire(etat);
    badge("KO", TEINTE.attente, tabId);
    return etat;
  }

  try {
    const issue = await envoyer(charge, port, cle);
    const etat = { etat: "envoyee", rang: issue.en_file, titre: charge.titre };
    await dire(etat);
    badge(String(issue.en_file || 1), TEINTE.avance, tabId);
    return etat;
  } catch (erreur) {
    if (erreur.cle) {
      // « Trop peu de texte » etait le message affiche pour une cle refusee :
      // l'utilisateur cherchait le defaut du cote de la page.
      const etat = { etat: "absent", motif: erreur.message };
      await dire(etat);
      badge("!", TEINTE.attente, tabId);
      return etat;
    }
    if (erreur.plafond) {
      // Un plafond est terre — le refus, la limite — pas moutarde : rien
      // n'attend, et « KO » sur la vue « courte » enverrait relire la page.
      const etat = { etat: "plafond", motif: erreur.message };
      await dire(etat);
      badge("MAX", TEINTE.refus, tabId);
      return etat;
    }
    if (erreur.refuse) {
      const etat = { etat: "courte", motif: erreur.message };
      await dire(etat);
      badge("KO", TEINTE.attente, tabId);
      return etat;
    }
    // Reseau : le serveur ne repond pas. La capture est gardee, et une alarme
    // ira la reposter. Rien n'est perdu, et le popup le dit.
    const id = await enFile(charge);
    if (id) await planifierDrainage();
    const etat = { etat: "panne", garde: Boolean(id) };
    await dire(etat);
    badge("OFF", TEINTE.refus, tabId);
    return etat;
  }
}

// -------------------------------------------------------------- la reprise

const ALARME = "drainer";

/**
 * L'alarme n'est creee QUE si une capture attend, et annulee des que la file est
 * vide. Une alarme periodique permanente reveillerait le worker toute la journee
 * pour rien.
 *
 * 0,5 minute est le minimum honore par Chrome ; en dessous il avertit et ignore.
 */
async function planifierDrainage() {
  const existante = await chrome.alarms.get(ALARME);
  if (!existante) chrome.alarms.create(ALARME, { periodInMinutes: 0.5 });
}

export async function drainer() {
  const { [INDEX]: index = [] } = await chrome.storage.local.get(INDEX);
  if (!index.length) {
    await chrome.alarms.clear(ALARME);
    return { envoyees: 0, restantes: 0 };
  }

  const { port, cle } = await reglages();
  if (!cle) return { envoyees: 0, restantes: index.length };

  let envoyees = 0;
  let plafond = "";
  for (const id of index) {
    const { [id]: charge } = await chrome.storage.local.get(id);
    if (!charge) { await retirer(id); continue; }
    // Une charge bloquee ne doit pas etre retentee toutes les trente secondes
    // jusqu'a la fin des temps : on la jette.
    if (domaineBloque(charge.url)) { await retirer(id); continue; }
    try {
      await envoyer(charge, port, cle);
      await retirer(id);
      envoyees += 1;
    } catch (erreur) {
      // Le plafond du mois : la charge est jetee comme un refus, mais PAS EN
      // SILENCE. Une capture gardee (Qandi ferme), rejouee ici et refusee 402
      // disparaissait sans un mot : le popup gardait son dernier etat et, si
      // une autre charge du meme drainage etait passee, le badge disait « 1 »
      // en avocat. Le chemin direct (capturer) montre la vue plafond ;
      // celui-ci aussi, apres la boucle, et il l'emporte sur « envoyee ».
      if (erreur.plafond) { plafond = erreur.message; await retirer(id); continue; }
      // Le serveur a refuse la charge : la reposter ne servirait qu'a boucler.
      if (erreur.refuse) { await retirer(id); continue; }
      break;   // toujours injoignable, on retentera au prochain reveil
    }
  }

  const { [INDEX]: reste = [] } = await chrome.storage.local.get(INDEX);
  if (!reste.length) await chrome.alarms.clear(ALARME);
  // Un rechargement de l'extension perd les alarmes. Sans cette ligne, une file
  // non vide au reveil n'etait drainee qu'une fois, puis plus jamais toute
  // seule : l'utilisateur devait rouvrir la fenetre et cliquer.
  else await planifierDrainage();
  if (plafond) {
    await dire({ etat: "plafond", motif: plafond });
    badge("MAX", TEINTE.refus);
  } else if (envoyees) {
    await dire({ etat: "envoyee", reprise: envoyees });
    badge(String(envoyees), TEINTE.avance);
  }
  return { envoyees, restantes: reste.length };
}

// ------------------------------------------------- la capture au clavier

/**
 * Le raccourci qui capture SANS ouvrir la fenetre.
 *
 * Il ne peut pas s'appeler _execute_action : ce nom est reserve et, avec un
 * default_popup declare, il ouvre le popup — en plus de ne jamais emettre
 * onCommand. Sans cette commande nommee a cote, l'ancien geste « un raccourci,
 * une capture » disparaissait en silence de l'extension.
 */
export async function capturerVite() {
  const [onglet] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!onglet || !onglet.id) return;

  const { cle } = await reglages();
  const verdict = decider(onglet.url || "", cle);
  if (verdict.etat === "impossible") { badge("!", TEINTE.attente, onglet.id); return; }
  if (verdict.etat === "bloque") {
    await dire(verdict);
    badge("STOP", TEINTE.refus, onglet.id);
    return;
  }
  if (verdict.etat === "absent") {
    await dire(verdict);
    badge("!", TEINTE.attente, onglet.id);
    chrome.runtime.openOptionsPage();
    return;
  }

  let lu;
  try {
    const [injecte] = await chrome.scripting.executeScript({
      target: { tabId: onglet.id },
      func: lirePage,
      args: [BLOQUES],
    });
    lu = injecte && injecte.result;
  } catch (erreur) {
    await dire({ etat: "illisible" });
    badge("KO", TEINTE.attente, onglet.id);
    return;
  }
  // null = la page s'est refusee depuis l'interieur, apres une navigation.
  if (!lu) {
    await dire({ etat: "bloque", domaine: domaineBloque(onglet.url || "") || "ce site" });
    badge("STOP", TEINTE.refus, onglet.id);
    return;
  }
  await capturer(lu, onglet.id);
}

// ================================================================ les prises

/*
 * ENREGISTREES AU NIVEAU SUPERIEUR, DE MANIERE SYNCHRONE. Un addListener place
 * dans un then() ou apres un await n'est pas enregistre a temps quand le worker
 * se reveille, et l'evenement est perdu. C'est la cause premiere des files MV3
 * qui « ne repartent jamais ».
 */

chrome.runtime.onMessage.addListener((message, _expediteur, repondre) => {
  if (message && message.quoi === "capturer") {
    capturer(message.charge, message.tabId).then(repondre);
    return true;   // reponse asynchrone
  }
  if (message && message.quoi === "drainer") {
    drainer().then(repondre);
    return true;
  }
  return false;
});

chrome.commands.onCommand.addListener((nom) => {
  if (nom === "capturer-vite") capturerVite();
});

chrome.alarms.onAlarm.addListener((alarme) => {
  if (alarme.name === ALARME) drainer();
});

// persistAcrossSessions n'est fiable qu'a partir de Chrome 150 : on remet
// l'alarme au demarrage plutot que de parier dessus.
chrome.runtime.onStartup.addListener(() => { drainer(); });
chrome.runtime.onInstalled.addListener(() => { drainer(); });
