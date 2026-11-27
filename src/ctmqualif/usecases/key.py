"""Cas d'usage « key » : création et vérification d'une clé cryptographique de test.

Ce cas d'usage crée une clé (AES par défaut), chiffre un texte de référence connu, puis
vérifie — c'est le contrôle le plus important — que ce texte se déchiffre toujours à l'identique.
C'est la preuve que le matériel de clé a survécu (notamment après un upgrade), pas seulement
ses métadonnées (CLAUDE.md §9).

Mode cryptographique par défaut : AES-GCM (chiffrement authentifié avec iv + tag).

Intervient aux étapes seed (create), baseline/post-upgrade (verify) et cleanup.
"""

from __future__ import annotations

import base64
import logging
import os
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator

from ctmqualif.errors import CTMApiError, UseCaseError
from ctmqualif.usecases.base import (
    TEST_PREFIX,
    CheckResult,
    UseCase,
    ensure_test_prefix,
    register,
)

logger = logging.getLogger(__name__)

# Texte clair de référence. Il n'est PAS secret : un ciphertext produit à partir de ce
# texte connu peut être stocké dans state.json (CLAUDE.md §10). On le garde volontairement
# court et explicite pour faciliter le débogage.
KNOWN_PLAINTEXT = "ctm-qualif reference plaintext"

# Mode de chiffrement par défaut : AES-GCM (authentifié : produit un tag en plus du ciphertext).
# À VÉRIFIER : chaîne exacte attendue par l'API crypto du CTM pour désigner AES-GCM.
_GCM_MODE = "AES/GCM/NoPadding"

# Taille de l'IV (vecteur d'initialisation) pour GCM : 12 octets, valeur recommandée pour
# ce mode (meilleur compromis performance/sécurité).
_GCM_IV_BYTES = 12


