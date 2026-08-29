/**
 * Tests du garde de capture.
 *
 * Ce garde est la piece a decharge de l'extension : si un jour quelqu'un le contourne
 * ou le remplace par un simple avertissement, ces tests doivent tomber. Ils sont donc
 * de la non-regression juridique, pas du confort.
 *
 * Aucune dependance : node:test et node:vm suffisent.
 *
 *   node --test extension/
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const SOURCE = fs.readFileSync(path.join(__dirname, "background.js"), "utf8");

/**
 * Charge background.js dans un contexte isole avec une API chrome espionnee.
 * Les declarations `function` du fichier deviennent accessibles sur le contexte,
 * ce qui evite d'avoir a transformer le service worker en module.
 */
function load({ token = "tok", port = 8765 } = {}) {
  const calls = { executeScript: [], tabsCreate: [], fetch: [], badges: [], options: 0 };

  const context = {
    console: { warn() {}, error() {} },
    setTimeout() {}, // le badge s'auto-efface, sans interet ici
    URL,
    fetch: async (url, init) => {
      calls.fetch.push({ url, init });
      return { ok: true, json: async () => ({ size: 1 }), text: async () => "" };
    },
    chrome: {
      storage: { local: { get: async () => ({ port, token }) } },
      action: {
        setBadgeBackgroundColor() {},
        setBadgeText(arg) {
          if (arg.text) calls.badges.push(arg.text);
        },
        onClicked: { addListener() {} },
      },
      scripting: {
        executeScript: async (arg) => {
          calls.executeScript.push(arg);
          return [{ result: { url: "https://x", title: "t", text: "o".repeat(500) } }];
        },
      },
      tabs: {
        create(arg) {
          calls.tabsCreate.push(arg);
        },
      },
      runtime: {
        openOptionsPage() {
          calls.options += 1;
        },
      },
    },
  };

  vm.createContext(context);
  vm.runInContext(SOURCE, context);
  return { context, calls };
}

test("blockedHost cible le domaine enregistrable, jamais la sous-chaine", () => {
  const { context } = load();

  const bloques = [
    "https://www.linkedin.com/jobs/view/123",
    "https://linkedin.com/jobs/view/123",
    "https://fr.linkedin.com/jobs/view/123",
    "https://WWW.LINKEDIN.COM/jobs/view/123",
    "https://www.linkedin.com./jobs/view/123", // forme pleinement qualifiee
  ];
  for (const url of bloques) {
    assert.equal(context.blockedHost(url), "linkedin.com", `doit etre bloque : ${url}`);
  }

  // Un `includes("linkedin")` naif echouerait sur les quatre premiers.
  const autorises = [
    "https://example.com/jobs?ref=linkedin",
    "https://mylinkedinhelper.io/jobs/1",
    "https://notlinkedin.com/jobs/1",
    "https://linkedin.com.evil.example/jobs/1",
    "https://www.welcometothejungle.com/fr/jobs/abc",
    "pas-une-url",
    "",
  ];
  for (const url of autorises) {
    assert.equal(context.blockedHost(url), "", `doit rester capturable : ${url}`);
  }
});

test("capture n'injecte jamais de script sur un hote bloque", async () => {
  const { context, calls } = load();

  await context.capture({ id: 7, url: "https://www.linkedin.com/jobs/view/123" });

  assert.equal(calls.executeScript.length, 0, "aucune injection ne doit avoir lieu");
  assert.equal(calls.fetch.length, 0, "rien ne doit partir vers le serveur");
  assert.equal(calls.tabsCreate.length, 1, "le repli doit ouvrir le collage manuel");

  const target = new URL(calls.tabsCreate[0].url);
  assert.equal(target.hostname, "127.0.0.1");
  assert.equal(target.searchParams.get("blocked"), "linkedin.com");
  assert.equal(
    target.searchParams.get("offer"),
    "https://www.linkedin.com/jobs/view/123",
    "le lien est transmis pour eviter de le retaper : une URL n'est pas le contenu"
  );
  assert.equal(target.searchParams.get("token"), "tok");
});

test("capture fonctionne normalement sur un site autorise", async () => {
  const { context, calls } = load();

  await context.capture({ id: 7, url: "https://www.welcometothejungle.com/fr/jobs/abc" });

  assert.equal(calls.executeScript.length, 1, "le chemin normal doit rester intact");
  assert.equal(calls.tabsCreate.length, 0, "pas de repli sur un site autorise");
  assert.equal(calls.fetch.length, 1, "l'offre doit partir vers le serveur local");
});

test("les pages internes du navigateur restent hors capture", async () => {
  const { context, calls } = load();

  await context.capture({ id: 7, url: "chrome://extensions" });

  assert.equal(calls.executeScript.length, 0);
  assert.equal(calls.tabsCreate.length, 0);
});

test("sans token, on renvoie vers les options sans rien lire", async () => {
  const { context, calls } = load({ token: "" });

  await context.capture({ id: 7, url: "https://www.linkedin.com/jobs/view/123" });

  assert.equal(calls.options, 1);
  assert.equal(calls.executeScript.length, 0);
});
