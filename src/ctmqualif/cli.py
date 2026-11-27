"""Interface en ligne de commande de ctm-qualif (phase 1).

Ce module ne contient AUCUNE logique métier (CLAUDE.md §4) : il parse les arguments, appelle
le runner, et affiche les résultats avec rich. Les erreurs attendues (`QualifError`) sont
affichées proprement, sans traceback, sauf en mode verbeux (-v).

Commandes de la phase 1 : check, seed, verify, cleanup.
Point d'entrée déclaré dans pyproject.toml : `qualif = "ctmqualif.cli:app"`.
"""

from __future__ import annotations

import logging
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from ctmqualif import runner
from ctmqualif import state as state_module
from ctmqualif.errors import QualifError
from ctmqualif.models import load_lab, load_scenario, load_secrets

# Application Typer : `no_args_is_help` affiche l'aide si on tape juste `qualif`.
app = typer.Typer(
    no_args_is_help=True, add_completion=False, help="Qualification des versions CTM."
)

# Consoles rich : une pour la sortie normale, une pour les erreurs (stderr).
console = Console()
error_console = Console(stderr=True)

# Valeur par défaut du chemin de configuration du lab.
_DEFAULT_LAB_PATH = "config/lab.yaml"


def _setup_logging(verbose: bool) -> None:
    """Configure le logging console pour la phase 1 (le log fichier viendra en phase 2).

    Args:
        verbose: Si True, niveau DEBUG (toutes les requêtes HTTP) ; sinon niveau INFO.
    """
    # En mode verbeux on veut tout voir (y compris les DEBUG du client) ; sinon on reste sobre.
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(level=level, format="%(levelname)s %(name)s: %(message)s")


def _fail(exc: QualifError, verbose: bool) -> None:
    """Affiche une erreur attendue et termine le programme avec le code 1.

    Args:
        exc: L'erreur à afficher.
        verbose: Si True, on relance l'exception pour obtenir la traceback complète.

    Raises:
        QualifError: Ré-émise telle quelle en mode verbeux (pour la traceback).
    """
    # En mode verbeux, on laisse remonter l'exception pour afficher la pile d'appels.
    if verbose:
        raise exc
    # Sinon, message propre en rouge et sortie en erreur.
    error_console.print(f"[bold red]Erreur :[/bold red] {exc}")
    raise typer.Exit(code=1)


