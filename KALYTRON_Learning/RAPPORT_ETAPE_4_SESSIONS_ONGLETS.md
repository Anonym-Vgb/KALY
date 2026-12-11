# Étape 4 — Sécurité des sessions et isolation des onglets

## Base
Cette étape reprend intégralement le ZIP de l’étape 3. Elle ne remplace pas les travaux des étapes 1 à 3.

## Contrôles présents et renforcés
- Durée d’inactivité configurée à cinq minutes (`SESSION_TTL_SECONDS = 300`).
- Un seul enregistrement de session active par compte (`login_sessions.user_id` est la clé primaire) ; une connexion concurrente ne remplace pas une session encore active.
- Les requêtes authentifiées vérifient l’identifiant de session côté serveur et le jeton d’onglet.
- Les pages HTML et réponses authentifiées sont marquées `private, no-store` pour éviter de réafficher un contenu de compte via le cache du navigateur.
- Les liens internes conservent le marqueur d’onglet ; les liens externes ne reçoivent pas ce marqueur.
- Le formulaire de connexion explique que les liens partagés ne doivent pas réutiliser l’identité de l’expéditeur.

## Limite connue à ne pas masquer
Le socle actuel lie l’identité Flask au cookie du navigateur. Il sécurise l’isolation d’un onglet et la session unique par compte, mais **ne permet pas encore d’ouvrir simultanément deux comptes distincts dans deux onglets du même profil de navigateur de façon pleinement indépendante**. Pour cela, il faut une authentification côté serveur fondée sur un identifiant de session propre à chaque onglet, sans faire dépendre l’identité de la session Flask partagée par tous les onglets. Cette refonte doit être faite et testée explicitement avant de déclarer cette exigence terminée.

## Vérifications
- Vérification syntaxique de `app.py` avec `py_compile`.
- Test de contrat statique ajouté pour les règles de session, le TTL, le cache et le jeton d’onglet.
- Les tests fonctionnels Flask n’ont pas été exécutés dans cet environnement, car Flask n’y est pas installé.

## Déploiement
Ne pas remplacer la base de données de production ni déployer cette étape sans tests fonctionnels sur une copie de test.
