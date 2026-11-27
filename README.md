# ctm-qualif

Automatisation de la **qualification des versions de Thales CipherTrust Manager (CTM)** :
création d'un état initial (utilisateurs, clés…), vérification qu'il est sain, puis — dans les
phases suivantes — upgrade et re-vérification.

> **État : phase 1 (socle).** Disponible : connexion à l'API, cas d'usage `user` et `key`,
> commandes `check`, `seed`, `verify`, `cleanup`. Pas encore d'upgrade, d'hyperviseur ni de rapport
> fichier. Voir `CLAUDE.md` pour l'architecture complète et le découpage en phases.

## Prérequis

- Python ≥ 3.11
- Un CTM **déjà allumé et configuré**, joignable en HTTPS depuis la machine qui exécute l'outil.

## Installation

### Linux

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### Windows (PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

Vérifier l'installation :

```bash
qualif --help          # doit lister check, seed, verify, cleanup
```

## Configuration

1. **Config du lab** : copier le modèle et l'adapter.
   ```bash
   cp config/lab.example.yaml config/lab.yaml
   ```
   Renseigner au minimum `ctm.admin_username` et, si besoin, les options TLS/timeout.

2. **Secrets** : copier le modèle `.env` et renseigner les mots de passe.
   ```bash
   cp .env.example .env
   ```
   | Variable | Rôle |
   |---|---|
   | `CTM_ADMIN_PASSWORD` | mot de passe du compte admin de l'API CTM |
   | `QUALIF_TEST_USER_PASSWORD` | mot de passe des utilisateurs de test créés |

   Les secrets ne sont jamais écrits dans les logs, `state.json` ou la console.

3. **Scénario** : adapter `scenarios/exemple_mono.yaml` (surtout l'`host` du nœud).

## Commandes de la phase 1

```bash
qualif check   scenarios/exemple_mono.yaml   # teste la connexion, affiche la version du CTM
qualif seed    scenarios/exemple_mono.yaml   # crée un utilisateur et une clé de test
qualif verify  scenarios/exemple_mono.yaml   # vérifie que tout est présent et fonctionnel
qualif cleanup scenarios/exemple_mono.yaml   # supprime les objets créés par le seed
```

Options communes :

- `--lab <chemin>` : chemin de la config du lab (défaut `config/lab.yaml`).
- `-v`, `--verbose` : logs détaillés (DEBUG) et tracebacks complètes.
- `verify` / `cleanup` : `--run <dossier>` pour cibler un run précis (défaut : le plus récent).
- `cleanup` : `--yes` pour ne pas demander de confirmation.

`verify` renvoie le **code de sortie 1** si au moins un contrôle échoue.

## Sorties des runs

Chaque `seed` crée un dossier horodaté :

```
runs/<scenario>/<AAAAMMJJ-HHMMSS>/
├── state.json      # objets créés (ids, ciphertext de référence — jamais de secret)
└── (phases suivantes : logs, dumps, rapport…)
```

Le fichier `runs/<scenario>/LATEST` pointe vers le dernier run.

## Développement

```bash
ruff format . && ruff check .   # formatage + lint (longueur de ligne 100)
pytest                          # tests unitaires (API mockée, aucun accès réseau)
```

## Avertissement API

Aucune doc API n'a été fournie pour cette phase : les endpoints utilisés sont les plus probables
mais **non confirmés** (marqués `À VÉRIFIER` dans le code et dans `docs/api-endpoints.md`). Les
confirmer sur le playground de la version qualifiée avant usage en production.