class KeyParams(BaseModel):
    """Paramètres du cas d'usage « key » (validés au chargement du scénario).

    Attributs:
        name: Nom de la clé, doit commencer par `qualif-`.
        algorithm: Algorithme de la clé (défaut "aes").
        size: Taille de la clé en bits (défaut 256).
        check_crypto: Si True, teste réellement chiffrement/déchiffrement (défaut True).
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    algorithm: str = "aes"
    size: int = 256
    check_crypto: bool = True

    @field_validator("name")
    @classmethod
    def _name_has_prefix(cls, value: str) -> str:
        """Impose le préfixe de test sur le nom de la clé.

        Args:
            value: Nom proposé dans le YAML.

        Returns:
            Le nom inchangé s'il est valide.

        Raises:
            ValueError: Si le nom ne commence pas par `qualif-`.
        """
        if not value.startswith(TEST_PREFIX):
            raise ValueError(f"le nom de la clé doit commencer par '{TEST_PREFIX}'")
        return value


@register
class KeyUseCase(UseCase):
    """Clé de test : création, chiffrement de référence, vérifications, suppression."""

    type = "key"
    Params = KeyParams

    def create(self) -> dict[str, Any]:
        """Crée la clé et, si demandé, chiffre le texte de référence.

        Returns:
            {"key_id", "name", "crypto": {...}} — le bloc crypto contient de quoi déchiffrer
            plus tard (mode, iv, ciphertext, tag). Aucune donnée secrète (CLAUDE.md §10).

        Raises:
            UseCaseError: Si une clé du même nom existe déjà.
        """
        params: KeyParams = self.params
        name = params.name

        # Même règle que pour l'utilisateur : pas de réutilisation silencieuse d'un objet existant.
        existing = self.ctx.ctm.list_keys(name=name)
        if any(key.get("name") == name for key in existing):
            raise UseCaseError(
                f"La clé '{name}' existe déjà. Lance 'qualif cleanup' avant un nouveau seed, "
                f"ou supprime-la manuellement."
            )

        # Création de la clé.
        created = self.ctx.ctm.create_key(name=name, algorithm=params.algorithm, size=params.size)
        # À VÉRIFIER : champ d'identifiant de la clé ("id") dans la réponse.
        key_id = created.get("id")
        if not key_id:
            raise UseCaseError(
                f"Création de la clé '{name}' : la réponse du CTM ne contient pas d'identifiant."
            )

        # Chiffrement du texte de référence, pour pouvoir prouver plus tard que la clé
        # déchiffre toujours correctement. On ne le fait que si check_crypto est activé.
        crypto: dict[str, Any] = {}
        if params.check_crypto:
            crypto = self._encrypt_reference(key_id)

        logger.info("Clé '%s' créée (id=%s).", name, key_id)
        return {"key_id": key_id, "name": name, "crypto": crypto}

    def verify(self, saved: dict[str, Any]) -> list[CheckResult]:
        """Vérifie présence/métadonnées, déchiffrement du ciphertext de seed, et round-trip.

        Args:
            saved: Données de create() (key_id, name, crypto).

        Returns:
            Les CheckResult : present, puis (si crypto activé) decrypt_saved_ciphertext et
            encrypt_roundtrip.
        """
        key_id = saved["key_id"]
        results: list[CheckResult] = []

        # --- Contrôle 1 : présence et métadonnées (id, nom, algorithme, taille) ---
        results.append(self._check_present(key_id, saved["name"]))

        # Les contrôles crypto n'ont de sens que si un chiffrement de référence a été fait.
        crypto = saved.get("crypto") or {}
        if crypto:
            # --- Contrôle 2 : le ciphertext du seed se déchiffre toujours en KNOWN_PLAINTEXT ---
            results.append(self._check_decrypt_saved(key_id, crypto))
            # --- Contrôle 3 : un nouveau chiffrement/déchiffrement fonctionne (round-trip) ---
            results.append(self._check_roundtrip(key_id))

        return results

    def cleanup(self, saved: dict[str, Any]) -> None:
        """Supprime la clé créée (avec contrôle du préfixe).

        Args:
            saved: Données de create() (key_id, name, crypto).
        """
        name = saved["name"]
        # Garde-fou : on ne supprime jamais une clé sans le préfixe de test.
        ensure_test_prefix(name)
        try:
            self.ctx.ctm.delete_key(saved["key_id"])
            logger.info("Clé '%s' supprimée.", name)
        except CTMApiError as exc:
            # Une clé déjà absente (404) n'est pas un échec de cleanup.
            if exc.status_code == 404:
                logger.info("Clé '%s' déjà absente, rien à supprimer.", name)
            else:
                raise

    # ------------------------------------------------------------------
    # Helpers internes
    # ------------------------------------------------------------------

    def _encrypt_reference(self, key_id: str) -> dict[str, Any]:
        """Chiffre KNOWN_PLAINTEXT en AES-GCM et renvoie de quoi le déchiffrer plus tard.

        Args:
            key_id: Identifiant de la clé à utiliser.

        Returns:
            {"mode", "iv", "ciphertext", "tag"} : tout le contexte crypto, sans secret.
        """
        # IV aléatoire propre à ce chiffrement (jamais réutilisé). Encodé en base64 pour
        # transiter dans l'API et être stocké en JSON.
        iv_b64 = base64.b64encode(os.urandom(_GCM_IV_BYTES)).decode("ascii")
        # Le clair est encodé en base64 avant d'être envoyé à l'API.
        plaintext_b64 = base64.b64encode(KNOWN_PLAINTEXT.encode("utf-8")).decode("ascii")

        # Appel de chiffrement. À VÉRIFIER : noms exacts des champs (mode/iv/tag).
        response = self.ctx.ctm.encrypt(
            key_id=key_id, plaintext_b64=plaintext_b64, mode=_GCM_MODE, iv=iv_b64
        )

        # On conserve exactement ce qu'il faudra pour rejouer le déchiffrement à l'identique.
        return {
            "mode": _GCM_MODE,
            "iv": iv_b64,
            "ciphertext": response.get("ciphertext"),
            "tag": response.get("tag"),
        }

    def _check_present(self, key_id: str, expected_name: str) -> CheckResult:
        """Contrôle que la clé existe et que ses métadonnées correspondent.

        Args:
            key_id: Identifiant de la clé.
            expected_name: Nom attendu.

        Returns:
            Un CheckResult « present ».
        """
        params: KeyParams = self.params
        key = self.ctx.ctm.get_key(key_id)

        # On compare nom, algorithme (insensible à la casse : le CTM peut renvoyer "AES")
        # et taille. Un seul écart fait échouer le contrôle.
        name_ok = key.get("name") == expected_name
        algo_ok = str(key.get("algorithm", "")).lower() == params.algorithm.lower()
        size_ok = key.get("size") == params.size
        ok = name_ok and algo_ok and size_ok

        detail = (
            "clé présente, métadonnées conformes"
            if ok
            else f"écart : nom={name_ok}, algo={algo_ok}, taille={size_ok}"
        )
        return self._result("present", ok, detail)

    def _check_decrypt_saved(self, key_id: str, crypto: dict[str, Any]) -> CheckResult:
        """Contrôle que le ciphertext produit au seed se déchiffre en KNOWN_PLAINTEXT.

        C'est le contrôle le plus important : il prouve que le matériel de clé a survécu.

        Args:
            key_id: Identifiant de la clé.
            crypto: Bloc crypto enregistré au seed (mode, iv, ciphertext, tag).

        Returns:
            Un CheckResult « decrypt_saved_ciphertext ».
        """
        # On rejoue le déchiffrement avec EXACTEMENT les mêmes paramètres qu'au chiffrement.
        response = self.ctx.ctm.decrypt(
            key_id=key_id,
            ciphertext=crypto["ciphertext"],
            mode=crypto["mode"],
            iv=crypto["iv"],
            tag=crypto["tag"],
        )
        # L'API renvoie le clair en base64 : on le décode avant de comparer à la référence.
        ok = self._decoded_equals_reference(response)
        detail = "clair identique à la référence" if ok else "clair différent de la référence"
        return self._result("decrypt_saved_ciphertext", ok, detail)

    def _check_roundtrip(self, key_id: str) -> CheckResult:
        """Contrôle qu'un nouveau cycle chiffrement → déchiffrement redonne KNOWN_PLAINTEXT.

        Args:
            key_id: Identifiant de la clé.

        Returns:
            Un CheckResult « encrypt_roundtrip ».
        """
        # On refait un chiffrement complet (nouvel IV) puis on le déchiffre aussitôt.
        fresh = self._encrypt_reference(key_id)
        response = self.ctx.ctm.decrypt(
            key_id=key_id,
            ciphertext=fresh["ciphertext"],
            mode=fresh["mode"],
            iv=fresh["iv"],
            tag=fresh["tag"],
        )
        ok = self._decoded_equals_reference(response)
        detail = "round-trip réussi" if ok else "round-trip échoué"
        return self._result("encrypt_roundtrip", ok, detail)

    @staticmethod
    def _decoded_equals_reference(decrypt_response: dict[str, Any]) -> bool:
        """Décode le clair base64 d'une réponse de déchiffrement et le compare à la référence.

        Args:
            decrypt_response: Réponse de l'API decrypt (contient "plaintext" en base64).

        Returns:
            True si le clair déchiffré est exactement KNOWN_PLAINTEXT.
        """
        # À VÉRIFIER : champ "plaintext" (base64) dans la réponse de déchiffrement.
        plaintext_b64 = decrypt_response.get("plaintext", "")
        try:
            plaintext = base64.b64decode(plaintext_b64).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            # Un clair indécodable est un échec de contrôle, pas une exception du programme.
            return False
        return plaintext == KNOWN_PLAINTEXT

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
