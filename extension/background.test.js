/**
 * Le service worker : ce qu'il envoie, ce qu'il garde, et ce qu'il ne lit pas.
 *
 * Les deux derniers tests sont les plus importants : sur un domaine bloque,
 * AUCUNE injection ne doit partir. Pas une injection annulee ensuite — aucune.
 * C'est la piece a decharge de l'extension, et elle se verifie en comptant les
 * appels a executeScript, pas en relisant le code.
 *
 *   cd extension && node --test
 */
import test from "node:test";
import assert from "node:assert/strict";

// ------------------------------------------------------- le faux navigateur

const espion = {};

function reinitialiser({ cle = "cle-de-test", port = 8765 } = {}) {
  espion.magasin = new Map([["port", port], ["cle", cle]]);
  espion.injections = [];
  espion.requetes = [];
  espion.badges = [];
  espion.teintes = [];
  espion.alarmes = new Map();
  espion.onglets = [];
  espion.optionsOuvertes = 0;
  espion.quotaPlein = false;
  espion.reponse = { ok: true, statut: 200, corps: { id: 1, en_file: 3 } };
}
reinitialiser();

// Le badge s'auto-efface au bout de 4 s ; le minuteur retiendrait le processus.
globalThis.setTimeout = () => 0;

globalThis.fetch = async (url, init) => {
  espion.requetes.push({ url, init });
  const r = espion.reponse;
  if (r.reseau) throw new TypeError("Failed to fetch");
  return {
    ok: r.ok,
    status: r.statut,
    json: async () => r.corps,
    text: async () => JSON.stringify(r.corps),
  };
};

globalThis.chrome = {
  storage: {
    local: {
      async get(demande) {
        const cles = typeof demande === "string" ? [demande]
          : Array.isArray(demande) ? demande : Object.keys(demande);
        const defauts = (demande && typeof demande === "object" && !Array.isArray(demande))
          ? demande : {};
        const issue = {};
        for (const c of cles) {
          issue[c] = espion.magasin.has(c) ? espion.magasin.get(c) : defauts[c];
        }
        return issue;
      },
      async set(objet) {
        if (espion.quotaPlein) throw new Error("QUOTA_BYTES quota exceeded");
        for (const [c, v] of Object.entries(objet)) espion.magasin.set(c, v);
      },
      async remove(c) { espion.magasin.delete(c); },
    },
    onChanged: { addListener() {} },
  },
  action: {
    // Un badge, c'est une teinte PUIS un texte : les deux listes vont de pair,
    // et `teinteDe` retrouve la couleur d'un texte. La teinte est le sens
    // (terre = refus, moutarde = il manque quelque chose) : un « MAX » en
    // moutarde enverrait chercher ce qui manque.
    setBadgeBackgroundColor(a) { espion.teintes.push(a.color); },
    setBadgeText(a) { if (a.text) espion.badges.push(a.text); },
  },
  alarms: {
    async get(nom) { return espion.alarmes.get(nom); },
    create(nom, opts) { espion.alarmes.set(nom, opts); },
    async clear(nom) { espion.alarmes.delete(nom); },
    onAlarm: { addListener() {} },
  },
  scripting: {
    async executeScript(arg) {
      espion.injections.push(arg);
      return [{ result: {
        url: "https://x.test/1", titre: "T", texte: "o".repeat(900),
        provenance: "jsonld", entreprise: "", poste: "", lieu: "",
      } }];
    },
  },
  tabs: {
    async query() { return espion.onglets; },
    create(a) { espion.onglets.push(a); },
  },
  runtime: {
    onMessage: { addListener() {} },
    onStartup: { addListener() {} },
    onInstalled: { addListener() {} },
    openOptionsPage() { espion.optionsOuvertes += 1; },
  },
  commands: { onCommand: { addListener() {} } },
};

const { capturer, drainer, capturerVite } = await import("./background.js");

const TERRE = "#94583F";

function teinteDe(texte) {
  return espion.teintes[espion.badges.indexOf(texte)];
}

const CHARGE = {
  url: "https://boards.greenhouse.io/x/jobs/1",
  titre: "Solutions Engineer",
  texte: "o".repeat(900),
  provenance: "jsonld",
};

// -------------------------------------------------------------- les envois

test("sans cle, rien ne part sur le reseau", async () => {
  reinitialiser({ cle: "" });
  const etat = await capturer(CHARGE, 7);
  assert.equal(etat.etat, "absent");
  assert.equal(espion.requetes.length, 0);
});

