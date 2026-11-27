"""Tests du chargement et de la validation de la configuration et des scénarios.

Scénarios testés : scénario valide, type de cas d'usage inconnu, paramètre manquant,
nom sans préfixe, secret manquant. Aucun accès réseau.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ctmqualif.errors import ConfigError
from ctmqualif.models import load_scenario, load_secrets


def _write(path: Path, content: str) -> Path:
    """Écrit un contenu YAML dans un fichier temporaire et renvoie son chemin.

    Args:
        path: Chemin du fichier à écrire.
        content: Contenu YAML.

    Returns:
        Le chemin du fichier écrit.
    """
    path.write_text(content, encoding="utf-8")
    return path


def test_load_scenario_valide(tmp_path: Path) -> None:
    """Un scénario bien formé est chargé et ses cas d'usage sont validés et typés."""
    scenario_file = _write(
        tmp_path / "s.yaml",
        """
name: exemple-mono
nodes:
  - name: ctm-q1
    host: 10.0.0.11
usecases:
  - type: user
    username: qualif-alice
    groups: [Key Users]
  - type: key
    name: qualif-aes256
""",
    )
    scenario = load_scenario(scenario_file)
    # Le nom, les nœuds et les deux cas d'usage doivent être présents et ordonnés.
    assert scenario.name == "exemple-mono"
    assert scenario.nodes[0].host == "10.0.0.11"
    assert [spec.type for spec in scenario.usecases] == ["user", "key"]
    # Les paramètres par défaut de la clé doivent avoir été appliqués.
    assert scenario.usecases[1].params.size == 256


def test_load_scenario_type_inconnu(tmp_path: Path) -> None:
    """Un type de cas d'usage inconnu est rejeté avec la liste des types disponibles."""
    scenario_file = _write(
        tmp_path / "s.yaml",
        """
name: s
nodes:
  - name: n1
    host: h
usecases:
  - type: inexistant
""",
    )
    with pytest.raises(ConfigError) as exc:
        load_scenario(scenario_file)
    # Le message doit nommer le type fautif et lister les types connus (user, key).
    assert "inexistant" in str(exc.value)
    assert "user" in str(exc.value) and "key" in str(exc.value)


def test_load_scenario_parametre_manquant(tmp_path: Path) -> None:
    """Un cas d'usage sans paramètre obligatoire est rejeté au chargement."""
    scenario_file = _write(
        tmp_path / "s.yaml",
        """
name: s
nodes:
  - name: n1
    host: h
usecases:
  - type: user
""",
    )
    # 'username' est obligatoire pour le cas d'usage user.
    with pytest.raises(ConfigError) as exc:
        load_scenario(scenario_file)
    assert "username" in str(exc.value)


def test_load_scenario_nom_sans_prefixe(tmp_path: Path) -> None:
    """Un nom d'objet sans le préfixe qualif- est rejeté au chargement."""
    scenario_file = _write(
        tmp_path / "s.yaml",
        """
name: s
nodes:
  - name: n1
    host: h
usecases:
  - type: user
    username: alice
""",
    )
    with pytest.raises(ConfigError) as exc:
        load_scenario(scenario_file)
    assert "qualif-" in str(exc.value)


def test_load_secrets_variable_manquante(monkeypatch: pytest.MonkeyPatch) -> None:
    """Un secret absent lève une erreur qui nomme la variable d'environnement exacte."""
    # On vide les variables pour simuler un .env incomplet. On neutralise aussi load_dotenv
    # pour éviter qu'un vrai .env du poste ne réinjecte les valeurs.
    monkeypatch.delenv("CTM_ADMIN_PASSWORD", raising=False)
    monkeypatch.delenv("QUALIF_TEST_USER_PASSWORD", raising=False)
    monkeypatch.setattr("ctmqualif.models.load_dotenv", lambda *a, **k: None)
    with pytest.raises(ConfigError) as exc:
        load_secrets()
    assert "CTM_ADMIN_PASSWORD" in str(exc.value)


def test_load_secrets_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    """Quand les deux secrets sont présents, ils sont chargés correctement."""
    monkeypatch.setattr("ctmqualif.models.load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("CTM_ADMIN_PASSWORD", "admin-secret")
    monkeypatch.setenv("QUALIF_TEST_USER_PASSWORD", "user-secret")
    secrets = load_secrets()
    assert secrets.ctm_admin_password == "admin-secret"
    assert secrets.qualif_test_user_password == "user-secret"
