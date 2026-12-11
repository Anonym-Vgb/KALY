# KALYTRON Learning 2.2.2 — Correctif de reconnexion en boucle

## Symptôme traité
Après une connexion, l'utilisateur revenait continuellement vers l'écran de connexion. La durée de session configurée à 30 jours était convertie en millisecondes puis transmise telle quelle à `setTimeout()`. Les navigateurs utilisent un entier signé 32 bits pour ce délai (maximum approximatif : 24,8 jours). Une durée supérieure peut être ramenée à un déclenchement immédiat.

## Changements
- Le minuteur d'inactivité fonctionne avec une échéance absolue et des tranches de délai inférieures à la limite du navigateur.
- Le temps restant est calculé à partir de `auth_sessions.last_activity_at` dans PostgreSQL, et non uniquement depuis un horodatage de cookie qui peut être périmé après des requêtes parallèles.
- L'activité d'une session d'appareil est explicitement validée en base.
- Un utilisateur déjà authentifié qui ouvre `/login` est renvoyé vers son tableau de bord au lieu de voir le formulaire de connexion dans son interface.
- Les redirections automatiques de réauthentification sont centralisées et empêchées de se déclencher plusieurs fois.

## Installation
1. Décompresser l'archive à la racine du dossier local `KALY`, en conservant les chemins de fichiers.
2. Accepter le remplacement des fichiers existants.
3. Ne jamais supprimer le dossier caché `.git`.
4. Dans GitHub Desktop, créer un commit `Fix session timer and login redirect loop - 2.2.2`.
5. Cliquer sur **Push origin** et attendre le redéploiement Render.
6. Ouvrir le site par son URL racine, puis faire un rechargement forcé avec `Ctrl + F5`.

## Configuration
Aucune migration SQL, aucune nouvelle variable Render et aucun changement de mot de passe ou secret ne sont requis. Conserver la valeur existante de `VAGABOND_SECRET_KEY` : ne pas la régénérer, car elle signe les cookies de session et protège les données MFA.

## Vérifications
- Compilation Python : réussite.
- Analyse Jinja : 106 modèles valides.
- JavaScript en ligne de `base.html` après rendu Jinja : 3 blocs syntaxiquement valides.
- Tests automatisés non intégration : 130 réussis.
- Les tests Flask d'intégration n'ont pas pu être exécutés dans l'environnement de préparation, car Flask n'y était pas installé. Le test réel doit donc être confirmé sur Render.
