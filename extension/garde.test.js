/**
 * Non-regression JURIDIQUE, pas du confort.
 *
 * Si un jour quelqu'un remplace le blocage par un avertissement franchissable,
 * ou deplace le test de la cle avant celui du domaine, ces tests doivent tomber.
 * C'est leur unique raison d'exister.
 *
 *   cd extension && node --test
 */
import test from "node:test";
import assert from "node:assert/strict";

import { decider, domaineBloque, pageInterne } from "./garde.js";

test("LinkedIn est bloque sous toutes ses formes", () => {
  for (const url of [
    "https://www.linkedin.com/jobs/view/123",
    "https://linkedin.com/jobs/view/123",
    "https://fr.linkedin.com/jobs/view/123",
    "https://WWW.LINKEDIN.COM/jobs/view/123",
    "https://www.linkedin.com./jobs/view/123",   // forme pleinement qualifiee
  ]) {
    assert.equal(domaineBloque(url), "linkedin.com", url);
  }
});

test("un includes() naif casserait ces six cas", () => {
  // Les quatre premiers seraient bloques a tort, le cinquieme laisse passer.
  for (const url of [
    "https://example.com/jobs?ref=linkedin",
    "https://mylinkedinhelper.io/jobs/1",
    "https://notlinkedin.com/jobs/1",
    "https://linkedin.com.evil.example/jobs/1",
    "https://www.welcometothejungle.com/fr/jobs/abc",
    "https://boards.greenhouse.io/x/jobs/1",
  ]) {
    assert.equal(domaineBloque(url), "", url);
  }
});

test("une chaine qui n'est pas une URL ne fait pas tomber le garde", () => {
  for (const brut of ["pas-une-url", "", null, undefined, "javascript:void(0)"]) {
    assert.equal(domaineBloque(brut), "");
  }
});

test("les pages du navigateur sont reconnues", () => {
  for (const url of ["chrome://extensions", "edge://settings", "about:blank",
                     "chrome-extension://abc/popup.html", "devtools://devtools/x",
                     "view-source:https://example.com"]) {
    assert.equal(pageInterne(url), true, url);
  }
  for (const url of ["https://example.com", "http://127.0.0.1:8766/", ""]) {
    assert.equal(pageInterne(url), false, url);
  }
});

// ------------------------------------------------------------------ l'ordre

test("le refus juridique passe AVANT le test de la cle", () => {
  // C'est le defaut exact de l'ancienne extension : sur une page LinkedIn d'un
  // utilisateur pas encore connecte, elle ouvrait la page d'options au lieu de
  // dire pourquoi elle refuse.
  const sansCle = decider("https://www.linkedin.com/jobs/view/1", "");
  assert.equal(sansCle.etat, "bloque");
  assert.equal(sansCle.domaine, "linkedin.com");

  const avecCle = decider("https://www.linkedin.com/jobs/view/1", "une-cle");
  assert.equal(avecCle.etat, "bloque");
});

test("une page du navigateur passe avant tout, meme LinkedIn", () => {
  assert.equal(decider("chrome://extensions", "").etat, "impossible");
});

test("l'ordre complet, cas par cas", () => {
  assert.equal(decider("https://x.test/offre", "").etat, "absent");
  assert.equal(decider("https://x.test/offre", "cle").etat, "lire");
  assert.equal(decider("http://127.0.0.1:8766/", "cle").etat, "lire");
});

test("tout ce qui n'est pas http(s) echoue FERME", () => {
  // domaineBloque() rend "" pour une URL a hote opaque, ce qui est juste pour
  // lui — ce n'est pas LinkedIn. Mais decider() en tirait « lire », donc on
  // injectait sans qu'aucun domaine n'ait pu etre teste. Une offre d'emploi vit
  // toujours sur http ou https.
  for (const url of ["", "pas-une-url", "blob:https://www.linkedin.com/abc",
                     "data:text/html,<h1>x</h1>", "file:///C:/offre.html",
                     "filesystem:https://x.test/temporary/o.html",
                     "javascript:void(0)", "ftp://x.test/offre"]) {
    assert.equal(decider(url, "cle").etat, "impossible", url);
  }
});
