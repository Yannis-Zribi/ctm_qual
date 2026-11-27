# CLAUDE.md — ctm-qualif

> Ce fichier est lu par Claude Code au début de chaque session.
> Il décrit le projet, son architecture et les règles à respecter.
> **En cas de doute ou de contradiction, ce fichier fait foi.**
> Les instructions détaillées de chaque phase sont dans `docs/prompts/`.

---

## 1. Contexte

`ctm-qualif` automatise la **qualification des nouvelles versions de Thales CipherTrust Manager (CTM)**.

Une qualification consiste à :

1. partir d'un CTM dans une **version source** connue (ex. 2.23), ou d'une **installation neuve** ;
2. créer un **état initial** : utilisateurs, clés, connexions SCP, syslog, backups, clients CTE… ;
3. vérifier que cet état est sain : c'est la **baseline** ;
4. faire l'**upgrade** vers la version cible (ex. 2.25), en **mono-nœud** ou en **cluster**, en
   respectant la **matrice d'upgrade fournie par Thales** :
   - sauts de version autorisés ou interdits ;
   - versions intermédiaires obligatoires (un upgrade peut donc comporter **plusieurs sauts**) ;
   - versions pour lesquelles le cluster doit être **détruit puis reconstruit** au lieu d'être mis
     à jour nœud par nœud ;
5. **revérifier** que tout est toujours **présent ET fonctionnel** ;
6. produire un **rapport** lisible.

Les VMs CTM tournent sur deux hyperviseurs : **VMware ESXi** et **Microsoft Hyper-V**.

**L'utilisateur doit pouvoir lire et comprendre la totalité du code à tout moment.**
La lisibilité passe avant l'élégance, la concision ou la performance.

---

## 2. Principes directeurs

1. **Simple avant tout.** Pas de framework maison, pas de métaprogrammation, pas d'abstraction
   « au cas où ». Si une fonction de 20 lignes suffit, on n'écrit pas de classe.
2. **Un cas d'usage = un fichier.** Ajouter un nouveau test ne doit jamais obliger à modifier
   l'orchestrateur (`runner.py`).
3. **Séparation stricte des couches** (voir §4) : les clients d'API ne contiennent aucune logique
   métier, et les cas d'usage ne font jamais de HTTP eux-mêmes.
4. **Chaque étape est exécutable seule** depuis la CLI (`seed`, `verify`, `upgrade`, `dump`…),
   pour pouvoir déboguer et reprendre un run à la main.
5. **Ne jamais inventer un endpoint ou une commande.** Voir §7.
6. **Avancer par phases.** On ne code que la phase demandée. Voir §11.
7. **Explicite plutôt qu'implicite.** Imports explicites, configuration explicite, pas de
   découverte automatique magique.

---

## 3. Arborescence cible

Les fichiers apparaissent au fil des phases (le numéro de phase est entre crochets).
**Ne pas créer de fichiers vides « pour plus tard ».**

