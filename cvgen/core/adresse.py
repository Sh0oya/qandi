"""Quelles adresses le serveur a le droit d'aller lire.

PUR : aucune resolution DNS, aucune socket. On decide ici, on agit ailleurs. C'est ce
qui rend la regle epuisable par les tests — et une regle de securite qu'on ne peut pas
epuiser n'en est pas une.

LE DEFAUT QUE CA FERME. La veille lit une page dont le lien vient de l'exterieur. Deux
validations existaient : le lien commence par http(s), et ce n'est pas LinkedIn.
`127.0.0.1`, `[::1]`, `169.254.169.254` (le service de metadonnees d'instance chez tous
les hebergeurs), `10.0.0.0/8` et n'importe quel nom qui resout en prive passaient donc
sans discussion. Le corps de la reponse revenait ensuite au client : de quoi lire les
identifiants de l'instance depuis un navigateur.

CE QUE CE MODULE NE PEUT PAS FERMER. Entre le moment ou l'on verifie une adresse et
celui ou la socket se connecte, le nom peut se resoudre autrement (DNS rebinding).
Fermer cette fenetre-la demande de se connecter a l'IP validee en portant le nom dans
l'en-tete Host, ce qui casse la verification du certificat en https. C'est un compromis
assume, ecrit ici pour qu'il ne soit pas redecouvert comme un oubli.
"""
from __future__ import annotations

import ipaddress

# Les schemes qu'on accepte, a l'aller COMME sur chaque redirection. L'opener par
# defaut d'urllib accepte aussi `ftp` sur un saut, et embarque le gestionnaire qui va
# avec : une page pouvait donc rediriger vers un FTP interne.
SCHEMES = ("http", "https")

# 100.64.0.0/10, l'espace partage des operateurs (RFC 6598). `is_private` ne le couvre
# pas, et c'est exactement le reseau interne d'un hebergeur mutualise.
_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def adresse_publique(brut: str) -> bool:
    """Vrai si cette adresse IP peut etre atteinte depuis l'exterieur.

    Tout ce qui n'est pas manifestement public est refuse : c'est la seule facon de
    ne pas avoir a enumerer les plages dangereuses, dont la liste s'allonge a chaque
    RFC. Une adresse qu'on ne sait pas classer est traitee comme dangereuse.
    """
    try:
        ip = ipaddress.ip_address(brut)
    except ValueError:
        return False

    # Une IPv6 qui encapsule une IPv4 (::ffff:127.0.0.1, ::ffff:169.254.169.254) doit
    # etre jugee sur l'adresse qu'elle transporte, pas sur son enveloppe.
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif getattr(ip, "sixtofour", None) is not None:
            ip = ip.sixtofour

    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT:
        return False

    return not (
        ip.is_private            # 10/8, 172.16/12, 192.168/16, fc00::/7
        or ip.is_loopback        # 127/8, ::1
        or ip.is_link_local      # 169.254/16 — les metadonnees d'instance
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified     # 0.0.0.0, ::
    )


def scheme_permis(scheme: str) -> bool:
    """Insensible a la casse : « HTTP://... » est une URL http parfaitement valide,
    et le test par prefixe de chaine qui existait avant la laissait passer."""
    return (scheme or "").lower() in SCHEMES
