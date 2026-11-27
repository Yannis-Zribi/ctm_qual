"""Paquet ctmqualif : qualification automatisée des versions de Thales CipherTrust Manager.

Ce fichier marque simplement le dossier comme un paquet Python. Le code applicatif est
réparti dans les sous-modules (cli, runner, models, ctm, usecases…) décrits dans CLAUDE.md §3.
"""

from __future__ import annotations

# Version du paquet, alignée sur pyproject.toml. Exposée pour affichage éventuel dans la CLI.
__version__ = "0.1.0"
