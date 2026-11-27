"""Socle des cas d'usage : interface commune, contexte, registre et garde-fous.

Un « cas d'usage » sait créer un objet sur le CTM (`create`), vérifier qu'il est toujours
présent et fonctionnel (`verify`), et le supprimer (`cleanup`). Ce fichier définit le contrat
exact que chaque cas d'usage doit respecter (CLAUDE.md §4), ainsi que :
- `CheckResult` : résultat d'un contrôle de vérification ;
- `Context` : tout ce dont un cas d'usage a besoin pour travailler ;
- un registre `USECASE_REGISTRY` + le décorateur `@register` + `get_usecase_class()` ;
- la constante `TEST_PREFIX` et le garde-fou `ensure_test_prefix()`.

Utilisé par : les cas d'usage concrets (user.py, key.py…) et le runner.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel

from ctmqualif.ctm.client import CTMClient
from ctmqualif.errors import UseCaseError
from ctmqualif.models import LabConfig, Secrets

# SÉCURITÉ : tout objet de test porte ce préfixe. Le cleanup refuse de supprimer un objet
# qui ne l'a pas (double vérification). C'est un garde-fou central (CLAUDE.md §10).
TEST_PREFIX = "qualif-"


@dataclass
class CheckResult:
    """Résultat d'un contrôle unitaire de vérification.

    Un contrôle en échec N'EST PAS une exception : c'est un CheckResult(ok=False).
    Cela permet au runner de continuer et de tout rapporter (CLAUDE.md §4).

    Attributs:
        usecase: Type du cas d'usage (ex. "user").
        check: Nom du contrôle (ex. "present", "login", "decrypt_saved_ciphertext").
        ok: True si le contrôle a réussi.
        detail: Message court expliquant le résultat.
        node: Nom logique du nœud sur lequel le contrôle a été fait.
    """

    usecase: str
    check: str
    ok: bool
    detail: str
    node: str


@dataclass
class Context:
    """Contexte d'exécution fourni à chaque cas d'usage.

    Regroupe tout ce dont un cas d'usage a besoin, pour qu'il n'aille jamais chercher
    une dépendance globale lui-même (CLAUDE.md §4).

    Attributs:
        ctm: Client API du nœud courant.
        node_name: Nom logique du nœud courant (repris dans les CheckResult).
        lab: Configuration du lab.
        secrets: Secrets chargés depuis l'environnement.
        run_dir: Dossier du run courant (sous runs/).
        step: Étape en cours (ex. "baseline", "post-upgrade").
    """

    ctm: CTMClient
    node_name: str
    lab: LabConfig
    secrets: Secrets
    run_dir: Path
    step: str


class UseCase(ABC):
    """Contrat commun à tous les cas d'usage.

    Chaque cas d'usage concret hérite de cette classe, définit `type` et `Params`, et
    implémente `create`, `verify` et `cleanup`. Voir user.py pour un exemple complet.

    Attributs de classe:
        type: Identifiant utilisé dans le YAML (ex. "user").
        Params: Modèle pydantic des paramètres (validé au chargement du scénario).
    """

    # Déclarations de classe : chaque sous-classe DOIT les redéfinir.
    type: ClassVar[str]
    Params: ClassVar[type[BaseModel]]

    def __init__(self, params: BaseModel, ctx: Context) -> None:
        """Mémorise les paramètres (déjà validés) et le contexte d'exécution.

        Args:
            params: Instance validée du modèle `Params` de ce cas d'usage.
            ctx: Contexte d'exécution (client CTM, secrets, nœud courant…).
        """
        self.params = params
        self.ctx = ctx

    @abstractmethod
    def create(self) -> dict[str, Any]:
        """Crée l'objet sur le CTM.

        Returns:
            Le minimum nécessaire à verify() (ids, ciphertext…). Ne renvoie JAMAIS de
            secret (mot de passe, token, matériel de clé).

        Raises:
            UseCaseError: Si la création est impossible (ex. objet déjà existant).
        """

    @abstractmethod
    def verify(self, saved: dict[str, Any]) -> list[CheckResult]:
        """Vérifie que l'objet est présent ET fonctionnel.

        Un contrôle KO renvoie un CheckResult(ok=False) : on ne lève PAS d'exception
        pour un contrôle en échec.

        Args:
            saved: Données renvoyées par create() et relues depuis state.json.

        Returns:
            La liste des résultats de contrôle.
        """

    @abstractmethod
    def cleanup(self, saved: dict[str, Any]) -> None:
        """Supprime l'objet créé par create().

        Ne doit toucher qu'aux objets préfixés `qualif-`.

        Args:
            saved: Données renvoyées par create() et relues depuis state.json.
        """


# Registre des cas d'usage : un simple dictionnaire type → classe, alimenté par @register.
USECASE_REGISTRY: dict[str, type[UseCase]] = {}


def register(cls: type[UseCase]) -> type[UseCase]:
    """Décorateur qui enregistre une classe de cas d'usage dans le registre.

    Le type doit être défini et unique. Un doublon est une erreur de programmation
    (deux cas d'usage avec le même `type`).

    Args:
        cls: La classe de cas d'usage à enregistrer.

    Returns:
        La classe, inchangée (pour pouvoir chaîner le décorateur).

    Raises:
        ValueError: Si `type` est absent ou déjà enregistré.
    """
    usecase_type = getattr(cls, "type", None)
    # Un cas d'usage sans `type` ne peut pas être référencé depuis un scénario.
    if not usecase_type:
        raise ValueError(f"La classe {cls.__name__} doit définir un attribut 'type'.")
    # On interdit deux classes avec le même type (collision silencieuse sinon).
    if usecase_type in USECASE_REGISTRY:
        raise ValueError(f"Le type de cas d'usage '{usecase_type}' est déjà enregistré.")
    USECASE_REGISTRY[usecase_type] = cls
    return cls


def get_usecase_class(usecase_type: str) -> type[UseCase]:
    """Renvoie la classe de cas d'usage correspondant à un type.

    Args:
        usecase_type: Identifiant du type (ex. "user").

    Returns:
        La classe de cas d'usage correspondante.

    Raises:
        KeyError: Si le type n'est pas enregistré (le message d'aide est produit par l'appelant).
    """
    return USECASE_REGISTRY[usecase_type]


def ensure_test_prefix(name: str) -> str:
    """Vérifie qu'un nom porte le préfixe de test `qualif-`, sinon lève une erreur.

    Garde-fou utilisé avant toute suppression (CLAUDE.md §10) : on ne supprime jamais
    un objet qui ne porte pas clairement la marque de la qualification.

    Args:
        name: Nom de l'objet à contrôler.

    Returns:
        Le nom inchangé s'il est valide.

    Raises:
        UseCaseError: Si le nom ne commence pas par `qualif-`.
    """
    if not name.startswith(TEST_PREFIX):
        raise UseCaseError(
            f"Refus d'agir sur '{name}' : un objet de test doit porter le préfixe "
            f"'{TEST_PREFIX}' (garde-fou de sécurité)."
        )
    return name