```
ctm-qualif/
├── CLAUDE.md                        # ce fichier
├── README.md                        # installation, usage, commandes          [1, mis à jour à chaque phase]
├── CHANGELOG.md                     # une entrée par phase                    [1]
├── pyproject.toml                   # dépendances + point d'entrée `qualif`   [1]
├── .gitignore                       # .venv, .env, runs/, config/lab.yaml     [1]
├── .env.example                     # liste des secrets attendus (sans valeur)[1]
├── config/
│   ├── lab.example.yaml             # modèle commenté de config du lab        [1]
│   ├── lab.yaml                     # config réelle (non versionnée)
│   └── upgrade_matrix.yaml          # matrice d'upgrade Thales (versionnée)   [3]
├── scenarios/                       # un fichier YAML = un scénario de qualif [1]
├── docs/
│   ├── prompts/                     # prompts des 6 phases
│   ├── api-endpoints.md             # inventaire des endpoints CTM utilisés   [1]
│   └── ctm-api/                     # (optionnel) doc/spec API fournie par l'utilisateur
├── src/ctmqualif/
│   ├── __init__.py
│   ├── cli.py                       # commandes typer, affichage uniquement   [1]
│   ├── errors.py                    # toutes les exceptions du projet         [1]
│   ├── models.py                    # modèles pydantic : lab, scénario, secrets [1]
│   ├── state.py                     # dossiers de run + state.json            [1]
│   ├── runner.py                    # orchestration des étapes                [1, enrichi ensuite]
│   ├── logging_setup.py             # logs console + fichier, masquage secrets[2]
│   ├── report.py                    # rapport Markdown + JSON                 [2]
│   ├── waiting.py                   # utilitaire wait_until (polling)         [3]
│   ├── versions.py                  # parsing/comparaison de versions CTM     [3]
│   ├── upgrade_plan.py              # matrice Thales → chemin d'upgrade       [3]
│   ├── ctm/
│   │   ├── client.py                # CTMClient : mapping de l'API REST       [1]
│   │   └── ssh.py                   # CTMShell : upload + upgrade via SSH     [3]
│   ├── hypervisors/
│   │   ├── base.py                  # interface Hypervisor + fabrique         [4]
│   │   ├── esxi.py                  # ESXi (pyvmomi ou SSH vim-cmd)           [4]
│   │   └── hyperv.py                # Hyper-V (WinRM ou PowerShell local)     [4]
│   ├── usecases/
│   │   ├── __init__.py              # imports explicites de tous les cas      [1]
│   │   ├── base.py                  # UseCase, CheckResult, Context, registre [1]
│   │   ├── user.py                  #                                         [1]
│   │   ├── key.py                   #                                         [1]
│   │   ├── scp_connection.py        #                                         [6]
│   │   ├── syslog.py                #                                         [6]
│   │   ├── backup.py                #                                         [6]
│   │   └── cte_client.py            #                                         [6]
│   ├── checks/
│   │   └── snapshot_diff.py         # dump des ressources + comparaison       [2]
│   └── helpers/
│       └── syslog_listener.py       # récepteur syslog de test                [6]
├── tests/                           # pytest, API et SSH mockés               [1+]
└── runs/                            # sorties des runs (non versionné)
    └── <scenario>/<AAAAMMJJ-HHMMSS>/
        ├── state.json               # objets créés pendant le seed            [1]
        ├── run.json                 # statut et durée de chaque étape         [3]
        ├── run.log                  # log DEBUG complet                       [2]
        ├── plan.json                # chemin d'upgrade calculé (sauts)        [3]
        ├── results/<etape>.json     # résultats des vérifications             [2]
        │                            #   (dont hop-<n>-<version>.json par saut [3])
        ├── dumps/<label>/<noeud>.json  # photos des ressources CTM            [2]
        └── report.md                # rapport final                           [2]
```

---

## 4. Architecture et règles de dépendance

```
cli.py ──► runner.py ──┬──► usecases/*  ──┬──► ctm/client.py ──► API REST du CTM
                       │                  └──► helpers/*
                       ├──► upgrade_plan.py  ──► config/upgrade_matrix.yaml (aucun réseau)
                       ├──► ctm/ssh.py       ──► SSH (compte ksadmin) ──► upgrade
                       ├──► hypervisors/*    ──► ESXi / Hyper-V
                       ├──► checks/snapshot_diff.py
                       ├──► state.py
                       └──► report.py
```

### Règles strictes

| Module | A le droit de… | N'a PAS le droit de… |
|---|---|---|
| `cli.py` | parser les arguments, appeler le runner, afficher (rich) | contenir de la logique métier |
| `runner.py` | enchaîner les étapes, gérer les erreurs, appeler les autres modules | faire du HTTP, du SSH ou du PowerShell lui-même |
| `usecases/*` | utiliser `ctx.ctm`, `ctx.helpers`, `ctx.secrets`, ses `params` | importer `requests`/`paramiko`, appeler un autre cas d'usage |
| `ctm/client.py` | appeler l'API REST, renvoyer le JSON, lever `CTMApiError` | décider quoi que ce soit (« si ceci alors cela ») |
| `ctm/ssh.py` | transférer des fichiers, exécuter les commandes définies en config | exécuter des commandes arbitraires non configurées |
| `upgrade_plan.py` | lire la matrice, calculer/valider un chemin d'upgrade (fonctions pures) | faire du réseau, connaître le CTM ou les hyperviseurs |
| `hypervisors/*` | implémenter exactement l'interface `Hypervisor` | ajouter des méthodes publiques hors interface |

Les couches basses n'importent **jamais** les couches hautes : `client.py` n'importe ni
`usecases`, ni `runner`.

### Interface `UseCase` (usecases/base.py)