test("sous 200 signes, rien ne part non plus", async () => {
  reinitialiser();
  const etat = await capturer({ ...CHARGE, texte: "trop court" }, 7);
  assert.equal(etat.etat, "courte");
  assert.equal(espion.requetes.length, 0, "le serveur n'a pas a arbitrer ca");
});

test("une capture part sur /api/generer, jamais sur /capture", async () => {
  reinitialiser();
  const etat = await capturer(CHARGE, 7);
  assert.equal(etat.etat, "envoyee");
  assert.equal(etat.rang, 3);

  const [envoi] = espion.requetes;
  assert.equal(envoi.url, "http://127.0.0.1:8765/api/generer");
  assert.equal(envoi.init.headers["X-Qandi-Cle"], "cle-de-test");

  // Les cles du corps sont en francais : c'est le contrat de /api/generer.
  const corps = JSON.parse(envoi.init.body);
  assert.deepEqual(Object.keys(corps).sort(), ["provenance", "texte", "titre", "url"]);
  assert.equal(corps.titre, "Solutions Engineer");
  assert.equal(corps.provenance, "jsonld");
});

// --------------------------------------------------------------- la reprise

test("un serveur injoignable garde la capture au lieu de la perdre", async () => {
  reinitialiser();
  espion.reponse = { reseau: true };
  const etat = await capturer(CHARGE, 7);

  assert.equal(etat.etat, "panne");
  assert.equal(etat.garde, true);
  assert.equal(espion.magasin.get("file").length, 1);
  assert.ok(espion.alarmes.has("drainer"), "une alarme doit aller la reposter");

  // Une cle par capture, pas un tableau geant sous une seule cle.
  const [id] = espion.magasin.get("file");
  assert.match(id, /^capture:/);
  assert.equal(espion.magasin.get(id).titre, "Solutions Engineer");
});

test("la file repart et l'alarme s'eteint quand elle est vide", async () => {
  reinitialiser();
  espion.reponse = { reseau: true };
  await capturer(CHARGE, 7);

  espion.reponse = { ok: true, statut: 200, corps: { id: 2, en_file: 1 } };
  const bilan = await drainer();

  assert.equal(bilan.envoyees, 1);
  assert.equal(bilan.restantes, 0);
  assert.equal(espion.alarmes.has("drainer"), false);
});

test("une charge refusee par le serveur n'est PAS remise en file", async () => {
  reinitialiser();
  espion.reponse = { ok: false, statut: 422, corps: { detail: "il manque 40 caractères" } };
  const etat = await capturer(CHARGE, 7);

  assert.equal(etat.etat, "courte");
  assert.equal(etat.motif, "il manque 40 caractères");
  assert.equal(espion.magasin.get("file"), undefined, "sinon elle boucle a l'infini");
});

test("un plafond atteint se dit comme tel, et la capture n'est pas remise en file", async () => {
  reinitialiser();
  const detail = "30 CV rédigés ce mois-ci : c’est le plafond de ton abonnement. "
    + "Le compteur repart à zéro le 1er octobre.";
  espion.reponse = { ok: false, statut: 402, corps: { detail } };
  const etat = await capturer(CHARGE, 7);

  // Ni « courte » (on enverrait relire la page), ni « absent » (la cle est
  // bonne), ni une reprise toutes les 30 s (409) : un neuvieme etat.
  assert.equal(etat.etat, "plafond");
  assert.equal(etat.motif, detail, "la phrase du serveur, telle quelle");
  assert.equal(espion.magasin.get("file"), undefined, "sinon elle boucle jusqu'a la fin du mois");
  assert.ok(espion.badges.includes("MAX"));
  assert.equal(teinteDe("MAX"), TERRE, "le plafond est terre, jamais moutarde");
  assert.equal(espion.magasin.get("dernier").etat, "plafond");
});

test("drainer() dit le plafond au lieu de jeter la capture en silence", async () => {
  reinitialiser();
  espion.reponse = { reseau: true };
  await capturer(CHARGE, 7);
  assert.equal(espion.magasin.get("file").length, 1, "gardee : Qandi etait injoignable");

  const detail = "30 CV rédigés ce mois-ci : c’est le plafond de ton abonnement. "
    + "Le compteur repart à zéro le 1er octobre.";
  espion.reponse = { ok: false, statut: 402, corps: { detail } };
  const bilan = await drainer();

  // Jetee (la rejouer toutes les 30 s jusqu'a la fin du mois ne servirait a
  // rien), mais dite : le popup montre la vue plafond, pas son dernier etat.
  assert.equal(bilan.envoyees, 0);
  assert.equal(bilan.restantes, 0);
  assert.equal(espion.alarmes.has("drainer"), false);
  assert.equal(espion.magasin.get("dernier").etat, "plafond");
  assert.equal(espion.magasin.get("dernier").motif, detail);
  assert.equal(teinteDe("MAX"), TERRE);
});

