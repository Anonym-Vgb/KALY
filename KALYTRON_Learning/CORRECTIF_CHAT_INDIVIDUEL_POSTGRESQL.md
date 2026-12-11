# Correctif Campus Numérique 1.5.1 — Chat individuel PostgreSQL

## Cause identifiée

Les journaux Render indiquaient une erreur `psycopg.errors.UndefinedColumn: column "last_at" does not exist` lors de `GET /messages`. La requête calculait `last_at` comme alias de colonne, puis tentait de faire `ORDER BY COALESCE(last_at, '')` au même niveau. PostgreSQL ne permet pas de référencer un alias de la liste `SELECT` dans une expression d’ordre au même niveau de requête. La requête des groupes avait le même défaut, et son tri utilisait aussi `g.name` à l’extérieur de la portée de l’alias de table.

## Correction effectuée

- Les listes de conversations privées et de groupes sont maintenant chacune sélectionnées dans une table dérivée (`direct_conversations` et `group_conversations`).
- Le tri applique `COALESCE(last_at, '')` depuis le niveau extérieur, où `last_at` est une colonne de la table dérivée.
- Le tri des groupes utilise `name`, colonne exposée par cette table dérivée, et non plus `g.name`.
- Aucun changement de schéma ou de variable d’environnement n’est nécessaire.
- Ajout d’un test de régression ciblant les deux requêtes.

## Vérifications réalisées

- `py_compile` sur `app.py`, `database.py` et `tests/test_database_adapter.py` : réussi.
- `python -m unittest tests.test_database_adapter -v` : 11 tests réussis.
- Exécution des requêtes exactes de la route `/messages` sur une base SQLite de test avec une conversation privée et un groupe : réussie ; les résultats et le tri retournent les lignes attendues.
- Intégrité de l’archive ZIP : vérifiée après création.

## Limites

La connexion à la base PostgreSQL Render n’est pas accessible depuis l’environnement de préparation. Flask n’y est pas installé et la tentative d’installation a échoué faute d’accès réseau. Par conséquent, les tests d’intégration Flask complets et un test contre PostgreSQL réel restent à confirmer après déploiement. Le SQL corrigé utilise des constructions compatibles PostgreSQL et SQLite, mais cette vérification locale ne constitue pas un test réel de la base Render.

## Déploiement

Remplacer les fichiers locaux avec le contenu de l’archive, conserver le dossier `.git`, puis faire un commit et pousser vers GitHub. Render redéploiera la dernière version. Aucune variable d’environnement ne doit être changée. Après affichage de `Live`, ouvrir **Chat individuel** et vérifier que `/messages` répond en HTTP 200. Si une autre erreur apparaît, transmettre les nouveaux logs Render.
