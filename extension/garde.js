/**
 * Les deux refus, et leur seule definition.
 *
 * Ils vivaient en double : le raccourci clavier passe par le service worker, la
 * fenetre passe par le popup, et chacun portait sa copie. Un garde juridique qui
 * existe en deux exemplaires finit corrige d'un cote seulement — c'est
 * exactement le defaut qu'on ne peut pas se permettre ici.
 */

/**
 * Sites dont les conditions interdisent explicitement aux extensions de copier
 * les pages. LinkedIn, User Agreement §8.2 : « Develop, support or use software,
 * devices, scripts, robots or any other means or processes (such as crawlers,
 * browser plugins and add-ons or any other technology) to scrape or copy the
 * Services ».
 *
 * Les trois verbes — develop, support, use — engagent l'editeur de l'extension,
 * pas seulement l'utilisateur. Un avertissement franchissable n'exonere donc de
 * rien : il documente au contraire qu'on avait identifie le cas et organise le
 * contournement. On bloque durement, et on renvoie vers le collage manuel, qui
 * n'actionne aucun moyen automatise et reste hors de portee de la clause.
 *
 * Verifie le 29 aout 2026 : la version en vigueur porte toujours « Effective
 * Date: November 3, 2025 », les trois puces sont inchangees, et LinkedIn publie
 * une page d'aide qui vise nommement les « browser extensions that scrape » en
 * annoncant la fermeture du compte du MEMBRE qui les utilise. Le risque ne pese
 * donc pas d'abord sur Qandi : il pese sur son utilisateur.
 */
export const BLOQUES = ["linkedin.com"];

/**
 * Test sur le domaine enregistrable, jamais sur une sous-chaine : un
 * `includes("linkedin")` naif bloquerait `mylinkedinhelper.io`,
 * `notlinkedin.com` et `example.com/jobs?ref=linkedin`, et laisserait passer
 * `linkedin.com.evil.example`.
 *
 * @returns {string} le domaine bloque, ou "" si la page est capturable.
 */
export function domaineBloque(url) {
  let hote;
  try {
    hote = new URL(url).hostname.toLowerCase();
  } catch (e) {
    // Une chaine non analysable n'est pas une URL LinkedIn ; le reste du code
    // refusera de toute facon d'y injecter quoi que ce soit.
    return "";
  }
  if (hote.endsWith(".")) hote = hote.slice(0, -1);   // forme pleinement qualifiee
  return BLOQUES.find((d) => hote === d || hote.endsWith("." + d)) || "";
}

/** Le schema d'une URL, ou "" si elle n'est pas analysable. */
function protocoleDe(url) {
  try {
    return new URL(url).protocol;
  } catch (e) {
    return "";
  }
}

/** Les pages du navigateur lui-meme, ou il n'y a rien a lire. */
export function pageInterne(url) {
  return /^(chrome|edge|about|chrome-extension|devtools|view-source):/i.test(url || "");
}

/**
 * L'ORDRE DES REFUS, en un seul endroit.
 *
 * Il etait applique a deux endroits — le raccourci clavier par le service
 * worker, la fenetre par le popup — donc verifiable a aucun. Le voici rendu
 * pur : il ne touche ni au DOM ni aux API chrome, et les tests peuvent
 * l'epuiser.
 *
 * L'ordre n'est pas arbitraire. L'ancienne extension testait la cle AVANT le
 * blocage : sur une page LinkedIn d'un utilisateur pas encore connecte, elle
 * ouvrait la page d'options au lieu de dire pourquoi elle refuse. Le refus
 * juridique doit passer en premier, toujours, parce qu'il est le seul qui ne
 * doit dependre d'aucune condition.
 *
 * @returns {{etat: "impossible"|"bloque"|"absent"|"lire", domaine?: string}}
 */
export function decider(url, cle) {
  if (pageInterne(url)) return { etat: "impossible" };

  // ECHOUER FERME. domaineBloque() rend "" pour tout ce qu'il ne sait pas
  // analyser, ce qui est le bon defaut pour LUI — une chaine illisible n'est pas
  // LinkedIn. Mais decider() en tirait « lire », donc une URL a hote opaque
  // (blob:, filesystem:, data:) partait a l'injection sans qu'aucun domaine
  // n'ait pu etre teste. Une offre d'emploi est toujours sur http ou https ;
  // tout le reste n'a rien a nous dire.
  if (!/^https?:$/i.test(protocoleDe(url))) return { etat: "impossible" };

  const bloque = domaineBloque(url);
  if (bloque) return { etat: "bloque", domaine: bloque };
  if (!cle) return { etat: "absent" };
  return { etat: "lire" };
}
