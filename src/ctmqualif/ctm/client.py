"""CTMClient : mapping fin de l'API REST du CipherTrust Manager.

Ce module est la SEULE porte d'entrée HTTP du projet (CLAUDE.md §4 et §7). Il ne contient
aucune logique métier : chaque méthode publique correspond à un endpoint, renvoie le JSON
brut et lève `CTMApiError` en cas d'erreur HTTP. Les décisions (« si l'utilisateur existe
alors… ») appartiennent aux cas d'usage.

Points clés :
- une seule `requests.Session` avec retry sur les erreurs transitoires (502/503/504, réseau) ;
- authentification par JWT court, renouvelé avant expiration, avec une retentative sur 401 ;
- un point de passage unique `_request()` qui applique le timeout, logue et lève les erreurs ;
- un helper de pagination `_list_all()`.

ATTENTION : aucune doc API n'a été fournie pour cette phase. Tous les chemins et formats de
réponse ci-dessous sont les plus probables mais NON confirmés : ils sont marqués `À VÉRIFIER`
et recensés dans docs/api-endpoints.md. Ils ont été calés sur une cible CTM 2.23.

Utilisé par : les cas d'usage, via `ctx.ctm`. Intervient aux étapes seed/baseline/verify/cleanup.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import requests
import urllib3
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ctmqualif.errors import CTMApiError

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Constantes : chemins d'API, groupés par domaine (CLAUDE.md §7).
# Tous « À VÉRIFIER » tant qu'aucune doc n'a confirmé l'API.
# ---------------------------------------------------------------------------

# Authentification
PATH_TOKENS = "/api/v1/auth/tokens"  # POST : obtention/refresh du JWT

# Système
PATH_SYSTEM_INFO = "/api/v1/system/info"  # GET : version, nom du CTM

# Gestion des utilisateurs
PATH_USERS = "/api/v1/usermgmt/users"  # GET (liste) / POST (création)
PATH_USER = "/api/v1/usermgmt/users/{id}"  # GET / DELETE sur un utilisateur
# À VÉRIFIER : endpoint d'ajout à un groupe non confirmé.
PATH_GROUP_USERS = "/api/v1/usermgmt/groups/{group}/users/{id}"  # POST : ajout au groupe
# À VÉRIFIER : la liste des groupes d'un utilisateur se récupère peut-être via GET /groups?user=...
# plutôt que par un sous-chemin dédié. On interroge l'endpoint des groupes filtré par utilisateur.
PATH_GROUPS = "/api/v1/usermgmt/groups"  # GET : groupes (filtrable par utilisateur)

# Coffre : clés (keys2 = API de gestion des clés des versions récentes)
PATH_KEYS = "/api/v1/vault/keys2"  # GET (liste) / POST (création)
PATH_KEY = "/api/v1/vault/keys2/{id}"  # GET / DELETE sur une clé

# Opérations cryptographiques
PATH_ENCRYPT = "/api/v1/crypto/encrypt"  # POST : chiffrement
PATH_DECRYPT = "/api/v1/crypto/decrypt"  # POST : déchiffrement


# ---------------------------------------------------------------------------
# Constantes de comportement (pas de valeur magique : CLAUDE.md §8).
# ---------------------------------------------------------------------------

# Marge (secondes) retranchée à la durée de vie du JWT pour le renouveler AVANT
# qu'il n'expire réellement, afin d'éviter un 401 au pire moment.
_TOKEN_REFRESH_MARGIN_SECONDS = 15

# Durée de vie supposée du JWT si l'API ne renvoie pas de champ « duration ».
# NOTE CTM (2.23) : les tokens sont généralement courts (~5 min).
_DEFAULT_TOKEN_DURATION_SECONDS = 300

# Paramètres de pagination : taille de page demandée à chaque appel de liste.
_PAGE_LIMIT = 100

# Codes HTTP transitoires sur lesquels on retente automatiquement (passerelle / service
# indisponible), en plus des erreurs de connexion gérées par urllib3.Retry.
_RETRY_STATUS = (502, 503, 504)
_RETRY_TOTAL = 3  # nombre de retentatives réseau
_RETRY_BACKOFF = 0.5  # facteur de backoff exponentiel entre deux retentatives (secondes)


class CTMClient:
    """Client HTTP pour un nœud CTM donné.

    Responsabilité : traduire chaque appel d'API en une méthode Python typée, gérer
    l'authentification et les erreurs HTTP. Rien de plus (CLAUDE.md §4).

    Attributs principaux:
        base_url: URL de base du nœud (https://<host>).
        username / password: identifiants du compte admin de l'API.
        session: session requests partagée (avec retry monté).
        timeout: timeout appliqué à chaque requête.

    Exemple:
        client = CTMClient("10.0.0.11", "admin", "secret", verify=False, timeout=30)
        client.login()
        info = client.get_system_info()
    """

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        verify: bool | str,
        timeout: int,
    ) -> None:
        """Prépare le client (sans se connecter : appeler `login()` ensuite).

        Args:
            host: IP ou FQDN du CTM.
            username: Compte admin de l'API.
            password: Mot de passe du compte admin.
            verify: True/False pour la vérification TLS, ou le chemin d'un bundle CA.
            timeout: Timeout (secondes) de chaque requête HTTP.
        """
        self.base_url = f"https://{host}"
        self.username = username
        self.password = password
        self.verify = verify
        self.timeout = timeout

        # État d'authentification. Rempli par login()/_refresh_if_needed().
        self._jwt: str | None = None
        self._refresh_token: str | None = None
        # Instant (horloge monotone) à partir duquel il faut renouveler le JWT.
        self._token_renew_at: float = 0.0

        # Session partagée + retry sur erreurs transitoires (sans dépendance en plus).
        self.session = self._build_session()

        # SÉCURITÉ : si la vérification TLS est désactivée, on émet UN seul warning clair
        # et on coupe le spam de warnings urllib3 (CLAUDE.md §7).
        if verify is False:
            logger.warning(
                "Vérification TLS désactivée pour %s : les certificats ne sont PAS contrôlés.",
                self.base_url,
            )
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    def _build_session(self) -> requests.Session:
        """Crée la session HTTP avec une politique de retry sur les erreurs transitoires.

        Returns:
            Une `requests.Session` prête à l'emploi, avec un adaptateur monté sur https://.
        """
        session = requests.Session()
        # Retry automatique : erreurs de connexion + codes 502/503/504. On ne retente PAS
        # sur les autres codes (un 404 ou un 400 est définitif et doit remonter tel quel).
        retry = Retry(
            total=_RETRY_TOTAL,
            connect=_RETRY_TOTAL,
            read=_RETRY_TOTAL,
            status=_RETRY_TOTAL,
            status_forcelist=_RETRY_STATUS,
            backoff_factor=_RETRY_BACKOFF,
            # On autorise le retry sur toutes les méthodes : nos appels sont idempotents
            # côté qualif (création précédée d'un contrôle d'existence par les cas d'usage).
            allowed_methods=None,
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("https://", adapter)
        return session

    # ---------------------------------------------------------------------
    # Authentification
    # ---------------------------------------------------------------------

    def login(self) -> None:
        """Obtient un JWT initial auprès du CTM (grant_type « password »).

        HTTP : POST /api/v1/auth/tokens

        Raises:
            CTMApiError: Si l'authentification échoue (identifiants, réseau…).
        """
        # SÉCURITÉ : le corps contient le mot de passe → on ne le logue jamais.
        payload = {
            "grant_type": "password",
            "username": self.username,
            "password": self.password,
        }
        # On passe par _request mais sans tenter d'ajouter de JWT (on n'en a pas encore)
        # et sans retry 401 (ce serait récursif).
        data = self._request("POST", PATH_TOKENS, authenticated=False, json=payload)
        self._store_token(data)

    def _store_token(self, data: dict[str, Any]) -> None:
        """Enregistre le JWT, le refresh token et calcule l'instant de renouvellement.

        Args:
            data: Corps de la réponse de l'endpoint de tokens.
        """
        # À VÉRIFIER : noms des champs de la réponse d'auth non confirmés pour la 2.23.
        self._jwt = data.get("jwt")
        self._refresh_token = data.get("refresh_token")
        # Durée de vie annoncée par l'API, sinon valeur par défaut prudente.
        duration = data.get("duration", _DEFAULT_TOKEN_DURATION_SECONDS)
        # On renouvelle AVANT l'expiration réelle grâce à une marge de sécurité.
        self._token_renew_at = time.monotonic() + duration - _TOKEN_REFRESH_MARGIN_SECONDS

    def _refresh_if_needed(self) -> None:
        """Renouvelle le JWT s'il est expiré ou sur le point de l'être.

        Utilise le refresh token si disponible, sinon refait un login complet.
        """
        # Pas encore authentifié : on fait un login initial.
        if self._jwt is None:
            self.login()
            return

        # Token encore valide (marge comprise) : rien à faire.
        if time.monotonic() < self._token_renew_at:
            return

        # Token périmé : on tente le refresh token, avec repli sur un login complet.
        if self._refresh_token:
            payload = {"grant_type": "refresh_token", "refresh_token": self._refresh_token}
            try:
                data = self._request("POST", PATH_TOKENS, authenticated=False, json=payload)
                self._store_token(data)
                return
            except CTMApiError:
                # Le refresh peut échouer si le refresh token a lui aussi expiré :
                # on retombe proprement sur un login complet.
                logger.debug("Refresh du token échoué, nouvelle authentification complète.")
        self.login()

    # ---------------------------------------------------------------------
    # Point de passage unique des requêtes
    # ---------------------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        authenticated: bool = True,
        **kwargs: Any,
    ) -> Any:
        """Exécute une requête HTTP, applique le timeout, logue, et lève sur erreur.

        C'est le SEUL endroit qui appelle réellement le réseau : toutes les méthodes
        publiques passent par ici.

        Args:
            method: Méthode HTTP ("GET", "POST", "DELETE"…).
            path: Chemin de l'endpoint (commençant par /api/...).
            authenticated: Si True, ajoute le JWT (en le renouvelant au besoin) et
                retente UNE fois en cas de 401. Mis à False pour les appels d'auth eux-mêmes.
            **kwargs: Transmis à requests (json=, params=…).

        Returns:
            Le corps JSON décodé, ou None si la réponse n'a pas de corps (ex. 204).

        Raises:
            CTMApiError: Pour tout code HTTP >= 400 (message extrait du corps).
        """
        url = self.base_url + path

        # Pour un appel authentifié, on s'assure d'avoir un JWT valide avant de partir.
        if authenticated:
            self._refresh_if_needed()

        # Première tentative.
        response = self._send(method, url, authenticated, kwargs)

        # NOTE CTM : un JWT peut être invalidé côté serveur avant son expiration théorique.
        # Sur un 401 pour un appel authentifié, on renouvelle et on retente UNE seule fois.
        if authenticated and response.status_code == 401:
            logger.debug(
                "401 reçu sur %s %s : renouvellement du token et nouvelle tentative.", method, path
            )
            self.login()
            response = self._send(method, url, authenticated, kwargs)

        # On logue le résultat (jamais le corps : il peut contenir des données sensibles).
        logger.debug("%s %s → HTTP %s", method, path, response.status_code)

        # Tout code d'erreur devient une CTMApiError avec un message exploitable.
        if response.status_code >= 400:
            raise CTMApiError(
                status_code=response.status_code,
                method=method,
                path=path,
                message=_extract_error_message(response),
            )

        # 204 (No Content) ou corps vide : on renvoie None plutôt que de planter au décodage.
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    def _send(
        self,
        method: str,
        url: str,
        authenticated: bool,
        kwargs: dict[str, Any],
    ) -> requests.Response:
        """Envoie réellement la requête HTTP (une tentative), avec timeout et en-têtes.

        Args:
            method: Méthode HTTP.
            url: URL complète.
            authenticated: Si True, ajoute l'en-tête Authorization avec le JWT courant.
            kwargs: Arguments transmis à requests.

        Returns:
            La réponse brute requests (non interprétée).

        Raises:
            CTMApiError: Si la requête échoue au niveau réseau (après épuisement des retries).
        """
        # En-tête d'authentification ajouté uniquement pour les appels authentifiés.
        headers = dict(kwargs.pop("headers", {}))
        if authenticated and self._jwt:
            headers["Authorization"] = f"Bearer {self._jwt}"

        # Appel réseau : on demande au CTM d'exécuter la requête. Le timeout est TOUJOURS
        # explicite (CLAUDE.md §7). Les erreurs de connexion deviennent des CTMApiError.
        try:
            return self.session.request(
                method,
                url,
                headers=headers,
                verify=self.verify,
                timeout=self.timeout,
                **kwargs,
            )
        except requests.RequestException as exc:
            # On masque le détail réseau derrière une CTMApiError homogène (status 0 = pas de réponse).
            raise CTMApiError(0, method, url, f"erreur réseau : {exc}") from exc

    def _list_all(self, path: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Récupère TOUS les éléments d'un endpoint paginé (gestion skip/limit).

        Args:
            path: Chemin de l'endpoint de liste.
            params: Filtres éventuels (ex. {"name": "qualif-..."}).

        Returns:
            La liste complète des ressources, pages concaténées.

        Raises:
            CTMApiError: En cas d'erreur HTTP.
        """
        # On part de la première page et on avance de _PAGE_LIMIT en _PAGE_LIMIT.
        results: list[dict[str, Any]] = []
        skip = 0
        base_params = dict(params or {})

        # Boucle de pagination : on s'arrête quand une page renvoie moins d'éléments que
        # demandé (il n'y a plus de page suivante) ou une page vide.
        while True:
            page_params = {**base_params, "skip": skip, "limit": _PAGE_LIMIT}
            data = self._request("GET", path, params=page_params)
            # À VÉRIFIER : les listes CTM renvoient les éléments sous la clé "resources".
            page = data.get("resources", []) if isinstance(data, dict) else []
            results.extend(page)
            # Dernière page atteinte : on sort.
            if len(page) < _PAGE_LIMIT:
                break
            skip += _PAGE_LIMIT

        return results

    # ---------------------------------------------------------------------
    # Système
    # ---------------------------------------------------------------------

    def get_system_info(self) -> dict[str, Any]:
        """Renvoie les informations système du CTM (dont la version).

        HTTP : GET /api/v1/system/info

        Returns:
            Le dictionnaire d'informations système renvoyé par le CTM.
        """
        return self._request("GET", PATH_SYSTEM_INFO)

    # ---------------------------------------------------------------------
    # Utilisateurs
    # ---------------------------------------------------------------------

    def list_users(self, username: str | None = None) -> list[dict[str, Any]]:
        """Liste les utilisateurs, éventuellement filtrés par nom.

        HTTP : GET /api/v1/usermgmt/users

        Args:
            username: Si fourni, filtre sur ce nom d'utilisateur.

        Returns:
            La liste des utilisateurs (dictionnaires).
        """
        # Le filtre par nom est passé en paramètre de requête quand il est fourni.
        params = {"username": username} if username else None
        return self._list_all(PATH_USERS, params)

    def get_user(self, user_id: str) -> dict[str, Any]:
        """Récupère un utilisateur par son identifiant.

        HTTP : GET /api/v1/usermgmt/users/{id}

        Args:
            user_id: Identifiant de l'utilisateur.

        Returns:
            Le dictionnaire décrivant l'utilisateur.
        """
        return self._request("GET", PATH_USER.format(id=user_id))

    def create_user(self, username: str, password: str, **extra: Any) -> dict[str, Any]:
        """Crée un utilisateur.

        HTTP : POST /api/v1/usermgmt/users

        Args:
            username: Nom du nouvel utilisateur.
            password: Mot de passe du nouvel utilisateur.
            **extra: Champs supplémentaires éventuels (email, etc.).

        Returns:
            Le dictionnaire de l'utilisateur créé (contient son id).
        """
        # SÉCURITÉ : le mot de passe part dans le corps mais n'est jamais logué (_request
        # ne logue pas les corps de requête).
        payload = {"username": username, "password": password, **extra}
        return self._request("POST", PATH_USERS, json=payload)

    def delete_user(self, user_id: str) -> None:
        """Supprime un utilisateur par son identifiant.

        HTTP : DELETE /api/v1/usermgmt/users/{id}

        Args:
            user_id: Identifiant de l'utilisateur à supprimer.
        """
        self._request("DELETE", PATH_USER.format(id=user_id))

    def add_user_to_group(self, group: str, user_id: str) -> None:
        """Ajoute un utilisateur à un groupe.

        HTTP : POST /api/v1/usermgmt/groups/{group}/users/{id}

        Args:
            group: Nom du groupe.
            user_id: Identifiant de l'utilisateur à ajouter.
        """
        # À VÉRIFIER : chemin d'ajout à un groupe non confirmé par la doc.
        self._request("POST", PATH_GROUP_USERS.format(group=group, id=user_id))

    def list_user_groups(self, user_id: str) -> list[dict[str, Any]]:
        """Liste les groupes auxquels appartient un utilisateur.

        HTTP : GET /api/v1/usermgmt/groups (filtré par utilisateur)

        Args:
            user_id: Identifiant de l'utilisateur.

        Returns:
            La liste des groupes de l'utilisateur.
        """
        # À VÉRIFIER : la récupération des groupes d'un utilisateur se fait probablement
        # en filtrant l'endpoint des groupes par l'id utilisateur (paramètre « user »).
        return self._list_all(PATH_GROUPS, params={"user": user_id})

    def check_credentials(self, username: str, password: str) -> bool:
        """Teste un couple identifiant/mot de passe SANS toucher à la session admin.

        HTTP : POST /api/v1/auth/tokens (grant_type « password »)

        Sert au contrôle « login » du cas d'usage user : on vérifie que l'utilisateur
        de test peut réellement s'authentifier, sans remplacer le JWT admin courant.

        Args:
            username: Nom d'utilisateur à tester.
            password: Mot de passe à tester.

        Returns:
            True si l'authentification réussit (HTTP 2xx), False sinon.
        """
        # SÉCURITÉ : on envoie un mot de passe → appel direct, hors session admin,
        # et jamais de log du corps. On n'utilise pas _request pour ne pas perturber
        # l'état d'authentification du client (self._jwt).
        payload = {"grant_type": "password", "username": username, "password": password}
        try:
            response = requests.post(
                self.base_url + PATH_TOKENS,
                json=payload,
                verify=self.verify,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            # Une erreur réseau n'est pas « identifiants invalides » : on la signale clairement.
            raise CTMApiError(0, "POST", PATH_TOKENS, f"erreur réseau : {exc}") from exc
        # Un 2xx signifie que les identifiants sont valides.
        return response.ok

    # ---------------------------------------------------------------------
    # Clés
    # ---------------------------------------------------------------------

    def list_keys(self, name: str | None = None) -> list[dict[str, Any]]:
        """Liste les clés, éventuellement filtrées par nom.

        HTTP : GET /api/v1/vault/keys2

        Args:
            name: Si fourni, filtre sur ce nom de clé.

        Returns:
            La liste des clés (dictionnaires).
        """
        params = {"name": name} if name else None
        return self._list_all(PATH_KEYS, params)

    def get_key(self, key_id: str) -> dict[str, Any]:
        """Récupère une clé par son identifiant.

        HTTP : GET /api/v1/vault/keys2/{id}

        Args:
            key_id: Identifiant de la clé.

        Returns:
            Le dictionnaire décrivant la clé.
        """
        return self._request("GET", PATH_KEY.format(id=key_id))

    def create_key(self, name: str, algorithm: str, size: int, **extra: Any) -> dict[str, Any]:
        """Crée une clé.

        HTTP : POST /api/v1/vault/keys2

        Args:
            name: Nom de la clé.
            algorithm: Algorithme (ex. "aes").
            size: Taille en bits (ex. 256).
            **extra: Champs supplémentaires éventuels (usage de la clé, etc.).

        Returns:
            Le dictionnaire de la clé créée (contient son id).
        """
        payload = {"name": name, "algorithm": algorithm, "size": size, **extra}
        return self._request("POST", PATH_KEYS, json=payload)

    def delete_key(self, key_id: str) -> None:
        """Supprime une clé par son identifiant.

        HTTP : DELETE /api/v1/vault/keys2/{id}

        Args:
            key_id: Identifiant de la clé à supprimer.
        """
        self._request("DELETE", PATH_KEY.format(id=key_id))

    # ---------------------------------------------------------------------
    # Cryptographie
    # ---------------------------------------------------------------------

    def encrypt(self, key_id: str, plaintext_b64: str, **params: Any) -> dict[str, Any]:
        """Chiffre un texte clair (encodé en base64) avec une clé du CTM.

        HTTP : POST /api/v1/crypto/encrypt

        Args:
            key_id: Identifiant de la clé à utiliser.
            plaintext_b64: Texte clair encodé en base64.
            **params: Paramètres cryptographiques (mode, iv, aad…) selon l'algorithme.

        Returns:
            Le résultat du chiffrement (ciphertext et, selon le mode, iv/tag).
        """
        # À VÉRIFIER : noms exacts des champs de l'API crypto (id/plaintext/mode/iv…).
        payload = {"id": key_id, "plaintext": plaintext_b64, **params}
        return self._request("POST", PATH_ENCRYPT, json=payload)

    def decrypt(self, key_id: str, ciphertext: str, **params: Any) -> dict[str, Any]:
        """Déchiffre un texte chiffré avec une clé du CTM.

        HTTP : POST /api/v1/crypto/decrypt

        Args:
            key_id: Identifiant de la clé à utiliser.
            ciphertext: Texte chiffré à déchiffrer.
            **params: Paramètres cryptographiques (mode, iv, tag, aad…) selon l'algorithme.

        Returns:
            Le résultat du déchiffrement (contient le clair, en base64).
        """
        # À VÉRIFIER : noms exacts des champs de l'API crypto.
        payload = {"id": key_id, "ciphertext": ciphertext, **params}
        return self._request("POST", PATH_DECRYPT, json=payload)


def _extract_error_message(response: requests.Response) -> str:
    """Extrait un message d'erreur lisible du corps d'une réponse HTTP d'erreur.

    Les réponses d'erreur du CTM contiennent en général un champ texte (message/error/
    codeDesc). On les essaie dans l'ordre, avec repli sur le texte brut tronqué.

    Args:
        response: La réponse HTTP en erreur.

    Returns:
        Un message court et lisible.
    """
    # On tente d'abord un décodage JSON structuré.
    try:
        data = response.json()
    except ValueError:
        # Pas de JSON : on renvoie le texte brut tronqué pour éviter un message énorme.
        return response.text.strip()[:200] or f"HTTP {response.status_code} sans corps"

    # À VÉRIFIER : noms des champs d'erreur du CTM non confirmés ; on essaie les plus courants.
    if isinstance(data, dict):
        for key in ("message", "error", "codeDesc", "detail"):
            value = data.get(key)
            if isinstance(value, str) and value:
                return value
    # Rien de reconnaissable : on renvoie une représentation compacte.
    return str(data)[:200]
