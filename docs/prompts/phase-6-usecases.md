# Phase 6 : cas d'usage SCP, syslog, backup, CTE et jeu de scénarios de qualification

## Avant de coder

1. Relis `CLAUDE.md` et le code existant, en particulier `usecases/base.py`, `user.py` et `key.py`,
   qui servent de modèles.
2. Cette phase se fait **un cas d'usage à la fois**, dans cet ordre :
   **`scp_connection` → `syslog` → `backup` → `cte_client` → jeu de scénarios**.
3. Pour **chaque** cas d'usage :
   - présente le plan (paramètres, endpoints avec niveau de certitude, contrôles prévus, impact sur
     le runner s'il y en a) ;
   - **attends ma validation**, implémente, teste ;
   - fais le résumé de fin (cf. CLAUDE.md §11) ;
   - **arrête-toi et attends mon feu vert** avant de passer au suivant (je le teste sur le lab
     entre-temps).

Rappel : un cas d'usage = un fichier. Si l'un d'eux semble exiger de modifier fortement le runner,
**signale-le avant de le faire**.

---

## 6.1 `usecases/scp_connection.py`

- `Params` : `name` (préfixe), `host`, `port` (défaut 22), `username`, `auth_method`
  (`password` | `key`), `path` (répertoire distant).
- Secret : `QUALIF_SCP_PASSWORD` (ou la clé selon `auth_method`).
- `create()` : création de la connexion SCP dans le Connection Manager du CTM.
- `verify()` :
  - `present` : la connexion existe avec les mêmes attributs (hôte, port, utilisateur, chemin) ;
  - `connection_test` : test de connexion via l'endpoint de test du CTM, s'il existe dans ta version
    de la doc. Sinon `# À VÉRIFIER` et on en discute.
- `cleanup()`.
- `lab.yaml` → `helpers.scp_server` : hôte/utilisateur/chemin du serveur SCP de test (valeurs par
  défaut des scénarios).

## 6.2 `helpers/syslog_listener.py` + `usecases/syslog.py`

**Le listener :**
- `SyslogListener(bind, port, transport)` (`udp` | `tcp`), dans un thread, utilisable avec `with`.
- Stocke en mémoire les messages reçus (horodatage, IP source, message brut).
- `wait_for(marker, timeout) -> Message | None`.
- Port par défaut **5514** (pas besoin d'être root). Le README rappelle d'ouvrir ce port dans le
  pare-feu (firewalld/ufw sous Linux, pare-feu Windows).
- Démarré à la demande par le runner et exposé via `ctx.helpers.syslog` (une seule instance par run).
- `lab.yaml` → `helpers.syslog_listener` : `bind`, `port`, `transport`, `advertised_host` (l'IP que
  le CTM doit utiliser pour joindre la machine qui fait tourner l'outil).

**Le cas d'usage :**
- `Params` : `name` (préfixe, si la ressource CTM a un nom), `host` (défaut : `advertised_host`),
  `port`, `transport`. TLS hors périmètre pour l'instant (à noter dans le CHANGELOG).
- `create()` : ajout de la destination syslog sur le CTM.
- `verify()` :
  - `present` : la configuration syslog existe avec les mêmes attributs ;
  - `delivery` :
    1. démarrer/obtenir le listener ;
    2. générer un **marqueur unique** (ex. `qualif-probe-<uuid court>`) ;
    3. déclencher sur le nœud vérifié un événement **audité** qui contient ce marqueur. Par exemple,
       créer puis supprimer une clé temporaire nommée avec le marqueur, ou une tentative de login
       échouée avec un utilisateur `qualif-probe-...` : choisis la plus fiable et justifie-la ;
    4. attendre le marqueur dans le listener (timeout configurable) ;
    5. nettoyer l'objet temporaire éventuel.
  - En cluster, `delivery` est testé **sur chaque nœud** (chaque nœud émet ses propres logs).
- `cleanup()`.

## 6.3 `usecases/backup.py`

- `Params` : `name` (préfixe), `scope` (selon ce que propose l'API : système/domaine),
  `backup_key` (nom d'une clé de backup `qualif-` à créer, ou utilisation de la clé par défaut),
  `restore_after_upgrade` (défaut `false`).
- `create()` :
  1. création de la clé de backup si nécessaire ;
  2. lancement du backup ;
  3. le backup est **asynchrone** : attente de son statut « terminé » via `wait_until` ;
  4. sauvegarde des ids (backup, clé de backup).
- `verify()` :
  - `present` : le backup est toujours listé, avec le statut « terminé » et les mêmes attributs ;
  - `backup_key_present` : la clé de backup existe toujours ;
  - `restore` (**uniquement** si `restore_after_upgrade: true` **et** `ctx.step == "post-upgrade"`) :
    restauration du backup pris dans la version source, puis `wait_until_ready`. Ce contrôle prouve
    qu'un backup d'une ancienne version se restaure sur la nouvelle.
- **Règles de sécurité de la restauration** (commentaires `# SÉCURITÉ :`) :
  - action destructive : confirmation au lancement du run (ou `--yes`) ;
  - validation au chargement du scénario : un backup avec `restore_after_upgrade: true` doit être le
    **dernier** cas d'usage de la liste, puisqu'il écrase l'état ;
  - après une restauration, le runner relance une vérification complète, enregistrée dans
    `results/post-restore.json`, et le rapport l'affiche.
- Si le CTM de ma version permet d'exporter un backup vers une connexion SCP, propose-le-moi en
  option `export_to_scp: <nom de connexion>` (et ne l'implémente qu'avec mon accord).
- `cleanup()` : suppression du backup et de la clé de backup `qualif-`.

## 6.4 `usecases/cte_client.py`

Prérequis : une **VM cliente CTE persistante** (Linux, agent CTE installé), décrite dans `lab.yaml` :

```yaml
cte:
  client_host: 10.0.0.60
  ssh_username: root            # mot de passe : CTE_CLIENT_SSH_PASSWORD
  register_command: "<À ADAPTER : commande d'enregistrement de l'agent, avec {ctm_host} et {token}>"
  unregister_command: "<À ADAPTER>"
```

- Le SSH vers la VM cliente réutilise `paramiko`, **sans** réutiliser `CTMShell` (qui est réservé au
  CTM). Une petite classe `RemoteHost` dans `helpers/` convient. Propose la solution la plus simple.
- `Params` : `client_name` (préfixe), `guardpoint` (optionnel : `path`, `policy`).
- `create()` :
  1. création d'un token d'enregistrement sur le CTM ;
  2. enregistrement de l'agent sur la VM cliente via `register_command` ;
  3. attente que le client apparaisse « sain » dans le CTM ;
  4. si `guardpoint` est défini : création de la policy de test et de la GuardPoint, puis écriture
     d'un fichier témoin dans le répertoire protégé (via SSH).
- `verify()` :
  - `registered` : le client existe toujours dans le CTM ;
  - `healthy` : statut/heartbeat OK ;
  - `guardpoint_active` (si défini) : la GuardPoint est toujours active ;
  - `guarded_file_readable` (si défini) : le fichier témoin se relit correctement depuis le client.
- `cleanup()` : désenregistrement sur le client, suppression de la GuardPoint/policy et du client
  côté CTM.
- Le README mentionne la consommation de licences CTE.

## 6.5 Jeu de scénarios de qualification

Les versions sources à qualifier découlent de la **matrice d'upgrade Thales**
(`config/upgrade_matrix.yaml`, cf. phase 3) : ce sont les versions que la matrice autorise à monter
vers la cible, plus l'installation neuve. Si je demande de qualifier une version source qui exige
des sauts intermédiaires, le scénario correspondant est un scénario multi-sauts (le plan est
calculé automatiquement).

Créer (entièrement commentés) les scénarios d'une qualification complète, avec **tous** les cas
d'usage. Exemple pour une cible 2.25 que la matrice autorise depuis 2.23 et 2.24 :

```
scenarios/
├── upgrade_2.23_2.25_mono.yaml
├── upgrade_2.23_2.25_cluster.yaml
├── upgrade_2.24_2.25_mono.yaml
├── upgrade_2.24_2.25_cluster.yaml
├── fresh_2.25_mono.yaml
└── fresh_2.25_cluster.yaml
```

Avant de les écrire, lance `qualif matrix check` et `qualif plan` sur chacun (sans réseau), et
montre-moi le plan obtenu : je vérifie qu'il correspond à la matrice Thales, en particulier les
sauts `rebuild` en cluster.

Le README ajoute une section « Qualifier une nouvelle version », la checklist complète :
1. mettre à jour `config/upgrade_matrix.yaml` depuis la doc Thales de la nouvelle version
   (`source_document`, `reviewed_on`) et lancer `qualif matrix check` ;
2. déposer les archives nécessaires (intermédiaires comprises) et les déclarer dans `lab.yaml` ;
3. préparer les snapshots de référence ;
4. créer ou adapter les scénarios, puis vérifier chaque plan avec `qualif plan` ;
5. lancer les runs ;
6. où trouver les rapports et comment les interpréter.

Une commande `run-all` qui enchaîne plusieurs scénarios est **hors périmètre** : propose-la-moi en
fin de phase si tu penses qu'elle vaut le coup.

---

## Pour chaque cas d'usage : à faire systématiquement

- [ ] Modèle `Params` validé au chargement, nom préfixé `qualif-`.
- [ ] Méthodes `CTMClient` ajoutées (une par endpoint) et ajoutées à `DUMPED_COLLECTIONS` si c'est
      pertinent.
- [ ] Import explicite dans `usecases/__init__.py`.
- [ ] Tests : `create`, `verify` OK, chaque contrôle KO, objet déjà existant, `cleanup` (+ tests
      propres au listener syslog et à la validation de la restauration de backup).
- [ ] `docs/api-endpoints.md`, `lab.example.yaml`, README et CHANGELOG à jour.
- [ ] Tout le code est commenté selon CLAUDE.md §9.
- [ ] `ruff` et `pytest` sont verts.
- [ ] Résumé de fin : comment tester ce cas d'usage seul sur le lab, et points `À VÉRIFIER`.
