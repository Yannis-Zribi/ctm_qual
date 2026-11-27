"""Modèles de configuration et de scénario, et leur chargement/validation.

Ce module centralise tout ce qui vient de l'extérieur du programme (CLAUDE.md §8) :
- `LabConfig`   : configuration du lab (lue dans config/lab.yaml) ;
- `Scenario`    : un scénario de qualification (lu dans scenarios/*.yaml) ;
- `Secrets`     : les secrets (lus dans l'environnement / .env).

Il expose trois points d'entrée : `load_lab()`, `load_scenario()` et `load_secrets()`.
La validation des paramètres de chaque cas d'usage se fait ICI, au chargement du scénario,
pour qu'une erreur de YAML apparaisse immédiatement, avant tout appel réseau (CLAUDE.md §4).

Utilisé par : cli.py et runner.py, au tout début de chaque commande.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ctmqualif.errors import ConfigError

# ---------------------------------------------------------------------------
# Configuration du lab (config/lab.yaml)
# ---------------------------------------------------------------------------


class CTMConfig(BaseModel):
    """Paramètres d'accès à l'API du CTM, communs à tous les scénarios.

    Attributs:
        admin_username: Compte admin utilisé pour l'API.
        verify_tls: Vérifier ou non le certificat HTTPS du CTM.
        ca_bundle: Chemin vers une CA à utiliser si verify_tls vaut True (sinon None).
        request_timeout: Timeout (secondes) appliqué à chaque requête HTTP.
    """

    # On interdit les clés inconnues : une faute de frappe dans le YAML doit être
    # signalée tout de suite plutôt qu'ignorée silencieusement.
    model_config = ConfigDict(extra="forbid")

    admin_username: str = "admin"
    verify_tls: bool = False
    ca_bundle: str | None = None
    request_timeout: int = 30


class LabConfig(BaseModel):
    """Configuration complète du lab pour la phase 1.

    Pour l'instant elle ne contient que la section `ctm`. Les sections des phases
    suivantes (ssh, hypervisors, upgrade_archives…) seront ajoutées plus tard ;
    le modèle est volontairement conçu pour pouvoir grandir sans casser l'existant.

    Attributs:
        ctm: Paramètres d'accès à l'API du CTM.
    """

    # NOTE : pas de `extra="forbid"` au niveau du lab : les phases suivantes ajouteront
    # des sections (ssh, hypervisors…). On tolère donc les clés encore inconnues ici,
    # tout en validant strictement la section `ctm` que l'on connaît déjà.
    ctm: CTMConfig = Field(default_factory=CTMConfig)


# ---------------------------------------------------------------------------
# Scénario (scenarios/*.yaml)
# ---------------------------------------------------------------------------


class NodeConfig(BaseModel):
    """Un nœud CTM visé par le scénario.

    Attributs:
        name: Nom logique du nœud, affiché dans les résultats (ex. "ctm-q1").
        host: IP ou FQDN du CTM.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    host: str


class UseCaseSpec(BaseModel):
    """Un cas d'usage du scénario, avec ses paramètres déjà validés.

    On ne stocke pas le dictionnaire brut du YAML mais l'instance `Params` validée
    de la classe de cas d'usage correspondante : les erreurs de paramètres sont donc
    détectées au chargement, pas à l'exécution.

    Attributs:
        index: Position du cas d'usage dans la liste (0, 1, 2…), pour les messages et le state.
        type: Identifiant du type de cas d'usage (ex. "user", "key").
        params: Instance pydantic validée des paramètres de ce cas d'usage.
    """

    # `params` est un modèle pydantic quelconque (celui de la classe de cas d'usage) :
    # on autorise donc les types arbitraires.
    model_config = ConfigDict(arbitrary_types_allowed=True)

    index: int
    type: str
    params: BaseModel


