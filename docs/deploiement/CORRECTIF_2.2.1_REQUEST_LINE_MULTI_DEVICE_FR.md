# KALYTRON Learning 2.2.1 — correctif de lenteur et de ligne de requête trop longue

## Cause identifiée

La version 2.2.0 conservait un ancien contrôle de session par onglet. En cas de désaccord entre le marqueur local du navigateur et le cookie de session, la page renvoyait vers `/login?next=...`. Le marqueur était réinjecté dans l’URL de retour. Une succession de redirections pouvait imbriquer `next` et dépasser la limite Gunicorn par défaut de 4 094 caractères, ce qui déclenche `Request Line is too large (4279 > 4094)`.

## Correction apportée

- Le contrôle par onglet (`sessionStorage` / `BroadcastChannel`) est supprimé.
- Le compte utilise le cookie Flask sécurisé `HttpOnly` et une ligne `auth_sessions` distincte par appareil.
- Les URL ne reçoivent plus le paramètre `tab_session`.
- Les anciennes valeurs sont retirées pendant la migration de session.
- Les destinations de redirection sont nettoyées et plafonnées à 1 800 caractères.
- Les connexions multiples sur différents appareils restent prises en charge ; les données persistées dans PostgreSQL restent partagées.

## Installation sur le dépôt KALY

1. Décompresser cette archive dans un dossier temporaire.
2. Copier son contenu dans le dossier local `Documents\GitHub\KALY`, en autorisant le remplacement des fichiers.
3. **Ne pas supprimer le dossier caché `.git`.** Ne modifier aucun secret dans GitHub.
4. Dans GitHub Desktop, créer un commit `Fix oversized request URL and multi-device sessions 2.2.1`.
5. Cliquer sur `Push origin` et laisser Render redéployer.
6. Après le déploiement, ouvrir l’URL courte racine dans un nouvel onglet : `https://kaly-s4rs.onrender.com/`. Ne pas réutiliser l’ancienne URL longue contenant `?next=`.

## Configuration

Aucune migration SQL, nouvelle variable d’environnement ou modification de la commande Gunicorn n’est nécessaire. Ne pas augmenter `limit_request_line` : la correction réduit la longueur des URL au lieu de relever la limite serveur.

## Vérifications effectuées

- `python -m py_compile app.py database.py owner_security_utils.py manage_access.py` : réussi.
- `node --check static/sw.js` : réussi.
- `pytest -q --ignore=tests/test_app.py` : 127 réussis.
- Les tests d’intégration Flask de `tests/test_app.py` ne sont pas exécutés dans l’environnement de préparation car Flask n’y est pas installé. Ils doivent être vérifiés à nouveau sur Render après le déploiement.
