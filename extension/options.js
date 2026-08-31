/**
 * Qandi Capture — les reglages.
 *
 * La cle est allee CHERCHER dans un onglet Qandi ou l'utilisateur est deja
 * connecte. Le script injecte fait un appel de MEME ORIGINE vers
 * /api/extension/cle : le cookie de session part avec, le serveur rend la cle,
 * et le secret ne passe jamais par le presse-papier ni par l'ecran.
 *
 * CE QU'ELLE RECUPERE A CHANGE DE NATURE, ET C'EST LE POINT. Avant, c'etait le
 * JETON DU SERVEUR : le meme pour tout le monde, valable partout, et qui
 * donnait acces a tous les CV generes. Maintenant c'est une cle d'extension,
 * propre a un compte, qui ne sait faire qu'une chose — mettre une capture en
 * file — et qui se revoque sans deconnecter le moindre onglet.
 *
 * DEMANDER LA CLE, C'EST EN FABRIQUER UNE NEUVE. Le serveur n'en garde qu'une
 * empreinte : il ne peut donc pas re-servir la precedente, il en emet une autre
 * et invalide l'ancienne. Une seule cle vive par compte, quel que soit l'endroit
 * d'ou on la demande.
 */

const $ = (s) => document.querySelector(s);

function dire(mot, echec) {
  const zone = $("[data-retour]");
  zone.hidden = false;
  zone.textContent = mot;
  zone.className = "retour" + (echec ? " retour--echec" : "");
  if (!echec) setTimeout(() => { zone.hidden = true; }, 4000);
}

async function etat() {
  const { port, cle } = await chrome.storage.local.get({ port: 8765, cle: "" });
  $("#port").value = port;

  const connectee = Boolean(cle);
  $("[data-etat-connexion]").dataset.etatConnexion = connectee ? "oui" : "non";
  $("[data-etat-mot]").textContent = connectee
    ? "Connectée à Qandi"
    : "Pas encore connectée";
  $("[data-connecter]").textContent = connectee ? "Reconnecter" : "Connecter à Qandi";
  $("[data-oublier]").hidden = !connectee;
}

/**
 * Ce bout de code est evalue DANS la page Qandi, donc a son origine. C'est toute
 * l'astuce : l'appel est de meme origine, le cookie samesite=lax part avec, et
 * l'extension n'a jamais eu besoin de connaitre le secret pour l'obtenir.
 */
function demanderLaCle() {
  return fetch("/api/extension/cle", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
  })
    .then((r) => (r.ok ? r.json() : null))
    .then((d) => (d && d.cle) || "")
    .catch(() => "");
}

async function connecter() {
  const bouton = $("[data-connecter]");
  const mot = bouton.textContent;
  bouton.disabled = true;
  bouton.textContent = "Recherche de l’onglet…";

  try {
    const port = Number($("#port").value) || 8765;
    const motif = [`http://127.0.0.1:${port}/*`, `http://localhost:${port}/*`];

    let [onglet] = await chrome.tabs.query({ url: motif });
    if (!onglet) {
      // Pas d'onglet Qandi : on en ouvre un et on laisse la main. La session
      // peut demander une authentification, et on ne veut surtout pas boucler
      // dessus depuis ici.
      chrome.tabs.create({ url: `http://127.0.0.1:${port}/` });
      dire("Qandi vient de s’ouvrir. Connecte-toi, puis reviens cliquer ici.", true);
      return;
    }

    bouton.textContent = "Récupération…";
    const [injecte] = await chrome.scripting.executeScript({
      target: { tabId: onglet.id },
      func: demanderLaCle,
    });
    const cle = injecte && injecte.result;

    if (!cle) {
      dire("L’onglet Qandi n’a pas rendu de clé — il n’est peut-être pas connecté.", true);
      return;
    }

    await chrome.storage.local.set({ cle, port });
    await etat();
    dire("Connectée. Les captures partiront désormais toutes seules.");

    // Une capture peut attendre depuis une panne : maintenant qu'on a la cle,
    // elle peut repartir sans que personne n'ait a y penser.
    chrome.runtime.sendMessage({ quoi: "drainer" }).catch(() => {});
  } catch (erreur) {
    dire(`Impossible de joindre l’onglet Qandi : ${erreur.message}`, true);
  } finally {
    bouton.disabled = false;
    if (bouton.textContent !== mot) await etat();
  }
}

async function oublier() {
  await chrome.storage.local.set({ cle: "" });
  await etat();
  dire("Clé oubliée. Plus aucune capture ne partira.");
}

$("[data-connecter]").addEventListener("click", connecter);
$("[data-oublier]").addEventListener("click", oublier);

// Le port se retient tout seul : un champ qu'il faut penser a valider est un
// champ qu'on oublie de valider.
$("#port").addEventListener("change", async (ev) => {
  const port = Number(ev.target.value) || 8765;
  await chrome.storage.local.set({ port });
  dire(`Port enregistré : ${port}`);
});

etat();