class Scenario(BaseModel):
    """Un scénario de qualification pour la phase 1.

    Les champs des phases suivantes (hypervisor, topology, upgrade…) ne sont pas créés
    maintenant mais le modèle est pensé pour les accueillir sans refonte.

    Attributs:
        name: Nom du scénario (sert aussi de nom de dossier dans runs/).
        nodes: Liste des nœuds CTM visés.
        usecases: Cas d'usage à exécuter, paramètres déjà validés.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str
    nodes: list[NodeConfig]
    usecases: list[UseCaseSpec]


# ---------------------------------------------------------------------------
# Secrets (.env / environnement)
# ---------------------------------------------------------------------------


class Secrets(BaseModel):
    """Secrets nécessaires à la phase 1, chargés depuis l'environnement.

    Les valeurs ne sont jamais écrites dans state.json ni dans les logs (CLAUDE.md §10).

    Attributs:
        ctm_admin_password: Mot de passe du compte admin de l'API CTM.
        qualif_test_user_password: Mot de passe des utilisateurs de test créés.
    """

    ctm_admin_password: str
    qualif_test_user_password: str


# Correspondance entre un attribut de `Secrets` et le nom EXACT de la variable
# d'environnement attendue. Sert à produire un message d'erreur précis quand un
# secret manque (CLAUDE.md §6).
_SECRET_ENV_VARS: dict[str, str] = {
    "ctm_admin_password": "CTM_ADMIN_PASSWORD",
    "qualif_test_user_password": "QUALIF_TEST_USER_PASSWORD",
}


# ---------------------------------------------------------------------------
# Fonctions de chargement
# ---------------------------------------------------------------------------


def _read_yaml(path: Path) -> dict[str, Any]:
    """Lit un fichier YAML et renvoie son contenu sous forme de dictionnaire.

    Args:
        path: Chemin du fichier YAML à lire.

    Returns:
        Le contenu du fichier (dictionnaire). Un fichier vide donne un dict vide.

    Raises:
        ConfigError: Si le fichier est absent, illisible, ou ne contient pas un mapping.
    """
    # Un fichier absent est une erreur de configuration explicite (pas un crash brut).
    if not path.exists():
        raise ConfigError(f"Fichier introuvable : {path}")

    # Lecture + parsing YAML. On attrape l'erreur de syntaxe pour la reformuler.
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML invalide dans {path} : {exc}") from exc

    # Un fichier vide est interprété par PyYAML comme None : on le traite comme {}.
    if raw is None:
        return {}

    # La racine doit être un mapping (dictionnaire), pas une liste ou une valeur scalaire.
    if not isinstance(raw, dict):
        raise ConfigError(f"Le fichier {path} doit contenir un mapping YAML en racine.")
    return raw


def load_lab(path: str | Path) -> LabConfig:
    """Charge et valide la configuration du lab depuis un fichier YAML.

    Args:
        path: Chemin de config/lab.yaml.

    Returns:
        La configuration du lab validée.

    Raises:
        ConfigError: Si le fichier est invalide ou si un champ ne respecte pas le modèle.
    """
    path = Path(path)
    data = _read_yaml(path)

    # Validation pydantic : toute erreur de type/champ devient un ConfigError lisible.
    try:
        return LabConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"Configuration de lab invalide ({path}) :\n{exc}") from exc


def load_scenario(path: str | Path) -> Scenario:
    """Charge et valide un scénario, y compris les paramètres de chaque cas d'usage.

    La validation des cas d'usage est faite ici, au chargement, pour que toute erreur
    de YAML apparaisse avant le moindre appel réseau (CLAUDE.md §4).

    Args:
        path: Chemin du fichier de scénario.

    Returns:
        Le scénario validé, avec les paramètres de chaque cas d'usage déjà typés.

    Raises:
        ConfigError: Si le fichier, un nœud, un type de cas d'usage ou un paramètre est invalide.
    """
    path = Path(path)
    data = _read_yaml(path)

    # On valide d'abord le nom et les nœuds (champs simples) via un modèle intermédiaire,
    # puis on traite les cas d'usage séparément pour produire des messages d'erreur précis.
    name = data.get("name")
    if not isinstance(name, str) or not name:
        raise ConfigError(f"Scénario {path} : le champ 'name' est obligatoire (chaîne non vide).")

    # Validation des nœuds par pydantic.
    try:
        nodes = [NodeConfig.model_validate(node) for node in data.get("nodes", [])]
    except ValidationError as exc:
        raise ConfigError(f"Scénario {path} : section 'nodes' invalide :\n{exc}") from exc
    if not nodes:
        raise ConfigError(f"Scénario {path} : au moins un nœud est requis dans 'nodes'.")

    # Validation des cas d'usage, un par un, contre le modèle Params de leur classe.
    specs = _validate_usecases(data.get("usecases", []), path)

    return Scenario(name=name, nodes=nodes, usecases=specs)


def _validate_usecases(raw_usecases: Any, path: Path) -> list[UseCaseSpec]:
    """Valide la liste des cas d'usage d'un scénario contre le registre des types connus.

    Chaque entrée doit avoir un champ `type` connu et des paramètres conformes au modèle
    `Params` de la classe correspondante.

    Args:
        raw_usecases: La valeur brute de la clé 'usecases' du YAML (devrait être une liste).
        path: Chemin du scénario, repris dans les messages d'erreur.

    Returns:
        La liste des cas d'usage validés, dans l'ordre du fichier.

    Raises:
        ConfigError: Type manquant/inconnu, ou paramètre invalide (avec fichier, index, type, champ).
    """
    # Import local (et non en tête de module) pour éviter un import circulaire :
    # usecases/base.py importe models.py (pour Context). Importer ici, au moment de
    # l'appel, garantit que le registre est déjà peuplé.
    from ctmqualif.usecases import USECASE_REGISTRY, get_usecase_class

    # La clé 'usecases' doit être une liste (éventuellement vide).
    if not isinstance(raw_usecases, list):
        raise ConfigError(f"Scénario {path} : 'usecases' doit être une liste.")

    specs: list[UseCaseSpec] = []
    for index, entry in enumerate(raw_usecases):
        # Chaque entrée doit être un mapping contenant au moins 'type'.
        if not isinstance(entry, dict):
            raise ConfigError(f"Scénario {path} : cas d'usage #{index} : doit être un mapping.")
        usecase_type = entry.get("type")
        if not usecase_type:
            raise ConfigError(f"Scénario {path} : cas d'usage #{index} : champ 'type' manquant.")

        # On récupère la classe correspondant au type ; un type inconnu liste les types valides.
        try:
            usecase_class = get_usecase_class(usecase_type)
        except KeyError:
            known = ", ".join(sorted(USECASE_REGISTRY)) or "(aucun)"
            raise ConfigError(
                f"Scénario {path} : cas d'usage #{index} : type inconnu "
                f"'{usecase_type}'. Types disponibles : {known}."
            ) from None

        # On valide les paramètres (toutes les clés sauf 'type') avec le modèle Params.
        params_data = {key: value for key, value in entry.items() if key != "type"}
        try:
            params = usecase_class.Params.model_validate(params_data)
        except ValidationError as exc:
            raise ConfigError(
                f"Scénario {path} : cas d'usage #{index} (type '{usecase_type}') : "
                f"paramètres invalides :\n{exc}"
            ) from exc

        specs.append(UseCaseSpec(index=index, type=usecase_type, params=params))

    return specs


def load_secrets() -> Secrets:
    """Charge les secrets depuis .env puis l'environnement, en validant leur présence.

    Un secret manquant lève une erreur qui donne le nom EXACT de la variable attendue
    (CLAUDE.md §6).

    Returns:
        Les secrets validés.

    Raises:
        ConfigError: Si une variable d'environnement attendue est absente ou vide.
    """
    # `load_dotenv` lit le fichier .env s'il existe. Il ne remplace pas une variable
    # déjà présente dans l'environnement (comportement par défaut), ce qui permet de
    # surcharger un secret sans toucher au fichier.
    load_dotenv()

    # On récupère chaque secret par son nom de variable et on signale le premier manquant.
    values: dict[str, str] = {}
    for attr, env_name in _SECRET_ENV_VARS.items():
        value = os.environ.get(env_name)
        if not value:
            raise ConfigError(
                f"Secret manquant : la variable d'environnement '{env_name}' est "
                f"absente ou vide (voir .env.example)."
            )
        values[attr] = value

    return Secrets(**values)
