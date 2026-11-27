"""Orchestration des étapes de la phase 1 : check, seed, verify, cleanup.

Le runner enchaîne les étapes et appelle les autres modules (cas d'usage, client, state).
Il ne fait JAMAIS de HTTP lui-même (CLAUDE.md §4) : il passe toujours par les cas d'usage
ou par le client via le contexte. L'affichage est réservé à cli.py.

Chaque étape correspond à une étape numérotée du pipeline de CLAUDE.md §5 : les commentaires
reprennent cette numérotation.

Utilisé par : cli.py.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ctmqualif import state as state_module
from ctmqualif.ctm.client import CTMClient
from ctmqualif.errors import QualifError
from ctmqualif.models import LabConfig, NodeConfig, Scenario, Secrets, UseCaseSpec
from ctmqualif.usecases import CheckResult, Context, get_usecase_class

logger = logging.getLogger(__name__)


def check(lab: LabConfig, scenario: Scenario, secrets: Secrets) -> list[dict[str, str]]:
    """Teste la connexion à chaque nœud et récupère sa version (étape de diagnostic).

    Args:
        lab: Configuration du lab.
        scenario: Scénario (pour la liste des nœuds).
        secrets: Secrets (mot de passe admin).

    Returns:
        Une liste de dicts {"node", "host", "version"} pour affichage par la CLI.

    Raises:
        QualifError: Si un nœud est injoignable ou refuse l'authentification.
    """
    results: list[dict[str, str]] = []
    # On interroge chaque nœud du scénario pour confirmer qu'il répond et afficher sa version.
    for node in scenario.nodes:
        client = _make_client(lab, node, secrets)
        # Connexion explicite : lève CTMApiError si les identifiants/réseau posent problème.
        client.login()
        info = client.get_system_info()
        version = _extract_version(info)
        results.append({"node": node.name, "host": node.host, "version": version})
    return results


def seed(lab: LabConfig, scenario: Scenario, secrets: Secrets) -> Path:
    """Crée tous les objets des cas d'usage sur le nœud principal et sauvegarde l'état.

    Correspond à l'étape 3 (seed) du pipeline (CLAUDE.md §5). Le state.json est réécrit
    APRÈS CHAQUE création, pour qu'un seed interrompu reste nettoyable.

    Args:
        lab: Configuration du lab.
        scenario: Scénario (nœuds + cas d'usage validés).
        secrets: Secrets.

    Returns:
        Le dossier de run créé (contient state.json).

    Raises:
        QualifError: Si une création échoue (le state déjà écrit reste exploitable par cleanup).
    """
    # Pour la phase 1, le seed s'applique au nœud principal (le premier déclaré).
    primary = scenario.nodes[0]
    client = _make_client(lab, primary, secrets)
    client.login()

    # On lit la version au moment du seed (tracée dans le state pour le futur diff d'upgrade).
    version_at_seed = _extract_version(client.get_system_info())

    # Création du dossier de run et initialisation du state.
    run_dir = state_module.new_run_dir(scenario.name)
    state: dict[str, Any] = {
        "scenario": scenario.name,
        "created_at": datetime.now(UTC).isoformat(),
        "ctm_version_at_seed": version_at_seed,
        "usecases": [],
    }
    # On écrit un state initial tout de suite : même sans aucune création, le dossier est cohérent.
    state_module.save_state(run_dir, state)

    ctx = _make_context(client, primary, lab, secrets, run_dir, step="seed")

    # --- Étape 3 : seed --- (CLAUDE.md §5)
    # On crée chaque cas d'usage dans l'ordre du scénario et on sauvegarde après chacun.
    for spec in scenario.usecases:
        usecase = get_usecase_class(spec.type)(spec.params, ctx)
        logger.info("Seed du cas d'usage #%s (type '%s')…", spec.index, spec.type)
        saved = usecase.create()
        # On enregistre l'objet créé immédiatement (reprise/cleanup possibles même si la
        # création suivante échoue).
        state["usecases"].append(
            {
                "index": spec.index,
                "type": spec.type,
                "params": spec.params.model_dump(),
                "saved": saved,
            }
        )
        state_module.save_state(run_dir, state)

    logger.info("Seed terminé : %s cas d'usage créés.", len(scenario.usecases))
    return run_dir


def verify(
    lab: LabConfig, scenario: Scenario, secrets: Secrets, run_dir: Path
) -> list[CheckResult]:
    """Rejoue verify() de chaque cas d'usage sur chaque nœud, et agrège les résultats.

    Correspond aux étapes 4/7 (baseline / post-upgrade) du pipeline. Une exception
    inattendue dans un verify() devient un CheckResult(ok=False, check="exception") et
    le traitement continue avec les cas suivants (CLAUDE.md §4).

    Args:
        lab: Configuration du lab.
        scenario: Scénario (nœuds + cas d'usage).
        secrets: Secrets.
        run_dir: Dossier du run contenant state.json.

    Returns:
        La liste de tous les CheckResult, tous nœuds confondus.
    """
    # On relit l'état produit au seed (objets créés et données nécessaires à verify).
    state = state_module.load_state(run_dir)
    # Index → spec, pour retrouver les paramètres validés correspondant à chaque objet sauvé.
    specs_by_index = {spec.index: spec for spec in scenario.usecases}

    all_results: list[CheckResult] = []
    # On vérifie sur chaque nœud : en mono-nœud c'est le seul, en cluster (phases suivantes)
    # cela permet de contrôler la réplication.
    for node in scenario.nodes:
        client = _make_client(lab, node, secrets)
        client.login()
        ctx = _make_context(client, node, lab, secrets, run_dir, step="verify")

        # Pour chaque objet enregistré au seed, on relance la vérification du cas d'usage.
        for entry in state["usecases"]:
            all_results.extend(_verify_one(entry, specs_by_index, ctx))

    return all_results


def _verify_one(
    entry: dict[str, Any], specs_by_index: dict[int, UseCaseSpec], ctx: Context
) -> list[CheckResult]:
    """Rejoue verify() d'un seul cas d'usage enregistré, en capturant toute exception.

    Args:
        entry: Entrée du state ({index, type, params, saved}).
        specs_by_index: Specs du scénario indexées par leur position.
        ctx: Contexte d'exécution du nœud courant.

    Returns:
        Les CheckResult du cas d'usage, ou un unique CheckResult "exception" en cas d'erreur.
    """
    index = entry["index"]
    spec = specs_by_index.get(index)
    # Garde-fou : le state pourrait référencer un cas d'usage absent du scénario courant.
    if spec is None:
        return [
            CheckResult(
                usecase=entry["type"],
                check="exception",
                ok=False,
                detail=f"cas d'usage #{index} absent du scénario courant",
                node=ctx.node_name,
            )
        ]

    usecase = get_usecase_class(spec.type)(spec.params, ctx)
    try:
        # Vérification normale : renvoie une liste de CheckResult (dont certains peuvent être KO).
        return usecase.verify(entry["saved"])
    except Exception as exc:
        # Une exception inattendue ne doit pas interrompre les autres vérifications :
        # on la transforme en contrôle KO et on logue la trace complète pour le débogage.
        logger.exception("Exception pendant verify() du cas d'usage '%s'.", spec.type)
        return [
            CheckResult(
                usecase=spec.type,
                check="exception",
                ok=False,
                detail=f"exception inattendue : {exc}",
                node=ctx.node_name,
            )
        ]


def cleanup(lab: LabConfig, scenario: Scenario, secrets: Secrets, run_dir: Path) -> None:
    """Supprime les objets créés, dans l'ordre INVERSE de leur création.

    Args:
        lab: Configuration du lab.
        scenario: Scénario.
        secrets: Secrets.
        run_dir: Dossier du run contenant state.json.

    Raises:
        QualifError: Si au moins une suppression a échoué (après avoir tenté toutes les autres).
    """
    state = state_module.load_state(run_dir)
    specs_by_index = {spec.index: spec for spec in scenario.usecases}

    # Le cleanup s'applique au nœud principal (celui où le seed a créé les objets).
    primary = scenario.nodes[0]
    client = _make_client(lab, primary, secrets)
    client.login()
    ctx = _make_context(client, primary, lab, secrets, run_dir, step="cleanup")

    # Ordre inverse de création : on défait d'abord ce qui a été fait en dernier.
    errors: list[str] = []
    for entry in reversed(state["usecases"]):
        spec = specs_by_index.get(entry["index"])
        if spec is None:
            # On ne sait pas reconstruire ce cas d'usage : on le signale sans bloquer les autres.
            errors.append(f"cas d'usage #{entry['index']} absent du scénario courant")
            continue
        usecase = get_usecase_class(spec.type)(spec.params, ctx)
        try:
            usecase.cleanup(entry["saved"])
        except QualifError as exc:
            # On continue le nettoyage des autres objets, mais on mémorise l'échec.
            logger.error("Échec du cleanup du cas d'usage '%s' : %s", spec.type, exc)
            errors.append(f"{spec.type} : {exc}")

    # Si des suppressions ont échoué, on le signale clairement à la fin.
    if errors:
        raise QualifError(
            "Cleanup partiel : certaines suppressions ont échoué :\n- " + "\n- ".join(errors)
        )
    logger.info("Cleanup terminé.")


# ---------------------------------------------------------------------------
# Helpers internes (construction des clients et du contexte)
# ---------------------------------------------------------------------------


def _make_client(lab: LabConfig, node: NodeConfig, secrets: Secrets) -> CTMClient:
    """Construit un CTMClient pour un nœud à partir de la config du lab et des secrets.

    Args:
        lab: Configuration du lab (paramètres TLS/timeout/compte admin).
        node: Nœud visé.
        secrets: Secrets (mot de passe admin).

    Returns:
        Un CTMClient non encore connecté (appeler login()).
    """
    # La vérification TLS vaut soit un booléen, soit le chemin d'un bundle CA si fourni.
    verify: bool | str = (
        lab.ctm.ca_bundle if (lab.ctm.verify_tls and lab.ctm.ca_bundle) else lab.ctm.verify_tls
    )
    return CTMClient(
        host=node.host,
        username=lab.ctm.admin_username,
        password=secrets.ctm_admin_password,
        verify=verify,
        timeout=lab.ctm.request_timeout,
    )


def _make_context(
    client: CTMClient,
    node: NodeConfig,
    lab: LabConfig,
    secrets: Secrets,
    run_dir: Path,
    step: str,
) -> Context:
    """Construit le Context passé aux cas d'usage pour un nœud donné.

    Args:
        client: Client CTM du nœud (déjà connecté).
        node: Nœud courant.
        lab: Configuration du lab.
        secrets: Secrets.
        run_dir: Dossier du run.
        step: Étape en cours (ex. "seed", "verify").

    Returns:
        Le Context prêt à être passé à un cas d'usage.
    """
    return Context(
        ctm=client,
        node_name=node.name,
        lab=lab,
        secrets=secrets,
        run_dir=run_dir,
        step=step,
    )


def _extract_version(system_info: dict[str, Any]) -> str:
    """Extrait la version du CTM de la réponse system/info.

    Args:
        system_info: Réponse de get_system_info().

    Returns:
        La version sous forme de chaîne, ou "inconnue" si le champ est absent.
    """
    # À VÉRIFIER : nom exact du champ de version dans /system/info (on essaie "version").
    version = system_info.get("version")
    return str(version) if version else "inconnue"
