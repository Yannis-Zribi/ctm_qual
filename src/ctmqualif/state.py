"""Gestion des dossiers de run et du fichier state.json.

Chaque exécution (seed) crée un dossier horodaté sous runs/<scenario>/<AAAAMMJJ-HHMMSS>/.
Le state.json y enregistre les objets créés, pour que verify et cleanup puissent les retrouver
même dans une session ultérieure. L'écriture est atomique pour qu'un arrêt brutal ne laisse
jamais un state.json à moitié écrit (CLAUDE.md §3, phase 1).

Le run le plus récent est pointé par un fichier texte LATEST (et NON un lien symbolique, pour
rester compatible Windows : CLAUDE.md §8).

Utilisé par : runner.py (seed/verify/cleanup) et cli.py (résolution du run par défaut).
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from ctmqualif.errors import ConfigError

# Racine de tous les runs. Chemin relatif au répertoire de travail courant (le projet).
RUNS_ROOT = Path("runs")

# Nom du fichier qui pointe vers le dernier run d'un scénario (contenu : nom du dossier).
LATEST_FILENAME = "LATEST"

# Nom du fichier d'état dans un dossier de run.
STATE_FILENAME = "state.json"

# Format d'horodatage des dossiers de run : AAAAMMJJ-HHMMSS (triable alphabétiquement = chronologiquement).
_TIMESTAMP_FORMAT = "%Y%m%d-%H%M%S"


def new_run_dir(scenario: str) -> Path:
    """Crée et renvoie un nouveau dossier de run horodaté pour un scénario.

    Met aussi à jour le fichier LATEST du scénario pour pointer vers ce nouveau run.

    Args:
        scenario: Nom du scénario (sert de nom de sous-dossier).

    Returns:
        Le chemin du dossier de run créé.
    """
    # Horodatage local au moment de l'appel (ex. 20261118-143005).
    timestamp = datetime.now().strftime(_TIMESTAMP_FORMAT)
    run_dir = RUNS_ROOT / scenario / timestamp
    # On crée toute l'arborescence ; parents=True couvre le cas où runs/<scenario> n'existe pas.
    run_dir.mkdir(parents=True, exist_ok=True)

    # On enregistre le nom du dossier dans LATEST pour que verify/cleanup le retrouvent.
    latest_file = RUNS_ROOT / scenario / LATEST_FILENAME
    latest_file.write_text(timestamp, encoding="utf-8")

    return run_dir


def latest_run_dir(scenario: str) -> Path:
    """Renvoie le dossier du run le plus récent d'un scénario (via le fichier LATEST).

    Args:
        scenario: Nom du scénario.

    Returns:
        Le chemin du dernier dossier de run.

    Raises:
        ConfigError: Si aucun run n'existe encore (pas de fichier LATEST), ou si le dossier
            pointé a disparu.
    """
    latest_file = RUNS_ROOT / scenario / LATEST_FILENAME
    # Sans fichier LATEST, aucun seed n'a été exécuté pour ce scénario.
    if not latest_file.exists():
        raise ConfigError(
            f"Aucun run trouvé pour le scénario '{scenario}'. Lance d'abord 'qualif seed'."
        )

    # Le fichier LATEST contient le nom du dossier horodaté.
    timestamp = latest_file.read_text(encoding="utf-8").strip()
    run_dir = RUNS_ROOT / scenario / timestamp
    # Le dossier pointé doit exister (il a pu être supprimé manuellement).
    if not run_dir.exists():
        raise ConfigError(
            f"Le dernier run de '{scenario}' ({timestamp}) est introuvable sur le disque."
        )
    return run_dir


def load_state(run_dir: Path) -> dict[str, Any]:
    """Charge le state.json d'un dossier de run.

    Args:
        run_dir: Dossier du run.

    Returns:
        Le contenu de state.json sous forme de dictionnaire.

    Raises:
        ConfigError: Si state.json est absent ou illisible.
    """
    state_file = run_dir / STATE_FILENAME
    if not state_file.exists():
        raise ConfigError(f"state.json introuvable dans {run_dir}.")
    # Lecture + parsing. Une erreur de JSON signale un fichier corrompu.
    try:
        return json.loads(state_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"state.json corrompu dans {run_dir} : {exc}") from exc


def save_state(run_dir: Path, state: dict[str, Any]) -> None:
    """Écrit state.json de façon atomique (fichier temporaire puis remplacement).

    L'écriture atomique garantit qu'un seed interrompu ne laisse jamais un state.json
    tronqué : soit l'ancien contenu, soit le nouveau, jamais un mélange.

    Args:
        run_dir: Dossier du run.
        state: Dictionnaire d'état à sérialiser en JSON.
    """
    state_file = run_dir / STATE_FILENAME
    # Fichier temporaire dans le MÊME dossier (os.replace n'est atomique que sur le même
    # système de fichiers). Suffixe .tmp explicite.
    tmp_file = run_dir / (STATE_FILENAME + ".tmp")

    # Sérialisation lisible (indent) et en UTF-8 sans échappement ASCII agressif.
    tmp_file.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")

    # Remplacement atomique : à cet instant précis, state.json devient le nouveau contenu.
    os.replace(tmp_file, state_file)
