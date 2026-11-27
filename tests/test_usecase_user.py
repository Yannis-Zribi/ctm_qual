"""Tests du cas d'usage « user » : create, verify OK/KO, objet existant, cleanup.

Le client CTM est remplacé par un mock : on teste la LOGIQUE du cas d'usage, pas l'API.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ctmqualif.errors import UseCaseError
from ctmqualif.models import LabConfig, Secrets
from ctmqualif.usecases.base import Context
from ctmqualif.usecases.user import UserParams, UserUseCase


def _context(ctm: MagicMock, tmp_path: Path) -> Context:
    """Construit un Context de test autour d'un client mocké.

    Args:
        ctm: Client CTM mocké.
        tmp_path: Dossier temporaire servant de run_dir.

    Returns:
        Un Context utilisable par un cas d'usage.
    """
    secrets = Secrets(ctm_admin_password="admin", qualif_test_user_password="userpw")
    return Context(
        ctm=ctm,
        node_name="ctm-q1",
        lab=LabConfig(),
        secrets=secrets,
        run_dir=tmp_path,
        step="test",
    )


def test_create_ok(tmp_path: Path) -> None:
    """create() crée l'utilisateur, l'ajoute au groupe, et renvoie id + nom (sans secret)."""
    ctm = MagicMock()
    ctm.list_users.return_value = []  # aucun utilisateur existant du même nom
    ctm.create_user.return_value = {"id": "u1"}

    usecase = UserUseCase(
        UserParams(username="qualif-alice", groups=["Key Users"]), _context(ctm, tmp_path)
    )
    saved = usecase.create()

    # L'utilisateur est créé avec le mot de passe de test et ajouté au groupe demandé.
    ctm.create_user.assert_called_once_with(username="qualif-alice", password="userpw")
    ctm.add_user_to_group.assert_called_once_with(group="Key Users", user_id="u1")
    assert saved == {"user_id": "u1", "username": "qualif-alice"}


def test_create_objet_existant(tmp_path: Path) -> None:
    """create() refuse de réutiliser un utilisateur déjà présent."""
    ctm = MagicMock()
    ctm.list_users.return_value = [{"username": "qualif-alice"}]
    usecase = UserUseCase(UserParams(username="qualif-alice"), _context(ctm, tmp_path))
    with pytest.raises(UseCaseError):
        usecase.create()


def test_verify_ok(tmp_path: Path) -> None:
    """verify() renvoie 3 contrôles OK quand tout est conforme."""
    ctm = MagicMock()
    ctm.get_user.return_value = {"username": "qualif-alice"}
    ctm.list_user_groups.return_value = [{"name": "Key Users"}]
    ctm.check_credentials.return_value = True

    usecase = UserUseCase(
        UserParams(username="qualif-alice", groups=["Key Users"]), _context(ctm, tmp_path)
    )
    results = usecase.verify({"user_id": "u1", "username": "qualif-alice"})

    # Les trois contrôles (present, groups, login) doivent être OK.
    assert {r.check: r.ok for r in results} == {"present": True, "groups": True, "login": True}


def test_verify_ko(tmp_path: Path) -> None:
    """verify() signale les contrôles KO : utilisateur renommé, groupe manquant, login refusé."""
    ctm = MagicMock()
    ctm.get_user.return_value = {"username": "autre"}  # nom différent => present KO
    ctm.list_user_groups.return_value = []  # groupe manquant => groups KO
    ctm.check_credentials.return_value = False  # login KO

    usecase = UserUseCase(
        UserParams(username="qualif-alice", groups=["Key Users"]), _context(ctm, tmp_path)
    )
    results = usecase.verify({"user_id": "u1", "username": "qualif-alice"})

    assert {r.check: r.ok for r in results} == {"present": False, "groups": False, "login": False}


def test_cleanup_avec_prefixe(tmp_path: Path) -> None:
    """cleanup() supprime l'utilisateur quand le nom porte le préfixe de test."""
    ctm = MagicMock()
    usecase = UserUseCase(UserParams(username="qualif-alice"), _context(ctm, tmp_path))
    usecase.cleanup({"user_id": "u1", "username": "qualif-alice"})
    ctm.delete_user.assert_called_once_with("u1")


def test_cleanup_sans_prefixe(tmp_path: Path) -> None:
    """cleanup() refuse de supprimer un objet sans le préfixe de test (garde-fou)."""
    ctm = MagicMock()
    usecase = UserUseCase(UserParams(username="qualif-alice"), _context(ctm, tmp_path))
    # Le state pointe (anormalement) un nom sans préfixe : la suppression doit être refusée.
    with pytest.raises(UseCaseError):
        usecase.cleanup({"user_id": "u1", "username": "intrus"})
    ctm.delete_user.assert_not_called()
