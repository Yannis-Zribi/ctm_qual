# Inventaire des endpoints CTM utilisés

> Source de vérité : le playground API du CTM qualifié (`https://<ctm>/playground_v2`) ou une
> doc/spec déposée dans `docs/ctm-api/` (CLAUDE.md §7).
>
> **Phase 1 : aucune doc API n'a été fournie.** Tous les chemins et formats ci-dessous sont les
> plus probables mais **non confirmés**. Ils ont été calés sur une cible **CTM 2.23** et sont
> marqués `À vérifier`. À confirmer sur le playground de la version qualifiée, puis passer le
> statut à `Vérifié en <version>`.

| Méthode HTTP | Chemin | Méthode Python | Cas d'usage | Statut |
|---|---|---|---|---|
| POST | `/api/v1/auth/tokens` | `login` / `check_credentials` | auth | À vérifier |
| GET | `/api/v1/system/info` | `get_system_info` | check / seed | À vérifier |
| GET | `/api/v1/usermgmt/users` | `list_users` | user | À vérifier |
| GET | `/api/v1/usermgmt/users/{id}` | `get_user` | user | À vérifier |
| POST | `/api/v1/usermgmt/users` | `create_user` | user | À vérifier |
| DELETE | `/api/v1/usermgmt/users/{id}` | `delete_user` | user | À vérifier |
| POST | `/api/v1/usermgmt/groups/{group}/users/{id}` | `add_user_to_group` | user | À vérifier |
| GET | `/api/v1/usermgmt/groups` (filtré `user`) | `list_user_groups` | user | À vérifier |
| GET | `/api/v1/vault/keys2` | `list_keys` | key | À vérifier |
| GET | `/api/v1/vault/keys2/{id}` | `get_key` | key | À vérifier |
| POST | `/api/v1/vault/keys2` | `create_key` | key | À vérifier |
| DELETE | `/api/v1/vault/keys2/{id}` | `delete_key` | key | À vérifier |
| POST | `/api/v1/crypto/encrypt` | `encrypt` | key | À vérifier |
| POST | `/api/v1/crypto/decrypt` | `decrypt` | key | À vérifier |

## Points précis à confirmer

- **Réponse d'auth** (`/auth/tokens`) : noms des champs `jwt`, `refresh_token`, `duration`.
- **Pagination** : les listes renvoient-elles bien les éléments sous la clé `resources` (avec
  `skip`/`limit`/`total`) ?
- **Identifiants** : les créations renvoient-elles l'id sous la clé `id` ?
- **Groupes d'un utilisateur** : endpoint exact (sous-chemin dédié vs filtre sur `/groups`) et
  champ `name` du groupe.
- **API crypto** : noms exacts des champs (`id`, `plaintext`, `ciphertext`, `mode`, `iv`, `tag`),
  chaîne de mode pour AES-GCM, et champ `plaintext` (base64) dans la réponse de déchiffrement.
- **system/info** : nom exact du champ de version (`version` ?).
- **Erreurs** : champ(s) de message d'erreur dans le corps (`message`/`error`/`codeDesc`…).
