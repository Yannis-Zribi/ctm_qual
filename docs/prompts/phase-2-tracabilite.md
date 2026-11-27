# Phase 2 : traçabilité (logs, dump/diff, rapport)

## Avant de coder

1. Relis `CLAUDE.md` et parcours le code existant de la phase 1.
2. Présente-moi ton **plan** (fichiers créés/modifiés, structures de données, format des fichiers
   produits) et pose tes questions.
3. **Attends ma validation avant d'écrire du code.**

---

## Objectif de la phase

Chaque run laisse une trace complète et relisable dans son dossier :

```
runs/<scenario>/<AAAAMMJJ-HHMMSS>/
├── state.json                 # (phase 1)
├── run.log                    # log DEBUG complet, secrets masqués
├── results/<etape>.json       # résultats de chaque vérification
├── dumps/<label>/<noeud>.json # photos des ressources du CTM
└── report.md                  # rapport lisible, régénérable à tout moment
```

Nouvelles commandes :

```bash
qualif verify scenarios/x.yaml --step baseline        # enregistre results/baseline.json
qualif dump   scenarios/x.yaml --label before         # écrit dumps/before/<noeud>.json
qualif diff   scenarios/x.yaml --before before --after after
qualif report scenarios/x.yaml                        # (re)génère report.md
```

---

## Périmètre

### 1. `logging_setup.py`

- Fonction `setup_logging(run_dir: Path | None, verbose: bool, secrets: Secrets)` :
  - console via `rich` : niveau INFO (DEBUG avec `-v`) ;
  - fichier `run.log` dans le dossier de run : toujours en DEBUG, avec horodatage et nom du module.
- **Filtre de masquage** (`logging.Filter`) : remplace toute occurrence de la valeur d'un secret
  connu par `***`. C'est une défense en profondeur, en plus de la règle « ne jamais logger de
  secret ». À commenter avec `# SÉCURITÉ :`.
- Les logs de `urllib3`/`paramiko` (bruyants) sont limités à WARNING en console mais restent
  complets dans le fichier.

### 2. Résultats de vérification persistés

- `verify` prend une option `--step` (défaut `manual`). Les résultats sont écrits dans
  `results/<step>.json` avec : l'étape, l'horodatage, la version du CTM au moment de la vérif
  (`get_system_info()`), le nœud et la liste des `CheckResult`.
- Fonctions de lecture/écriture dans `state.py` (pas de nouveau module pour ça).

### 3. `checks/snapshot_diff.py`

**Dump :**
- Constante `DUMPED_COLLECTIONS` : un dictionnaire `nom de collection → nom de méthode CTMClient`
  (ex. `"users": "list_users"`, `"keys": "list_keys"`). Ajouter une collection = ajouter une
  ligne. Ce dictionnaire sera complété dans les phases suivantes.
- `dump_resources(ctm, node_name) -> dict` : appelle chaque méthode de liste et renvoie
  `{collection: [ressources]}`.
- **Normalisation** avant écriture :
  - suppression des champs volatils listés dans la constante `VOLATILE_FIELDS` (`updatedAt`,
    `lastLogin`, compteurs de connexion, tokens… : à commenter un par un), complétée par
    `diff.ignore_fields` de `lab.yaml` ;
  - tri des ressources par id pour un diff stable.
- On dumpe **toutes** les ressources, pas seulement celles préfixées `qualif-` : on veut aussi voir
  si l'upgrade touche à autre chose.

**Diff :**
- `diff_dumps(before, after) -> list[DiffEntry]`, implémenté **à la main** (comparaison récursive
  de dictionnaires, environ 50 lignes lisibles, pas de dépendance).
- `DiffEntry` (dataclass) : `collection`, `resource_id`, `resource_name`, `kind`, `field`, `old`,
  `new`, `severity`.
- Classification (à commenter, c'est une règle métier importante) :

  | Situation | `kind` | `severity` | Pourquoi |
  |---|---|---|---|
  | Ressource présente avant, absente après | `removed` | **ERROR** | perte de données |
  | Ressource absente avant, présente après | `added` | INFO | ex. objet système créé par la nouvelle version |
  | Valeur d'un champ existant modifiée | `changed` | **WARNING** | à examiner par un humain |
  | Champ apparu (nouveau dans le schéma) | `field_added` | INFO | évolution normale de l'API |
  | Champ disparu du schéma | `field_removed` | WARNING | changement d'API à noter |

- Écriture du diff dans `results/diff-<before>-<after>.json`.

### 4. `report.py`

- `generate_report(run_dir) -> Path` : construit `report.md` **uniquement à partir des fichiers du
  dossier de run** (state, results, diffs). On peut donc le régénérer à tout moment, même après un
  crash.
- Contenu du rapport :
  1. **En-tête** : scénario, date, nœuds, version au seed, version à la dernière vérif.
  2. **Verdict global** : ✅ QUALIFIÉ / ❌ NON QUALIFIÉ / ⚠️ À EXAMINER.
     - ❌ si au moins un contrôle KO ou un diff ERROR ;
     - ⚠️ si tout est OK mais avec des diffs WARNING ;
     - ✅ sinon.
  3. **Synthèse** : par étape, nombre de contrôles OK/KO.
  4. **Détail par étape** : un tableau (cas d'usage, contrôle, nœud, résultat, détail).
  5. **Diff** : erreurs et warnings détaillés ; les INFO résumés en nombre (détail complet dans le
     JSON).
  6. **Annexes** : chemin du log, du state, des dumps.
- Pas de HTML dans cette phase : Markdown + JSON seulement.

### 5. CLI

- Nouvelles commandes `dump`, `diff`, `report`.
- Option `--step` sur `verify`.
- `setup_logging()` est appelé au début de chaque commande qui travaille dans un dossier de run.

### 6. Tests

- `test_logging_setup.py` : un secret présent dans un message de log est masqué (console et
  fichier).
- `test_snapshot_diff.py` : normalisation (champs volatils retirés, tri) et chaque cas du tableau de
  classification.
- `test_report.py` : génération à partir de faux fichiers de run, avec chacun des 3 verdicts.

---

## Hors périmètre (ne pas faire)

SSH, upgrade, hyperviseurs, cluster, nouveaux cas d'usage, rapport HTML.

---

## Critères d'acceptation

- [ ] Après `seed` + `verify --step baseline` + `dump --label before` + `report`, le dossier de run
      contient tous les fichiers attendus et `report.md` est lisible tel quel.
- [ ] Un secret injecté volontairement dans un log de test n'apparaît nulle part.
- [ ] Le diff classe correctement les 5 situations du tableau.
- [ ] `ruff` et `pytest` sont verts ; README, CHANGELOG et `docs/api-endpoints.md` sont à jour.
- [ ] Tout le code est commenté selon CLAUDE.md §9.
- [ ] Le résumé final explique comment tester sur le lab.
