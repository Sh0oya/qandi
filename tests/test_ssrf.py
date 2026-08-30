"""La veille ne doit pas devenir un navigateur pour le reseau interne.

Un audit a qualifie POST /api/veille/ajouter de « defaut le plus grave du depot » :
SSRF complete et REFLECHIE — le corps de la page lue revenait au client. Ces tests
sont la piece qui empeche le retour en arriere.

Ils sont deliberement exhaustifs sur les adresses : une regle de securite qu'on ne
peut pas epuiser n'en est pas une.
"""
import sys
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class Adresses(unittest.TestCase):
    """La partie pure : aucun DNS, aucune socket, donc epuisable."""

    def test_tout_ce_qui_n_est_pas_public_est_refuse(self):
        from cvgen.core.adresse import adresse_publique

        interdites = [
            ("127.0.0.1", "boucle locale"),
            ("127.1.2.3", "boucle locale, autre forme"),
            ("::1", "boucle locale IPv6"),
            ("169.254.169.254", "metadonnees d'instance — le vrai but d'une SSRF"),
            ("169.254.1.1", "lien-local"),
            ("10.0.0.1", "prive 10/8"),
            ("172.16.0.1", "prive 172.16/12"),
            ("192.168.1.1", "prive 192.168/16"),
            ("fc00::1", "prive IPv6"),
            ("fe80::1", "lien-local IPv6"),
            ("0.0.0.0", "non specifiee"),
            ("::", "non specifiee IPv6"),
            ("224.0.0.1", "multicast"),
            ("240.0.0.1", "reservee"),
            ("100.64.0.1", "CGNAT — is_private ne le couvre pas"),
            ("100.127.255.255", "CGNAT, borne haute"),
            ("::ffff:127.0.0.1", "IPv4 encapsulee : l'enveloppe ne doit pas tromper"),
            ("::ffff:169.254.169.254", "metadonnees, encapsulees"),
            ("pas-une-ip", "illisible : on refuse ce qu'on ne sait pas classer"),
            ("", "vide"),
        ]
        for brut, pourquoi in interdites:
            with self.subTest(adresse=brut, pourquoi=pourquoi):
                self.assertFalse(adresse_publique(brut), pourquoi)

    def test_le_web_public_reste_joignable(self):
        from cvgen.core.adresse import adresse_publique

        for brut in ("93.184.216.34", "8.8.8.8", "2606:2800:220:1:248:1893:25c8:1946",
                     "100.63.255.255", "100.128.0.0"):
            with self.subTest(adresse=brut):
                self.assertTrue(adresse_publique(brut))

    def test_le_scheme_est_insensible_a_la_casse(self):
        from cvgen.core.adresse import scheme_permis

        for bon in ("http", "https", "HTTP", "HttpS"):
            self.assertTrue(scheme_permis(bon), bon)
        # ftp etait accepte par l'opener par defaut d'urllib SUR UNE REDIRECTION,
        # et le gestionnaire FTP est embarque avec.
        for mauvais in ("ftp", "file", "gopher", "data", "javascript", "", None):
            self.assertFalse(scheme_permis(mauvais), str(mauvais))


