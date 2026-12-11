# Campus Numérique 1.5.1 — configuration avant déploiement PostgreSQL

Cette version utilise automatiquement PostgreSQL lorsque `DATABASE_URL` existe dans l’environnement. La variable est déjà configurée dans ton service Render : **ne la supprime pas et ne la remplace pas**. SQLite reste le mode de secours pour les installations locales sans `DATABASE_URL`.

## Variables Render à conserver

Ne recrée pas le service Render et ne modifie pas tes secrets existants. Vérifie simplement que `DATABASE_URL` est toujours présente dans **Render → campus-numerique → Environment**. Ne copie jamais sa valeur dans une capture, GitHub ou un message.

Les autres variables existantes restent en place, notamment :

- `VAGABOND_SECRET_KEY` : clé secrète de session.
- `VAGABOND_OWNER_REGISTRATION_PIN` : code confidentiel de création du propriétaire.
- `VAGABOND_DATA_DIR=/tmp/vagabond_city/data` et `VAGABOND_UPLOADS_DIR=/tmp/vagabond_city/uploads`.
- Les variables `VAGABOND_VAPID_*` pour les notifications hors application.
- `VAGABOND_DB=/tmp/vagabond_city/data/vagabond_city.sqlite3` reste le chemin de secours lorsque `DATABASE_URL` n’est pas défini.

La commande de démarrage reste :

```bash
gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --timeout 120
```

## Première connexion à la base PostgreSQL

La base PostgreSQL est prévue pour commencer avec un schéma neuf. Important : la base PostgreSQL gratuite de Render expire 30 jours après sa création ; après une période de grâce de 14 jours sans mise à niveau, Render la supprime avec ses données. Le plan gratuit ne fournit pas de sauvegardes gérées. Prévois la mise à niveau ou l’export de la base avant l’échéance. Les comptes de test et les données qui étaient dans l’ancien fichier SQLite **ne sont pas copiés** dans PostgreSQL. Après le déploiement réussi, crée de nouveau le compte propriétaire depuis la page d’inscription avec le PIN déjà configuré. Puis teste la connexion propriétaire, un compte étudiant, une demande de cours, les paiements et les duels.

Au démarrage, les logs de Render doivent contenir :

`Base de données active : PostgreSQL via DATABASE_URL`

Le contrôle de santé `https://campus-numerique.onrender.com/health` doit répondre avec un JSON contenant `"status":"ok"` et `"database":"postgresql"`. Si `database` indique `sqlite`, ne poursuis pas : la variable n’est pas vue par le service ou ce n’est pas le nouveau code. Si le service n’est pas `Live` ou si `/health` renvoie une erreur, copie le message des logs en masquant toutes les URL, mots de passe et valeurs secrètes.

## Limite du stockage des fichiers

La base PostgreSQL conserve les données relationnelles, mais les dossiers `VAGABOND_DATA_DIR` et `VAGABOND_UPLOADS_DIR` utilisent toujours `/tmp`, qui est éphémère sur cette configuration Render. Cela signifie que les lignes liées aux preuves de paiement, pièces d’identité, médias ou documents peuvent rester dans PostgreSQL alors que les fichiers eux-mêmes sont perdus après un redémarrage ou redéploiement. Avant de traiter de vrais paiements et documents, il faudra prévoir un stockage durable dédié.

## Vérifications avant usage

Les tests hors ligne du convertisseur SQL et le contrôle de syntaxe Python sont inclus dans cette version. Ils ne remplacent pas un test sur un vrai serveur PostgreSQL. Après le déploiement, contrôle `/health`, puis fais des essais avec des comptes de test : inscription du propriétaire, connexion, demande d’accès à un cours, paiement sans preuve (refus), paiement avec preuve (ne valider qu’après contrôle réel), création d’un duel, démarrage et accès au salon.

Ne publie jamais `DATABASE_URL`, une clé privée VAPID, le PIN propriétaire, une base réelle ou un fichier `.env` sur GitHub.

## Connexion sur plusieurs appareils

Ajoute `VAGABOND_SESSION_TTL_DAYS=30` dans les variables Render si tu veux expliciter la durée standard. La valeur par défaut est 30 jours d’inactivité (borne de configuration : 1 à 90 jours). Chaque appareil possède une session indépendante ; le même compte peut rester connecté sur plusieurs appareils. Les données enregistrées dans PostgreSQL sont communes. Les fichiers sur `/tmp` ne sont pas durables sur Render Free.
