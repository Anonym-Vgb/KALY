# Rapport — Campus Numérique 1.5.1 « Sécurité et fluidité »

Date : 21 octobre 2026

## Périmètre

Cette archive cumulative conserve les correctifs de sécurité, sessions, Service Worker, compétitions/duels et paiements. Le connecteur PostgreSQL est maintenant intégré : lorsque `DATABASE_URL` est défini, l’application l’utilise ; SQLite est conservé comme mode local de secours. Aucun changement n’a été appliqué directement au service Render en ligne par cet environnement de préparation.

## Modifications principales

### Connexion et sessions
- Conservation du mécanisme serveur qui ne garde qu’une seule session active par identifiant : une nouvelle connexion invalide l’ancienne au prochain accès protégé.
- Ajout d’un marqueur propre à l’onglet et contrôle serveur des requêtes protégées ; les liens et formulaires ordinaires de l’onglet courant conservent ce marqueur, tandis qu’un nouvel onglet doit se reconnecter.
- Ajout d’une détection de doublon par `BroadcastChannel` lorsque le navigateur permet la communication entre onglets, afin de détecter un marqueur `sessionStorage` cloné lors d’une duplication.
- Les pages authentifiées ne sont pas mises en cache. Les en-têtes de sécurité existants sont complétés.

**Limite à connaître :** les navigateurs contrôlent la duplication d’onglets et la copie de leur état local. Aucun site web ne peut garantir une isolation parfaite de chaque onglet face à toutes les fonctions de duplication du navigateur. La limitation serveur à une session active par compte reste le contrôle principal ; la liaison par onglet est une défense supplémentaire.

### Demandes et priorités
- Les demandes d’accès aux cours en attente font maintenant partie de la file prioritaire du propriétaire, avec compteur et accès direct à leur traitement.
- Le compteur apparaît aussi dans la surveillance administrateur.
- Le tableau de bord de gestion actualise les compteurs environ toutes les cinq secondes, suspend l’interrogation lorsque l’onglet est en arrière-plan et rafraîchit au retour. Il s’agit d’une actualisation périodique, pas d’un flux WebSocket.

### Notifications du bot
- Ajout de notifications « Bot Campus » pour l’enregistrement, la réception et le traitement des demandes d’accès aux cours.
- La demande prévient l’étudiant et le propriétaire ; la décision du propriétaire est ensuite notifiée à l’étudiant.
- La console affiche une alerte lorsqu’une file prioritaire augmente.

### Interface et utilisation
- Mise en évidence de l’action « Demander l’accès aux cours » dans la navigation et accès direct depuis la console du propriétaire.
- Réduction de messages techniques qui ne sont pas nécessaires aux utilisateurs.
- Amélioration des messages de surveillance et du retour visuel en cas de nouvelle action prioritaire.

## Contrôles réalisés

- `python -m py_compile app.py tests/test_app.py` : réussi.
- `python -m compileall -q .` : réussi.
- Analyse Jinja des 83 gabarits, avec enregistrement du filtre applicatif `fromjson` pour le contrôle statique : aucune erreur.
- Contrôle syntaxique avec Node.js des scripts intégrés aux gabarits : aucune erreur dans les gabarits concernés.
- Vérification statique des références `url_for` de `app.py` : aucune référence de route applicative inconnue.
- Vérification de l’archive de livraison : à confirmer au moment du packaging.

## Contrôle non exécuté

