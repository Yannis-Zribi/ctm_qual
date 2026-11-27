# Phase 4 : hyperviseurs (ESXi et Hyper-V) et étape `prepare`

## Avant de coder

1. Relis `CLAUDE.md` et le code des phases précédentes.
2. **Questions à me poser obligatoirement dans ton plan :**
   - **par quel hyperviseur commencer** (on en implémente un entièrement, je le teste, puis on fait
     le second) ;
   - pour ESXi : le mode qui fonctionne sur mon « ESXi modifié ». L'API vSphere (`pyvmomi`) est en
     lecture seule avec une licence gratuite, d'où l'alternative du mode SSH + `vim-cmd` ;
   - pour Hyper-V : si l'outil tournera **sur l'hôte Hyper-V** (mode `local`) ou **à distance**
     (mode `winrm`) ;
   - **avant d'écrire les parseurs du mode SSH ESXi**, demande-moi des exemples de sortie réelle de
     `vim-cmd vmsvc/getallvms`, `vim-cmd vmsvc/snapshot.get <vmid>` et
     `vim-cmd vmsvc/power.getstate <vmid>`.
3. Présente ton **plan** et **attends ma validation avant d'écrire du code.**

---

## Objectif de la phase

Le run part d'un snapshot de référence propre, sans intervention manuelle :

```bash
qualif vm list-snapshots --hypervisor esxi-lab --vm ctm-q1
qualif vm revert         --hypervisor esxi-lab --vm ctm-q1 --snapshot base-2.23
qualif vm power-on|power-off|state --hypervisor esxi-lab --vm ctm-q1
qualif vm snapshot       --hypervisor esxi-lab --vm ctm-q1 --name qualif-post-seed
qualif prepare scenarios/upgrade_2.23_2.25_mono.yaml
qualif run     scenarios/upgrade_2.23_2.25_mono.yaml     # inclut maintenant `prepare`
```

Les snapshots de référence (`base-2.23`, `fresh-2.25`…) sont préparés **à la main** une fois par
version : VM installée, IP fixe, mot de passe admin changé. Le script ne fait jamais d'installation.

---

## Périmètre

### 1. Configuration

`lab.yaml` (et `lab.example.yaml`, commenté) :

```yaml
hypervisors:
  esxi-lab:
    type: esxi                  # esxi | hyperv
    mode: ssh                   # esxi : api | ssh   —   hyperv : winrm | local
    host: 10.0.0.2
    verify_tls: false           # mode api uniquement
    managed_vms: [ctm-q1, ctm-q2]   # SÉCURITÉ : seules VMs sur lesquelles l'outil a le droit d'agir
  hyperv-lab:
    type: hyperv
    mode: winrm
    host: 10.0.0.3
    managed_vms: [ctm-h1, ctm-h2]
```

Secrets : `HV_<NOM>_USERNAME` / `HV_<NOM>_PASSWORD` (ex. `HV_ESXI_LAB_USERNAME`).

`Scenario` :

```yaml
hypervisor: esxi-lab
nodes:
  - name: ctm-q1
    host: 10.0.0.11
    vm: ctm-q1                  # nom de la VM sur l'hyperviseur
    snapshot: base-2.23         # snapshot de départ
snapshot_after_seed: false      # true = snapshot "qualif-post-seed-<date>" après la baseline
```

`snapshot_after_seed` permet de rejouer l'upgrade à la main sans refaire le seed
(`qualif vm revert` puis `qualif upgrade`).

### 2. `hypervisors/base.py`

```python
class Hypervisor(ABC):
    def list_snapshots(self, vm: str) -> list[str]: ...
    def revert_snapshot(self, vm: str, snapshot: str) -> None: ...
    def create_snapshot(self, vm: str, name: str, description: str = "") -> None: ...
    def power_on(self, vm: str) -> None: ...
    def power_off(self, vm: str, hard: bool = True) -> None: ...
    def get_power_state(self, vm: str) -> PowerState: ...  # enum ON / OFF / UNKNOWN
```

- Méthode commune `_check_managed(vm)` : lève `HypervisorError` (à ajouter dans `errors.py`) si la
  VM n'est pas dans `managed_vms`. **Appelée en première ligne de chaque méthode publique.**
- `validate_name(name)` : regex `^[A-Za-z0-9._ -]+$`, appliquée aux noms de VM et de snapshot avant
  toute injection dans une commande (`# SÉCURITÉ :`).
