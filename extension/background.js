/**
 * Capture l'offre affichee dans l'onglet courant et la pousse vers le serveur local.
 *
 * Aucun scraping serveur : on lit la page que l'utilisateur consulte deja, dans sa
 * propre session. Le site ne voit qu'une navigation humaine normale.
 */

const DEFAULTS = { port: 8765, token: "" };

/**
 * Sites dont les conditions interdisent explicitement aux extensions de copier les
 * pages. LinkedIn, User Agreement 8.2 : « Develop, support or use software, devices,
 * scripts, robots or any other means or processes (such as crawlers, browser plugins
 * and add-ons or any other technology) to scrape or copy the Services ».
 *
 * Les trois verbes engagent l'editeur de l'extension, pas seulement l'utilisateur.
 * Un avertissement franchissable n'exonere donc de rien : il documente au contraire
 * qu'on avait identifie le cas et organise le contournement. On bloque durement, et
 * on renvoie vers le collage manuel, qui n'actionne aucun moyen automatise et reste
 * hors de portee de la clause.
 */
const BLOCKED_HOSTS = ["linkedin.com"];

/**
 * Test sur le domaine enregistrable, jamais sur une sous-chaine : `mylinkedinhelper.io`
 * et `example.com/jobs?ref=linkedin` ne sont pas LinkedIn et doivent rester capturables.
 * Renvoie le domaine bloque, ou "" si la page est autorisee.
 */
function blockedHost(rawUrl) {
  let host;
  try {
    host = new URL(rawUrl).hostname.toLowerCase();
  } catch (e) {
    return "";
  }
  if (host.endsWith(".")) host = host.slice(0, -1); // forme pleinement qualifiee
  return BLOCKED_HOSTS.find((d) => host === d || host.endsWith("." + d)) || "";
}

async function settings() {
  return await chrome.storage.local.get(DEFAULTS);
}

function badge(text, color, tabId) {
  const target = tabId ? { tabId } : {};
  chrome.action.setBadgeBackgroundColor({ color, ...target });
  chrome.action.setBadgeText({ text, ...target });
  if (text) {
    setTimeout(() => chrome.action.setBadgeText({ text: "", ...target }), 4000);
  }
}

/**
 * Execute dans la page. Deplie les "voir plus" puis recupere le texte.
 *
 * On ne parse pas de selecteurs fins volontairement : on prend le plus gros bloc de
 * contenu, sinon le body entier. Quand LinkedIn change ses classes, ca continue de
 * marcher, le modele se debrouille avec du texte brut.
 */
