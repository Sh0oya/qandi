/**
 * La lecture d'une page d'offre.
 *
 * Cette fonction est INJECTEE dans la page consultee : elle est serialisee en
 * chaine de caracteres avant d'y etre evaluee, donc elle ne peut rien fermer sur
 * son module. Toutes ses constantes vivent a l'interieur. C'est la raison de sa
 * longueur, pas une negligence.
 *
 * CE QU'ELLE REND EN PLUS DE L'ANCIENNE. Elle disait seulement le texte ; elle
 * dit maintenant PAR OU elle l'a pris. Les trois voies ne donnent pas la meme
 * proprete de capture — une description structuree est propre, la page entiere
 * ramene le menu et le pied de page — et le produit le savait deja sans jamais
 * le dire. Le popup l'affiche avant d'envoyer quoi que ce soit.
 *
 * CE QU'ELLE A PERDU. Les selecteurs propres a LinkedIn. Ils etaient
 * inatteignables depuis que blockedHost() refuse le domaine en amont de
 * l'injection, et une liste de selecteurs LinkedIn dans le depot documente une
 * intention que le produit desavoue. Du code mort qui plaide contre soi.
 */

/**
 * @param {string[]} bloques  les domaines refuses, passes par executeScript.
 *   Ils ne sont pas ecrits ici : garde.js en reste la seule definition, et
 *   `args` les fait traverser la frontiere que `import` ne peut pas franchir.
 *
 * @returns {Promise<null|{url: string, titre: string, texte: string,
 *                    provenance: "jsonld"|"selecteur"|"page",
 *                    entreprise: string, poste: string, lieu: string}>}
 *   null si la page est refusee — voir le premier bloc.
 */
