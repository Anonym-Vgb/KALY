# Campus Numérique 1.5.1 — Correctif sessions et inscriptions

Date : 21 octobre 2026

## Changements

1. Expiration après **30 minutes d’inactivité** avec un compte à rebours côté navigateur et une validation côté serveur.
2. Ajout du champ SQLite `login_sessions.last_activity_at`. Une migration automatique ajoute le champ aux bases existantes, sans exiger de variable d’environnement supplémentaire.
3. Une connexion depuis un second appareil/navigateur est refusée si la session précédente est encore active. Le code conserve le premier `session_id` et n’écrase pas la session active. Un verrou d’écriture SQLite protège la vérification contre deux connexions concurrentes.
4. L’inscription avec un identifiant déjà utilisé affiche : « Pour votre sécurité, cet identifiant est déjà utilisé. Choisis un autre identifiant pour créer ton compte. » L’utilisateur n’est pas invité à se connecter à la place. Un identifiant différent peut être utilisé sur le même appareil et le suivi de la demande reste disponible.
5. Le correctif du Service Worker, les priorités de demande d’accès, les notifications du Bot Campus et les contrôles de l’archive précédente sont conservés.

## Contrôles effectués

- `python -m py_compile app.py tests/test_app.py` : réussi.
- `python -m compileall -q .` : réussi.
- Analyse syntaxique Jinja : 83 gabarits, aucune erreur.
- `node --check static/sw.js` : réussi.
- Tests d’intégration Flask : **non exécutés** ; Flask n’est pas installé dans l’environnement de préparation et le réseau ne permet pas de le télécharger. Les tests ont été actualisés mais doivent être exécutés dans un environnement avec les dépendances du projet.

## À savoir

- Après déploiement, les utilisateurs déjà connectés peuvent devoir se reconnecter une fois, car le serveur migre l’ancienne table des sessions.
- Si l’appareil d’origine n’est plus disponible, une nouvelle connexion ne sera acceptée qu’après déconnexion de l’ancienne session ou expiration de ses 30 minutes d’inactivité.
- Cette règle bloque les nouvelles connexions avec identifiant/mot de passe. Elle ne peut pas empêcher l’usage malveillant d’un cookie de session déjà volé ; HTTPS, cookies HTTP-only, protection CSRF et la session serveur restent essentiels.