test("la file pleine se dit, au lieu de perdre la capture en silence", async () => {
  reinitialiser();
  espion.reponse = { reseau: true };
  espion.quotaPlein = true;
  const etat = await capturer(CHARGE, 7);

  assert.equal(etat.etat, "panne");
  assert.equal(etat.garde, false);
});

// ------------------------------------------------------- la piece a decharge

test("sur un domaine bloque, AUCUNE injection n'est emise", async () => {
  reinitialiser();
  espion.onglets = [{ id: 9, url: "https://www.linkedin.com/jobs/view/4021" }];

  await capturerVite();

  assert.equal(espion.injections.length, 0, "rien ne doit etre lu, pas meme le titre");
  assert.equal(espion.requetes.length, 0);
  assert.ok(espion.badges.includes("STOP"));
  assert.equal(espion.magasin.get("dernier").etat, "bloque");
  assert.equal(espion.magasin.get("dernier").domaine, "linkedin.com");
});

test("sur un domaine bloque SANS cle, le motif reste le blocage", async () => {
  reinitialiser({ cle: "" });
  espion.onglets = [{ id: 9, url: "https://fr.linkedin.com/jobs/view/1" }];

  await capturerVite();

  assert.equal(espion.injections.length, 0);
  assert.equal(espion.optionsOuvertes, 0, "l'ancienne extension ouvrait les options ici");
  assert.equal(espion.magasin.get("dernier").etat, "bloque");
});

test("ailleurs, le raccourci lit puis envoie", async () => {
  reinitialiser();
  espion.onglets = [{ id: 9, url: "https://boards.greenhouse.io/x/jobs/1" }];

  await capturerVite();

  assert.equal(espion.injections.length, 1);
  assert.equal(espion.requetes.length, 1);
});

test("une cle refusee se dit comme telle, pas comme un texte trop court", async () => {
  reinitialiser();
  espion.reponse = { ok: false, statut: 401, corps: { detail: "jeton invalide" } };
  const etat = await capturer(CHARGE, 7);

  // « Trop peu de texte » envoyait chercher le defaut du cote de la page.
  assert.equal(etat.etat, "absent");
  assert.equal(espion.magasin.get("file"), undefined);
});

test("une file qui reste pleine se redonne une alarme", async () => {
  reinitialiser();
  espion.reponse = { reseau: true };
  await capturer(CHARGE, 7);

  // Un rechargement de l'extension perd les alarmes : on les recree au reveil.
  espion.alarmes.clear();
  const bilan = await drainer();

  assert.equal(bilan.restantes, 1);
  assert.ok(espion.alarmes.has("drainer"), "sinon la file ne repart plus jamais seule");
});

test("capturer() refuse une charge venue d'un domaine bloque", async () => {
  reinitialiser();
  // Le cas se produit quand l'onglet a navigue entre la lecture et l'envoi.
  const etat = await capturer({ ...CHARGE, url: "https://www.linkedin.com/jobs/view/1" }, 7);

  assert.equal(etat.etat, "bloque");
  assert.equal(espion.requetes.length, 0, "c'est la derniere porte avant le reseau");
});

test("drainer() jette une charge bloquee au lieu de la reposter sans fin", async () => {
  reinitialiser();
  espion.reponse = { reseau: true };
  await capturer(CHARGE, 7);
  // On maquille la charge gardee : elle vient d'un domaine desormais refuse.
  const [id] = espion.magasin.get("file");
  espion.magasin.set(id, { ...CHARGE, url: "https://fr.linkedin.com/jobs/view/2" });

  espion.reponse = { ok: true, statut: 200, corps: { id: 3, en_file: 1 } };
  // La mise en file a deja tente un envoi : on compte le DELTA du drainage.
  const avant = espion.requetes.length;
  const bilan = await drainer();

  assert.equal(bilan.envoyees, 0);
  assert.equal(bilan.restantes, 0, "elle est jetee, pas retentee toutes les 30 s");
  assert.equal(espion.requetes.length - avant, 0, "le drainage n'a rien emis");
});
