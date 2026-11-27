"""Cas d'usage « user » : création et vérification d'un utilisateur de test.

Ce cas d'usage crée un utilisateur préfixé `qualif-`, l'ajoute à des groupes, puis vérifie
qu'il est toujours présent, membre des bons groupes, et capable de s'authentifier. C'est
l'un des deux cas d'usage de la phase 1 (avec « key »).

Intervient aux étapes seed (create), baseline/post-upgrade (verify) et cleanup.
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ctmqualif.errors import CTMApiError, UseCaseError
from ctmqualif.usecases.base import (
    TEST_PREFIX,
    CheckResult,
    UseCase,
    ensure_test_prefix,
    register,
)

logger = logging.getLogger(__name__)


class UserParams(BaseModel):
    """Paramètres du cas d'usage « user » (validés au chargement du scénario).

    Attributs:
        username: Nom de l'utilisateur, doit commencer par `qualif-`.
        groups: Groupes auxquels ajouter l'utilisateur (liste, vide par défaut).
    """

    model_config = ConfigDict(extra="forbid")

    username: str
    groups: list[str] = Field(default_factory=list)

    @field_validator("username")
    @classmethod
    def _username_has_prefix(cls, value: str) -> str:
        """Impose le préfixe de test sur le nom d'utilisateur.

        Args:
            value: Nom proposé dans le YAML.

        Returns:
            Le nom inchangé s'il est valide.

        Raises:
            ValueError: Si le nom ne commence pas par `qualif-` (devient une erreur de config).
        """
        # On valide dès le chargement pour qu'un nom non conforme soit rejeté avant tout réseau.
        if not value.startswith(TEST_PREFIX):
            raise ValueError(f"le nom d'utilisateur doit commencer par '{TEST_PREFIX}'")
        return value


@register
class UserUseCase(UseCase):
    """Utilisateur de test : création, vérifications (présence, groupes, login), suppression."""

    type = "user"
    Params = UserParams

    def create(self) -> dict[str, Any]:
        """Crée l'utilisateur et l'ajoute à ses groupes.

        Returns:
            {"user_id": ..., "username": ...} — aucune donnée secrète (CLAUDE.md §4/§10).

        Raises:
            UseCaseError: Si un utilisateur du même nom existe déjà.
        """
        params: UserParams = self.params
        username = params.username

        # On refuse de réutiliser silencieusement un objet existant : un seed doit partir
        # d'un état propre. Si l'utilisateur existe, on conseille `qualif cleanup`.
        existing = self.ctx.ctm.list_users(username=username)
        if any(user.get("username") == username for user in existing):
            raise UseCaseError(
                f"L'utilisateur '{username}' existe déjà. Lance 'qualif cleanup' avant un "
                f"nouveau seed, ou supprime-le manuellement."
            )

        # Création de l'utilisateur avec le mot de passe de test (jamais logué).
        password = self.ctx.secrets.qualif_test_user_password
        created = self.ctx.ctm.create_user(username=username, password=password)
        # À VÉRIFIER : champ d'identifiant de l'utilisateur ("id") dans la réponse.
        user_id = created.get("id")
        if not user_id:
            raise UseCaseError(
                f"Création de '{username}' : la réponse du CTM ne contient pas d'identifiant."
            )

        # Ajout à chaque groupe demandé. Un échec ici est une vraie erreur de seed.
        for group in params.groups:
            self.ctx.ctm.add_user_to_group(group=group, user_id=user_id)

        logger.info("Utilisateur '%s' créé (id=%s).", username, user_id)
        return {"user_id": user_id, "username": username}

    def verify(self, saved: dict[str, Any]) -> list[CheckResult]:
        """Vérifie présence, appartenance aux groupes et capacité de connexion.

        Args:
            saved: Données de create() (user_id, username).

        Returns:
            Trois CheckResult : present, groups, login.
        """
        params: UserParams = self.params
        user_id = saved["user_id"]
        username = saved["username"]
        results: list[CheckResult] = []

        # --- Contrôle 1 : présence (GET par id, le nom doit correspondre) ---
        user = self.ctx.ctm.get_user(user_id)
        present_ok = user.get("username") == username
        results.append(
            self._result(
                "present",
                present_ok,
                "utilisateur présent" if present_ok else "utilisateur introuvable ou renommé",
            )
        )

        # --- Contrôle 2 : appartenance à tous les groupes attendus ---
        # On récupère les groupes actuels et on vérifie qu'aucun groupe attendu ne manque.
        current_groups = self._current_group_names(user_id)
        missing = [group for group in params.groups if group not in current_groups]
        groups_ok = not missing
        results.append(
            self._result(
                "groups",
                groups_ok,
                "tous les groupes présents" if groups_ok else f"groupes manquants : {missing}",
            )
        )

        # --- Contrôle 3 : login (l'utilisateur peut s'authentifier avec son mot de passe) ---
        password = self.ctx.secrets.qualif_test_user_password
        login_ok = self.ctx.ctm.check_credentials(username=username, password=password)
        results.append(
            self._result(
                "login",
                login_ok,
                "authentification réussie" if login_ok else "authentification refusée",
            )
        )

        return results

    def cleanup(self, saved: dict[str, Any]) -> None:
        """Supprime l'utilisateur créé (avec contrôle du préfixe).

        Args:
            saved: Données de create() (user_id, username).
        """
        username = saved["username"]
        # Garde-fou : on ne supprime jamais un objet sans le préfixe de test.
        ensure_test_prefix(username)
        try:
            self.ctx.ctm.delete_user(saved["user_id"])
            logger.info("Utilisateur '%s' supprimé.", username)
        except CTMApiError as exc:
            # Un objet déjà absent (404) n'est pas un échec de cleanup : on l'ignore en INFO.
            if exc.status_code == 404:
                logger.info("Utilisateur '%s' déjà absent, rien à supprimer.", username)
            else:
                raise

    def _current_group_names(self, user_id: str) -> set[str]:
        """Renvoie l'ensemble des noms de groupes d'un utilisateur.

        Args:
            user_id: Identifiant de l'utilisateur.

        Returns:
            L'ensemble des noms de groupes actuels.
        """
        # À VÉRIFIER : les groupes sont identifiés par leur champ "name" dans la réponse.
        groups = self.ctx.ctm.list_user_groups(user_id)
        return {group.get("name") for group in groups if group.get("name")}

    def _result(self, check: str, ok: bool, detail: str) -> CheckResult:
        """Fabrique un CheckResult pré-rempli avec le type et le nœud courants.

        Args:
            check: Nom du contrôle.
            ok: Résultat du contrôle.
            detail: Message explicatif.

        Returns:
            Le CheckResult correspondant.
        """
        return CheckResult(
            usecase=self.type,
            check=check,
            ok=ok,
            detail=detail,
            node=self.ctx.node_name,
        )
