# KALYTRON Learning — déploiement Cloudflare + Supabase

## Ce qui change
- Le nom et les textes de marque visibles deviennent **KALYTRON Learning**.
- Les routes, les pages, les rôles, les cours, les salons, les outils du propriétaire, les paiements, les laboratoires et les fonctions existantes restent dans l'application Python d'origine.
- Les nouveaux comptes utilisent **Supabase Auth (e-mail + mot de passe)**. L'application conserve sa base applicative pour les rôles, validations, cours, évaluations et données métier.
- Les anciens comptes non liés restent compatibles avec leur authentification locale. Ils ne sont pas supprimés ni automatiquement convertis.
- Cloudflare Worker sert de point d'entrée/proxy HTTPS vers le serveur Python. Il ne remplace pas le serveur Flask.

## Architecture — choix de déploiement
Cloudflare prend désormais en charge les applications Flask/WSGI dans les **Python Workers** (documentation officielle mise à jour le 30 septembre 2026). Il ne faut donc plus dire que Flask est impossible sur Cloudflare.

Cependant, cette application précise utilise `threading` pour certains traitements temps réel et tâches de fond, ainsi que des fichiers locaux pour des médias et documents. Dans les Python Workers, `threading` est présent mais n'est pas fonctionnel, et le système de fichiers est éphémère et isolé par instance. Une exécution intégrale dans un Python Worker demanderait donc de remplacer ces mécanismes par des services Cloudflare adaptés (Queues, Durable Objects, R2/KV) et de réadapter les accès à la base. Cela risquerait de modifier des fonctions que cette livraison doit justement conserver.

**Choix de cette livraison :** Cloudflare Worker est le point d'entrée HTTPS et la passerelle Edge ; l'application Flask et ses traitements restent exécutés sur un hébergeur Python WSGI (Render dans le guide). C'est le chemin le moins risqué pour conserver les routes, sessions, salons, tâches de fond et fonctions existantes sans prétendre à une migration Cloudflare intégrale non testée.

Pour conserver toutes les fonctions sans réécrire toute l'application, le déploiement prévu est :
1. **Origine Python** : déployer le projet sur Render ou un autre hébergeur Python WSGI avec PostgreSQL persistant.
2. **Cloudflare Worker** : publier `cloudflare/worker.js` et faire pointer `ORIGIN_URL` vers l'URL HTTPS de l'origine Python.
3. **Domaine public** : utiliser le domaine Workers ou rattacher un domaine à Cloudflare Worker.
4. **Supabase Auth** : les identités et mots de passe des nouveaux comptes sont gérés par Supabase ; le Worker transmet les requêtes vers l'origine, qui appelle l'API Auth côté serveur.

Les fichiers uploadés de cours et les pièces jointes doivent être conservés dans un stockage durable externe. L'origine doit utiliser PostgreSQL persistant ; ne pas utiliser SQLite dans un système de fichiers éphémère en production.

## A. Supabase
1. Crée ou sélectionne le projet Supabase destiné à KALYTRON Learning.
2. Dans **Project Settings → API**, copie le Project URL et la clé publique `anon`/`publishable`.
3. Dans **Authentication → URL Configuration** :
   - Site URL : l'URL HTTPS finale Cloudflare.
   - Redirect URLs : ajoute aussi `https://TON-DOMAINE/login`.
4. Dans l'origine Python (Render → Environment), ajoute :
   - `SUPABASE_URL` = URL du projet Supabase.
   - `SUPABASE_ANON_KEY` = clé publique anon/publishable.
   - `APP_ORIGIN` = URL HTTPS finale Cloudflare.
   - `SUPABASE_REDIRECT_URL` = même URL HTTPS finale.
5. Redéploie l'origine Python.

**Ne place jamais** la clé `service_role`/`secret` Supabase dans le navigateur, dans GitHub, ni dans les variables publiques Cloudflare. Cette intégration n'en a pas besoin.