- Fabrique `build_hypervisor(name, lab, secrets) -> Hypervisor`.

### 3. `hypervisors/esxi.py`

- **Mode `api`** (`pyvmomi`) :
  - connexion `SmartConnect` (contexte SSL selon `verify_tls`), déconnexion garantie ;
  - recherche de la VM par nom via une container view ;
  - recherche du snapshot par nom dans l'arbre des snapshots. Erreur explicite si le nom est
    **ambigu** (deux snapshots du même nom) ou introuvable ;
  - attente de fin de chaque tâche vSphere avec gestion d'erreur.
- **Mode `ssh`** (`paramiko`, commandes `vim-cmd`) :
  - `vim-cmd vmsvc/getallvms` pour trouver le `vmid` d'une VM par son nom ;
  - `vim-cmd vmsvc/snapshot.get <vmid>` pour trouver l'id d'un snapshot par son nom ;
  - `snapshot.revert`, `snapshot.create`, `power.on`, `power.off`, `power.getstate` ;
  - **un parseur = une petite fonction pure**, testée sur les sorties réelles que je t'aurai
    fournies, avec un exemple d'entrée/sortie en commentaire.

### 4. `hypervisors/hyperv.py`

- **Mode `winrm`** : `pypsrp` (exécution de script PowerShell à distance).
- **Mode `local`** : `subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive",
  "-Command", script])` (jamais `shell=True`).
- Scripts PowerShell en **constantes-modèles** dans le module, chacune commentée :
  - `Get-VMSnapshot -VMName '<vm>' | Select-Object Name, CreationTime | ConvertTo-Json` ;
  - `Restore-VMSnapshot -VMName '<vm>' -Name '<snap>' -Confirm:$false` ;
  - `Checkpoint-VM -Name '<vm>' -SnapshotName '<name>'` ;
  - `Start-VM -Name '<vm>'` / `Stop-VM -Name '<vm>' -TurnOff` (hard) ou `-Force` (soft) ;
  - `(Get-VM -Name '<vm>').State`.
- Échappement des apostrophes dans les noms (en plus de la validation regex).
- Code de sortie non nul ou erreur PowerShell : `HypervisorError` avec la sortie complète.

### 5. Étape `prepare` dans le runner

Pour chaque nœud du scénario :
1. si la VM est allumée : `power_off(hard=True)`, puis attente de l'état OFF ;
2. `revert_snapshot` ;
3. `power_on` ;
4. `wait_until_ready` (version attendue = `source_version`, ou la version d'install neuve) ;
5. contrôle de la version.

- `run` inclut `prepare` en première étape si le scénario a un `hypervisor`. Option
  `--skip-prepare` pour la sauter.
- Si `snapshot_after_seed: true`, un snapshot est pris après la baseline (VM éteinte ou à chaud :
  pose-moi la question).
- `prepare` est une action destructive : confirmation sauf `--yes`.

### 6. Dépendances

Ajouter `pyvmomi` et `pypsrp` aux dépendances principales.

### 7. Tests

- `test_hypervisor_guard.py` : VM non gérée refusée, nom invalide refusé (avant tout appel).
- `test_esxi_parsers.py` : parseurs `vim-cmd` sur les vraies sorties fournies, VM introuvable,
  snapshot ambigu.
- `test_esxi_api.py` : `pyvmomi` mocké (recherche VM/snapshot, attente de tâche en erreur).
- `test_hyperv.py` : construction exacte des scripts, échappement, code retour en erreur (mode
  `local` avec `subprocess` mocké, mode `winrm` avec `pypsrp` mocké).
- `test_runner_prepare.py` : faux hyperviseur, ordre des appels, `--skip-prepare`.

---

## Hors périmètre (ne pas faire)

Cluster, nouveaux cas d'usage, déploiement d'OVA/VHDX, configuration réseau des VMs.

---

## Critères d'acceptation

- [ ] Impossible d'agir sur une VM absente de `managed_vms`.
- [ ] `qualif run` enchaîne `prepare` → … → `report` sur le premier hyperviseur, puis sur le second.
- [ ] Les deux modes de chaque hyperviseur sont implémentés et testés (mocks).
- [ ] `ruff` et `pytest` sont verts ; README, CHANGELOG et docs sont à jour.
- [ ] Tout le code est commenté selon CLAUDE.md §9 (scripts PowerShell compris).
- [ ] Le résumé final explique comment préparer un snapshot de référence et lancer un run complet.
