# Changelog

Toutes les évolutions notables du projet, une entrée par phase.

## Phase 1 — Socle, client API CTM, cas d'usage `user` et `key`

Première version. Met en place le socle du projet et la boucle
seed → verify → cleanup contre un CTM déjà allumé.

### Ajouté

- Squelette du projet : `pyproject.toml` (point d'entrée `qualif`), `.gitignore`,
  `.env.example`, `README.md`, `docs/api-endpoints.md`.
- `errors.py` : hiérarchie d'exceptions (`QualifError`, `ConfigError`, `CTMApiError`,
  `UseCaseError`).
- `models.py` : modèles pydantic `LabConfig`, `Scenario`, `Secrets` + chargement/validation,
  avec validation des paramètres de chaque cas d'usage **au chargement du scénario**.
- `ctm/client.py` : `CTMClient` (session + retry transitoire, auth JWT avec refresh et
  retentative sur 401, `_request` unique, pagination `_list_all`, méthodes users/keys/crypto).
- `usecases/base.py` : interface `UseCase`, `CheckResult`, `Context`, registre `@register`,
  garde-fou de préfixe `qualif-`.
- `usecases/user.py` et `usecases/key.py` : cas d'usage `user` et `key` (create/verify/cleanup),
  avec contrôle de déchiffrement d'un ciphertext de référence (AES-GCM).
- `state.py` : dossiers de run horodatés, fichier `LATEST`, `state.json` en écriture atomique.
- `runner.py` : orchestration `check` / `seed` / `verify` / `cleanup`.
- `cli.py` : commandes Typer `check`, `seed`, `verify`, `cleanup` (affichage rich).
- Fichiers d'exemple commentés : `config/lab.example.yaml`, `scenarios/exemple_mono.yaml`.
- Tests unitaires (API HTTP mockée, aucun accès réseau).

### À vérifier

- Tous les endpoints et formats de réponse CTM (aucune doc fournie) : voir
  `docs/api-endpoints.md`. Calés sur une cible CTM 2.23.