```python
class UseCase(ABC):
    """Un cas d'usage : sait créer un objet sur le CTM, puis vérifier qu'il fonctionne."""

    type: ClassVar[str]  # identifiant utilisé dans le YAML, ex. "user"
    Params: ClassVar[type[BaseModel]]  # modèle pydantic des paramètres (validé au chargement)

    def __init__(self, params: BaseModel, ctx: Context) -> None: ...

    def create(self) -> dict[str, Any]:
        """Crée l'objet. Renvoie le minimum nécessaire à verify() (ids, ciphertext…).
        Ne renvoie JAMAIS de secret (mot de passe, token, matériel de clé)."""

    def verify(self, saved: dict[str, Any]) -> list[CheckResult]:
        """Vérifie présence + fonctionnement. Un contrôle KO renvoie CheckResult(ok=False) :
        on ne lève PAS d'exception pour un contrôle échoué."""

    def cleanup(self, saved: dict[str, Any]) -> None:
        """Supprime l'objet créé. Ne doit toucher qu'aux objets préfixés `qualif-`."""
```

- `CheckResult` : dataclass `(usecase, check, ok, detail, node)`.
- `Context` : dataclass qui contient le `CTMClient` du nœud courant (`ctx.ctm`), les clients de
  tous les nœuds, la config du lab, les secrets, les helpers, le dossier de run et l'étape en cours
  (`ctx.step`, ex. `"baseline"` ou `"post-upgrade"`).
- Registre : un simple `dict[str, type[UseCase]]` alimenté par un décorateur `@register`.
  `usecases/__init__.py` importe **explicitement** chaque module de cas d'usage.
- Les paramètres de chaque cas d'usage sont validés **au chargement du scénario**, avant toute
  action, pour que les erreurs de YAML apparaissent tout de suite.
- Une exception inattendue dans `verify()` est attrapée par le runner, convertie en
  `CheckResult(ok=False, check="exception")`, et sa trace complète part dans le log.

---

## 5. Pipeline d'un run complet (`qualif run`)

| # | Étape | Description | Phase |
|---|---|---|---|
| 0 | `plan` | Calcul et validation du chemin d'upgrade à partir de la matrice Thales, **avant toute action**. Écrit `plan.json` | 3 |
| 1 | `prepare` | Revert du snapshot, démarrage de la VM, attente que le CTM soit prêt, contrôle de la version source | 4 |
| 2 | `cluster` | Création/jointure du cluster ou simple contrôle de santé | 5 |
| 3 | `seed` | `create()` de chaque cas d'usage, puis sauvegarde dans `state.json` après **chaque** création | 1 |
| 4 | `baseline` | `verify()` de tout. Doit être 100 % OK, sinon le run s'arrête (sauf `--force`) | 1 |
| 5 | `dump-before` | Photo JSON de toutes les ressources | 2 |
| 6 | `upgrade` | **Pour chaque saut du chemin** : upgrade (en cluster : nœud par nœud *ou* destruction/reconstruction selon la matrice), attente du retour du CTM, vérification intermédiaire | 3/5 |
| 7 | `post-upgrade` | `verify()` sur chaque nœud | 1/3 |
| 8 | `dump-after` + `diff` | Nouvelle photo, comparaison avec la photo d'avant | 2 |
| 9 | `report` | Génération de `report.md` | 2 |

Pour une **installation neuve** (pas de section `upgrade` dans le scénario), les étapes 0 et 6 à 8
sont sautées.

Dans `runner.py`, chaque étape est précédée d'un commentaire numéroté qui reprend ce tableau
(`# --- Étape 3 : seed ---`).

---

## 6. Fichiers de configuration

### `config/lab.yaml` : description du lab (non versionné, modèle dans `lab.example.yaml`)

Contient tout ce qui est stable d'un scénario à l'autre : TLS, timeouts, SSH vers le CTM, commande
d'upgrade, **archives d'upgrade disponibles (une par version)**, hyperviseurs, VMs autorisées,
serveurs annexes (SCP, syslog, client CTE).

### `config/upgrade_matrix.yaml` : matrice d'upgrade Thales (versionnée)

Recopie **fidèle** de la matrice d'upgrade publiée par Thales. Pour chaque version cible, elle
indique :
- les versions depuis lesquelles on peut monter **directement** ;
- la **procédure cluster** : `rolling` (nœud par nœud) ou `rebuild` (destruction puis reconstruction
  du cluster), avec la possibilité d'une exception pour une version source précise ;
- des notes libres (prérequis, remarques de la doc Thales).

Elle indique aussi la référence du document Thales source et la date de dernière relecture, qui
sont reprises dans chaque rapport.

