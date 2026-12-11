# Rapport — Rétention automatique configurable des chats

## Objectif
Réduire l’accumulation de messages et pièces jointes dans la base et le répertoire d’uploads sans toucher aux comptes, aux données système ni au contenu des cours.

## Règles appliquées

- Médias de chat : nettoyage activé par défaut après 15 minutes, modifiable dans **Paramètres de Bot Campus** de 1 minute à 30 jours. L’option s’applique aussi bien aux médias en attente qu’aux médias certifiés ou refusés.
- Messages textuels : nettoyage activé par défaut après 30 jours, réglable de 1 à 3650 jours. Il s’agit d’un réglage distinct du délai de suppression des médias.
- Si un message texte expiré possède une pièce jointe, celle-ci est supprimée avec le message afin d’éviter les entrées et fichiers orphelins.
- Le nettoyage traite des lots limités : jusqu’à 500 médias par catégorie de traitement et 250 messages par table et par passage. Les contrôles périodiques suivants poursuivent le nettoyage en cas d’accumulation importante.
- Le propriétaire peut lancer immédiatement le nettoyage avec **Exécuter le nettoyage selon les paramètres**. L’action et les volumes supprimés sont journalisés par Bot Campus.

## Périmètre des chats

Les messages concernés sont ceux du chat général (`community_messages`), des conversations individuelles (`direct_messages`), des groupes (`group_messages`), des espaces de travail de tutorat (`tutor_workspace_messages`), des chats de séances (`tutor_session_messages`) et des salons de duels/compétitions (`duel_room_messages`, `competition_room_messages`). Les médias sont pris en charge via la liste autorisée des contextes de chat `shared_media_assets` ainsi que `tutor_session_media`.

## Données explicitement préservées

- Comptes utilisateurs et sessions de connexion.
- Cours, leçons, progression et évaluations.
- Vidéos de cours et ressources pédagogiques (`course_video`, `course_resource`, `resources`).
- Documents des groupes et fichiers d’espaces de travail, indépendants d’un message de chat.
- Paiements, preuves de paiement, portefeuilles, historique commercial et registres de transactions.
- Notifications, journaux système/activité, journaux de séances pédagogiques, cours et évaluations.

Avant d’effacer un fichier sur disque, le code vérifie qu’il n’est encore référencé par une ligne active de média partagé, ressource, document, remise de travail ou preuve de paiement. La suppression SQL des médias est strictement limitée aux contextes de chat autorisés : les contextes `course_video` et `course_resource` ne sont jamais sélectionnés par la requête de rétention.

## Déclenchement

Un thread de fond fait une vérification environ toutes les 60 secondes dans chaque processus WSGI. Un bail conservé dans `app_settings.chat_cleanup_last_run` évite que plusieurs travailleurs effectuent simultanément le même nettoyage. Le crochet `before_request` est conservé en secours. Aucun nouveau paramètre Render n’est nécessaire.

**Limite Render :** lorsque l’instance est en veille, le processus et le thread ne peuvent pas exécuter de tâche. Le nettoyage reprend au prochain réveil ; une suppression strictement à la seconde près n’est donc pas garantie pendant la veille.

## Tests effectués dans l’environnement de préparation

- `py_compile` sur `app.py` et `tests/test_app.py` : réussi.
- Tests du connecteur de base de données : 11/11 réussis.
- Tests isolés de la fonction de rétention : 2/2 réussis, y compris le contrôle que les médias de cours et les comptes restent présents.
- Analyse Jinja de 86 gabarits avec le filtre applicatif `fromjson` : vérification après correction du contexte de test.
- Tests d’intégration Flask présents dans `tests/test_app.py`, mais non exécutés : Flask n’est pas installé dans l’environnement de préparation.
- Connexion réelle à la base PostgreSQL hébergée sur Render non exécutée depuis cet environnement.

Cette archive est une version de travail intermédiaire. Les tests réels sur Render restent nécessaires après publication.
