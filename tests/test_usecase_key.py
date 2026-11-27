"""Tests du cas d'usage « key » : create, verify OK/KO (déchiffrement), objet existant, cleanup.

Le client CTM est mocké : on teste la logique crypto du cas d'usage, pas l'API réelle.
"""

from __future__ import annotations

import base64
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ctmqualif.errors import UseCaseError
from ctmqualif.models import LabConfig, Secrets
from ctmqualif.usecases.base import Context
from ctmqualif.usecases.key import KNOWN_PLAINTEXT, KeyParams, KeyUseCase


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


def _b64(text: str) -> str:
    """Encode une chaîne en base64 (utilitaire de test).

    Args:
        text: Texte à encoder.

    Returns:
        Le texte encodé en base64.
    """
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def test_create_ok(tmp_path: Path) -> None:
    """create() crée la clé, chiffre le texte de référence et renvoie le bloc crypto."""
    ctm = MagicMock()
    ctm.list_keys.return_value = []
    ctm.create_key.return_value = {"id": "k1"}
    ctm.encrypt.return_value = {"ciphertext": "CT", "tag": "TG"}

    usecase = KeyUseCase(KeyParams(name="qualif-aes256"), _context(ctm, tmp_path))
    saved = usecase.create()

    # On conserve de quoi déchiffrer plus tard, sans aucun secret.
    assert saved["key_id"] == "k1"
    assert saved["crypto"]["ciphertext"] == "CT"
    assert saved["crypto"]["tag"] == "TG"
    ctm.encrypt.assert_called_once()


def test_create_objet_existant(tmp_path: Path) -> None:
    """create() refuse de réutiliser une clé déjà présente."""
    ctm = MagicMock()
    ctm.list_keys.return_value = [{"name": "qualif-aes256"}]
    usecase = KeyUseCase(KeyParams(name="qualif-aes256"), _context(ctm, tmp_path))
    with pytest.raises(UseCaseError):
        usecase.create()


def test_verify_ok(tmp_path: Path) -> None:
    """verify() renvoie present + decrypt_saved_ciphertext + encrypt_roundtrip, tous OK."""
    ctm = MagicMock()
    ctm.get_key.return_value = {"name": "qualif-aes256", "algorithm": "AES", "size": 256}
    # Les deux déchiffrements (sauvegardé + round-trip) rendent bien le texte de référence.
    ctm.decrypt.return_value = {"plaintext": _b64(KNOWN_PLAINTEXT)}
    ctm.encrypt.return_value = {"ciphertext": "CT2", "tag": "TG2"}

    saved = {
        "key_id": "k1",
        "name": "qualif-aes256",
        "crypto": {"mode": "AES/GCM/NoPadding", "iv": "IV", "ciphertext": "CT", "tag": "TG"},
    }
    usecase = KeyUseCase(KeyParams(name="qualif-aes256"), _context(ctm, tmp_path))
    results = usecase.verify(saved)

    assert {r.check: r.ok for r in results} == {
        "present": True,
        "decrypt_saved_ciphertext": True,
        "encrypt_roundtrip": True,
    }


def test_verify_decrypt_ko(tmp_path: Path) -> None:
    """Un déchiffrement qui ne redonne pas le texte de référence fait échouer le contrôle clé."""
    ctm = MagicMock()
    ctm.get_key.return_value = {"name": "qualif-aes256", "algorithm": "aes", "size": 256}
    # Le CTM renvoie un clair différent : le contrôle le plus important doit être KO.
    ctm.decrypt.return_value = {"plaintext": _b64("texte different")}
    ctm.encrypt.return_value = {"ciphertext": "CT2", "tag": "TG2"}

    saved = {
        "key_id": "k1",
        "name": "qualif-aes256",
        "crypto": {"mode": "AES/GCM/NoPadding", "iv": "IV", "ciphertext": "CT", "tag": "TG"},
    }
    usecase = KeyUseCase(KeyParams(name="qualif-aes256"), _context(ctm, tmp_path))
    results = usecase.verify(saved)

    checks = {r.check: r.ok for r in results}
    assert checks["present"] is True
    assert checks["decrypt_saved_ciphertext"] is False


def test_verify_present_ko(tmp_path: Path) -> None:
    """Des métadonnées non conformes (taille différente) font échouer le contrôle present."""
    ctm = MagicMock()
    ctm.get_key.return_value = {"name": "qualif-aes256", "algorithm": "aes", "size": 128}
    ctm.decrypt.return_value = {"plaintext": _b64(KNOWN_PLAINTEXT)}
    ctm.encrypt.return_value = {"ciphertext": "CT2", "tag": "TG2"}

    saved = {
        "key_id": "k1",
        "name": "qualif-aes256",
        "crypto": {"mode": "AES/GCM/NoPadding", "iv": "IV", "ciphertext": "CT", "tag": "TG"},
    }
    usecase = KeyUseCase(KeyParams(name="qualif-aes256", size=256), _context(ctm, tmp_path))
    results = usecase.verify(saved)
    assert {r.check: r.ok for r in results}["present"] is False


def test_cleanup_sans_prefixe(tmp_path: Path) -> None:
    """cleanup() refuse de supprimer une clé sans le préfixe de test (garde-fou)."""
    ctm = MagicMock()
    usecase = KeyUseCase(KeyParams(name="qualif-aes256"), _context(ctm, tmp_path))
    with pytest.raises(UseCaseError):
        usecase.cleanup({"key_id": "k1", "name": "intrus", "crypto": {}})
    ctm.delete_key.assert_not_called()