async function extractOffer() {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const EXPAND = /voir plus|afficher plus|lire la suite|see more|show more|read more|view more/i;

  for (let pass = 0; pass < 3; pass++) {
    const buttons = Array.from(
      document.querySelectorAll('button, a[role="button"], span[role="button"], [aria-expanded="false"]')
    ).filter((el) => {
      const label = (el.innerText || el.getAttribute("aria-label") || "").trim();
      return EXPAND.test(label) && el.offsetParent !== null;
    });
    if (!buttons.length) break;
    for (const button of buttons.slice(0, 5)) {
      try { button.click(); } catch (e) { /* bouton non cliquable, on continue */ }
    }
    await sleep(400);
  }

  // Ordre de PRIORITE, pas de taille. Sur linkedin.com/jobs/search, l'offre ouverte est
  // dans le panneau de droite mais la colonne de gauche liste 25 autres offres : prendre
  // le plus gros bloc revient a capturer la liste entiere plus la navigation, et le
  // modele redige alors un CV pour la mauvaise offre.
  // On retient le PREMIER conteneur qui rend assez de texte, et on ne descend vers
  // main/body qu'en dernier recours.
  // Beaucoup de sites (Welcome to the Jungle, Greenhouse, Lever, Workday) publient un
  // bloc JSON-LD normalise contenant la description complete. Quand il est la, il vaut
  // mieux que n'importe quel selecteur : il ne casse pas a la refonte du site et il ne
  // ramene aucun bruit de navigation.
  for (const node of document.querySelectorAll('script[type="application/ld+json"]')) {
    try {
      const raw = JSON.parse(node.textContent);
      for (const item of (Array.isArray(raw) ? raw : [raw])) {
        if (!item || item["@type"] !== "JobPosting") continue;
        const strip = (s) => String(s || "").replace(/<[^>]+>/g, " ")
          .replace(/\s+/g, " ").trim();
        const org = item.hiringOrganization || {};
        let place = item.jobLocation;
        if (Array.isArray(place)) place = place[0] || {};
        const city = ((place || {}).address || {}).addressLocality || "";
        const body = String(item.description || "")
          .replace(/<(br|\/p|\/li|\/div|\/h\d)[^>]*>/gi, "\n")
          .replace(/<[^>]+>/g, "");
        const doc = new DOMParser().parseFromString(body, "text/html");
        const texte = (doc.body.textContent || "").replace(/\n{3,}/g, "\n\n").trim();
        if (texte.length >= 400) {
          return { url: location.href, title: document.title || "",
            text: [strip(item.title), strip(org.name), strip(city), "", texte]
              .join("\n").slice(0, 40000) };
        }
      }
    } catch (e) { /* JSON-LD invalide, on passe aux selecteurs */ }
  }

  const CANDIDATES = [
    // LinkedIn, panneau de detail d'une recherche
    ".jobs-search__job-details--container",
    ".jobs-search__job-details",
    ".jobs-details__main-content",
    ".job-view-layout",
    // LinkedIn, page d'offre dediee et version publique
    ".jobs-description__container",
    ".jobs-box__html-content",
    ".decorated-job-posting__details",
    ".description__text",
    // Welcome to the Jungle, Workday, Greenhouse, Lever, Ashby
    '[data-testid="job-section-description"]',
    '[data-testid="job-metadata-block"]',
    "section[data-testid]",
    '[data-automation-id="jobPostingPage"]',
    "#content",
    ".posting",
    ".opening",
    // generique
    "article",
    '[role="main"]',
    "main",
  ];

  const MIN_USEFUL = 600;
  let chosen = "";
  for (const selector of CANDIDATES) {
    for (const node of document.querySelectorAll(selector)) {
      const text = (node.innerText || "").trim();
      if (text.length >= MIN_USEFUL) { chosen = text; break; }
    }
    if (chosen) break;
  }

  const body = (document.body.innerText || "").trim();
  if (!chosen) chosen = body;

  return {
    url: location.href,
    title: document.title || "",
    text: `${document.title || ""}\n\n${chosen}`.slice(0, 40000),
  };
}

async function capture(tab) {
  if (!tab || !tab.id) return;
  if (/^(chrome|edge|about|chrome-extension):/i.test(tab.url || "")) {
    badge("!", "#b45309", tab.id);
    return;
  }

  const { port, token } = await settings();
  if (!token) {
    badge("!", "#b45309", tab.id);
    chrome.runtime.openOptionsPage();
    return;
  }

  // Avant toute injection : sur un site bloque, on ne lit rien du tout. Ce garde est
  // la piece a decharge de l'extension, il doit rester en amont de executeScript.
  const blocked = blockedHost(tab.url || "");
  if (blocked) {
    badge("STOP", "#b45309", tab.id);
    console.warn(
      `cvgen: capture desactivee sur ${blocked}, ses conditions interdisent aux ` +
        "extensions de copier ses pages. Selectionne le texte de l'offre puis " +
        "colle-le dans cvgen, le resultat est identique."
    );
    const target = new URL(`http://127.0.0.1:${port}/`);
    target.searchParams.set("token", token);
    target.searchParams.set("blocked", blocked);
    if (tab.url) target.searchParams.set("offer", tab.url);
    chrome.tabs.create({ url: target.toString() });
    return;
  }

  badge("...", "#2563eb", tab.id);

  let payload;
  try {
    const [injected] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: extractOffer,
    });
    payload = injected && injected.result;
  } catch (error) {
    console.error("cvgen: lecture de la page impossible", error);
    badge("KO", "#dc2626", tab.id);
    return;
  }

  if (!payload || (payload.text || "").trim().length < 200) {
    console.error("cvgen: page trop courte, capture incomplete");
    badge("KO", "#dc2626", tab.id);
    return;
  }

  try {
    const response = await fetch(`http://127.0.0.1:${port}/capture`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CVGEN-Token": token },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      const detail = await response.text();
      console.error(`cvgen: serveur ${response.status} ${detail}`);
      badge("KO", "#dc2626", tab.id);
      return;
    }
    const data = await response.json();
    badge(String(data.size || 1), "#16a34a", tab.id);
  } catch (error) {
    console.error("cvgen: serveur local injoignable, lance `python -m cvgen serve`", error);
    badge("OFF", "#dc2626", tab.id);
  }
}

chrome.action.onClicked.addListener(capture);
