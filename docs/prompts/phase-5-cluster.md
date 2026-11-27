# Phase 5 : cluster

## Avant de coder

1. Relis `CLAUDE.md` et le code des phases précédentes.
2. Si `docs/ctm-api/` contient la doc du clustering, base-toi dessus. Sinon, **présente-moi le flux
   de création/jointure que tu comptes implémenter, étape par étape avec les endpoints, et attends
   que je le confirme**. C'est la partie de l'API la plus susceptible de différer de tes suppositions.
3. Demande-moi l'**ordre d'upgrade des nœuds** recommandé par la doc Thales pour ma version, et s'il
   faut une action particulière avant/après chaque nœud.
4. Demande-moi la **procédure Thales exacte de destruction/reconstruction du cluster** (sauts
   `rebuild` de la matrice). La procédure par défaut décrite plus bas est une **proposition à
   confronter à la doc Thales**. En particulier :
   - comment retirer proprement un nœud du cluster (endpoint, ordre) ;
   - si un nœud retiré doit être réinitialisé avant de pouvoir rejoindre un nouveau cluster ;
   - sur quel nœud les données sont conservées.
5. Présente ton **plan** et **attends ma validation avant d'écrire du code.**

---

## Objectif de la phase

Les mêmes scénarios fonctionnent en cluster. Chaque saut du plan d'upgrade (phase 3) est exécuté
avec la procédure que la matrice Thales lui attribue : `rolling` (nœud par nœud) ou `rebuild`
(destruction puis reconstruction du cluster).

```bash
qualif cluster status scenarios/upgrade_2.23_2.25_cluster.yaml
qualif cluster create scenarios/upgrade_2.23_2.25_cluster.yaml
qualif plan           scenarios/upgrade_2.23_2.25_cluster.yaml   # montre rolling / rebuild par saut
qualif run            scenarios/upgrade_2.23_2.25_cluster.yaml
```

---

## Périmètre

### 1. Configuration

`Scenario` :

```yaml
topology: cluster               # mono | cluster (défaut : mono)
cluster:
  create: true                  # true  = les snapshots sont des nœuds isolés : on crée le cluster
                                # false = les snapshots contiennent déjà le cluster : contrôle de santé seul
  rebuild:
    data_node: ctm-q1           # nœud qui CONSERVE les données lors d'un saut « rebuild »
                                # (défaut : premier nœud de la liste `nodes`)
verify_between_nodes: false     # true = vérification complète après l'upgrade de CHAQUE nœud
                                #        lors d'un saut « rolling » (détecte les problèmes en état
                                #        « versions mixtes »)
upgrade:
  target_version: "2.25.0"      # (phase 3) le chemin et la procédure de chaque saut viennent de la matrice
  path: null
  verify_after_each_hop: true
  order: [ctm-q1, ctm-q2]       # ordre des nœuds pour un saut « rolling » (défaut : ordre de `nodes`)
```

Validation : `topology: cluster` exige au moins 2 nœuds ; `order` et `rebuild.data_node` ne
contiennent que des noms de nœuds existants.

`lab.yaml` → `timeouts` : `cluster_ready` (formation/reformation du cluster) et `replication`
(propagation d'un objet vers les autres nœuds).

### 2. `CTMClient` : méthodes cluster

Une méthode par endpoint du flux validé avec moi. Typiquement (**à confirmer**) :
1. nœud 1 : création du cluster ;
2. nouveau nœud : génération d'une CSR ;
3. nœud membre : ajout du nouveau nœud à partir de sa CSR, ce qui renvoie un certificat ;
4. nouveau nœud : jointure avec le certificat et les infos du membre ;
5. lecture de l'état du cluster et de la liste des nœuds avec leur statut ;
6. **retrait d'un nœud du cluster** (nécessaire pour la procédure `rebuild`) ;
7. si la doc Thales l'exige : réinitialisation d'un nœud retiré avant qu'il rejoigne un cluster.

Plus `get_cluster_info()` et `list_nodes()`, ajoutés à `DUMPED_COLLECTIONS`.

Les fonctions « créer le cluster » et « joindre un nœud » sont écrites **une seule fois** dans le
runner et réutilisées à l'identique par l'étape `cluster` et par la procédure `rebuild`.

### 3. Runner

- **Un `CTMClient` par nœud** (`ctx.clients` : `dict[nom_nœud, CTMClient]`).
- **Étape `cluster`** (après `prepare`) :
  - si `create: true` : créer sur le premier nœud, puis joindre chaque autre nœud **un par un**, en
    attendant après chaque jointure que le cluster soit sain ;
  - dans tous les cas : `wait_cluster_healthy(clients, timeout)`. Le cluster est sain quand tous les
    nœuds sont visibles depuis chaque nœud, avec un statut OK.
- **Seed** : toujours sur le **premier nœud** (nœud primaire du scénario).
- **Vérifications (baseline et post-upgrade)** : exécutées **sur chaque nœud**, chacun avec son
  propre `Context`. Sur les nœuds non primaires, la vérification d'un cas d'usage KO est **retentée**
  jusqu'au timeout `replication` (le temps que l'objet se réplique). Le nombre de tentatives est
  logué.
