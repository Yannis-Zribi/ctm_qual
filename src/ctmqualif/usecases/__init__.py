"""Sous-paquet des cas d'usage.

Ce fichier importe EXPLICITEMENT chaque module de cas d'usage (CLAUDE.md §4/§7 : pas de
découverte automatique magique). Importer un module exécute son décorateur `@register`,
ce qui peuple `USECASE_REGISTRY`. Ajouter un nouveau cas d'usage = créer son fichier et
ajouter une ligne d'import ici (sans jamais toucher au runner).

Il réexporte aussi les objets du socle utilisés ailleurs (registre, base…), pour que les
autres modules puissent faire `from ctmqualif.usecases import get_usecase_class`.
"""

from __future__ import annotations

# Import explicite de chaque cas d'usage concret : c'est ce qui les enregistre.
from ctmqualif.usecases import key, user  # noqa: F401  (import pour effet de bord : @register)

# Socle commun (interface, registre, contexte, garde-fous).
from ctmqualif.usecases.base import (
    TEST_PREFIX,
    USECASE_REGISTRY,
    CheckResult,
    Context,
    UseCase,
    ensure_test_prefix,
    get_usecase_class,
    register,
)

__all__ = [
    "TEST_PREFIX",
    "USECASE_REGISTRY",
    "CheckResult",
    "Context",
    "UseCase",
    "ensure_test_prefix",
    "get_usecase_class",
    "register",
]
