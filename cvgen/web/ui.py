"""Tableau de bord servi par le serveur local.

Tout au meme endroit : coller une offre, suivre la file en direct, relire les CV,
valider en lot, verifier la configuration. Une seule page, aucune dependance externe,
aucune requete sortante.

Le token est injecte dans le HTML et exige par toutes les routes de donnees. Combine a
l'absence d'en-tete CORS sur ces routes, une page ouverte par ailleurs dans le navigateur
ne peut ni lire les CV ni declencher une generation.
"""
from __future__ import annotations

import html
import json

from cvgen.app.tracking import Entry

PAGE = """<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>cvgen</title>
<script>
  /* Avant tout rendu, sinon un theme sombre choisi s'ouvre sur un flash de creme. */
  (function () {{
    /* Clair par defaut, quel que soit le reglage du systeme : le fond creme et
       l'encre ardoise sont le rendu de reference, et un CV se relit sur du clair.
       Le choix explicite de l'utilisateur, lui, fait toujours autorite. */
    var choix = null;
    try {{ choix = localStorage.getItem("cvgen-theme"); }} catch (e) {{ }}
    document.documentElement.dataset.theme = choix === "dark" ? "dark" : "light";
  }})();
</script>
<style>
  /* =========================================================================
     Atelier — fond papier, encre ardoise, corail pour l'action.
     Aucune requete sortante : les familles nommees en tete de pile sont prises
     si elles sont installees, la pile retombe sinon sur ce que la machine a.
     ========================================================================= */
  :root {{
    --sans:"Suisse Int'l","Sohne","Basis Grotesque",ui-sans-serif,-apple-system,
      "Segoe UI Variable Text","Segoe UI",system-ui,"Helvetica Neue",sans-serif;
    --serif:"Martina Plantijn","Freight Text Pro",Georgia,"Iowan Old Style",
      "Palatino Linotype",Palatino,serif;

    /* Toutes les paires texte/fond de ce jeu passent 4.5:1, verifie par calcul et
       pas a l'oeil. Deux nuances portent la hierarchie des gris : elles ne peuvent
       pas etre plus claires sans tomber sous le seuil. */
    --paper:#fef7ec; --card:#fffdfa; --sunk:#f8efe1;
    --ink:#222c36; --dim:rgba(34,44,54,.74); --faint:rgba(34,44,54,.66);
    --line:#ecdfcc; --line-soft:#f4ebdc;

    /* Le corail se dedouble : une version foncee pour le texte, la version vive
       d'Indy pour les aplats. Le blanc sur ce corail ne fait que 3,00:1 ; l'encre
       ardoise dessus en fait 4,72:1, donc on garde leur teinte et on change l'encre. */
    --accent:#cf214a; --accent-hot:#fa5d89; --accent-lift:#ff8fae;
    --accent-wash:#fdeaf0; --on-accent:#222c36;
    --traj:#7a44f5; --traj-wash:#f3ebff;
    --ok:#0d775d; --ok-wash:#e2f2ec;
    --ko:#c2410c; --ko-wash:#fdeee5;
    --warn:#9a4a08;

    --r-lg:24px; --r-md:16px; --r-sm:11px;
    --lift:0 1px 2px rgba(109,135,159,.10), 0 4px 18px rgba(109,135,159,.13);
    --lift-hi:0 2px 6px rgba(109,135,159,.13), 0 12px 34px rgba(109,135,159,.18);
    --grain:.035;
  }}
  :root[data-theme="dark"] {{
    --paper:#15120e; --card:#1f1b16; --sunk:#17140f;
    --ink:#f4ece1; --dim:rgba(244,236,225,.72); --faint:rgba(244,236,225,.52);
    --line:#332b22; --line-soft:#2a231c;

    --accent:#ff7ba0; --accent-hot:#ff7ba0; --accent-lift:#ff9ab8;
    --accent-wash:#2e1c23; --on-accent:#1a1410;
    --traj:#c4a6ff; --traj-wash:#241d33;
    --ok:#4ade80; --ok-wash:#16261f;
    --ko:#fb923c; --ko-wash:#2a1c12;
    --warn:#fbbf24;

    --lift:0 1px 2px rgba(0,0,0,.4), 0 4px 18px rgba(0,0,0,.32);
    --lift-hi:0 2px 8px rgba(0,0,0,.45), 0 14px 38px rgba(0,0,0,.42);
    --grain:.06;
  }}

  * {{ box-sizing:border-box; }}
  html, body {{ margin:0; }}
  body {{
    background:var(--paper); color:var(--ink);
    font:400 14px/1.6 var(--sans);
    -webkit-font-smoothing:antialiased; text-rendering:optimizeLegibility;
    font-feature-settings:"kern" 1,"liga" 1;
  }}
  /* Grain : c'est ce qui empeche le creme de virer au plastique. */
  body::before {{
    content:""; position:fixed; inset:0; z-index:0; pointer-events:none;
    opacity:var(--grain); mix-blend-mode:multiply;
    background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='140' height='140'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='3'/%3E%3C/filter%3E%3Crect width='140' height='140' filter='url(%23n)'/%3E%3C/svg%3E");
  }}
  :root[data-theme="dark"] body::before {{ mix-blend-mode:screen; }}
  a {{ color:var(--accent); }}
  ::selection {{ background:var(--accent-wash); color:var(--ink); }}
  :focus-visible {{ outline:2px solid var(--accent); outline-offset:2px; border-radius:6px; }}

  /* ---- barre du haut ---------------------------------------------------- */
  header {{
    position:sticky; top:0; z-index:30; padding:0 24px;
    background:color-mix(in srgb, var(--paper) 86%, transparent);
    backdrop-filter:saturate(180%) blur(14px);
    border-bottom:1px solid var(--line-soft);
  }}
  .bar {{ display:flex; align-items:center; gap:18px; height:66px;
    max-width:1200px; margin:0 auto; }}
  .brand {{ display:flex; align-items:baseline; gap:9px; flex:none; }}
  .brand i {{ font-style:normal; font-family:var(--serif); font-size:23px;
    letter-spacing:-.025em; line-height:1; }}
  .brand i b {{ font-weight:400; color:var(--accent); }}
  .brand span {{ color:var(--faint); font-size:12px; letter-spacing:.01em; }}
  @media (max-width:900px) {{ .brand span {{ display:none; }} }}

  .live {{ display:inline-flex; align-items:center; gap:7px; font-size:12px;
    color:var(--dim); padding:5px 12px 5px 10px; border-radius:999px;
    background:var(--sunk); border:1px solid var(--line-soft); white-space:nowrap; }}
  .live.busy {{ background:var(--accent-wash); border-color:transparent; color:var(--accent); }}
  .dot {{ width:7px; height:7px; border-radius:50%; display:inline-block; flex:none;
    background:var(--ok); }}
  .dot.ko {{ background:var(--ko); }}
  .live.busy .dot {{ background:var(--accent); animation:pulse 1.5s ease-in-out infinite; }}
  @keyframes pulse {{ 0%,100% {{ opacity:1; }} 50% {{ opacity:.25; }} }}

  nav {{ display:flex; gap:1px; margin-left:auto; }}
  nav button {{ position:relative; background:none; border:none; padding:9px 13px 11px;
    font:inherit; font-size:13.5px; color:var(--dim); cursor:pointer; border-radius:9px;
    transition:color .16s; }}
  nav button::after {{ content:""; position:absolute; left:13px; right:13px; bottom:3px;
    height:2px; border-radius:2px; background:var(--accent-hot);
    transform:scaleX(0); transform-origin:left; transition:transform .22s cubic-bezier(.2,.8,.3,1); }}
  nav button:hover {{ color:var(--ink); }}
  nav button.on {{ color:var(--ink); font-weight:600; }}
  nav button.on::after {{ transform:scaleX(1); }}
  nav button span {{ color:var(--accent); font-weight:600; font-size:12px; }}

  .ghost {{ flex:none; width:36px; height:36px; display:grid; place-items:center;
    border-radius:999px; border:1px solid var(--line); background:var(--card);
    color:var(--dim); cursor:pointer; font-size:14px; transition:.16s; }}
  .ghost:hover {{ color:var(--ink); border-color:var(--accent); }}

  main {{ position:relative; z-index:1; max-width:1200px; margin:0 auto; padding:26px 24px 80px; }}
  section {{ display:none; }}
  section.on {{ display:block; animation:rise .34s cubic-bezier(.2,.8,.3,1) both; }}
  @keyframes rise {{ from {{ opacity:0; transform:translateY(7px); }} }}
  @media (prefers-reduced-motion:reduce) {{
    *, *::before, *::after {{ animation-duration:.01ms !important; transition-duration:.01ms !important; }}
  }}

  .panel {{ background:var(--card); border:1px solid var(--line-soft);
    border-radius:var(--r-lg); padding:22px 24px; margin-bottom:18px; box-shadow:var(--lift); }}
  h2 {{ font-family:var(--serif); font-size:19px; font-weight:400; letter-spacing:-.015em;
    margin:0 0 5px; }}
  .hint {{ color:var(--dim); font-size:13px; margin:0 0 15px; max-width:74ch; }}
  .hint b {{ font-weight:600; color:var(--ink); }}

  /* ---- statistiques ----------------------------------------------------- */
  .stats {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(142px,1fr));
    gap:14px; margin-bottom:18px; }}
  /* Aucune animation d'entree ici : ces cases sont rafraichies toutes les deux
     secondes. Animees, elles rejouaient leur apparition en boucle — c'est ce qui
     donnait l'impression qu'elles clignotaient. Seul le chiffre change desormais,
     le noeud, lui, ne bouge plus. */
  .stat {{ position:relative; overflow:hidden; background:var(--card);
    border:1px solid var(--line-soft); border-radius:var(--r-md); padding:16px 18px;
    box-shadow:var(--lift); }}
  .stat b {{ transition:color .25s; }}
  .stat.change b {{ color:var(--accent); }}
  .stat b {{ display:block; font-family:var(--serif); font-size:31px; font-weight:400;
    letter-spacing:-.03em; line-height:1.05; font-variant-numeric:lining-nums tabular-nums; }}
  .stat span {{ display:block; margin-top:3px; color:var(--faint); font-size:11px;
    text-transform:uppercase; letter-spacing:.075em; }}

  .deux {{ display:grid; grid-template-columns:1fr 1fr; gap:18px; }}
  @media (max-width:860px) {{ .deux {{ grid-template-columns:1fr; }} }}

  .todo {{ list-style:none; margin:0; padding:0; }}
  .todo li {{ display:flex; align-items:center; gap:12px; padding:11px 0;
    border-top:1px solid var(--line-soft); }}
  .todo li:first-child {{ border-top:none; padding-top:0; }}
  .todo .n {{ font-family:var(--serif); font-size:23px; line-height:1; min-width:34px;
    font-variant-numeric:lining-nums tabular-nums; }}
  .todo .quoi {{ flex:1; font-size:13.5px; }}
  .todo .quoi small {{ display:block; color:var(--faint); font-size:12px; }}
  .todo .rien {{ color:var(--faint); font-size:13.5px; padding:6px 0; }}

  /* Entonnoir : la largeur porte le volume, c'est ce qui rend une chute visible
     d'un coup d'oeil la ou quatre nombres alignes ne disent rien. */
  .etage {{ display:flex; align-items:center; gap:11px; margin-bottom:9px; }}
  .etage span {{ font-size:12px; color:var(--dim); min-width:78px; }}
  .etage .jauge {{ flex:1; height:22px; background:var(--sunk); border-radius:6px;
    overflow:hidden; }}
  .etage .jauge i {{ display:block; height:100%; border-radius:6px;
    background:var(--accent-hot); transition:width .5s cubic-bezier(.2,.8,.3,1); }}
  .etage.e1 .jauge i {{ background:var(--traj); }}
  .etage.e2 .jauge i {{ background:var(--ok); }}
  .etage b {{ font-size:13px; min-width:26px; text-align:right;
    font-variant-numeric:tabular-nums; }}

  /* ---- formulaires ------------------------------------------------------ */
  label {{ display:block; font-size:12px; font-weight:600; letter-spacing:.03em;
    text-transform:uppercase; color:var(--dim); margin:16px 0 7px; }}
  textarea, input[type=text] {{ width:100%; padding:12px 14px; font:inherit;
    background:var(--sunk); color:var(--ink); border:1px solid var(--line);
    border-radius:var(--r-sm); transition:border-color .16s, background .16s; }}
  textarea {{ min-height:200px; resize:vertical; font-size:13.5px; line-height:1.62; }}
  textarea::placeholder, input::placeholder {{ color:var(--faint); }}
  textarea:focus, input[type=text]:focus {{ outline:none; background:var(--card);
    border-color:var(--accent); box-shadow:0 0 0 3px var(--accent-wash); }}

  button.act {{ font:inherit; font-size:13.5px; font-weight:500; padding:9px 17px;
    border-radius:999px; border:1px solid var(--line); background:var(--card);
    color:var(--ink); cursor:pointer; transition:.16s; white-space:nowrap; }}
  button.act:hover:not(:disabled) {{ border-color:var(--ink); box-shadow:var(--lift); }}
  button.act:active:not(:disabled) {{ transform:translateY(1px); }}
  button.act.primary {{ background:var(--accent-hot); border-color:var(--accent-hot);
    color:var(--on-accent); font-weight:600; }}
  button.act.primary:hover:not(:disabled) {{ background:var(--accent-lift);
    border-color:var(--accent-lift); box-shadow:var(--lift-hi); }}
  button.act.on {{ background:var(--ink); border-color:var(--ink); color:var(--paper); }}
  button.act:disabled {{ opacity:.4; cursor:default; }}
  .row {{ display:flex; gap:9px; align-items:center; flex-wrap:wrap; margin-top:16px; }}
  .row.tight {{ margin-top:0; }}

  /* ---- pastilles de note ------------------------------------------------ */
  .scores {{ display:flex; gap:8px; margin-left:auto; flex:none; }}
  .chip {{ min-width:80px; text-align:center; border-radius:var(--r-sm);
    padding:8px 11px 7px; background:var(--sunk); border:1px solid transparent; }}
  .chip b {{ display:block; font-family:var(--serif); font-size:23px; font-weight:400;
    letter-spacing:-.03em; line-height:1.05; font-variant-numeric:lining-nums tabular-nums; }}
  .chip span {{ display:block; font-size:9.5px; text-transform:uppercase;
    letter-spacing:.07em; color:var(--faint); margin-top:3px; }}
  /* La pertinence est calculee en local et gratuitement : elle reste discrete.
     Les deux notes du modele sont colorees, ce sont elles qu'on lit en premier. */
  .chip.match {{ background:var(--accent-wash); }}
  .chip.match b {{ color:var(--accent); }}
  .chip.traj {{ background:var(--traj-wash); }}
  .chip.traj b {{ color:var(--traj); }}
  .chip.none b {{ color:var(--faint); }}

  /* ---- file d'attente --------------------------------------------------- */
  .job {{ display:flex; align-items:center; gap:13px; padding:14px 0;
    border-top:1px solid var(--line-soft); }}
  .job:first-child {{ border-top:none; padding-top:2px; }}
  .job .idx {{ width:28px; height:28px; border-radius:50%; background:var(--sunk);
    color:var(--dim); display:grid; place-items:center; font-size:11.5px; font-weight:600;
    flex:none; }}
  .job .idx.ok {{ background:var(--ok-wash); color:var(--ok); }}
  .job .idx.ko {{ background:var(--ko-wash); color:var(--ko); }}
  .job .txt {{ min-width:0; flex:1; }}
  .job .txt b {{ display:block; font-weight:600; white-space:nowrap; overflow:hidden;
    text-overflow:ellipsis; }}
  .job .txt small {{ color:var(--dim); font-size:12.5px; }}
  .spin {{ width:17px; height:17px; border:2px solid var(--line);
    border-top-color:var(--accent); border-radius:50%;
    animation:spin .75s linear infinite; flex:none; }}
  @keyframes spin {{ to {{ transform:rotate(360deg); }} }}
  /* Barre indeterminee : la duree reelle varie de 50 s a 6 min selon le backend,
     une progression en pourcentage serait un mensonge. On montre que ca travaille. */
  .bar-progress {{ height:3px; background:var(--line-soft); border-radius:2px;
    overflow:hidden; margin-top:8px; position:relative; }}
  .bar-progress i {{ position:absolute; inset:0 auto 0 0; width:38%; border-radius:2px;
    background:linear-gradient(90deg,transparent,var(--accent),transparent);
    animation:slide 1.5s cubic-bezier(.5,0,.5,1) infinite; }}
  @keyframes slide {{ from {{ transform:translateX(-100%); }} to {{ transform:translateX(340%); }} }}

  /* ---- cartes ------------------------------------------------------------ */
  .card {{ position:relative; background:var(--card); border:1px solid var(--line-soft);
    border-radius:var(--r-md); padding:19px 21px; margin-bottom:14px;
    box-shadow:var(--lift); transition:box-shadow .18s, transform .18s; }}
  .card:hover {{ box-shadow:var(--lift-hi); }}
  /* Le statut se lit sur une reglette laterale plutot qu'en changeant le fond :
     une carte ecartee reste lisible, elle est juste manifestement rangee. */
  .card.postulee::before, .card.entretien::before, .card.offre::before,
  .card.refusee::before {{ content:""; position:absolute;
    left:0; top:16px; bottom:16px; width:3px; border-radius:0 3px 3px 0; }}
  .card.postulee::before {{ background:var(--accent); }}
  .card.entretien::before {{ background:var(--traj); }}
  .card.offre::before {{ background:var(--ok); }}
  .card.refusee::before {{ background:var(--faint); }}
  .card.refusee {{ opacity:.6; }}
  .card.refusee:hover {{ opacity:1; }}
  [hidden] {{ display:none !important; }}
  .head {{ display:flex; gap:13px; align-items:flex-start; }}
  .head h3 {{ font-size:15.5px; font-weight:600; margin:0 0 3px; letter-spacing:-.008em; }}
  .head h3 em {{ font-family:var(--serif); font-style:italic; font-weight:400;
    font-size:16px; color:var(--dim); letter-spacing:0; }}
  .meta {{ color:var(--dim); font-size:12.5px; }}
  .grid {{ display:grid; grid-template-columns:1fr 1fr; gap:18px; margin-top:15px;
    padding-top:15px; border-top:1px solid var(--line-soft); }}
  @media (max-width:760px) {{ .grid {{ grid-template-columns:1fr; }} }}
  .grid h4 {{ font-size:10.5px; text-transform:uppercase; letter-spacing:.075em;
    color:var(--faint); margin:0 0 8px; font-weight:600; }}
  ul {{ margin:0; padding-left:16px; }}
  li {{ margin-bottom:4px; }}
  li::marker {{ color:var(--faint); }}
  .kw span {{ display:inline-block; background:var(--sunk); border-radius:999px;
    padding:3px 11px; margin:0 5px 5px 0; font-size:12px; color:var(--dim); }}
  details {{ margin-top:13px; }}
  summary {{ cursor:pointer; color:var(--accent); font-size:13px; font-weight:500;
    list-style:none; display:inline-flex; align-items:center; gap:6px; }}
  summary::-webkit-details-marker {{ display:none; }}
  summary::before {{ content:"+"; font-size:15px; line-height:1; }}
  details[open] summary::before {{ content:"\\2212"; }}
  .letter {{ white-space:pre-wrap; background:var(--sunk); border-radius:var(--r-sm);
    padding:16px 18px; margin-top:11px; font-size:13.5px; line-height:1.68;
    border:1px solid var(--line-soft); }}
  .alert {{ background:var(--ko-wash); color:var(--ink); padding:10px 14px;
    border-radius:var(--r-sm); margin-top:11px; font-size:13px;
    border-left:3px solid var(--warn); }}
  input[type=checkbox] {{ width:17px; height:17px; margin-top:4px; cursor:pointer;
    flex:none; accent-color:var(--accent); }}

  /* ---- tableau de suivi --------------------------------------------------
     Le defilement horizontal est ici un choix, pas un accident : cinq colonnes
     ne rentrent pas dans une demi-fenetre et les empiler casserait la lecture
     du pipeline, qui est justement de gauche a droite. */
  /* Les colonnes s'ajustent, elles ne s'imposent pas. `minmax(262px, 1fr)` demandait
     a la fois « au moins 262 » et « partage l'espace » : des que 5x262 depasse le
     conteneur, les deux sont contradictoires et la derniere colonne se fait couper
     sans barre de defilement visible. `minmax(0, 1fr)` laisse la grille retrecir. */
  .board {{ display:grid; grid-template-columns:repeat(4, minmax(0, 1fr));
    gap:12px; align-items:start; padding:2px 0 14px; }}
  /* En dessous, cinq colonnes deviennent illisibles : on repasse au defilement
     horizontal, mais cette fois avec une largeur fixe et une barre visible. */
  @media (max-width:1080px) {{
    .board {{ grid-template-columns:none; grid-auto-flow:column;
      grid-auto-columns:242px; overflow-x:auto; scrollbar-width:thin;
      scroll-snap-type:x proximity; padding-bottom:6px; }}
    .col {{ scroll-snap-align:start; }}
  }}
  .col {{ background:var(--sunk); border:1px solid var(--line-soft);
    border-radius:var(--r-md); padding:13px 12px; min-height:130px;
    transition:background .15s, border-color .15s; }}
  .col.over {{ border-color:var(--accent); background:var(--accent-wash); }}
  .col > header {{ position:static; padding:0; background:none; border:none;
    backdrop-filter:none; display:flex; align-items:baseline; gap:7px; margin:0 2px 11px; }}
  .col > header b {{ font-size:12px; font-weight:600; letter-spacing:.045em;
    text-transform:uppercase; color:var(--dim); }}
  .col > header i {{ font-style:normal; font-size:11.5px; color:var(--faint);
    font-variant-numeric:tabular-nums; }}
  .col[data-stage="offre"] > header b {{ color:var(--ok); }}
  .col[data-stage="refusee"] > header b {{ color:var(--faint); }}
  .col .vide {{ color:var(--faint); font-size:12.5px; text-align:center;
    padding:16px 8px; border:1px dashed var(--line); border-radius:var(--r-sm); }}

  .kcard {{ position:relative; background:var(--card); border:1px solid var(--line-soft);
    border-radius:10px; padding:10px 11px; margin-bottom:8px; cursor:grab;
    box-shadow:var(--lift); transition:box-shadow .15s, border-color .15s; }}
  .kcard:hover {{ box-shadow:var(--lift-hi); border-color:var(--line); }}
  .kcard:active {{ cursor:grabbing; }}
  .kcard.dragging {{ opacity:.35; }}
  .kcard b {{ display:block; font-size:13px; font-weight:600; line-height:1.3;
    overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
  .kcard em {{ display:block; font-family:var(--serif); font-style:italic;
    font-size:12.5px; color:var(--dim); line-height:1.35; margin-top:1px;
    overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
  .kcard .pips {{ display:flex; gap:5px; align-items:center; margin-top:8px; }}
  .pip {{ font-size:10.5px; font-variant-numeric:tabular-nums; padding:1px 7px;
    border-radius:999px; background:var(--sunk); color:var(--dim); }}
  .pip.m {{ background:var(--accent-wash); color:var(--accent); font-weight:600; }}
  .pip.t {{ background:var(--traj-wash); color:var(--traj); font-weight:600; }}
  .kcard .mini {{ border:none; background:none; cursor:pointer; color:var(--faint);
    display:grid; place-items:center; width:24px; height:24px; border-radius:6px;
    padding:0; flex:none; }}
  .kcard .mini:hover {{ background:var(--sunk); color:var(--ink); }}
  .kcard .go {{ margin-left:auto; }}
  .kcard .redige {{ color:var(--accent); }}
  .kcard .redige:hover {{ background:var(--accent-wash); }}
  /* Une candidature reperee mais pas encore redigee : le tableau contient desormais
     tout l'entonnoir, y compris ce qui n'a pas encore de document. */
  .kcard.sansdoc {{ border-style:dashed; }}
  .kcard .rej:hover {{ background:var(--ko-wash); color:var(--ko); }}

  /* Refusees : elles quittent le tableau mais restent consultables. Une colonne
     dediee occupait un cinquieme de la largeur pour une pile qui ne fait que
     grossir et qu'on ne relit jamais. */
  .refus {{ display:flex; align-items:center; gap:10px; margin:-4px 2px 18px;
    font-size:12.5px; color:var(--faint); }}
  .refus button {{ font:inherit; font-size:12.5px; background:none; border:none;
    color:var(--accent); cursor:pointer; padding:0; text-decoration:underline;
    text-underline-offset:2px; }}

  /* ---- confirmation ------------------------------------------------------ */
  .voile {{ position:fixed; inset:0; z-index:60; display:grid; place-items:center;
    background:rgba(18,14,10,.5); backdrop-filter:blur(3px);
    animation:fondu .16s ease both; }}
  @keyframes fondu {{ from {{ opacity:0; }} }}
  .dialogue {{ background:var(--card); border:1px solid var(--line);
    border-radius:var(--r-lg); padding:24px 26px; max-width:420px; margin:20px;
    box-shadow:var(--lift-hi); animation:rise .2s cubic-bezier(.2,.8,.3,1) both; }}
  .dialogue h3 {{ font-family:var(--serif); font-size:19px; font-weight:400;
    margin:0 0 8px; letter-spacing:-.015em; }}
  .dialogue p {{ color:var(--dim); font-size:13.5px; margin:0 0 20px; }}
  .dialogue p b {{ color:var(--ink); font-weight:600; }}
  .dialogue .row {{ margin:0; justify-content:flex-end; }}
  /* Le glisser-deposer n'est ni tactile ni accessible au clavier : le selecteur reste
     le chemin garanti. Mais il se superpose desormais a un bouton discret au lieu de
     prendre une ligne entiere — c'etait 66 des 152 px de hauteur de la carte. */
  .kcard .move {{ position:relative; }}
  .kcard .move select {{ position:absolute; inset:0; width:100%; height:100%;
    opacity:0; cursor:pointer; font:inherit; }}

  /* ---- reglages ---------------------------------------------------------- */
  .kv {{ display:grid; grid-template-columns:200px 1fr; gap:11px 20px; font-size:13.5px; }}
  .kv dt {{ color:var(--faint); }}
  .kv dd {{ margin:0; word-break:break-word; display:flex; align-items:center; gap:8px;
    flex-wrap:wrap; }}
  .kv dd .dot {{ margin-right:2px; }}
  code {{ font-family:ui-monospace,"SFMono-Regular","Cascadia Mono",Consolas,monospace;
    background:var(--sunk); padding:3px 8px; border-radius:6px; font-size:12.5px;
    border:1px solid var(--line-soft); }}
  code.secret {{ letter-spacing:.14em; }}

  .empty {{ text-align:center; color:var(--dim); padding:56px 24px; }}
  .empty b {{ display:block; font-family:var(--serif); font-size:18px; font-weight:400;
    color:var(--ink); margin-bottom:5px; }}

  .toast {{ position:fixed; bottom:24px; left:50%; z-index:50;
    transform:translateX(-50%) translateY(10px); opacity:0; pointer-events:none;
    background:var(--ink); color:var(--paper); padding:11px 20px; border-radius:999px;
    font-size:13.5px; font-weight:500; box-shadow:var(--lift-hi);
    transition:opacity .22s, transform .22s cubic-bezier(.2,.8,.3,1); }}
  .toast.on {{ opacity:1; transform:translateX(-50%) translateY(0); }}

  /* ---- fenetres etroites -------------------------------------------------
     Un tableau de bord local finit souvent dans une demi-fenetre a cote de
     l'offre qu'on lit. Rien ne doit deborder : c'est une barre de defilement
     horizontale en moins a chaque consultation. */
  nav {{ min-width:0; overflow-x:auto; scrollbar-width:none; -ms-overflow-style:none;
    scroll-snap-type:x proximity; }}
  nav::-webkit-scrollbar {{ display:none; }}
  nav button {{ flex:none; scroll-snap-align:end; }}
  .head {{ flex-wrap:wrap; }}
  .scores {{ flex-wrap:wrap; }}
  .head > div:first-of-type, .head > div:nth-of-type(1) {{ flex:1 1 220px; }}

  /* Cibles tactiles a 44 px seulement en l'absence de pointeur fin : au clavier et
     a la souris, elargir tout ferait perdre la densite qui rend le tableau lisible. */
  @media (pointer:coarse) {{
    .kcard .mini {{ width:40px; height:40px; }}
    button.act {{ min-height:44px; }}
    nav button {{ min-height:44px; }}
    input[type=checkbox] {{ width:22px; height:22px; }}
    .ghost {{ width:44px; height:44px; }}
  }}

  @media (max-width:1040px) {{
    .bar {{ gap:12px; }}
    header, main {{ padding-left:16px; padding-right:16px; }}
  }}
  @media (max-width:820px) {{
    .live {{ display:none; }}
    .stats {{ grid-template-columns:repeat(2,1fr); gap:10px; }}
    .stat b {{ font-size:27px; }}
  }}
  @media (max-width:620px) {{
    .bar {{ height:auto; padding:12px 0; flex-wrap:wrap; }}
    nav {{ order:3; width:100%; margin-left:0; }}
    #theme {{ margin-left:auto; }}
    .panel {{ padding:18px 16px; border-radius:var(--r-md); }}
    .card {{ padding:16px 15px; }}
    /* Les notes passent sous le titre plutot que de le comprimer a deux mots. */
    .scores {{ margin-left:0; width:100%; }}
    .chip {{ flex:1 1 0; min-width:0; }}
    .kv {{ grid-template-columns:1fr; gap:3px 0; }}
    .kv dt {{ margin-top:9px; }}
    .row button.act {{ flex:1 1 auto; }}
  }}
</style>
</head>
<body>
<header>
  <div class="bar">
    <div class="brand"><i>cv<b>gen</b></i><span>CV taille sur l'offre</span></div>
    <div class="live" id="live"><span class="dot" id="pulse"></span><span id="livetxt">pret</span></div>
    <nav>
      <button data-tab="accueil" class="on">Accueil</button>
      <button data-tab="veille">Veille <span id="vbadge"></span></button>
      <button data-tab="postule">Postule <span id="pbadge"></span></button>
      <button data-tab="capture">Nouvelle offre</button>
      <button data-tab="file">File <span id="qbadge"></span></button>
      <button data-tab="cv">Suivi <span id="sbadge"></span></button>
      <button data-tab="conf">Reglages</button>
    </nav>
    <button class="ghost" id="theme" title="Basculer clair / sombre" aria-label="Basculer le theme"><svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M12 3a9 9 0 0 1 0 18z" fill="currentColor"/></svg></button>
  </div>
</header>

<main>

  <section id="tab-accueil" class="on">
    <div class="stats" id="stats"></div>

    <div class="deux">
      <div class="panel">
        <h2>A faire maintenant</h2>
        <p class="hint">Ce qui attend une decision de ta part, rien d'autre.</p>
        <ul class="todo" id="todo"></ul>
      </div>
      <div class="panel">
        <h2>Entonnoir</h2>
        <p class="hint">Ou se perdent les candidatures.</p>
        <div id="funnel"></div>
      </div>
    </div>

    <div class="panel">
      <h2>Derniere activite</h2>
      <div id="activite"></div>
    </div>
  </section>

  <section id="tab-veille">
    <div class="panel">
      <h2>Veille</h2>
      <p class="hint">Les requêtes sont dérivées de ton profil, pas d'une liste figée :
        <code>veille.titres_recherches</code> dans <code>profile.json</code> décide de
        ce qui est cherché. Deux sources, toutes deux autorisées à être reprises —
        l'<b>API France Travail</b> sous Licence Ouverte 2.0, et les <b>boards ATS
        publics</b> (Greenhouse, Lever, Ashby). Le tri se fait ici : titre, séniorité,
        entreprise et zone géographique.</p>
      <div class="row" style="margin-top:0">
        <button class="act primary" id="scan">Lancer la veille</button>
        <button class="act" id="rate">Evaluer les offres</button>
        <span class="hint" style="margin:0" id="scanline"></span>
      </div>
      <label for="addurl" style="display:block; font-weight:600; margin:18px 0 6px">
        Ajouter une offre par son lien</label>
      <div class="row" style="margin-top:0">
        <input type="text" id="addurl" style="flex:1 1 200px; min-width:0"
          placeholder="https://www.welcometothejungle.com/... ou tout autre lien d'offre">
        <button class="act" id="addbtn">Ajouter</button>
      </div>
      <p class="hint" style="margin:8px 0 0">Welcome to the Jungle, pages carrière,
        Greenhouse, Lever : la description est lue depuis la page. <b>Sauf LinkedIn</b>,
        dont les conditions interdisent la lecture automatisée — ouvre l'offre,
        copie le texte, colle-le dans « Nouvelle offre ».</p>
      <p class="hint" style="margin:12px 0 0">« Evaluer les offres » calcule le score de
        match et la trajectoire vers Forward Deployed, sans rediger de CV. Compte
        <b>80 secondes par offre</b>, contre 6 minutes pour une generation complete. La
        passe tourne en fond et les notes apparaissent au fil de l'eau, tu peux commencer
        a trier avant la fin.</p>
    </div>
    <div class="panel">
      <div class="row" style="margin:0">
        <span class="hint" style="margin:0">Trier par</span>
        <button class="act osort on" data-osort="pert">Pertinence</button>
        <button class="act osort" data-osort="match">Match</button>
        <button class="act osort" data-osort="traj">Trajectoire</button>
      </div>
    </div>
    <div id="offers"></div>
  </section>

  <section id="tab-postule">
    <div class="panel">
      <h2>Offres pour lesquelles un CV a ete genere</h2>
      <p class="hint">Elles quittent la liste de veille une fois traitees. Le CV
        correspondant est dans l'onglet Candidatures.</p>
    </div>
    <div id="applied"></div>
  </section>

  <section id="tab-capture">
    <div class="panel" id="blocked" style="display:none; border-color:var(--warn)">
      <h2 style="color:var(--warn)">Capture desactivee sur <span id="blockedhost"></span></h2>
      <p class="hint" style="margin-bottom:0">Ses conditions d'utilisation interdisent aux
        extensions de navigateur de copier ses pages. Reviens sur l'onglet de l'offre,
        selectionne le texte (<b>Ctrl+A</b> puis <b>Ctrl+C</b>) et colle-le ci-dessous :
        le CV produit est identique. Le lien est deja rempli.</p>
    </div>
    <div class="panel">
      <h2>Coller une offre</h2>
      <p class="hint">Copie la page de l'offre entiere et colle-la ici. Ou utilise
        <b>Ctrl+Shift+Y</b> depuis Chrome, c'est la meme file derriere.</p>
      <label for="url">Lien de l'offre, pour la tracabilite</label>
      <input type="text" id="url" placeholder="https://..." spellcheck="false">
      <label for="text">Texte de l'offre</label>
      <textarea id="text" placeholder="Colle ici l'intitule, l'entreprise, les missions, le profil recherche..."></textarea>
      <div class="row">
        <button class="act primary" id="send">Generer le CV</button>
        <button class="act" id="paste">Coller depuis le presse-papier</button>
        <button class="act" id="clear">Vider</button>
        <span class="hint" style="margin:0" id="count">0 caractere</span>
      </div>
      <p class="hint" style="margin-top:14px">Compte 5 a 6 minutes par offre. Tu peux en
        empiler plusieurs a la suite, elles se traitent une par une.</p>
    </div>
  </section>

  <section id="tab-file">
    <div class="panel">
      <h2>En cours</h2>
      <p class="hint">Mis a jour toutes les 2 secondes.</p>
      <div id="jobs"></div>
    </div>
    <div class="panel">
      <h2>Derniers traitements</h2>
      <div id="recent"></div>
    </div>
  </section>

  <section id="tab-cv">
    <div class="panel">
      <div class="row tight">
        <button class="act on" id="vboard">Tableau</button>
        <button class="act" id="vlist">Liste detaillee</button>
        <span style="flex:1"></span>
        <span class="hint" style="margin:0">Glisse une carte d'une colonne a l'autre,
          ou utilise le menu de la carte.</span>
      </div>
    </div>

    <div id="board" class="board"></div>
    <div class="refus" id="refus"></div>

    <div id="listwrap" hidden>
      <div class="panel">
        <div class="row tight">
          <span class="hint" style="margin:0">Trier par</span>
          <button class="act sortby on" data-sort="date">Plus recent</button>
          <button class="act sortby" data-sort="score">Match</button>
          <button class="act sortby" data-sort="traj">Trajectoire</button>
          <span style="flex:1"></span>
          <label style="margin:0; text-transform:none; letter-spacing:0; font-weight:400">
            <input type="checkbox" id="hide" style="vertical-align:-3px"> masquer les cloturees</label>
        </div>
        <div class="row">
          <button class="act" id="all">Tout cocher</button>
          <button class="act" id="none">Tout decocher</button>
          <button class="act primary" id="applied" disabled>Marquer postulee</button>
          <button class="act" id="rejected" disabled>Marquer refusee</button>
        </div>
      </div>
      <div id="list"></div>
    </div>
  </section>

  <section id="tab-conf">
    <div class="panel">
      <h2>Configuration</h2>
      <p class="hint">Tout se regle dans le fichier <code>.env</code> a la racine du projet.</p>
      <dl class="kv" id="conf"></dl>
    </div>
    <div class="panel">
      <h2>Extension Chrome</h2>
      <p class="hint">A charger une seule fois via <code>chrome://extensions</code>, mode
        developpeur, puis « Charger l'extension non empaquetee ».</p>
      <dl class="kv">
        <dt>Dossier</dt><dd><code id="extpath"></code></dd>
        <dt>Token a coller</dt><dd><code id="tok" class="secret"></code>
          <button class="act" id="showtok" style="padding:4px 12px; font-size:12px">Afficher</button>
          <button class="act" id="copytok" style="padding:4px 12px; font-size:12px">Copier</button></dd>
        <dt>Raccourci</dt><dd><code>Ctrl+Shift+Y</code></dd>
      </dl>
    </div>
  </section>
</main>

<div class="toast" id="toast"></div>

<script>
const TOKEN = {token};
const HEALTH = {health};
let DATA = {data};

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g,
  (c) => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}})[c]);
const api = (p) => p + (p.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(TOKEN);

function toast(msg) {{
  const t = $("toast"); t.textContent = msg; t.classList.add("on");
  setTimeout(() => t.classList.remove("on"), 2400);
}}

/* ------------------------------------------------------------ theme */
$("theme").onclick = () => {{
  const suivant = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = suivant;
  try {{ localStorage.setItem("cvgen-theme", suivant); }} catch (e) {{ }}
  toast(suivant === "dark" ? "theme sombre" : "theme clair");
}};

/* ------------------------------------------------------------ onglets */
document.querySelectorAll("nav button").forEach((b) => {{
  b.onclick = () => {{
    document.querySelectorAll("nav button").forEach((x) => x.classList.remove("on"));
    document.querySelectorAll("section").forEach((x) => x.classList.remove("on"));
    b.classList.add("on");
    $("tab-" + b.dataset.tab).classList.add("on");
  }};
}});

/* ------------------------------------------------------------ capture */
$("text").addEventListener("input", () => {{
  const n = $("text").value.length;
  $("count").textContent = n.toLocaleString("fr-FR") + " caractere" + (n > 1 ? "s" : "");
  $("send").disabled = n < 200;
}});
$("send").disabled = true;

$("paste").onclick = async () => {{
  try {{
    const t = await navigator.clipboard.readText();
    $("text").value = t;
    $("text").dispatchEvent(new Event("input"));
    toast("presse-papier colle");
  }} catch (e) {{ toast("le navigateur a refuse l'acces au presse-papier"); }}
}};
$("clear").onclick = () => {{ $("text").value = ""; $("url").value = "";
  $("text").dispatchEvent(new Event("input")); }};

$("send").onclick = async () => {{
  const text = $("text").value.trim();
  if (text.length < 200) {{ toast("offre trop courte"); return; }}
  $("send").disabled = true;
  try {{
    const r = await fetch("/capture", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json", "X-CVGEN-Token": TOKEN }},
      body: JSON.stringify({{ text, url: $("url").value.trim(), title: text.split("\\n")[0].slice(0, 110) }}),
    }});
    const d = await r.json();
    if (!r.ok) {{ toast("refuse : " + (d.error || r.status)); $("send").disabled = false; return; }}
    toast("offre " + d.queued + " ajoutee a la file");
    $("clear").click();
    document.querySelector('nav button[data-tab="file"]').click();
    poll();
  }} catch (e) {{ toast("serveur injoignable"); $("send").disabled = false; }}
}};

/* ------------------------------------------------------------ file */
function mmss(s) {{
  return Math.floor(s / 60) + " min " + String(s % 60).padStart(2, "0");
}}

/* ------------------------------------------------------------ accueil */
const JOURS_RELANCE = 10;

function jours(iso) {{
  if (!iso) return null;
  const d = Date.parse(iso);
  return isNaN(d) ? null : Math.floor((Date.now() - d) / 86400000);
}}

/* Ce qui attend une decision. Une ligne n'apparait que si elle a un contenu :
   une liste de zeros n'est pas une liste de taches. */
function peindreTodo(s) {{
  // Depuis l'unification, une candidature reperee peut avoir un CV ou pas. Les
  // compter ensemble annoncait « 99 CV generes » alors que 44 n'en ont aucun.
  const reperees = DATA.filter((e) => e.stage === "reperee");
  const aEnvoyer = reperees.filter((e) => e.has_document).length;
  const aRediger = reperees.filter((e) => !e.has_document).length;
  const aEvaluer = reperees.filter((e) => !e.has_document && e.score == null).length;
  const aRelancer = DATA.filter((e) => e.stage === "postulee"
                                 && (jours(e.stage_at) || 0) >= JOURS_RELANCE);

  const lignes = [
    [aEnvoyer, "CV prets, pas encore envoyes",
     "Suivi > Reperee, cartes pleines", "cv"],
    [aRediger, "pistes sans CV", aEvaluer
      ? `dont ${{aEvaluer}} pas encore evaluees` : "toutes evaluees", "cv"],
    [aRelancer.length, "candidatures sans reponse",
     `postulees il y a plus de ${{JOURS_RELANCE}} jours`, "cv"],
    [s.queue || 0, "generations en file", "en cours de traitement", "file"],
  ].filter(([n]) => n > 0);

  $("todo").innerHTML = lignes.length
    ? lignes.map(([n, quoi, detail, onglet]) =>
        `<li><span class="n">${{n}}</span><span class="quoi">${{quoi}}
         <small>${{detail}}</small></span>
         <button class="act" data-aller="${{onglet}}">Ouvrir</button></li>`).join("")
    : `<li class="rien">Rien en attente. Lance une veille pour alimenter le pipeline.</li>`;
}}

/* Entonnoir : la largeur porte le volume. Quatre nombres alignes ne montrent pas
   ou ca coince ; quatre barres, si. */
function peindreFunnel(s) {{
  const etapes = [["Reperees", "reperee", ""], ["Postulees", "postulee", ""],
                  ["Entretiens", "entretien", "e1"], ["Offres", "offre", "e2"]];
  const valeurs = etapes.map(([, cle]) => s.counts[cle] || 0);
  const max = Math.max(1, ...valeurs);
  $("funnel").innerHTML = etapes.map(([nom, cle, classe], i) => {{
    const v = valeurs[i];
    return `<div class="etage ${{classe}}"><span>${{nom}}</span>
      <div class="jauge"><i style="width:${{Math.round(100 * v / max)}}%"></i></div>
      <b>${{v}}</b></div>`;
  }}).join("");
  const refus = s.counts.refusee || 0;
  if (refus) {{
    $("funnel").innerHTML +=
      `<p class="hint" style="margin:12px 0 0">${{refus}} refusee(s), hors entonnoir.</p>`;
  }}
}}

/* Les quatre chiffres du pipeline. On ne reconstruit pas le DOM a chaque tour :
   c'est ce qui faisait clignoter les cases toutes les deux secondes. */
const CASES = [["reperees", "reperee"], ["postulees", "postulee"],
               ["entretiens", "entretien"], ["en file", "queue"]];

function peindreStats(s) {{
  const hote = $("stats");
  if (!hote.firstElementChild) {{
    hote.innerHTML = CASES.map(([libelle]) =>
      `<div class="stat"><b>0</b><span>${{libelle}}</span></div>`).join("");
  }}
  CASES.forEach(([, cle], i) => {{
    const boite = hote.children[i];
    const valeur = cle === "queue" ? (s.queue || 0) : (s.counts[cle] || 0);
    const b = boite.querySelector("b");
    if (b.textContent !== String(valeur)) {{
      b.textContent = valeur;
      boite.classList.add("change");
      setTimeout(() => boite.classList.remove("change"), 700);
    }}
  }});
}}

async function poll() {{
  let s;
  try {{ s = await (await fetch(api("/api/status"))).json(); }}
  catch (e) {{ $("pulse").className = "dot ko"; $("livetxt").textContent = "serveur arrete"; return; }}
  $("pulse").className = "dot ok";

  const busy = s.active ? 1 : 0;
  $("livetxt").textContent = busy
    ? (s.queue ? `1 en cours, ${{s.queue}} en attente` : "traitement en cours")
    : (s.queue ? `${{s.queue}} en attente` : "pret");
  $("live").className = busy || s.queue ? "live busy" : "live";
  $("qbadge").textContent = s.queue ? s.queue : "";

  peindreStats(s);
  peindreTodo(s);
  peindreFunnel(s);
  $("activite").innerHTML = $("recent").innerHTML;

  let jobs = "";
  if (s.active) {{
    // Pas de pourcentage : la duree reelle va de 50 s en API a 6 min en CLI. Une
    // progression lineaire inventee vieillit mal et ment a chaque changement de moteur.
    jobs += `<div class="job"><div class="spin"></div><div class="txt">
      <b>${{esc(s.active.label)}}</b>
      <small>${{esc(s.active.step)}} &middot; ${{mmss(s.active.elapsed)}}</small>
      <div class="bar-progress"><i></i></div></div></div>`;
  }}
  jobs += (s.waiting || []).map((w, i) =>
    `<div class="job"><div class="idx">${{i + 1}}</div><div class="txt">
      <b>${{esc(w.label)}}</b><small>en attente</small></div></div>`).join("");
  $("jobs").innerHTML = jobs
    || `<div class="empty"><b>Rien en cours</b>La file est vide.</div>`;

  $("recent").innerHTML = (s.recent || []).map((h) => h.ok
    ? `<div class="job"><div class="idx ok"><svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12 5 5L20 6"/></svg></div>
       <div class="txt"><b>${{esc(h.company)}} &middot; ${{esc(h.title)}}</b>
       <small>${{h.score}}/100 &middot; ${{esc(h.mail || "")}} &middot; ${{esc(h.at || "")}}</small></div></div>`
    : `<div class="job"><div class="idx ko"><svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M12 7v6M12 17h.01"/></svg></div>
       <div class="txt"><b>${{esc(h.label || "offre")}}</b>
       <small>${{esc(h.error || "echec")}} &middot; ${{esc(h.at || "")}}</small></div></div>`
  ).join("") || `<div class="empty"><b>Aucun traitement</b>Les generations passees s'afficheront ici.</div>`;

  const total = STAGES.reduce((n, k) => n + (s.counts[k] || 0), 0);
  if (!busy && DATA.length !== total) refresh();

  const sc = s.scout || {{}};
  $("scan").disabled = !!sc.running;
  $("rate").disabled = !!sc.running;
  $("scan").textContent = sc.running ? "Traitement en cours..." : "Lancer la veille";
  if (sc.line) $("scanline").textContent = sc.line;
  // Rafraichissement pendant la passe : les notes apparaissent au fil de l'eau.
  if (sc.running || WAS_SCANNING) loadOffers();
  WAS_SCANNING = !!sc.running;
}}
let WAS_SCANNING = false;

async function refresh() {{
  try {{
    const d = await (await fetch(api("/review/data"))).json();
    DATA = d.entries; render();
  }} catch (e) {{ /* le serveur repondra au prochain tour */ }}
}}

/* ------------------------------------------------------------ veille */
let OFFERS = [];

$("scan").onclick = async () => {{
  $("scan").disabled = true;
  const r = await fetch("/api/scout/run", {{
    method: "POST", headers: {{ "X-CVGEN-Token": TOKEN, "Content-Type": "application/json" }},
    body: "{{}}",
  }});
  toast(r.ok ? "veille lancee" : "echec " + r.status);
  poll();
}};

function offerCard(o) {{
  const age = o.posted ? Math.round((Date.now() - Date.parse(o.posted)) / 86400000) : null;
  return `<div class="card" data-oid="${{esc(o.id)}}">
    <div class="head">
      <div style="min-width:0">
        <h3>${{esc(o.title)}} <em>${{esc(o.company)}}</em></h3>
        <div class="meta">${{esc(o.location || "lieu non precise")}}
          ${{age !== null ? " &middot; publiee il y a " + age + " j" : ""}}
          ${{o.reasons && o.reasons.length ? " &middot; " + esc(o.reasons.join(" / ")) : ""}}</div>
      </div>
      <div class="scores">
        <div class="chip" title="Force du titre, fraicheur et lieu. Calculee sans appeler le modele.">
          <b>${{o.score}}</b><span>pertinence</span></div>
        ${{chip("match", o.match_estimate, "Correspondance avec ton profil aujourd'hui")}}
        ${{chip("traj", o.trajectory_estimate, "Rapprochement d'un poste Forward Deployed a 2 ans")}}
      </div>
    </div>
    ${{o.exclusion_warning ? `<div class="alert">${{esc(o.exclusion_warning)}}</div>` : ""}}
    ${{o.verdict ? `<div class="meta" style="margin-top:9px"><b>Verdict :</b> ${{esc(o.verdict)}}</div>` : ""}}
    ${{(o.apports || []).length ? `<div class="grid">
      <div><h4>Ce que ce poste construit</h4><ul>${{
        (o.apports || []).map((a) => `<li>${{esc(a)}}</li>`).join("")}}</ul></div>
      <div><h4>Ce qu'il n'apportera pas</h4><ul>${{
        (o.impasses || []).map((a) => `<li>${{esc(a)}}</li>`).join("") || "<li class='meta'>rien d'identifie</li>"}}</ul></div>
    </div>` : ""}}
    <div class="row">
      <button class="act primary" data-gen="${{esc(o.id)}}">Generer le CV</button>
      <button class="act" data-open="${{esc(o.url)}}">Voir l'offre</button>
      <button class="act" data-skip="${{esc(o.id)}}">Ignorer</button>
      ${{o.status === "envoye" ? `<span class="meta">deja envoyee en file</span>` : ""}}
    </div>
  </div>`;
}}

function chip(kind, value, title) {{
  const vide = value === null || value === undefined;
  return `<div class="chip ${{vide ? "none" : kind}}" title="${{title}}">
    <b>${{vide ? "&mdash;" : value}}</b>
    <span>${{kind === "match" ? "match" : "trajectoire"}}</span></div>`;
}}

let OSORT = "pert";
const OSORTERS = {{
  pert: (a, b) => (b.score || 0) - (a.score || 0),
  match: (a, b) => ((b.match_estimate ?? -1) - (a.match_estimate ?? -1))
    || (b.score || 0) - (a.score || 0),
  traj: (a, b) => ((b.trajectory_estimate ?? -1) - (a.trajectory_estimate ?? -1))
    || (b.score || 0) - (a.score || 0),
}};

function renderOffers() {{
  const shown = [...OFFERS].sort(OSORTERS[OSORT]);
  $("offers").innerHTML = shown.length
    ? shown.map(offerCard).join("")
    : `<div class="panel empty"><b>Aucune offre en base</b>Lance une veille, ou colle un lien d'offre ci-dessus.</div>`;
  const reste = OFFERS.filter((o) => o.status === "nouveau" && o.match_estimate == null).length;
  $("rate").disabled = reste === 0;
  $("rate").textContent = reste ? `Evaluer les offres (${{reste}})` : "Tout est evalue";
}}

let APPLIED = [];

function renderApplied() {{
  $("pbadge").textContent = APPLIED.length ? APPLIED.length : "";
  $("applied").innerHTML = APPLIED.length ? APPLIED.map((o) => `<div class="card">
    <div class="head">
      <div style="min-width:0">
        <h3>${{esc(o.title)}} <em>${{esc(o.company)}}</em></h3>
        <div class="meta">${{esc(o.location || "lieu non precise")}}
          ${{o.applied_at ? " &middot; CV genere le " + esc(o.applied_at) : ""}}
          &middot; ${{esc(o.source || "")}}</div>
      </div>
      <div class="scores">
        ${{chip("match", o.match_estimate, "Estimation avant generation")}}
        ${{chip("traj", o.trajectory_estimate, "Trajectoire vers Forward Deployed a 2 ans")}}
      </div>
    </div>
    <div class="row">
      ${{o.url ? `<button class="act" data-open="${{esc(o.url)}}">Voir l'offre</button>` : ""}}
      <button class="act" data-back="${{esc(o.id)}}">Remettre dans la veille</button>
    </div>
  </div>`).join("")
    : `<div class="panel empty"><b>Aucune candidature</b>
       Genere un CV depuis la veille, l'offre arrivera ici.</div>`;
  document.querySelectorAll("[data-back]").forEach((b) => b.onclick = async () => {{
    b.disabled = true;
    await scoutPost("restore", {{ ids: [b.dataset.back] }});
    loadOffers(); toast("offre remise dans la veille");
  }});
}}

async function loadOffers() {{
  try {{
    const d = await (await fetch(api("/api/scout"))).json();
    OFFERS = d.offers || [];
    APPLIED = d.applied || [];
    const nouv = OFFERS.filter((o) => o.status === "nouveau").length;
    $("vbadge").textContent = nouv ? nouv : "";
    renderOffers();
    renderApplied();
    if (d.ran_at) $("scanline").textContent = "dernier scan : " + d.ran_at.replace("T", " ");
  }} catch (e) {{ /* au prochain tour */ }}
}}

$("addbtn").onclick = async () => {{
  const field = $("addurl");
  const url = field.value.trim();
  if (!url) {{ field.focus(); return; }}
  $("addbtn").disabled = true;
  $("addbtn").textContent = "lecture...";
  const r = await scoutPost("add-url", {{ url }});
  const d = await r.json().catch(() => ({{}}));
  $("addbtn").disabled = false;
  $("addbtn").textContent = "Ajouter";
  if (!r.ok) {{ toast(d.error || ("echec " + r.status)); return; }}
  field.value = "";
  toast(`${{d.added.company}} ajoutee`);
  loadOffers();
}};
$("addurl").addEventListener("keydown", (ev) => {{
  if (ev.key === "Enter") {{ ev.preventDefault(); $("addbtn").click(); }}
}});

document.querySelectorAll(".osort").forEach((b) => {{
  b.onclick = () => {{
    document.querySelectorAll(".osort").forEach((x) => x.classList.remove("on"));
    b.classList.add("on");
    OSORT = b.dataset.osort;
    renderOffers();
  }};
}});
$("rate").onclick = async () => {{
  $("rate").disabled = true;
  const r = await scoutPost("score", {{}});
  const d = await r.json().catch(() => ({{}}));
  toast(r.ok ? `evaluation lancee sur ${{d.pending}} offre(s)` : "echec " + r.status);
  poll();
}};

/* ------------------------------------------------------------ candidatures */
function card(e) {{
  const kw = e.matched_keywords.map((k) => `<span>${{esc(k)}}</span>`).join("")
    || `<span class="meta">aucun</span>`;
  const miss = e.missing_requirements.map((m) => `<li>${{esc(m)}}</li>`).join("")
    || `<li class="meta">rien d'identifie</li>`;
  const alerts = [
    e.exclusion_warning ? "Alerte : " + e.exclusion_warning : "",
    e.missing_info.length ? "Infos absentes de tes sources : " + e.missing_info.join(" ; ") : "",
    e.trims.length ? "Coupes pour tenir : " + e.trims.join(" ; ") : "",
  ].filter(Boolean).map((a) => `<div class="alert">${{esc(a)}}</div>`).join("");
  return `<div class="card ${{esc(e.stage)}}" data-key="${{esc(e.key)}}">
    <div class="head">
      <input type="checkbox" class="pick">
      <div style="min-width:0">
        <h3>${{esc(e.company)}} <em>${{esc(e.job_title)}}</em></h3>
        <div class="meta">${{esc(e.location || "lieu non precise")}} &middot;
          angle : ${{esc(e.angle)}} &middot; ${{e.pages}} page(s) &middot; ${{esc(e.language)}}</div>
      </div>
      <div class="scores">
        <div class="chip match"><b>${{e.score}}</b><span>match</span></div>
        ${{e.trajectory_score === null || e.trajectory_score === undefined
          ? `<div class="chip none" title="CV genere avant l'ajout de ce critere">
               <b>&mdash;</b><span>trajectoire</span></div>`
          : `<div class="chip traj" title="Rapprochement d'un poste Forward Deployed a 2 ans">
               <b>${{e.trajectory_score}}</b><span>trajectoire</span></div>`}}
      </div>
    </div>
    ${{alerts}}
    <div class="meta" style="margin-top:9px">${{esc(e.score_rationale)}}</div>
    ${{e.trajectory_rationale ? `<div class="meta" style="margin-top:6px">
      <b>Trajectoire :</b> ${{esc(e.trajectory_rationale)}}</div>` : ""}}
    <div class="grid">
      <div><h4>Mots-cles repris</h4><div class="kw">${{kw}}</div></div>
      <div><h4>Ce qui te manque</h4><ul>${{miss}}</ul></div>
    </div>
    ${{(e.apports || []).length || (e.impasses || []).length ? `<div class="grid">
      <div><h4>Ce que ce poste construit</h4><ul>${{
        (e.apports || []).map((a) => `<li>${{esc(a)}}</li>`).join("") || "<li class='meta'>rien d'identifie</li>"}}</ul></div>
      <div><h4>Ce qu'il n'apportera pas</h4><ul>${{
        (e.impasses || []).map((a) => `<li>${{esc(a)}}</li>`).join("") || "<li class='meta'>rien d'identifie</li>"}}</ul></div>
    </div>` : ""}}
    <details><summary>Lettre de motivation</summary><div class="letter">${{esc(e.cover_letter)}}</div></details>
    <div class="row">
      ${{e.has_document
        ? `<button class="act" data-pdf="${{esc(e.key)}}">Ouvrir le PDF</button>`
        : `<button class="act primary" data-rediger="${{esc(e.key)}}">Rediger le CV</button>`}}
      ${{e.offer_url ? `<button class="act" data-open="${{esc(e.offer_url)}}">Voir l'offre</button>` : ""}}
      <button class="act" data-copy="${{esc(e.key)}}">Copier la lettre</button>
      ${{e.application_contact ? `<span class="meta">Candidature : ${{esc(e.application_contact)}}</span>` : ""}}
    </div>
  </div>`;
}}

let SORT = "date";
const SORTERS = {{
  date: (a, b) => String(b.generated_at).localeCompare(String(a.generated_at)),
  score: (a, b) => (b.score || 0) - (a.score || 0)
    || String(b.generated_at).localeCompare(String(a.generated_at)),
  // Les non evaluees passent en fin de liste plutot que d'etre traitees comme des zeros.
  traj: (a, b) => ((b.trajectory_score ?? -1) - (a.trajectory_score ?? -1))
    || (b.score || 0) - (a.score || 0),
}};

/* ---- pipeline ---------------------------------------------------------- */
const STAGES = ["reperee", "postulee", "entretien", "offre", "refusee"];
/* Le refus reste une etape du modele, mais plus une colonne : une pile qui ne fait
   que grossir et qu'on ne relit jamais ne merite pas un cinquieme de la largeur. */
const COLONNES = ["reperee", "postulee", "entretien", "offre"];
const SLABEL = {{ reperee:"Reperee", postulee:"Postulee", entretien:"Entretien",
  offre:"Offre", refusee:"Refusee" }};
const CLOTUREES = new Set(["refusee"]);

function kcard(e) {{
  const traj = (e.trajectory_score === null || e.trajectory_score === undefined)
    ? "" : `<span class="pip t" title="Trajectoire">${{e.trajectory_score}}</span>`;
  const lien = `<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></svg>`;
  const chevron = `<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>`;
  const plume = `<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>`;
  const croix = `<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>`;
  return `<div class="kcard${{e.has_document ? "" : " sansdoc"}}" draggable="true" data-key="${{esc(e.key)}}">
    <b title="${{esc(e.company)}}">${{esc(e.company)}}</b>
    <em title="${{esc(e.job_title)}}">${{esc(e.job_title)}}</em>
    <div class="pips">
      <span class="pip m" title="Match sur l'offre">${{e.score}}</span>${{traj}}
      ${{e.has_document
        ? `<button class="mini go" data-pdf="${{esc(e.key)}}" title="Ouvrir le PDF">${{lien}}</button>`
        : `<button class="mini go redige" data-rediger="${{esc(e.key)}}" title="Rediger le CV">${{plume}}</button>`}}
      <button class="mini rej" data-rejeter="${{esc(e.key)}}" title="Marquer refusee">${{croix}}</button>
      <span class="mini move" title="Deplacer vers une autre colonne">${{chevron}}
        <select data-move="${{esc(e.key)}}" aria-label="Deplacer cette candidature">
          ${{COLONNES.map((s) => `<option value="${{s}}"${{s === e.stage ? " selected" : ""}}>${{SLABEL[s]}}</option>`).join("")}}
        </select>
      </span>
    </div>
  </div>`;
}}

function renderBoard() {{
  const refusees = DATA.filter((e) => e.stage === "refusee");
  $("refus").innerHTML = refusees.length
    ? `${{refusees.length}} candidature(s) refusee(s) <button id="voirrefus">les voir</button>`
    : "";
  $("board").innerHTML = COLONNES.map((s) => {{
    const items = DATA.filter((e) => e.stage === s)
      .sort((a, b) => String(b.generated_at).localeCompare(String(a.generated_at)));
    return `<div class="col" data-stage="${{s}}">
      <header><b>${{SLABEL[s]}}</b><i>${{items.length}}</i></header>
      ${{items.map(kcard).join("") || `<div class="vide">rien ici</div>`}}
    </div>`;
  }}).join("");
}}

/* Le glisser-deposer natif ne couvre ni le tactile ni le clavier : le selecteur
   de chaque carte fait le meme travail et reste le chemin garanti. */
let DRAG = null;
const board = $("board");
board.addEventListener("dragstart", (ev) => {{
  const c = ev.target.closest(".kcard");
  if (!c) return;
  DRAG = c.dataset.key;
  c.classList.add("dragging");
  ev.dataTransfer.effectAllowed = "move";
  ev.dataTransfer.setData("text/plain", DRAG);
}});
board.addEventListener("dragend", () => {{
  document.querySelectorAll(".kcard.dragging").forEach((x) => x.classList.remove("dragging"));
  document.querySelectorAll(".col.over").forEach((x) => x.classList.remove("over"));
  DRAG = null;
}});
board.addEventListener("dragover", (ev) => {{
  const col = ev.target.closest(".col");
  if (!col || !DRAG) return;
  ev.preventDefault();
  ev.dataTransfer.dropEffect = "move";
  document.querySelectorAll(".col.over").forEach((x) => {{ if (x !== col) x.classList.remove("over"); }});
  col.classList.add("over");
}});
board.addEventListener("drop", async (ev) => {{
  const col = ev.target.closest(".col");
  if (!col) return;
  ev.preventDefault();
  const key = DRAG || ev.dataTransfer.getData("text/plain");
  col.classList.remove("over");
  if (key && col.dataset.stage) await moveTo([key], col.dataset.stage);
}});

/* Confirmation avant refus. Demandee explicitement : une carte refusee quitte le
   tableau, et l'action se declenche sur une cible de 24 px voisine du bouton PDF. */
function confirmer(titre, texte, libelleAction) {{
  return new Promise((resoudre) => {{
    const voile = document.createElement("div");
    voile.className = "voile";
    voile.innerHTML = `<div class="dialogue" role="dialog" aria-modal="true">
      <h3>${{titre}}</h3><p>${{texte}}</p>
      <div class="row"><button class="act" data-non>Annuler</button>
      <button class="act primary" data-oui>${{libelleAction}}</button></div></div>`;
    const fermer = (reponse) => {{
      document.removeEventListener("keydown", auClavier);
      voile.remove();
      resoudre(reponse);
    }};
    const auClavier = (ev) => {{
      if (ev.key === "Escape") fermer(false);
      if (ev.key === "Enter") fermer(true);
    }};
    voile.addEventListener("click", (ev) => {{
      if (ev.target === voile || ev.target.hasAttribute("data-non")) fermer(false);
      if (ev.target.hasAttribute("data-oui")) fermer(true);
    }});
    document.addEventListener("keydown", auClavier);
    document.body.appendChild(voile);
    voile.querySelector("[data-oui]").focus();
  }});
}}

function setVue(v) {{
  const plateau = v !== "list";
  $("board").hidden = !plateau;
  $("listwrap").hidden = plateau;
  $("vboard").classList.toggle("on", plateau);
  $("vlist").classList.toggle("on", !plateau);
  try {{ localStorage.setItem("cvgen-vue", plateau ? "board" : "list"); }} catch (e) {{ }}
}}
$("vboard").onclick = () => setVue("board");
$("vlist").onclick = () => setVue("list");

function render() {{
  renderBoard();
  const hide = $("hide").checked;
  const shown = DATA.filter((e) => !hide || !CLOTUREES.has(e.stage)).sort(SORTERS[SORT]);
  $("list").innerHTML = shown.length ? shown.map(card).join("")
    : `<div class="panel empty"><b>Aucun CV genere</b>Colle une offre dans l'onglet Nouvelle offre.</div>`;
  sync();
}}

const picked = () => [...document.querySelectorAll(".pick:checked")]
  .map((c) => c.closest(".card").dataset.key);

function sync() {{
  const n = picked().length;
  $("applied").disabled = $("rejected").disabled = n === 0;
  $("applied").textContent = n ? `Marquer postulee (${{n}})` : "Marquer postulee";
  $("rejected").textContent = n ? `Marquer refusee (${{n}})` : "Marquer refusee";
}}

async function moveTo(keys, stage) {{
  if (!keys.length || !SLABEL[stage]) return;
  const r = await fetch("/review/stage", {{
    method: "POST",
    headers: {{ "Content-Type": "application/json", "X-CVGEN-Token": TOKEN }},
    body: JSON.stringify({{ keys, stage }}),
  }});
  if (!r.ok) {{ toast("echec " + r.status); return; }}
  keys.forEach((k) => {{ const e = DATA.find((x) => x.key === k); if (e) e.stage = stage; }});
  render(); poll();
  toast(keys.length > 1 ? `${{keys.length}} cartes vers ${{SLABEL[stage]}}`
                        : `deplacee vers ${{SLABEL[stage]}}`);
}}

document.addEventListener("change", (ev) => {{
  if (ev.target.classList.contains("pick")) sync();
  if (ev.target.id === "hide") render();
  if (ev.target.dataset && ev.target.dataset.move) {{
    moveTo([ev.target.dataset.move], ev.target.value);
  }}
}});
async function scoutPost(action, body) {{
  return fetch("/api/scout/" + action, {{
    method: "POST",
    headers: {{ "Content-Type": "application/json", "X-CVGEN-Token": TOKEN }},
    body: JSON.stringify(body),
  }});
}}

document.addEventListener("click", async (ev) => {{
  const t = ev.target;
  const rejeter = t.closest("[data-rejeter]");
  if (rejeter) {{
    const e = DATA.find((x) => x.key === rejeter.dataset.rejeter);
    const ok = await confirmer(
      "Marquer comme refusee ?",
      `<b>${{esc((e && e.company) || "Cette candidature")}}</b> quittera le tableau. ` +
      "Tu pourras la retrouver dans la liste detaillee.",
      "Marquer refusee");
    if (ok) await moveTo([rejeter.dataset.rejeter], "refusee");
    return;
  }}
  if (t.id === "voirrefus") {{
    setVue("list");
    $("hide").checked = false;
    SORT = "date"; render();
    return;
  }}
  const rediger = t.closest("[data-rediger]");
  if (rediger) {{
    const e = DATA.find((x) => x.key === rediger.dataset.rediger);
    if (!e || !e.offer_url) {{
      toast("pas de lien d'offre : colle le texte dans « Nouvelle offre »");
      return;
    }}
    rediger.disabled = true;
    const r = await scoutPost("add-url", {{ url: e.offer_url }});
    const d = await r.json().catch(() => ({{}}));
    toast(r.ok ? "offre relue, lance la generation depuis la veille"
               : (d.error || "echec " + r.status));
    rediger.disabled = false;
    if (r.ok) document.querySelector('nav button[data-tab="veille"]').click();
    return;
  }}
  if (t.dataset.aller) {{
    document.querySelector(`nav button[data-tab="${{t.dataset.aller}}"]`).click();
    return;
  }}
  if (t.dataset.pdf) window.open(api("/review/file?key=" + encodeURIComponent(t.dataset.pdf)), "_blank");
  if (t.dataset.open) window.open(t.dataset.open, "_blank", "noopener");
  if (t.dataset.copy) {{
    const e = DATA.find((x) => x.key === t.dataset.copy);
    if (e) {{ await navigator.clipboard.writeText(e.cover_letter); toast("lettre copiee"); }}
  }}
  if (t.dataset.gen) {{
    t.disabled = true; t.textContent = "recuperation...";
    const r = await scoutPost("generate", {{ id: t.dataset.gen }});
    const d = await r.json().catch(() => ({{}}));
    if (r.ok) {{
      toast("offre " + d.queued + " ajoutee a la file");
      loadOffers(); poll();
      document.querySelector('nav button[data-tab="file"]').click();
    }} else {{
      toast("echec : " + (d.error || r.status));
      t.disabled = false; t.textContent = "Generer le CV";
    }}
  }}
  if (t.dataset.skip) {{
    await scoutPost("ignore", {{ ids: [t.dataset.skip] }});
    loadOffers(); toast("offre ignoree");
  }}
}});
document.querySelectorAll(".sortby").forEach((b) => {{
  b.onclick = () => {{
    document.querySelectorAll(".sortby").forEach((x) => x.classList.remove("on"));
    b.classList.add("on");
    SORT = b.dataset.sort;
    render();
  }};
}});
$("all").onclick = () => {{ document.querySelectorAll(".pick").forEach((c) => c.checked = true); sync(); }};
$("none").onclick = () => {{ document.querySelectorAll(".pick").forEach((c) => c.checked = false); sync(); }};
$("applied").onclick = () => moveTo(picked(), "postulee");
$("rejected").onclick = () => moveTo(picked(), "refusee");

/* ------------------------------------------------------------ configuration */
const yn = (b, t, f) => b ? `<span class="dot ok"></span>${{t}}` : `<span class="dot ko"></span>${{f}}`;
$("conf").innerHTML = [
  ["Moteur", `${{esc(HEALTH.moteur)}} &middot; modele ${{esc(HEALTH.modele)}}`],
  ["Authentification", yn(HEALTH.auth, "token present", "absent, voir .env")],
  ["Profil", yn(HEALTH.profil, "profile/profile.json", "introuvable")],
  ["Corpus", `${{HEALTH.corpus_ko}} Ko &middot; ${{HEALTH.sources}} CV sources`],
  ["Mail", HEALTH.mail ? `<span class="dot ok"></span>vers ${{esc(HEALTH.mail_to)}}`
    : `<span class="dot ko"></span>non configure`],
  ["Vault Obsidian", HEALTH.vault ? esc(HEALTH.vault) : "desactive"],
  ["Serveur", `127.0.0.1:${{HEALTH.port}}`],
].map(([k, v]) => `<dt>${{k}}</dt><dd>${{v}}</dd>`).join("");
/* Le token ouvre la generation et la lecture de tous les CV. Il reste masque par
   defaut : cet onglet finit ouvert pendant un partage d'ecran ou une capture. */
let TOK_VU = false;
const masque = () => "\\u2022".repeat(Math.min(TOKEN.length, 32));
$("tok").textContent = masque();
$("showtok").onclick = () => {{
  TOK_VU = !TOK_VU;
  $("tok").textContent = TOK_VU ? TOKEN : masque();
  $("tok").classList.toggle("secret", !TOK_VU);
  $("showtok").textContent = TOK_VU ? "Masquer" : "Afficher";
}};
$("extpath").textContent = "extension\\\\ (dossier du projet)";
$("copytok").onclick = async () => {{
  await navigator.clipboard.writeText(TOKEN); toast("token copie");
}};

/* ---------------------------------------------- repli depuis l'extension */
/* L'extension refuse de lire les sites qui interdisent aux plugins de copier leurs
   pages. Elle ouvre alors cet onglet avec le lien deja rempli : il ne reste que le
   collage du texte, que l'utilisateur fait lui-meme. */
(function () {{
  const q = new URLSearchParams(location.search);
  const host = q.get("blocked");
  const offer = q.get("offer");
  if (!host && !offer) return;
  if (host) {{
    $("blockedhost").textContent = host;
    $("blocked").style.display = "";
  }}
  if (offer) $("url").value = offer;
  document.querySelector('nav button[data-tab="capture"]').click();
  $("text").focus();
  // On retire les parametres de l'URL : un rafraichissement ne doit pas rejouer
  // la banniere, et le token seul suffit a rester authentifie.
  history.replaceState(null, "", location.pathname + "?token=" + encodeURIComponent(TOKEN));
}})();

try {{ setVue(localStorage.getItem("cvgen-vue") || "board"); }} catch (e) {{ setVue("board"); }}

render();
loadOffers();
poll();
setInterval(poll, 2000);
</script>
</body>
</html>
"""