Les tests d’intégration Flask n’ont pas pu tourner dans l’environnement de préparation : le module Flask n’y est pas installé et il n’a pas été possible d’y obtenir la dépendance. Les contrôles statiques ne remplacent pas ces tests, ni une vérification dans un vrai navigateur. Avant mise en production, lancer dans un environnement disposant des dépendances :

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests
```

Puis vérifier manuellement : connexion, ouverture d’un deuxième onglet, deuxième connexion avec le même compte, soumission d’une demande d’accès, apparition en priorité, décision du propriétaire et notification de l’étudiant.

## Mise en service

Cette archive est une version préparée, pas un déploiement. Le site Render et le dépôt GitHub n’ont pas été modifiés par ce travail. Conserver une copie du dépôt courant avant de remplacer les fichiers, puis publier l’archive seulement après les vérifications ci-dessus. Ne jamais publier de variables secrètes, de base SQLite réelle, de clés privées ou de fichier `.env`.


## Correctif de test — inscription du Service Worker

- **Cause identifiée :** le contrôle d’authentification par onglet appliquait une redirection au point d’entrée `/sw.js`, car le navigateur télécharge le script sans transmettre le marqueur de l’onglet. Le navigateur refusait alors l’inscription parce que la ressource était derrière une redirection.
- **Correction :** `/sw.js` est exclu de ce contrôle par onglet et reste servi directement en JavaScript avec `Service-Worker-Allowed: /`. Les routes et données privées restent protégées par leurs contrôles habituels.
- **Test ajouté :** vérifier en mode production simulé qu’une requête authentifiée vers `/sw.js` renvoie HTTP 200 sans en-tête `Location`.
- **Limite de vérification dans cet environnement :** Flask n’est pas installé ici ; les tests d’intégration Flask doivent être lancés dans l’environnement du projet avant de considérer le correctif entièrement validé.

## Correctif intermédiaire d’authentification — 2026-10-21

- Les sessions authentifiées expirent après 30 minutes d’inactivité. L’heure de dernière activité est désormais suivie côté serveur dans `login_sessions.last_activity_at`, avec migration automatique des bases SQLite existantes.
- Une tentative de connexion sur un compte qui possède encore une session active sur un autre navigateur/appareil renvoie un refus clair et ne remplace pas la première session. L’enregistrement est protégé par une transaction SQLite avec verrou d’écriture.
- Un identifiant déjà utilisé durant l’inscription affiche un message demandant de choisir un autre identifiant. L’inscription avec un identifiant différent reste autorisée sur le même appareil ; le suivi de la demande d’inscription demeure disponible.
- Les tests d’intégration ont été mis à jour. Contrôles réalisés dans l’environnement de préparation : compilation de Python, compilation de l’ensemble des modules Python, analyse Jinja des 83 gabarits et vérification JavaScript du Service Worker. Les tests Flask n’ont pas pu être exécutés, car Flask est absent et l’accès réseau nécessaire à son installation n’est pas disponible.

## Correctif intermédiaire — traitement des paiements sans justificatif

- Le propriétaire peut désormais refuser une demande de recharge encore en état `awaiting_proof`, y compris lorsqu’aucun fichier de preuve n’a été transmis.
- Les demandes incomplètes restent visibles avec le statut « Preuve à fournir » et une action de refus séparée. Les demandes avec justificatif gardent l’action d’approbation, mais le serveur bloque strictement l’approbation si le statut n’est pas `pending_review` ou si le fichier de preuve est absent.
- Le refus conserve un motif fourni par le propriétaire ou génère un motif explicite en l’absence de note. Le portefeuille de l’utilisateur affiche des statuts lisibles et ce motif.
- Le demandeur reçoit une notification « Bot Campus » au moment de la décision. Aucun jeton n’est crédité lors d’un refus ; l’opération est inscrite dans le journal d’activité.
- Deux tests d’intégration ont été ajoutés : refuser un paiement sans preuve et empêcher l’approbation d’un paiement sans preuve.

Contrôles statiques de cette correction : compilation Python réussie et analyse syntaxique Jinja de l’ensemble des gabarits réussie. Les tests d’intégration Flask restent non exécutés dans l’environnement de préparation, car Flask/Werkzeug n’y sont pas installés et le téléchargement de paquets échoue sans accès réseau.


## Correctif cumulatif — PostgreSQL via `DATABASE_URL`

### Fonctionnement ajouté
- Ajout de `database.py`, une couche de compatibilité entre l’API SQLite utilisée par les routes et PostgreSQL via `psycopg` 3.
- Ajout de `psycopg[binary]` dans `requirements.txt` ; Render installe cette dépendance au build. Aucune nouvelle variable Render n’est requise : la version utilise la variable `DATABASE_URL` déjà configurée.
- Le code utilise PostgreSQL si `DATABASE_URL` n’est pas vide. Sans cette variable, le lancement local reste sur SQLite.
- Traduction des opérations SQLite identifiées dans le code : marqueurs `?`, identifiants auto-générés et `lastrowid`, `INSERT OR IGNORE`, remplacement des réponses de quiz, `PRAGMA table_info`, comparaisons insensibles à la casse et les deux mises à jour de dates propres à SQLite.
- Initialisation du schéma et migrations additives sérialisées par verrou consultatif PostgreSQL, afin d’éviter que les workers Gunicorn exécutent simultanément les migrations initiales.
- Le contrôle `/health` indique le backend utilisé (`postgresql` ou `sqlite`) sans exposer d’informations confidentielles.
- La sauvegarde propriétaire sur PostgreSQL exporte un instantané JSON des tables ; la sauvegarde SQLite continue d’utiliser l’API native SQLite.

### Données et déploiement
- Aucun contenu de l’ancienne base SQLite n’est migré automatiquement. La base PostgreSQL doit être traitée comme une base neuve ; recréer le compte propriétaire et les comptes de test après avoir confirmé le bon backend. Sur l’offre gratuite Render, les bases PostgreSQL expirent 30 jours après leur création et sont supprimées après une période de grâce de 14 jours si elles ne sont pas mises à niveau ; elles n’ont pas de sauvegardes gérées. Prévoir une mise à niveau ou un export avant l’échéance.
- La variable `DATABASE_URL` existante doit rester secrète et ne doit jamais être collée dans GitHub, un rapport ou une capture d’écran.
- Les lignes en PostgreSQL sont persistantes, mais les fichiers dans `VAGABOND_DATA_DIR` et `VAGABOND_UPLOADS_DIR` sont encore sous `/tmp` sur la configuration Render actuelle. Les preuves de paiement, pièces d’identité, médias et documents nécessiteront un stockage persistant distinct.

### Vérifications exécutées dans l’environnement de préparation
- `python -m py_compile app.py database.py tests/test_database_adapter.py` : réussi.
- `python -m unittest tests.test_database_adapter -v` : 10 tests hors ligne réussis, dont les règles de traduction SQL, la compatibilité de lignes, la sélection de PostgreSQL quand `DATABASE_URL` est définie et la conservation du secours SQLite.
- Analyse des 5 blocs de schéma : 79 tables repérées ; les 61 tables avec `id INTEGER PRIMARY KEY` sont traduites en identifiants PostgreSQL appropriés. Aucun champ `id INTEGER PRIMARY KEY` non converti n’a été repéré dans les scripts contrôlés.
- Contrôle final cumulatif : compilation Python réussie, 85 gabarits Jinja analysés sans erreur et 35 blocs JavaScript intégrés vérifiés avec Node.js sans erreur de syntaxe. Les tests Flask d’intégration et le test de connexion sur un vrai serveur PostgreSQL restent à exécuter.

### Limites à lever après déploiement
- Le pilote `psycopg` et Flask ne sont pas installés dans cet environnement, et l’accès au serveur PostgreSQL Render n’est pas disponible. Il n’a donc pas été possible d’exécuter un test d’intégration réel contre PostgreSQL ni de valider la totalité des routes Flask. Ne pas présenter le succès des tests hors ligne comme une preuve que la connexion Render a déjà réussi.
- Après publication, vérifier les logs Render (`Base de données active : PostgreSQL via DATABASE_URL`) et appeler `/health` : la réponse attendue est `{"status":"ok","database":"postgresql"}`. Ensuite, réaliser les essais manuels d’inscription, de session, de demande de cours, de paiement, de compétition/duel et d’accès aux salons avant de considérer le site prêt pour de vrais utilisateurs.