@app.command()
def check(
    scenario_path: Path = typer.Argument(..., help="Chemin du fichier de scénario."),
    lab: Path = typer.Option(_DEFAULT_LAB_PATH, "--lab", help="Chemin de la config du lab."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Logs détaillés + tracebacks."),
) -> None:
    """Teste la connexion aux nœuds du scénario et affiche la version de chaque CTM."""
    _setup_logging(verbose)
    try:
        # Chargement + validation de toute la configuration AVANT tout appel réseau.
        lab_config = load_lab(lab)
        scenario = load_scenario(scenario_path)
        secrets = load_secrets()
        # Diagnostic de connexion/version par le runner.
        results = runner.check(lab_config, scenario, secrets)
    except QualifError as exc:
        _fail(exc, verbose)
        return

    # Affichage d'un tableau récapitulatif (nœud, hôte, version).
    table = Table(title="Connexion aux nœuds CTM")
    table.add_column("Nœud")
    table.add_column("Hôte")
    table.add_column("Version")
    for row in results:
        table.add_row(row["node"], row["host"], row["version"])
    console.print(table)


@app.command()
def seed(
    scenario_path: Path = typer.Argument(..., help="Chemin du fichier de scénario."),
    lab: Path = typer.Option(_DEFAULT_LAB_PATH, "--lab", help="Chemin de la config du lab."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Logs détaillés + tracebacks."),
) -> None:
    """Crée les objets de test (utilisateur, clé…) et enregistre l'état du run."""
    _setup_logging(verbose)
    try:
        lab_config = load_lab(lab)
        scenario = load_scenario(scenario_path)
        secrets = load_secrets()
        # Création des objets ; renvoie le dossier de run créé.
        run_dir = runner.seed(lab_config, scenario, secrets)
    except QualifError as exc:
        _fail(exc, verbose)
        return

    # Confirmation visuelle de ce qui a été fait, et où l'état est enregistré.
    console.print(f"[green]Seed terminé.[/green] État enregistré dans : [bold]{run_dir}[/bold]")


@app.command()
def verify(
    scenario_path: Path = typer.Argument(..., help="Chemin du fichier de scénario."),
    lab: Path = typer.Option(_DEFAULT_LAB_PATH, "--lab", help="Chemin de la config du lab."),
    run: Path | None = typer.Option(
        None, "--run", help="Dossier de run à vérifier (défaut : le plus récent)."
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Logs détaillés + tracebacks."),
) -> None:
    """Vérifie que les objets créés sont toujours présents et fonctionnels."""
    _setup_logging(verbose)
    try:
        lab_config = load_lab(lab)
        scenario = load_scenario(scenario_path)
        secrets = load_secrets()
        # Résolution du dossier de run : celui donné, sinon le plus récent du scénario.
        run_dir = run if run is not None else state_module.latest_run_dir(scenario.name)
        # Exécution des vérifications sur tous les nœuds.
        results = runner.verify(lab_config, scenario, secrets, run_dir)
    except QualifError as exc:
        _fail(exc, verbose)
        return

    # Affichage d'un tableau coloré des contrôles.
    table = Table(title=f"Vérifications ({run_dir})")
    table.add_column("Nœud")
    table.add_column("Cas d'usage")
    table.add_column("Contrôle")
    table.add_column("Résultat")
    table.add_column("Détail")
    for result in results:
        # Couleur selon le résultat du contrôle (vert = OK, rouge = KO).
        status = "[green]OK[/green]" if result.ok else "[red]KO[/red]"
        table.add_row(result.node, result.usecase, result.check, status, result.detail)
    console.print(table)

    # Code de sortie 1 si au moins un contrôle est KO (critère d'acceptation de la phase 1).
    if any(not result.ok for result in results):
        raise typer.Exit(code=1)


@app.command()
def cleanup(
    scenario_path: Path = typer.Argument(..., help="Chemin du fichier de scénario."),
    lab: Path = typer.Option(_DEFAULT_LAB_PATH, "--lab", help="Chemin de la config du lab."),
    run: Path | None = typer.Option(
        None, "--run", help="Dossier de run à nettoyer (défaut : le plus récent)."
    ),
    yes: bool = typer.Option(False, "--yes", help="Ne pas demander de confirmation."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Logs détaillés + tracebacks."),
) -> None:
    """Supprime les objets créés par le seed (action destructive, confirmée par défaut)."""
    _setup_logging(verbose)
    try:
        lab_config = load_lab(lab)
        scenario = load_scenario(scenario_path)
        secrets = load_secrets()
        run_dir = run if run is not None else state_module.latest_run_dir(scenario.name)

        # On montre ce qui va être supprimé avant de demander confirmation (CLAUDE.md §10).
        state = state_module.load_state(run_dir)
        _print_cleanup_preview(state, run_dir)

        # Confirmation interactive, sauf si --yes a été passé.
        if not yes and not typer.confirm("Confirmer la suppression de ces objets ?"):
            console.print("Annulé.")
            raise typer.Exit(code=0)

        runner.cleanup(lab_config, scenario, secrets, run_dir)
    except QualifError as exc:
        _fail(exc, verbose)
        return

    console.print("[green]Cleanup terminé.[/green]")


def _print_cleanup_preview(state: dict, run_dir: Path) -> None:
    """Affiche la liste des objets qui seront supprimés par le cleanup.

    Args:
        state: Contenu de state.json.
        run_dir: Dossier du run concerné.
    """
    table = Table(title=f"Objets à supprimer ({run_dir})")
    table.add_column("Type")
    table.add_column("Nom / identifiant")
    for entry in state.get("usecases", []):
        saved = entry.get("saved", {})
        # On affiche le nom lisible si disponible, sinon l'identifiant brut.
        label = saved.get("name") or saved.get("username") or str(saved)
        table.add_row(entry.get("type", "?"), str(label))
    console.print(table)