def page(entries: list[Entry], token: str, health: dict | None = None) -> str:
    data = json.dumps([e.as_dict() for e in entries], ensure_ascii=False)
    # json.dumps sert d'echappement : le contenu vient du modele, il ne doit pas
    # pouvoir fermer la balise script ni injecter du HTML.
    data = data.replace("</", "<\\/")
    payload = json.dumps(health or {}, ensure_ascii=False).replace("</", "<\\/")
    return PAGE.format(token=json.dumps(token), data=data, health=payload)


def unauthorized_page(port: int) -> str:
    return (
        "<!doctype html><meta charset='utf-8'><title>cvgen</title>"
        "<style>body{font:15px/1.6 system-ui;margin:70px auto;max-width:560px;padding:0 22px}"
        "code{background:#eee;padding:2px 7px;border-radius:4px}</style>"
        "<h2>Token manquant</h2>"
        "<p>Lance le tableau de bord avec le raccourci <code>cvgen.bat</code>, "
        "ou avec la commande :</p>"
        "<p><code>python -m cvgen review</code></p>"
        "<p>Elle place le token dans l'URL. Tu peux aussi le recuperer avec "
        f"<code>python -m cvgen token</code> et l'ajouter a "
        f"<code>http://127.0.0.1:{html.escape(str(port))}/?token=...</code></p>"
    )
