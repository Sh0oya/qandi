"""Noyau metier : pur, deterministe, sans entree-sortie.

Regle unique et verifiee par `tests/test_architecture.py` : **rien dans `core/` ne
peut importer `adapters/`, `web/` ou `worker/`**, ni ouvrir un fichier, ni lire une
variable d'environnement, ni faire de reseau.

C'est ce qui rend le metier testable sans base ni disque, executable dans un conteneur,
et surtout reutilisable pour plusieurs utilisateurs : un module qui lit un chemin
derive de `__file__` fait du repertoire d'installation la frontiere de tenant, ce qui
etait exactement le blocage de la version precedente.
"""
