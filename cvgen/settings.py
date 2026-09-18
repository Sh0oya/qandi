"""Configuration centralisee. Tout se lit dans .env a la racine du projet."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent

# LES CHEMINS DE DONNEES NE SONT PLUS DES CONSTANTES, ET C'EST LE POINT.
# `PROFILE_JSON`, `CORPUS_TXT`, `SOURCES_DIR` et `OUT_DIR` vivaient ici, derives
# de `__file__` : le repertoire d'installation faisait office de frontiere de
# locataire. Avec un seul utilisateur ca marche ; avec deux, B lit le profil de
# A. Ils sont dans `cvgen/app/espace.py`, ou ils sont des FONCTIONS qui exigent
# de savoir de qui on parle — et qui levent quand on ne le sait pas.

load_dotenv(ROOT / ".env")


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


@dataclass
class Config:
    engine: str
    model: str
    port: int
    # Le cookie de session part en `secure` des que le serveur est derriere
    # HTTPS. Un reglage explicite plutot qu'une deduction : en local le serveur
    # est en clair, et un cookie `secure` n'y serait jamais renvoye — donc
    # personne ne pourrait entrer, sans aucun message.
    https: bool
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    # PAS DE DESTINATAIRE ICI. `MAIL_TO` etait l'adresse globale du .env, et
    # chaque CV de chaque compte y partait : le destinataire est le courriel
    # du profil de la personne, lu au moment de l'envoi (`app/generate.py`).
    mail_enabled: bool
    api_key: str
    oauth_token: str
    vault: str

    # Le plafond mensuel de CV par compte. Le cout de Qandi est lineaire en
    # usage : chaque generation est un appel modele paye, et un seul compte non
    # plafonne annule la marge de quinze abonnes. 30 CV = 4 a 12 EUR de modele
    # pour 19-29 EUR de prix. Un reglage, pas un secret : il a une valeur dans
    # .env.example. Zero ou negatif ne veut rien dire ; `doctor` le signale.
    generations_par_mois: int

    # --- Supabase : la base multi-locataire ---
    supabase_url: str
    # La cle ANONYME, celle que porte le navigateur. Elle n'ouvre rien toute
    # seule : c'est le RLS qui decide, a partir du JWT de la personne.
    supabase_cle: str
    # La cle de SERVICE. Elle porte BYPASSRLS : elle voit tout, et FORCE ROW
    # LEVEL SECURITY ne l'arrete pas. Elle ne sert qu'a la reprise des donnees et
    # a l'administration, jamais a servir une requete d'utilisateur.
    supabase_cle_service: str

    # L'ADRESSE PUBLIQUE DE QANDI, celle que portent les liens des courriels
    # (confirmation d'inscription, mot de passe oublie, changement d'adresse).
    # Supabase renvoie la personne vers cette adresse : sans elle, aucun lien
    # de courriel ne peut aboutir sur une page de Qandi. En local, le serveur
    # lui-meme ; en ligne, `QANDI_URL=https://…` — la meme valeur que « Site
    # URL » dans le tableau de bord Supabase, et dans ses « Redirect URLs ».
    url_publique: str
    # L'adresse a laquelle ecrire quand on est bloque. Vide : le pied de page
    # ne montre pas de lien de contact, et les mentions le disent en creux.
    contact: str
    # L'EXPLOITANT, PAS L'ABONNE. Reglages parlait au developpeur : « applique
    # supabase/004_sessions.sql » s'affichait a quiconque ouvrait la page sur
    # un serveur en repli memoire. Cette phrase ne sert qu'a celui qui tient
    # le serveur ; `QANDI_EXPLOITANT=1` la fait apparaitre, et `doctor` la dit
    # de toute facon. Faux par defaut : un abonne ne peut rien en faire.
    exploitant: bool

    @property
    def supabase_prete(self) -> bool:
        return bool(self.supabase_url and self.supabase_cle)

    @property
    def mail_ready(self) -> bool:
        return bool(self.smtp_user and self.smtp_password)

    @property
    def mail_missing(self) -> str:
        absent = [
            name for name, value in (
                ("SMTP_USER", self.smtp_user),
                ("SMTP_APP_PASSWORD", self.smtp_password),
            ) if not value
        ]
        return ", ".join(absent)


def load_config() -> Config:
    port = _int("CVGEN_PORT", 8765)
    return Config(
        engine=os.getenv("CVGEN_ENGINE", "cli").strip().lower(),
        model=os.getenv("CVGEN_MODEL", "sonnet").strip(),
        port=port,
        url_publique=(os.getenv("QANDI_URL", "").strip().rstrip("/")
                      or f"http://127.0.0.1:{port}"),
        contact=os.getenv("QANDI_CONTACT", "").strip(),
        exploitant=os.getenv("QANDI_EXPLOITANT", "0").strip() in ("1", "true", "yes", "oui"),
        https=os.getenv("QANDI_HTTPS", "0").strip() in ("1", "true", "yes", "oui"),
        smtp_host=os.getenv("SMTP_HOST", "smtp.gmail.com").strip(),
        smtp_port=_int("SMTP_PORT", 587),
        smtp_user=os.getenv("SMTP_USER", "").strip(),
        smtp_password=os.getenv("SMTP_APP_PASSWORD", "").replace(" ", "").strip(),
        mail_enabled=os.getenv("CVGEN_MAIL", "1").strip() not in ("0", "false", "no"),
        api_key=os.getenv("ANTHROPIC_API_KEY", "").strip(),
        oauth_token=os.getenv("CLAUDE_CODE_OAUTH_TOKEN", "").strip(),
        vault=os.getenv("OBSIDIAN_VAULT", "").strip().strip('"'),
        generations_par_mois=_int("QANDI_GENERATIONS_PAR_MOIS", 30),
        supabase_url=os.getenv("SUPABASE_URL", "").strip().rstrip("/"),
        supabase_cle=os.getenv("SUPABASE_ANON_KEY", "").strip(),
        supabase_cle_service=os.getenv("SUPABASE_SERVICE_KEY", "").strip(),
    )
