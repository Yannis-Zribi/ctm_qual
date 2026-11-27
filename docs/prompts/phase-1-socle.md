# Phase 1 : socle, client API CTM, cas d'usage `user` et `key`

## Avant de coder

1. Lis `CLAUDE.md` en entier, en particulier les §4 (architecture), §7 (API), §9 (commentaires)
   et §10 (sécurité).
2. Si le dossier `docs/ctm-api/` existe, lis-le : c'est la doc API de référence.
3. Présente-moi ton **plan** : fichiers à créer, classes et fonctions principales, choix
   techniques, et la liste des endpoints que tu comptes utiliser avec ton niveau de certitude.
4. Pose tes questions sur les points ambigus.
5. **Attends ma validation avant d'écrire du code.**

---

## Objectif de la phase

À la fin de cette phase, je dois pouvoir faire ceci contre un CTM **déjà allumé et configuré** :

```bash
qualif check   scenarios/exemple_mono.yaml   # teste la connexion, affiche la version du CTM
qualif seed    scenarios/exemple_mono.yaml   # crée un utilisateur et une clé de test
qualif verify  scenarios/exemple_mono.yaml   # vérifie que tout est présent et fonctionnel
qualif cleanup scenarios/exemple_mono.yaml   # supprime les objets créés par le seed
```

Il n'y a encore ni hyperviseur, ni upgrade, ni rapport fichier.

---

## Périmètre

### 1. Squelette du projet

- `pyproject.toml` :
  - nom `ctm-qualif`, package `ctmqualif` dans `src/` ;
  - point d'entrée `qualif = "ctmqualif.cli:app"` ;
  - dépendances : `requests`, `pydantic>=2`, `pyyaml`, `typer`, `rich`, `python-dotenv` ;
  - extra `dev` : `pytest`, `responses`, `ruff` ;
  - configuration ruff : longueur de ligne 100.
- `.gitignore` : `.venv/`, `.env`, `runs/`, `config/lab.yaml`, `__pycache__/`, `*.egg-info/`.
- `.env.example` : `CTM_ADMIN_PASSWORD=` et `QUALIF_TEST_USER_PASSWORD=`, chacune avec un
  commentaire.
- `README.md` : présentation, installation (Linux et Windows), configuration, commandes de la phase.
- `CHANGELOG.md` : entrée « Phase 1 ».
- `docs/api-endpoints.md` : tableau des endpoints utilisés (voir CLAUDE.md §7).

### 2. `errors.py`

Hiérarchie simple et commentée :
- `QualifError` (base) ;
- `ConfigError` : YAML invalide, secret manquant ;
- `CTMApiError` : erreur HTTP du CTM (attributs : `status_code`, `method`, `path`, `message`) ;
- `UseCaseError` : erreur métier dans un cas d'usage (ex. l'objet existe déjà).

### 3. `models.py` : configuration et scénario

- **`LabConfig`** (chargé depuis `config/lab.yaml`). Pour cette phase, seulement :
  ```yaml
  ctm:
    admin_username: admin       # compte utilisé pour l'API
    verify_tls: false           # vérifier le certificat HTTPS du CTM
    ca_bundle: null             # chemin vers une CA si verify_tls est true
    request_timeout: 30         # timeout (secondes) de chaque requête HTTP
  ```
- **`Scenario`** (chargé depuis `scenarios/*.yaml`). Pour cette phase, seulement :
  ```yaml
  name: exemple-mono            # nom du scénario (sert aussi de nom de dossier dans runs/)
  nodes:
    - name: ctm-q1              # nom logique du nœud (affiché dans les résultats)
      host: 10.0.0.11           # IP ou FQDN du CTM
  usecases:
    - type: user
      username: qualif-alice
      groups: [Key Users]
    - type: key
      name: qualif-aes256
      algorithm: aes
      size: 256
  ```
  Concevoir les modèles pour qu'on puisse ajouter des champs dans les phases suivantes
  (`hypervisor`, `topology`, `upgrade`…) **sans** les créer maintenant.
- **`Secrets`** : chargé depuis l'environnement (`python-dotenv` lit `.env`). Un secret manquant
  lève `ConfigError` avec le nom exact de la variable.
- Fonctions `load_lab(path)` et `load_scenario(path)`.
- **Validation des paramètres de chaque cas d'usage au chargement** : chaque entrée de `usecases`
  est validée avec le modèle `Params` de la classe correspondante. Le message d'erreur indique le
  fichier, l'index du cas d'usage, son type et le champ fautif. Un `type` inconnu donne la liste des
  types disponibles.

### 4. `ctm/client.py` : `CTMClient`

Mapping fin de l'API, **sans logique métier** (CLAUDE.md §4 et §7).