- **Upgrade** : la boucle sur les sauts du plan (phase 3) reste identique. Seule l'exécution d'un
  saut change selon sa procédure. Deux fonctions distinctes, `upgrade_hop_rolling()` et
  `upgrade_hop_rebuild()`, avec un simple `if` dans la boucle. Pas de pattern « stratégie ».

  **Saut `rolling`** : séquentiel, dans l'ordre `upgrade.order`. Pour chaque nœud :
  1. upgrade SSH du nœud ;
  2. `wait_until_ready` sur ce nœud (version attendue = celle du saut) ;
  3. `wait_cluster_healthy` sur tout le cluster ;
  4. si `verify_between_nodes` : vérification complète sur tous les nœuds, enregistrée dans
     `results/hop-<i>-between-<nœud>.json` ;
  5. passage au nœud suivant.

  L'état « versions mixtes » entre deux nœuds est attendu : il est commenté et logué.

  **Saut `rebuild`** : procédure par défaut, **à valider avec moi d'après la doc Thales** avant de
  la coder :
  1. `wait_cluster_healthy` : on ne détruit qu'un cluster sain ;
  2. retrait des nœuds secondaires (tous sauf `rebuild.data_node`), **un par un**, puis attente que
     le nœud de données soit seul et sain ;
  3. *(si la doc l'exige)* réinitialisation des nœuds retirés ;
  4. upgrade SSH du **nœud de données** + `wait_until_ready` ;
  5. vérification complète **sur le nœud de données seul**, enregistrée dans
     `results/hop-<i>-data-node.json`. Elle prouve que les données ont survécu à l'upgrade avant
     même la reconstruction ;
  6. upgrade SSH de chaque nœud secondaire, en standalone, vers la même version + `wait_until_ready` ;
  7. recréation du cluster depuis le nœud de données, puis jointure des secondaires un par un
     (mêmes fonctions que l'étape `cluster`) ;
  8. `wait_cluster_healthy` ;
  9. la vérification sur **tous** les nœuds (vérification intermédiaire du saut, ou `post-upgrade`
     si c'est le dernier saut) prouve que les données ont été répliquées depuis le nœud de données.

  À commenter avec `# NOTE CTM :` : en rejoignant le cluster, un nœud secondaire voit ses données
  locales remplacées par celles du cluster. C'est le comportement attendu, et c'est pour cela que
  seul le nœud de données compte pour la conservation de l'état initial.

  Le `rebuild` est une action destructive : il est annoncé dans le plan affiché avant la
  confirmation (CLAUDE.md §10).
- **Dumps** : un fichier par nœud (`dumps/<label>/<nœud>.json`). Après un `rebuild`, les
  identifiants et champs propres aux nœuds changent normalement : la collection des nœuds est
  comparée avec les champs propres au nœud ignorés, pour ne pas produire de faux positifs.
- **Contrôle de cohérence inter-nœuds** : après la vérification post-upgrade, comparer les dumps de
  tous les nœuds entre eux (avec le `diff_dumps` existant). Ils doivent être identiques, aux champs
  volatils et propres au nœud près. Les champs propres au nœud sont listés dans une constante
  commentée. Écrit dans `results/cross-node.json`.

### 4. Rapport

- Les tableaux de résultats affichent une **colonne par nœud** (matrice contrôle × nœud).
- Nouvelles sections : « Santé du cluster » (avant/après chaque saut), « Cohérence inter-nœuds »
  et, si activé, « Vérifications intermédiaires ».
- Dans la section « Chemin d'upgrade » (phase 3), la procédure de chaque saut n'est plus « sans
  objet ». Pour un `rebuild`, le rapport détaille les sous-étapes (retrait, upgrade du nœud de
  données, vérification du nœud seul, reconstruction) avec leur statut et leur durée.
- Le verdict global prend en compte la cohérence inter-nœuds (une divergence = ❌).

### 5. CLI

- `qualif cluster status <scenario>` : tableau de l'état du cluster vu depuis chaque nœud.
- `qualif cluster create <scenario> [--yes]`.
- `verify` accepte `--node <nom>` pour ne vérifier qu'un nœud (défaut : tous).

### 6. Tests

- `test_cluster_flow.py` : enchaînement création/jointure (API mockée), erreur en cours de jointure.
- `test_cluster_health.py` : cluster sain / nœud manquant / timeout.
- `test_runner_cluster.py` : seed sur le primaire uniquement, vérification sur tous les nœuds,
  retentative de réplication, upgrade séquentiel dans le bon ordre, `verify_between_nodes`.
- `test_runner_rebuild.py` : ordre exact des appels d'un saut `rebuild` (retrait → upgrade du nœud
  de données → vérification du nœud seul → upgrade des secondaires → reconstruction → santé),
  arrêt si la vérification du nœud de données est KO, `data_node` personnalisé, et un plan mixte
  (un saut `rolling` puis un saut `rebuild`) exécuté correctement.
- `test_cross_node.py` : dumps identiques, divergence détectée, champs propres au nœud ignorés.

---

## Hors périmètre (ne pas faire)

Nouveaux cas d'usage, ajout/retrait de nœud après upgrade, scénarios de panne.

---

## Critères d'acceptation

- [ ] Un scénario `mono` existant fonctionne toujours sans modification.
- [ ] `qualif run` sur un scénario cluster produit un rapport avec une matrice par nœud et la section
      de cohérence inter-nœuds.
- [ ] Les deux modes `cluster.create: true/false` fonctionnent.
- [ ] Un saut `rolling` et un saut `rebuild` s'exécutent selon la matrice, y compris dans un même
      run multi-sauts.
- [ ] La procédure `rebuild` implémentée correspond à celle validée avec moi d'après la doc Thales.
- [ ] `ruff` et `pytest` sont verts ; README, CHANGELOG et `docs/api-endpoints.md` sont à jour.
- [ ] Tout le code est commenté selon CLAUDE.md §9.
- [ ] Le résumé final explique comment préparer les snapshots pour un cluster et lancer le run.
