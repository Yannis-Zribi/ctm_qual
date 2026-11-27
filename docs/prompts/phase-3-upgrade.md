# Phase 3 : matrice d'upgrade Thales, plan multi-sauts, upgrade SSH mono-nœud et commande `run`

## Avant de coder

1. Relis `CLAUDE.md` (en particulier §5, §6 sur la matrice d'upgrade, et §10) et le code des phases
   1 et 2.
2. **Questions à me poser obligatoirement dans ton plan :**
   - la commande d'upgrade exacte de ma version de CTM (je la mettrai dans `lab.yaml`) ;
   - si le script d'upgrade est **interactif** (demande de confirmation…) : on choisira ensemble
     entre une option non interactive et l'envoi des réponses sur stdin ;
   - le mode d'authentification SSH du compte `ksadmin` (clé ou mot de passe) ;
   - le format exact de la version renvoyée par `system/info` (ex. `2.25.0` ou `2.25.0+12345`) ;
   - **comment la matrice Thales exprime les versions** : versions exactes (`2.23.0`), familles
     (`2.23.x`, toutes les versions de patch) ou les deux. Le parsing et la comparaison en dépendent ;
   - si la matrice Thales contient des contraintes que le format décrit ci-dessous ne sait pas
     représenter (prérequis, versions de patch minimales, etc.) : **montre-moi comment tu proposes
     de les représenter, sans complexifier au-delà du besoin.**
3. Présente ton **plan** et **attends ma validation avant d'écrire du code.**

---

## Objectif de la phase

Une commande qui enchaîne tout le pipeline sur un CTM mono-nœud **déjà allumé**, en suivant le
chemin d'upgrade imposé par la matrice Thales, éventuellement en plusieurs sauts :

```bash
qualif matrix check                                         # valide config/upgrade_matrix.yaml
qualif matrix path --from 2.21.0 --to 2.25.0                # affiche le chemin calculé
qualif plan    scenarios/upgrade_2.23_2.25_mono.yaml        # affiche le plan du scénario, sans rien faire
qualif upgrade scenarios/upgrade_2.23_2.25_mono.yaml        # upgrade seul (tous les sauts)
qualif run     scenarios/upgrade_2.23_2.25_mono.yaml        # pipeline complet
qualif run     scenarios/fresh_2.25_mono.yaml               # install neuve : sans upgrade
```

Exemple de sortie attendue de `qualif plan` :

```
Chemin d'upgrade : 2.21.0 → 2.25.0 (topologie : mono, source : <document Thales>)
 #  De      Vers    Procédure cluster   Archive                          Notes
 1  2.21.0  2.23.0  rolling (sans objet) /isos/ctm/ctm-2.23.0.tar.gz.gpg  —
 2  2.23.0  2.25.0  rebuild (sans objet) /isos/ctm/ctm-2.25.0.tar.gz.gpg  « … »
```

Les options `--yes` (pas de confirmation) et `--force` (continuer malgré une vérification KO)
existent sur `run`.

---

## Périmètre

### 1. Configuration

**`config/upgrade_matrix.yaml`** (versionné ; tu écris un exemple **fictif**, je saisirai les vraies
valeurs) :

```yaml
# ⚠️ EXEMPLE FICTIF — à remplacer par la matrice d'upgrade officielle Thales.
schema_version: 1                       # version du format de ce fichier
source_document: "<référence du document Thales : titre, version, date>"
reviewed_on: "2026-11-17"               # date de dernière relecture par rapport à la doc Thales

versions:                               # une entrée par version CIBLE
  "2.25.0":
    upgrade_from:                       # versions depuis lesquelles on monte DIRECTEMENT en 2.25.0
      - "2.23.0"
      - "2.24.0"
    cluster_procedure: rolling          # rolling = nœud par nœud | rebuild = détruire puis reconstruire
    notes: ""                           # remarque libre reprise dans le plan et le rapport

  "2.24.0":
    upgrade_from:
      - "2.23.0"
      - version: "2.22.0"               # forme longue : exception pour une version source précise
        cluster_procedure: rebuild      # depuis 2.22.0 uniquement, reconstruction obligatoire
        notes: "Voir §x de la doc Thales"
    cluster_procedure: rolling

  "2.23.0":
    upgrade_from: ["2.21.0", "2.22.0"]
    cluster_procedure: rebuild
```

Validation au chargement (pydantic), avec un message d'erreur clair pour chaque cas :
- chaque version est parseable ;
- `cluster_procedure` vaut `rolling` ou `rebuild` ;
- chaque version de `upgrade_from` est **strictement inférieure** à sa version cible (pas de
  downgrade) ;
- pas de doublon dans un même `upgrade_from` ;
- `source_document` et `reviewed_on` sont présents (traçabilité).

**`LabConfig`** (et `lab.example.yaml`, commenté) :

```yaml
ssh:
  username: ksadmin
  auth: key                     # key | password
  key_path: ~/.ssh/ctm_ksadmin  # si auth = key (passphrase éventuelle : CTM_SSH_KEY_PASSPHRASE)
  host_key_policy: warn         # strict = known_hosts obligatoire | warn = accepte et logue l'empreinte
  known_hosts: config/known_hosts
upgrade:
  matrix: config/upgrade_matrix.yaml
  remote_dir: /home/ksadmin     # où déposer l'archive sur le CTM
  command: "<À ADAPTER : commande d'upgrade documentée par Thales, avec {archive}>"
  archives:                     # archive signée Thales disponible localement, par version cible
    "2.23.0": /isos/ctm/ctm-2.23.0.tar.gz.gpg
    "2.24.0": /isos/ctm/ctm-2.24.0.tar.gz.gpg
    "2.25.0": /isos/ctm/ctm-2.25.0.tar.gz.gpg
timeouts:                       # en secondes
  upgrade_ready: 3600           # attente max du retour du CTM après un upgrade
  api_ready: 900                # attente max de l'API (démarrage normal)
  poll_interval: 15             # intervalle entre deux sondages
  stabilization_checks: 3       # nb de réponses OK consécutives exigées
```

**`Scenario`** :

```yaml
source_version: "2.23.0"        # version attendue AVANT le run (contrôlée au démarrage)
upgrade:                        # absent = scénario d'installation neuve
  target_version: "2.25.0"      # version finale visée
  path: null                    # optionnel : chemin imposé, ex. ["2.24.0", "2.25.0"]
                                #   (versions intermédiaires + cible, sans la source).
                                #   Absent = chemin le plus court calculé depuis la matrice.
  verify_after_each_hop: true   # vérification complète après chaque saut intermédiaire
```

Le contrôle de `source_version` au démarrage évite de qualifier par erreur la mauvaise base. Si la
version réelle du CTM ne correspond pas, le run s'arrête.

### 2. `versions.py`

- `parse_version(text) -> tuple[int, ...]` : accepte `2.25.0`, `2.25.0+12345`, etc. (formats
  confirmés avec moi), et lève `ConfigError` sur un format inconnu.
- `same_version(a, b) -> bool` et comparaison d'ordre (`a < b`).
- Gestion des familles `2.23.x` **seulement si** la matrice Thales l'exige (question du plan).
- Une fonction pure par besoin, chacune avec des exemples d'entrée/sortie en commentaire.

### 3. `upgrade_plan.py` : de la matrice au chemin d'upgrade

Fonctions **pures** (aucun réseau, aucun accès au CTM) :

- `load_matrix(path) -> UpgradeMatrix`.
- `allowed_sources(matrix, target) -> list[str]`.
- `plan_upgrade(matrix, source, target, topology, archives, explicit_path=None) -> UpgradePlan`.

Structures (dataclasses) :

```python
@dataclass
class Hop:
    index: int  # 1, 2, 3… dans l'ordre d'exécution
    from_version: str
    to_version: str
    cluster_procedure: str  # "rolling" | "rebuild" (exception de la source > défaut de la cible)
    archive: Path  # archive à utiliser pour ce saut (depuis lab.yaml)
    notes: str


@dataclass
class UpgradePlan:
    source_version: str
    target_version: str
    topology: str  # "mono" | "cluster"
    hops: list[Hop]
    matrix_source_document: str
    matrix_reviewed_on: str
    alternatives: list[list[str]]  # autres chemins de même longueur (information)
```

Règles de calcul (chacune commentée dans le code, c'est le cœur métier de la phase) :

1. **Graphe** : il existe un saut direct `S → V` si et seulement si `S` figure dans
   `upgrade_from` de `V`.
2. `target <= source` → erreur (pas de downgrade ni d'upgrade vers la même version).
3. **Chemin imposé** (`explicit_path`) : chaque saut consécutif doit exister dans le graphe. Sinon,
   l'erreur précise **quel saut** est interdit et liste les sources autorisées pour cette cible.
4. **Chemin calculé** : parcours en largeur (BFS) qui donne le chemin au **plus petit nombre de
   sauts**. S'il existe plusieurs chemins de même longueur : choix déterministe (règle à me proposer
   dans le plan, par exemple les versions intermédiaires les plus récentes). Les alternatives sont
   loguées et stockées dans `alternatives`, et le README explique comment forcer un chemin avec
   `path`.
5. **Aucun chemin possible** → erreur qui liste les sources autorisées pour la cible et rappelle de
   vérifier la matrice.
6. **Procédure cluster d'un saut** : l'exception définie sur la version source (forme longue) prime
   sur la valeur par défaut de la version cible.
7. **Archives** : chaque `to_version` doit avoir une archive dans `lab.yaml` et le fichier doit
   exister. Toutes les archives manquantes sont listées **en une seule erreur**.
8. En topologie `mono`, la procédure cluster est conservée dans le plan (pour l'affichage) mais
   marquée « sans objet ».

Le plan est écrit dans `plan.json` dans le dossier de run.

### 4. `waiting.py`

- `wait_until(predicate, timeout, interval, description) -> T` :
  - appelle `predicate()` jusqu'à ce qu'il renvoie une valeur « vraie » ; les exceptions sont
    loguées en DEBUG et traitées comme « pas encore » ;
  - logue la progression en INFO à chaque tentative (description, temps écoulé / timeout) ;
  - lève `WaitTimeoutError` (à ajouter dans `errors.py`) avec la description et la dernière erreur ;
  - utilise une horloge injectable (paramètre optionnel) pour que les tests ne dorment pas vraiment.

### 5. `ctm/ssh.py` : `CTMShell`

Basé sur `paramiko`. Méthodes :
- `connect()` / `close()` (+ gestionnaire de contexte `with`) ;
- `upload(local_path, remote_path)` : SFTP avec log de progression tous les 10 % (l'archive est
  volumineuse) ;
- `remote_sha256(remote_path) -> str` : via `sha256sum`, pour vérifier que l'archive est intacte
  après le transfert ;
- `run(command, timeout) -> CommandResult(exit_code, stdout, stderr)` : chaque ligne de sortie est
  **streamée en direct** dans le log ;
- `upgrade(archive_path, lab_upgrade_config)` (un seul saut) :
  1. vérifie que l'archive locale existe et logue sa taille ;
  2. calcule son sha256 local, l'uploade, compare avec le sha256 distant ;
  3. lance la commande d'upgrade configurée (seule commande autorisée : CLAUDE.md §10) ;
  4. **une coupure SSH pendant l'upgrade est normale** (le CTM redémarre) : elle est loguée en INFO
     comme « redémarrage probable », pas traitée comme une erreur. Un code de sortie non nul
     *avant* la coupure, lui, est une erreur.
- Politique de clé d'hôte selon `host_key_policy` (à commenter avec `# SÉCURITÉ :`).

### 6. Attente du retour du CTM : `wait_until_ready()`

À placer dans `runner.py` ou dans une petite fonction dédiée. Elle passe par 4 phases, chacune
commentée :
1. *(optionnel, timeout court)* attendre que l'API **ne réponde plus** : confirme que le
   redémarrage a eu lieu ;
2. attendre que `system/info` réponde ;
3. attendre que la version corresponde à la version attendue (**celle du saut en cours**, pas
   forcément la cible finale) ;
4. **stabilisation** : `stabilization_checks` réponses OK consécutives + un login admin réussi
   (l'API revient souvent avant que tous les services soient prêts).

### 7. `runner.run()`

Enchaînement (commentaires numérotés selon CLAUDE.md §5 ; `prepare` arrive en phase 4, `cluster`
en phase 5) :

0. **`plan`** : calcul du `UpgradePlan`, écriture de `plan.json`, affichage. Une erreur de plan
   arrête tout, **avant la moindre action sur le CTM** ;
1. contrôle de la `source_version` réelle du CTM ;
2. `seed` ;
3. `baseline` (`verify --step baseline`) : si KO, arrêt (sauf `--force`) ;
4. `dump-before` ;
5. **`upgrade` : pour chaque saut du plan**
   1. log en bannière : « Saut i/n : A → B » ;
   2. `CTMShell.upgrade(hop.archive)` ;
   3. `wait_until_ready(version attendue = hop.to_version)` ;
   4. si ce n'est pas le dernier saut et que `verify_after_each_hop` est vrai : vérification
      complète, enregistrée dans `results/hop-<i>-<version>.json`. Si KO, arrêt (sauf `--force`) :
      continuer sur une version intermédiaire cassée n'a pas de sens ;
6. `post-upgrade` (`verify --step post-upgrade`) : c'est la vérification après le dernier saut ;
7. `dump-after` + `diff` ;
8. `report` (**toujours** exécuté, même si une étape précédente a échoué).

**`run.json`** : pour chaque étape, statut (`ok`, `failed`, `skipped`), heure de début/fin, durée et
message d'erreur. Chaque saut d'upgrade y apparaît comme une sous-étape (`upgrade-hop-1`,
`upgrade-hop-2`…).

Si une étape échoue, on peut reprendre à la main avec les commandes unitaires
(`qualif verify --run ... --step post-upgrade`, puis `qualif report --run ...`). À documenter dans
le README.

Le runner reçoit ses dépendances (fabrique de `CTMClient`, de `CTMShell`) en paramètres optionnels,
pour pouvoir le tester avec des faux objets. Sans framework d'injection : de simples paramètres.

### 8. Rapport

Nouvelles sections dans `report.md` :
- **« Chemin d'upgrade »** : tableau des sauts (de, vers, procédure cluster, notes, résultat de la
  vérification intermédiaire), avec la référence du document Thales et la date de relecture de la
  matrice ;
- **« Déroulé »** : étapes et sous-étapes de `run.json`, avec les durées et la durée totale.

### 9. CLI

- `qualif matrix check [--matrix <fichier>]` : valide la matrice et affiche un résumé (versions
  cibles, sources autorisées, procédure).
- `qualif matrix path --from <v> --to <v> [--topology mono|cluster]` : affiche le chemin calculé et
  les alternatives.
- `qualif plan <scenario>` : affiche le plan complet du scénario (y compris les archives), sans
  rien exécuter.
- `qualif upgrade <scenario> [--yes]` : affiche le plan, demande confirmation, exécute tous les
  sauts.
- `qualif run <scenario> [--yes] [--force]` : affichage `rich` de l'avancement étape par étape et
  tableau final.

### 10. Tests

- `test_versions.py` : parsing de plusieurs formats, comparaisons, format invalide.
- `test_upgrade_matrix.py` : chargement valide, downgrade dans `upgrade_from`, procédure inconnue,
  doublon, champs de traçabilité manquants.
- `test_upgrade_plan.py` :
  - saut direct ;
  - chemin multi-sauts obligatoire ;
  - plusieurs chemins de même longueur (choix déterministe + alternatives) ;
  - chemin imposé valide / chemin imposé avec un saut interdit (message précis) ;
  - aucun chemin ; downgrade ;
  - exception de procédure sur une version source ;
  - archives manquantes (toutes listées).
- `test_waiting.py` : succès, timeout, exceptions avalées puis succès (horloge factice).
- `test_ssh.py` : `paramiko` mocké. Couvre upload + sha256 identique/différent, coupure pendant
  l'upgrade = OK, code retour non nul avant la coupure = erreur.
- `test_runner_run.py` : avec faux client, faux shell et faux cas d'usage. Couvre l'ordre des étapes,
  une erreur de plan qui arrête tout avant le seed, les sauts multiples exécutés dans l'ordre avec la
  bonne version attendue, la vérification intermédiaire et l'arrêt si KO, l'arrêt sur baseline KO,
  `--force`, l'installation neuve, le rapport généré même après un échec, et le contenu de `run.json`.

---

## Hors périmètre (ne pas faire)

Hyperviseurs, cluster (la procédure `rebuild` sera **exécutée** en phase 5 : ici, elle est seulement
calculée et affichée), nouveaux cas d'usage.

---

## Critères d'acceptation

- [ ] `qualif matrix check` et `qualif plan` fonctionnent sans aucun accès réseau.
- [ ] Un scénario dont le chemin est impossible ou interdit est rejeté **avant toute action sur le
      CTM**, avec un message qui explique pourquoi.
- [ ] Un upgrade multi-sauts s'enchaîne avec la bonne archive et la bonne version attendue à
      chaque saut.
- [ ] `report.md` contient « Chemin d'upgrade » (avec la référence Thales) et « Déroulé ».
- [ ] Une coupure SSH pendant l'upgrade ne fait pas échouer le run.
- [ ] Une `source_version` incorrecte arrête le run avant toute création.
- [ ] Aucune commande distante autre que celles prévues n'est exécutable.
- [ ] `ruff` et `pytest` sont verts ; README, CHANGELOG et docs sont à jour (le README explique
      comment saisir la matrice Thales).
- [ ] Tout le code est commenté selon CLAUDE.md §9.
- [ ] Le résumé final explique comment remplir la matrice et faire un premier upgrade réel sur le
      lab, étape par étape.