- Constructeur : `host`, `username`, `password`, `verify` (bool ou chemin CA), `timeout`.
- Une `requests.Session` avec la base URL `https://<host>`.
- Une **retry HTTP transitoire** (erreurs de connexion, 502/503/504) via `urllib3.Retry` monté sur la
  session. Pas de dépendance supplémentaire.
- **Authentification** :
  - `login()` : `POST /api/v1/auth/tokens` ;
  - le JWT est renouvelé avant expiration (à partir de la durée renvoyée), via le refresh token ;
  - en cas de 401, on renouvelle et on retente **une seule fois**.
- `_request(method, path, **kwargs)` : point de passage unique de toutes les requêtes. Il applique
  le timeout, logue en DEBUG `méthode + chemin + code retour` (jamais les corps d'authentification)
  et lève `CTMApiError` avec le message extrait du corps de réponse.
- `_list_all(path, params)` : gère la pagination `skip`/`limit` et renvoie la liste complète.
- Méthodes publiques de cette phase (une méthode = un endpoint ; chemins à confirmer selon §7) :

  | Méthode Python | Rôle | Endpoint probable |
  |---|---|---|
  | `get_system_info()` | version, nom, etc. | `GET /api/v1/system/info` |
  | `list_users(username=None)` | lister/filtrer | `GET /api/v1/usermgmt/users` |
  | `get_user(user_id)` | | `GET /api/v1/usermgmt/users/{id}` |
  | `create_user(username, password, **extra)` | | `POST /api/v1/usermgmt/users` |
  | `delete_user(user_id)` | | `DELETE /api/v1/usermgmt/users/{id}` |
  | `add_user_to_group(group, user_id)` | | `POST /api/v1/usermgmt/groups/{group}/users/{id}` |
  | `list_user_groups(user_id)` | | à déterminer |
  | `check_credentials(username, password)` | tente une auth **sans** toucher à la session admin, renvoie `bool` | `POST /api/v1/auth/tokens` |
  | `list_keys(name=None)` | | `GET /api/v1/vault/keys2` |
  | `get_key(key_id)` | | `GET /api/v1/vault/keys2/{id}` |
  | `create_key(name, algorithm, size, **extra)` | | `POST /api/v1/vault/keys2` |
  | `delete_key(key_id)` | | `DELETE /api/v1/vault/keys2/{id}` |
  | `encrypt(key_id, plaintext_b64, **params)` | | `POST /api/v1/crypto/encrypt` |
  | `decrypt(key_id, ciphertext, **params)` | | `POST /api/v1/crypto/decrypt` |

- Si TLS n'est pas vérifié : un seul warning explicite et suppression des warnings urllib3.

### 5. `usecases/base.py`

Exactement l'interface décrite dans CLAUDE.md §4 :
- `CheckResult` (dataclass) : `usecase`, `check`, `ok`, `detail`, `node` ;
- `Context` (dataclass) : `ctm`, `node_name`, `lab`, `secrets`, `run_dir`, `step` ;
- `UseCase` (ABC) avec `type`, `Params`, `create`, `verify`, `cleanup` ;
- registre `USECASE_REGISTRY` + décorateur `@register` + `get_usecase_class(type)` ;
- constante `TEST_PREFIX = "qualif-"` et fonction `ensure_test_prefix(name)`, qui lève une erreur
  si le préfixe manque.

`usecases/__init__.py` importe explicitement `user` et `key`.

### 6. `usecases/user.py`

- `Params` : `username` (doit commencer par `qualif-`, validé par pydantic), `groups` (liste, défaut
  vide).
- `create()` :
  - si un utilisateur du même nom existe déjà, lever `UseCaseError` avec un message qui conseille
    `qualif cleanup` (pas de réutilisation silencieuse) ;
  - créer l'utilisateur avec le mot de passe `QUALIF_TEST_USER_PASSWORD`, puis l'ajouter à chaque
    groupe ;
  - renvoyer `{"user_id": ..., "username": ...}`.
- `verify()` renvoie 3 contrôles :
  - `present` : `GET` par id, le nom correspond ;
  - `groups` : l'utilisateur appartient toujours à tous les groupes attendus ;
  - `login` : `check_credentials()` réussit avec son mot de passe.
- `cleanup()` : suppression par id (avec contrôle du préfixe). Si l'objet est déjà absent, on logue
  en INFO sans échouer.

### 7. `usecases/key.py`

- `Params` : `name` (préfixe obligatoire), `algorithm` (défaut `aes`), `size` (défaut `256`),
  `check_crypto` (défaut `true`).
- Constante `KNOWN_PLAINTEXT` (texte de référence, commenté).
- `create()` :
  - même règle d'existence préalable que `user` ;
  - créer la clé ;
  - si `check_crypto`, chiffrer `KNOWN_PLAINTEXT` et sauvegarder tout ce qu'il faut pour
    déchiffrer plus tard (ciphertext, iv, tag, mode…) ;
  - renvoyer `{"key_id", "name", "crypto": {...}}`.
- `verify()` renvoie 3 contrôles :
  - `present` : id, nom, algorithme et taille identiques ;
  - `decrypt_saved_ciphertext` : le ciphertext produit au seed se déchiffre en `KNOWN_PLAINTEXT`
    (c'est le contrôle le plus important : voir l'exemple dans CLAUDE.md §9) ;
  - `encrypt_roundtrip` : un nouveau chiffrement/déchiffrement fonctionne.
- `cleanup()` : suppression (avec contrôle du préfixe).

### 8. `state.py` : dossiers de run et `state.json`

- Structure : `runs/<nom-scenario>/<AAAAMMJJ-HHMMSS>/`.
- Le run le plus récent est indiqué par un fichier texte `runs/<nom-scenario>/LATEST` qui contient
  le nom du dossier (**pas de lien symbolique**, à cause de Windows).
- Fonctions : `new_run_dir(scenario)`, `latest_run_dir(scenario)`, `load_state(run_dir)`,
  `save_state(run_dir, state)`.
- Écriture **atomique** : fichier temporaire puis `replace()`.
- Format de `state.json` :
  ```json
  {
    "scenario": "exemple-mono",
    "created_at": "2026-11-15T10:42:00+01:00",
    "ctm_version_at_seed": "2.23.0",
    "usecases": [
      {"index": 0, "type": "user", "params": {"...": "..."}, "saved": {"user_id": "..."}}
    ]
  }
  ```

### 9. `runner.py` (version minimale)

- Fonctions : `check()`, `seed()`, `verify()`, `cleanup()`.
- `seed()` crée un nouveau dossier de run et **sauvegarde `state.json` après chaque création**, pour
  qu'un seed interrompu reste nettoyable. Une exception arrête le seed avec un message clair.
- `verify()` exécute `verify()` de chaque cas d'usage. Une exception inattendue devient un
  `CheckResult(ok=False, check="exception")` et le traitement continue avec les cas suivants.
- `cleanup()` traite les cas d'usage **dans l'ordre inverse** de création.
- Les étapes sont commentées avec la numérotation de CLAUDE.md §5.

### 10. `cli.py`

- Commandes `check`, `seed`, `verify`, `cleanup`.
- Options communes : `--lab` (défaut `config/lab.yaml`), `--verbose/-v`.
- `verify` et `cleanup` : option `--run <dossier>` (défaut : run le plus récent).
- `cleanup` : confirmation interactive, sauf avec `--yes`.
- `verify` affiche un tableau `rich` (cas d'usage, contrôle, OK/KO coloré, détail) et retourne le
  **code de sortie 1** si au moins un contrôle est KO.
- Les erreurs `QualifError` s'affichent proprement (sans traceback, sauf avec `-v`).

### 11. Fichiers d'exemple

- `config/lab.example.yaml` : entièrement commenté.
- `scenarios/exemple_mono.yaml` : entièrement commenté.

### 12. Tests (`tests/`, avec `responses`, sans aucun accès réseau)

- `test_models.py` : scénario valide, type inconnu, paramètre manquant, nom sans préfixe, secret
  manquant.
- `test_client.py` : login, refresh sur 401 (une seule retentative), pagination, `CTMApiError`
  correctement rempli, aucun secret dans les logs (`caplog`).
- `test_usecase_user.py` et `test_usecase_key.py` : `create`, `verify` OK, `verify` KO (ex. clé
  disparue, déchiffrement faux), objet déjà existant, `cleanup` avec et sans préfixe.
- `test_state.py` : création de dossier, `LATEST`, écriture atomique, relecture.

---

## Hors périmètre (ne pas faire)

SSH, upgrade, hyperviseurs, cluster, dump/diff, fichier de log, rapport, autres cas d'usage.

---

## Critères d'acceptation

- [ ] `pip install -e ".[dev]"` fonctionne et `qualif --help` liste les 4 commandes.
- [ ] `ruff format .`, `ruff check .` et `pytest` sont verts.
- [ ] Un scénario invalide est rejeté avec un message clair **avant tout appel réseau**.
- [ ] Aucun secret dans les logs, `state.json` ou la sortie console.
- [ ] Tout le code est commenté selon CLAUDE.md §9 (modules, classes, fonctions, blocs).
- [ ] `docs/api-endpoints.md` liste chaque endpoint avec son statut.
- [ ] Le résumé final contient la procédure pas à pas pour tester sur mon lab et la liste des
      points `À VÉRIFIER`.