class Puits(unittest.TestCase):
    """Le seul point ou une URL de l'exterieur devient une requete sortante."""

    PUBLIQUE = [(2, 1, 6, "", ("93.184.216.34", 443))]

    def _sans_dns(self, hotes_publics=("exemple-public.test",)):
        """Les hotes en .test ne resolvent pas — c'est fait pour. On rend donc une
        adresse publique pour eux, et on laisse le vrai resolveur pour le reste,
        afin que le garde d'adresse continue de faire son travail sur les sauts."""
        from cvgen.app import watch

        vrai = watch.socket.getaddrinfo

        def faux(hote, port, *a, **k):
            if hote in hotes_publics:
                return self.PUBLIQUE
            return vrai(hote, port, *a, **k)

        watch.socket.getaddrinfo = faux
        self.addCleanup(lambda: setattr(watch.socket, "getaddrinfo", vrai))

    def test_les_adresses_internes_sont_refusees_a_l_entree(self):
        from cvgen.app.watch import ScoutError, from_url

        for url in ("http://127.0.0.1:8766/reglages",
                    "http://169.254.169.254/latest/meta-data/",
                    "http://[::1]:8766/",
                    "http://10.0.0.1/admin",
                    "http://localhost:8766/",
                    "HTTP://127.0.0.1/",            # la casse ne sauve pas
                    "http://[::ffff:127.0.0.1]/"):
            with self.subTest(url=url):
                with self.assertRaises(ScoutError) as ctx:
                    from_url(url)
                self.assertIn("web public", str(ctx.exception))

    def test_le_message_de_refus_ne_dit_pas_ce_qu_il_a_trouve(self):
        """Un message qui distinguerait « connexion refusee » de « hote inconnu »
        serait un scanner de ports rendu au client."""
        from cvgen.app.watch import ScoutError, from_url

        with self.assertRaises(ScoutError) as ctx:
            from_url("http://10.0.0.1/admin")
        motif = str(ctx.exception)
        for fuite in ("10.0.0.1", "refused", "refuse", "timed out", "unknown", "Errno"):
            self.assertNotIn(fuite, motif)

    def test_une_redirection_vers_une_adresse_interne_est_refusee(self):
        """LE TROU PRINCIPAL. urlopen suivait jusqu'a dix redirections tout seul, et
        aucune validation d'entree n'etait rejouee sur les sauts 2 a 10 : une page
        parfaitement publique n'avait qu'a repondre « Location: 169.254.169.254 »."""
        from cvgen.app import watch

        self._sans_dns()

        appels = []

        class FauxOuvreur:
            def open(self, request, timeout=None):
                appels.append(request.full_url)
                raise urllib.error.HTTPError(
                    request.full_url, 302, "Found",
                    {"Location": "http://169.254.169.254/latest/meta-data/"}, None)

        vrai = watch.urllib.request.build_opener
        watch.urllib.request.build_opener = lambda *a, **k: FauxOuvreur()
        try:
            with self.assertRaises(watch.ScoutError) as ctx:
                watch._get("https://exemple-public.test/offre")
        finally:
            watch.urllib.request.build_opener = vrai

        self.assertIn("web public", str(ctx.exception))
        self.assertEqual(len(appels), 1, "le second saut ne doit jamais partir")

    def test_une_boucle_de_redirections_s_arrete(self):
        from cvgen.app import watch

        self._sans_dns()

        class FauxOuvreur:
            def open(self, request, timeout=None):
                raise urllib.error.HTTPError(
                    request.full_url, 302, "Found",
                    {"Location": "https://exemple-public.test/offre"}, None)

        vrai = watch.urllib.request.build_opener
        watch.urllib.request.build_opener = lambda *a, **k: FauxOuvreur()
        try:
            with self.assertRaises(watch.ScoutError) as ctx:
                watch._get("https://exemple-public.test/offre")
        finally:
            watch.urllib.request.build_opener = vrai
        self.assertIn("rond", str(ctx.exception))

    def test_une_page_enorme_est_refusee_au_lieu_d_etre_avalee(self):
        from cvgen.app import watch

        self._sans_dns()

        class FauxCorps:
            def read(self, n=-1):
                return b"x" * n if n and n > 0 else b"x" * (watch.MAX_OCTETS * 2)
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        class FauxOuvreur:
            def open(self, request, timeout=None):
                return FauxCorps()

        vrai = watch.urllib.request.build_opener
        watch.urllib.request.build_opener = lambda *a, **k: FauxOuvreur()
        try:
            with self.assertRaises(watch.ScoutError) as ctx:
                watch._get("https://exemple-public.test/offre")
        finally:
            watch.urllib.request.build_opener = vrai
        self.assertIn("lourde", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