### Comportement des comptes
- Un nouvel apprenant ou tuteur saisit un identifiant, un nom, un e-mail et un mot de passe.
- Supabase Auth crée/valide l'identité e-mail. Si la confirmation e-mail est activée dans Supabase, l'utilisateur doit cliquer sur le lien reçu.
- L'application crée la fiche métier avec le rôle demandé et le statut `pending` ; l'approbation de l'équipe de gestion reste inchangée.
- Une fois l'e-mail confirmé ET le compte approuvé, l'utilisateur peut se connecter avec son identifiant ou son e-mail et son mot de passe.
- Les rôles, sanctions, suspensions, permissions et profils restent gouvernés par la base applicative, pas par les métadonnées publiques Supabase.
- Les anciens comptes ont `supabase_user_id` vide et peuvent encore utiliser leur mode de connexion historique. Une migration de leurs identités doit être organisée individuellement ; ne supprime pas leurs comptes.

## B. Origine Python
Utilise les fichiers `requirements.txt`, `render.yaml`, `Procfile` et le démarrage Gunicorn fournis. Configure au minimum :
- `DATABASE_URL` : PostgreSQL persistant.
- `VAGABOND_SECRET_KEY` : secret aléatoire long et stable.
- `VAGABOND_OWNER_REGISTRATION_PIN` : code propriétaire long, privé.
- `VAGABOND_HTTPS=1`.
- `VAGABOND_TRUST_PROXY=1` (fait confiance au Worker Cloudflare comme unique proxy ; nécessaire pour les liens et redirections avec le domaine public).
- Les quatre variables Supabase listées ci-dessus.
- Les variables VAPID Push si la fonction Push est déjà utilisée.

Ne réinitialise pas la base existante. Le démarrage exécute les migrations additives `CREATE/ALTER IF NOT EXISTS` nécessaires pour les deux nouveaux champs `users.email` et `users.supabase_user_id`.

## C. Cloudflare Worker
1. Dans Cloudflare, ouvre **Workers & Pages → Create → Worker**.
2. Déploie le contenu de `cloudflare/worker.js` (ou connecte le dépôt Git et configure `wrangler.toml`).
3. Dans **Settings → Variables and Secrets**, ajoute une variable texte :
   - `ORIGIN_URL` = URL HTTPS de l'origine Python, par exemple `https://ton-service.onrender.com`.
4. Déploie/redéploie le Worker.
5. Ouvre l'URL du Worker : elle doit afficher la page d'accueil KALYTRON Learning.
6. Configure ensuite ton domaine personnalisé dans Cloudflare si nécessaire et reporte exactement cette URL dans `APP_ORIGIN` et dans les Redirect URLs Supabase.

Le Worker ne met pas en cache les pages authentifiées, les API, les réponses contenant un cookie ni les requêtes d'écriture. Il ajoute des en-têtes de sécurité et transmet les cookies de session.

## D. Tests après déploiement
- `/health` sur l'origine doit répondre en JSON et indiquer PostgreSQL.
- Créer un compte d'essai avec une adresse e-mail contrôlée ; confirmer l'e-mail si demandé.
- Vérifier dans Supabase Authentication → Users que l'identité existe.
- Vérifier dans la base métier que le même compte possède un `supabase_user_id` et un statut d'inscription `pending`.
- Approuver le compte depuis la console propriétaire puis vérifier la connexion.
- Vérifier ensuite les cours, évaluations, messages, salons et autres fonctions existantes.

## Limites à connaître
- Le Worker Cloudflare est le point d'entrée Edge, mais l'application Python reste exécutée sur un hébergeur WSGI. Une exécution 100 % Cloudflare demanderait de remplacer les tâches utilisant `threading`, les traitements périodiques, les stockages fichiers locaux et une partie de l'accès SQL ; cette livraison ne prétend pas avoir effectué cette migration.
- Le Worker transmet les fichiers à l'origine Python. La limite de taille entrante dépend du forfait Cloudflare et peut atteindre 100 Mo sur les offres Free/Pro selon la documentation actuelle. Pour les médias lourds, prévoir un téléversement direct vers un stockage objet durable (R2 ou stockage compatible) au lieu de faire transiter le fichier complet par le Worker.
- Documentation officielle : [Flask sur Python Workers](https://developers.cloudflare.com/workers/languages/python/packages/flask/), [bibliothèque standard et système de fichiers des Python Workers](https://developers.cloudflare.com/workers/languages/python/stdlib/), [limites Workers](https://developers.cloudflare.com/workers/platform/limits/).
