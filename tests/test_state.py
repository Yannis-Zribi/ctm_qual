"""Tests de la gestion des dossiers de run et du state.json.

Scénarios : création de dossier, fichier LATEST, écriture atomique, relecture. Pas de réseau.
On se place dans un dossier temporaire (RUNS_ROOT est relatif au répertoire courant).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ctmqualif import state as state_module
from ctmqualif.errors import ConfigError


def test_new_run_dir_cree_dossier_et_latest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """new_run_dir crée le dossier horodaté et renseigne le fichier LATEST."""
    # RUNS_ROOT est relatif : on exécute depuis un dossier temporaire isolé.
    monkeypatch.chdir(tmp_path)
    run_dir = state_module.new_run_dir("mon-scenario")

    # Le dossier de run doit exister, sous runs/mon-scenario/<horodatage>.
    assert run_dir.exists()
    assert run_dir.parent.name == "mon-scenario"
    # Le fichier LATEST doit contenir le nom du dossier créé.
    latest = (tmp_path / "runs" / "mon-scenario" / "LATEST").read_text(encoding="utf-8").strip()
    assert latest == run_dir.name


def test_latest_run_dir_retrouve_le_dernier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """latest_run_dir renvoie le dossier pointé par LATEST."""
    monkeypatch.chdir(tmp_path)
    run_dir = state_module.new_run_dir("mon-scenario")
    assert state_module.latest_run_dir("mon-scenario") == run_dir


def test_latest_run_dir_sans_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """latest_run_dir lève une erreur claire si aucun run n'existe."""
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ConfigError):
        state_module.latest_run_dir("inexistant")


def test_save_et_load_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """save_state écrit atomiquement un state relisible par load_state (aller-retour fidèle)."""
    monkeypatch.chdir(tmp_path)
    run_dir = state_module.new_run_dir("mon-scenario")
    state = {"scenario": "mon-scenario", "usecases": [{"index": 0, "type": "user"}]}

    state_module.save_state(run_dir, state)
    # Aucun fichier temporaire ne doit subsister après l'écriture atomique.
    assert not (run_dir / "state.json.tmp").exists()
    # La relecture doit rendre exactement ce qui a été écrit.
    assert state_module.load_state(run_dir) == state


def test_load_state_absent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """load_state lève une erreur si state.json n'existe pas."""
    monkeypatch.chdir(tmp_path)
    run_dir = tmp_path / "vide"
    run_dir.mkdir()
    with pytest.raises(ConfigError):
        state_module.load_state(run_dir)
