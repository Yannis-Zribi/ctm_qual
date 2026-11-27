"""Tests du CTMClient : auth, retentative sur 401, pagination, erreurs, absence de secret.

Toutes les requêtes HTTP sont simulées avec la bibliothèque `responses` : aucun accès réseau.
"""

from __future__ import annotations

import logging

import pytest
import responses

from ctmqualif.ctm.client import PATH_KEYS, PATH_SYSTEM_INFO, PATH_TOKENS, CTMClient
from ctmqualif.errors import CTMApiError

# Hôte factice utilisé par tous les tests ; l'URL de base devient https://ctm.test.
HOST = "ctm.test"
BASE = f"https://{HOST}"


def _make_client() -> CTMClient:
    """Crée un client de test (TLS désactivé, timeout court).

    Returns:
        Un CTMClient prêt à l'emploi (non connecté).
    """
    return CTMClient(HOST, "admin", "s3cret", verify=False, timeout=5)


@responses.activate
def test_login_stocke_le_jwt() -> None:
    """login() obtient un JWT et le mémorise pour les requêtes suivantes."""
    responses.add(
        responses.POST,
        BASE + PATH_TOKENS,
        json={"jwt": "jwt-abc", "refresh_token": "r1", "duration": 300},
        status=200,
    )
    client = _make_client()
    client.login()
    # Le JWT renvoyé doit être conservé pour authentifier les appels suivants.
    assert client._jwt == "jwt-abc"


@responses.activate
def test_retentative_sur_401() -> None:
    """Sur un 401, le client renouvelle le token et retente l'appel UNE seule fois."""
    # Deux réponses d'auth (login initial + renouvellement après le 401).
    responses.add(
        responses.POST, BASE + PATH_TOKENS, json={"jwt": "jwt-1", "duration": 300}, status=200
    )
    responses.add(
        responses.POST, BASE + PATH_TOKENS, json={"jwt": "jwt-2", "duration": 300}, status=200
    )
    # Le premier GET échoue en 401, le second (après renouvellement) réussit.
    responses.add(responses.GET, BASE + PATH_SYSTEM_INFO, json={}, status=401)
    responses.add(responses.GET, BASE + PATH_SYSTEM_INFO, json={"version": "2.23.0"}, status=200)

    client = _make_client()
    client.login()
    info = client.get_system_info()
    # L'appel doit finalement réussir, et le token avoir été renouvelé (jwt-2).
    assert info == {"version": "2.23.0"}
    assert client._jwt == "jwt-2"


@responses.activate
def test_pagination_list_all() -> None:
    """_list_all concatène toutes les pages jusqu'à une page incomplète."""
    responses.add(
        responses.POST, BASE + PATH_TOKENS, json={"jwt": "j", "duration": 300}, status=200
    )
    # Première page : exactement 100 éléments (=> il y a une page suivante).
    first_page = [{"name": f"qualif-{i}"} for i in range(100)]
    # Deuxième page : 3 éléments (< 100 => dernière page).
    second_page = [{"name": f"qualif-{i}"} for i in range(100, 103)]
    responses.add(responses.GET, BASE + PATH_KEYS, json={"resources": first_page}, status=200)
    responses.add(responses.GET, BASE + PATH_KEYS, json={"resources": second_page}, status=200)

    client = _make_client()
    client.login()
    keys = client.list_keys()
    # Au total : 100 + 3 = 103 clés agrégées.
    assert len(keys) == 103


@responses.activate
def test_ctmapierror_rempli() -> None:
    """Une erreur HTTP devient une CTMApiError avec code, méthode, chemin et message."""
    responses.add(
        responses.POST, BASE + PATH_TOKENS, json={"jwt": "j", "duration": 300}, status=200
    )
    responses.add(responses.GET, BASE + PATH_SYSTEM_INFO, json={"message": "boom"}, status=500)
    client = _make_client()
    client.login()
    with pytest.raises(CTMApiError) as exc:
        client.get_system_info()
    # Tous les attributs de l'erreur doivent être renseignés à partir de la réponse.
    assert exc.value.status_code == 500
    assert exc.value.method == "GET"
    assert exc.value.path == PATH_SYSTEM_INFO
    assert exc.value.message == "boom"


@responses.activate
def test_aucun_secret_dans_les_logs(caplog: pytest.LogCaptureFixture) -> None:
    """Le mot de passe ne doit jamais apparaître dans les logs (même en DEBUG)."""
    responses.add(
        responses.POST, BASE + PATH_TOKENS, json={"jwt": "j", "duration": 300}, status=200
    )
    with caplog.at_level(logging.DEBUG):
        client = _make_client()
        client.login()
    # Le corps d'authentification (donc le mot de passe) n'est jamais logué.
    assert "s3cret" not in caplog.text