export async function lirePage(bloques) {
  // LE DERNIER MOT SUR LE DOMAINE SE DIT ICI, ET NULLE PART AILLEURS.
  //
  // L'appelant a teste l'URL de l'onglet, mais entre son test et cette
  // execution il y a plusieurs await : la page a pu naviguer. Ici, location est
  // la verite AU MOMENT DE LIRE. Le test est donc refait a l'interieur de
  // l'enclos, avant la premiere ligne de DOM touchee, et on rend null.
  {
    // Meme regle qu'au dehors : une offre vit sur http ou https. Un document
    // blob: ou data: n'a pas d'hote a tester, donc il ne peut pas etre refuse
    // par le nom — il l'est par le schema.
    if (!/^https?:$/i.test(location.protocol)) return null;

    let hote = String(location.hostname || "").toLowerCase();
    if (hote.endsWith(".")) hote = hote.slice(0, -1);
    const refuse = (bloques || []).find((d) => hote === d || hote.endsWith("." + d));
    if (refuse) return null;
  }

  const dormir = (ms) => new Promise((r) => setTimeout(r, ms));
  const DEPLIER = /voir plus|afficher plus|lire la suite|see more|show more|read more|view more/i;
  const MAX = 40000;

  // --------------------------------------------------------------- deplier
  // Trois passes de 400 ms. Un « voir plus » en revele parfois un autre, mais
  // au-dela de trois on tourne en rond sur les sites qui rechargent leur bloc.
  for (let passe = 0; passe < 3; passe++) {
    const boutons = Array.from(
      document.querySelectorAll('button, a[role="button"], span[role="button"], [aria-expanded="false"]')
    ).filter((el) => {
      const mot = (el.innerText || el.getAttribute("aria-label") || "").trim();
      return DEPLIER.test(mot) && el.offsetParent !== null;
    });
    if (!boutons.length) break;
    for (const bouton of boutons.slice(0, 5)) {
      try { bouton.click(); } catch (e) { /* pas cliquable, on passe au suivant */ }
    }
    await dormir(400);
  }

  // ---------------------------------------------------------- 1. le JSON-LD
  // Beaucoup de sites (Welcome to the Jungle, Greenhouse, Lever, Workday)
  // publient un bloc JobPosting normalise. Quand il est la il vaut mieux que
  // n'importe quel selecteur : il ne casse pas a la refonte du site et il ne
  // ramene aucun bruit de navigation.
  const propre = (s) => String(s || "").replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();

  for (const noeud of document.querySelectorAll('script[type="application/ld+json"]')) {
    try {
      const brut = JSON.parse(noeud.textContent);
      for (const item of (Array.isArray(brut) ? brut : [brut])) {
        if (!item || item["@type"] !== "JobPosting") continue;

        const org = item.hiringOrganization || {};
        let ou = item.jobLocation;
        if (Array.isArray(ou)) ou = ou[0] || {};
        const ville = ((ou || {}).address || {}).addressLocality || "";

        const corps = String(item.description || "")
          .replace(/<(br|\/p|\/li|\/div|\/h\d)[^>]*>/gi, "\n")
          .replace(/<[^>]+>/g, "");
        const doc = new DOMParser().parseFromString(corps, "text/html");
        const texte = (doc.body.textContent || "").replace(/\n{3,}/g, "\n\n").trim();

        if (texte.length >= 400) {
          const poste = propre(item.title);
          const entreprise = propre(org.name);
          return {
            url: location.href,
            titre: poste || document.title || "",
            provenance: "jsonld",
            entreprise, poste, lieu: propre(ville),
            texte: [poste, entreprise, propre(ville), "", texte].join("\n").slice(0, MAX),
          };
        }
      }
    } catch (e) { /* JSON-LD invalide, on descend d'un cran */ }
  }

  // ------------------------------------------------------- 2. un selecteur
  // Ordre de PRIORITE, pas de taille. Prendre le plus gros bloc d'une page de
  // recherche revient a capturer la liste des autres offres plus la navigation,
  // et le modele redige alors un CV pour la mauvaise offre.
  const CANDIDATS = [
    '[data-testid="job-section-description"]',   // Welcome to the Jungle
    '[data-testid="job-metadata-block"]',
    "section[data-testid]",
    '[data-automation-id="jobPostingPage"]',     // Workday
    "#content",                                  // Greenhouse
    ".posting",                                  // Lever
    ".opening",                                  // Ashby
    "article",
    '[role="main"]',
    "main",
  ];
  const UTILE = 600;

  for (const selecteur of CANDIDATS) {
    for (const noeud of document.querySelectorAll(selecteur)) {
      const texte = (noeud.innerText || "").trim();
      if (texte.length >= UTILE) {
        return {
          url: location.href,
          titre: document.title || "",
          provenance: "selecteur",
          entreprise: "", poste: "", lieu: "",
          texte: `${document.title || ""}\n\n${texte}`.slice(0, MAX),
        };
      }
    }
  }

  // ------------------------------------------------------ 3. la page entiere
  // Dernier recours, et le popup le dit : la capture contient sans doute le
  // menu et le pied de page.
  return {
    url: location.href,
    titre: document.title || "",
    provenance: "page",
    entreprise: "", poste: "", lieu: "",
    texte: `${document.title || ""}\n\n${(document.body.innerText || "").trim()}`.slice(0, MAX),
  };
}

/**
 * Ce que le popup affiche pour chaque provenance. Le texte vit ici, a cote de
 * la logique qui le produit, pour qu'un ajout de voie ne puisse pas oublier sa
 * phrase.
 */
export const PROVENANCE = {
  jsonld: {
    ton: "sur",
    signe: "✓",
    titre: "Description structurée",
    dit: "Le site publie un bloc JobPosting. C’est la description complète, sans navigation autour.",
  },
  selecteur: {
    ton: "sur",
    signe: "✓",
    titre: "Bloc principal",
    dit: "Le bloc de l’offre a été reconnu sur la page.",
  },
  page: {
    ton: "tiede",
    signe: "!",
    titre: "Page entière",
    dit: "Aucun bloc reconnu : la capture contient sans doute le menu et le pied de page. Relis avant d’envoyer.",
  },
};