**Règles :**
- **Claude Code n'invente jamais le contenu de la matrice.** Le fichier d'exemple est marqué
  `EXEMPLE FICTIF`, et c'est l'utilisateur qui saisit les vraies valeurs depuis la doc Thales.
- Le chemin d'upgrade est **calculé et validé avant toute action** (étape 0). Un saut absent de la
  matrice est refusé, **sans option de contournement** : si la matrice est fausse, on corrige le
  fichier.
- Toute la logique de la matrice est dans `upgrade_plan.py`, en fonctions pures, testables sans
  réseau.

### `scenarios/*.yaml` : un scénario de qualification

Contient : nom, hyperviseur, topologie, nœuds (hôte, VM, snapshot), version source, section
`upgrade` (version cible, chemin imposé optionnel, vérification après chaque saut), liste des cas
d'usage avec leurs paramètres.

### `.env` : secrets (non versionné, modèle dans `.env.example`)

| Variable | Usage | Phase |
|---|---|---|
| `CTM_ADMIN_PASSWORD` | compte admin de l'API CTM | 1 |
| `QUALIF_TEST_USER_PASSWORD` | mot de passe des utilisateurs de test créés | 1 |
| `CTM_SSH_PASSWORD` / `CTM_SSH_KEY_PASSPHRASE` | SSH ksadmin (selon le mode d'auth) | 3 |
| `HV_<NOM>_USERNAME` / `HV_<NOM>_PASSWORD` | hyperviseur `<NOM>` (en majuscules, `-` → `_`) | 4 |
| `QUALIF_SCP_PASSWORD` | connexion SCP de test | 6 |
| `CTE_CLIENT_SSH_PASSWORD` | SSH vers la VM cliente CTE | 6 |

Un secret manquant doit produire une erreur claire qui donne le nom exact de la variable.

**Tous les fichiers YAML d'exemple sont commentés clé par clé.**

---

## 7. API CipherTrust Manager : règles

- **Source de vérité** : le playground API du CTM de la version qualifiée
  (`https://<ctm>/playground_v2`), ou la doc/spec que l'utilisateur dépose dans `docs/ctm-api/`.
- **Ne jamais deviner silencieusement un endpoint, un champ ou un format de réponse.** Si ce n'est
  pas confirmé par la doc fournie :
  - l'implémenter quand même avec le chemin le plus probable ;
  - mettre au-dessus le commentaire `# À VÉRIFIER : endpoint non confirmé dans la doc` ;
  - le signaler comme « À vérifier » dans `docs/api-endpoints.md` ;
  - le lister dans le résumé de fin de phase.
- Tous les chemins sont des **constantes en tête de `client.py`**, groupées par domaine et
  commentées (`PATH_USERS = "/api/v1/usermgmt/users"`).
- `docs/api-endpoints.md` est tenu à jour : méthode HTTP, chemin, méthode Python, cas d'usage qui
  l'utilise, statut (`À vérifier` / `Vérifié en <version>`).
- **Authentification** : `POST /api/v1/auth/tokens` (grant_type `password`). On obtient un JWT de
  courte durée et un refresh token. Le client renouvelle le JWT avant expiration et retente **une
  fois** sur un 401.
- **Pagination** : un seul helper `_list_all()` qui gère `skip`/`limit`.
- **TLS** : `verify_tls` / `ca_bundle` viennent de `lab.yaml`. Si la vérification est désactivée,
  on émet un seul warning clair au démarrage (pas de spam urllib3).
- **Timeout explicite sur chaque requête.**
- **Ne jamais logger** de token, de mot de passe ni de corps de requête d'authentification.

---

## 8. Conventions de code

- **Python ≥ 3.11**, `from __future__ import annotations` en tête de chaque module.
- **Multiplateforme Linux + Windows** : l'outil peut tourner sur l'hôte Hyper-V. Utiliser
  `pathlib`, jamais `shell=True`, aucun chemin en dur (`/tmp`…), pas de lien symbolique.
- **Langue** : identifiants (variables, fonctions, classes) en **anglais** ; commentaires,
  docstrings, messages de log, messages CLI, README et docs en **français**.
- **Typage** de toutes les signatures.
- **pydantic v2** pour tout ce qui vient de l'extérieur (YAML, env), **dataclasses** pour les
  structures internes.
- Toutes les exceptions custom sont dans `errors.py` et héritent de `QualifError`.
- **Logging** : module `logging` standard, un `logger = logging.getLogger(__name__)` par module.
  Pas de `print()` (seul `cli.py` affiche, via `rich`).
- **Pas de valeur magique** : constantes nommées et commentées en tête de module.
- Fonctions courtes (repère : moins de 40 lignes). On découpe dès que ça aide la lecture.
- **Polling/attente** : toujours via `waiting.wait_until()` (phase 3+), jamais de `while True`
  ad hoc.
- **Formatage et lint** : `ruff format` + `ruff check` (longueur de ligne 100).
- **Dépendances** : uniquement celles listées dans les prompts de phase. En ajouter une demande
  justification et accord de l'utilisateur.

---

## 9. Règles de commentaires (OBLIGATOIRES)

L'objectif : **quelqu'un qui ouvre n'importe quel fichier comprend ce qu'il fait et pourquoi, sans
avoir à lire le reste du projet.** On préfère trop commenter que pas assez.

1. **En-tête de module** : une docstring qui explique le rôle du fichier dans le projet, ce qu'il
   contient, qui l'utilise et à quelle étape du pipeline il intervient.
2. **Chaque classe** : une docstring avec sa responsabilité, ses attributs principaux et un court
   exemple d'utilisation.
3. **Chaque fonction ou méthode, privées comprises** : une docstring au format Google, en français,
   avec une description, `Args:`, `Returns:` et `Raises:`. Pour les méthodes de `CTMClient`, on
   indique aussi la **méthode HTTP + le chemin** de l'endpoint.
4. **Dans le corps des fonctions** :
   - un commentaire avant chaque bloc logique (repère : un commentaire toutes les 3 à 6 lignes)
     qui explique **ce qui se passe et pourquoi** ;
   - chaque appel réseau (HTTP, SSH, WinRM) est commenté : ce qu'on demande et pourquoi ;
   - chaque attente ou boucle de polling est commentée : ce qu'on attend, le timeout, ce qui se
     passe en cas d'échec ;
   - chaque transformation de données non triviale (compréhension, filtre, tri, regex) est
     commentée, avec un exemple d'entrée/sortie si c'est utile ;
   - chaque valeur par défaut est justifiée.
5. **Marqueurs normalisés** :
   - `# NOTE CTM :` pour un comportement spécifique du CTM ou un contournement (préciser la version) ;
   - `# À VÉRIFIER :` pour un point non confirmé par la doc ;
   - `# SÉCURITÉ :` pour un choix lié à la sécurité (masquage, garde-fou, TLS…).
   - Pas de `TODO` vague. Une fonctionnalité future se note dans le CHANGELOG, pas dans le code.
6. **Tests** : chaque test a une docstring qui décrit le scénario testé et le résultat attendu.
7. **YAML d'exemple** : chaque clé est commentée (rôle, valeurs possibles, défaut).
8. **Les commentaires suivent le code** : toute modification de code met à jour ses commentaires.

### Exemple du niveau attendu

```python
def decrypt_saved_ciphertext(self, saved: dict[str, Any]) -> CheckResult:
    """Vérifie qu'un ciphertext produit AVANT l'upgrade se déchiffre toujours APRÈS.

    C'est le contrôle le plus important pour une clé : il prouve que le matériel de clé
    a survécu à l'upgrade, pas seulement ses métadonnées.

    Args:
        saved: Données enregistrées par create() (key_id, ciphertext, iv, tag).

    Returns:
        Un CheckResult OK si le texte déchiffré est identique au texte de référence.
    """
    # Appel à l'API crypto du CTM avec exactement les mêmes paramètres qu'au chiffrement
    # (même clé, même IV, même tag), sinon le déchiffrement ne peut pas réussir.
    response = self.ctx.ctm.decrypt(
        key_id=saved["key_id"],
        ciphertext=saved["ciphertext"],
        iv=saved["iv"],
        tag=saved["tag"],
    )

    # L'API renvoie le clair encodé en base64 : on le décode avant de comparer
    # avec la constante de référence.
    plaintext = base64.b64decode(response["plaintext"]).decode("utf-8")
    is_identical = plaintext == KNOWN_PLAINTEXT

    # On renvoie un résultat (sans lever d'exception) : un échec de déchiffrement
    # est un résultat de test, pas une erreur du programme.
    return CheckResult(
        usecase=self.type,
        check="decrypt_saved_ciphertext",
        ok=is_identical,
        detail="clair identique" if is_identical else "clair différent du texte de référence",
        node=self.ctx.node_name,
    )
```

---

## 10. Sécurité et garde-fous

- **Secrets** : uniquement dans `.env` ou les variables d'environnement. Jamais dans les YAML, ni
  dans `state.json`, ni dans les logs, ni dans les rapports. Un filtre de logging masque les
  valeurs connues des secrets (phase 2).
- Un ciphertext produit à partir du texte de test connu n'est pas un secret et peut aller dans
  `state.json`.
- **Préfixe des objets de test** : la constante `TEST_PREFIX = "qualif-"`. Tout objet créé porte ce
  préfixe. `cleanup` refuse de supprimer un objet qui ne l'a pas (double vérification).
- **Hyperviseurs** : on n'agit que sur les VMs listées dans `managed_vms` de `lab.yaml`. Toute autre
  VM est refusée avec une erreur explicite.
- **Actions destructives** (revert de snapshot, upgrade, destruction/reconstruction de cluster,
  restauration de backup, cleanup) : confirmation interactive, sauf avec l'option `--yes`. Avant la
  confirmation d'un upgrade, le chemin calculé (sauts + procédure cluster) est affiché.
- **Matrice d'upgrade** : aucun upgrade ne peut suivre un saut absent de `upgrade_matrix.yaml`.
- **Commandes distantes** : on n'exécute sur le CTM et les hyperviseurs que des commandes définies
  dans le code ou dans `lab.yaml`. Les noms (VM, snapshot…) injectés dans une commande sont validés
  par regex et correctement échappés.
- Claude Code **ne lance jamais de commande contre un vrai CTM ou un vrai hyperviseur**. Les tests
  utilisent des mocks. C'est l'utilisateur qui exécute sur le lab.

---

## 11. Méthode de travail par phases

| Phase | Prompt | Contenu |
|---|---|---|
| 1 | `docs/prompts/phase-1-socle.md` | Squelette, `CTMClient`, cas `user` et `key`, `seed` / `verify` / `cleanup` |
| 2 | `docs/prompts/phase-2-tracabilite.md` | Logs fichier, dossiers de run, dump/diff, rapport |
| 3 | `docs/prompts/phase-3-upgrade.md` | Matrice Thales + plan multi-sauts, upgrade SSH mono-nœud, `wait_until`, commande `run` |
| 4 | `docs/prompts/phase-4-hyperviseurs.md` | ESXi + Hyper-V, étape `prepare` |
| 5 | `docs/prompts/phase-5-cluster.md` | Cluster : création, upgrade `rolling` ou `rebuild` selon la matrice, vérifs par nœud |
| 6 | `docs/prompts/phase-6-usecases.md` | SCP, syslog, backup, CTE + jeu de scénarios de qualification |

**Règles :**

1. **Une phase à la fois.** Ne rien implémenter qui relève d'une phase suivante.
2. **Début de phase** : lire `CLAUDE.md` et le prompt de la phase, puis présenter un plan (fichiers
   créés/modifiés, classes et fonctions principales, choix techniques) et poser les questions sur
   les points ambigus. **Attendre la validation de l'utilisateur avant d'écrire du code.**
3. **Fin de phase**, obligatoirement :
   - `ruff format .` et `ruff check .` sans erreur ;
   - `pytest` 100 % vert ;
   - `README.md` à jour (installation, configuration, nouvelles commandes, exemples) ;
   - `docs/api-endpoints.md` à jour ;
   - une entrée dans `CHANGELOG.md` ;
   - un **résumé final** : fichiers créés/modifiés, procédure pas à pas pour tester sur le lab,
     liste des points `À VÉRIFIER`.

---

## 12. Commandes utiles

```bash
# Environnement (Linux)
python -m venv .venv && source .venv/bin/activate
# Environnement (Windows PowerShell)
python -m venv .venv ; .venv\Scripts\Activate.ps1

pip install -e ".[dev]"     # installation en mode éditable + outils de dev
ruff format . && ruff check .
pytest                      # tests unitaires (aucun accès réseau)
qualif --help               # liste des commandes
```

---

## 13. À ne pas faire

- Ajouter une couche d'abstraction qui n'est pas demandée (plugins, injection de dépendances
  complexe, async…).
- Faire du HTTP ailleurs que dans `ctm/client.py`.
- Mettre de la logique dans `cli.py`.
- Avaler une exception sans la logger (`except: pass`).
- Écrire un `sleep()` fixe à la place d'une attente sur une condition.
- Créer un objet sur le CTM sans le préfixe `qualif-`.
- Logger ou persister un secret.
- Coder une phase future « pendant qu'on y est ».
- Laisser du code sans commentaire (voir §9).
