# Déploiement final — Campus Numérique 1.6.1

Cette archive reprend la version cumulative du site et ajoute la mise à niveau propriétaire : MFA optionnelle (activation au choix du propriétaire), tuteurs de confiance, pilotage, exports et commandes d’urgence. Déploie-la comme un commit unique dans le dépôt GitHub relié à Render. Lis aussi `GUIDE_PRIORITES_PROPRIETAIRE.md` avant d’activer les fonctions privilégiées.

## Avant de déployer

1. Fais une sauvegarde/export de la base PostgreSQL actuelle et conserve le code source précédent pour pouvoir revenir en arrière.
2. Dans Render → service `campus-numerique` → **Environment**, conserve les variables déjà configurées. Ne publie jamais leurs valeurs.
3. Vérifie particulièrement `DATABASE_URL` (base PostgreSQL persistante), `VAGABOND_SECRET_KEY` et `VAGABOND_OWNER_REGISTRATION_PIN`. Le code propriétaire doit être long, privé et non trivial; ne le mets pas dans GitHub. Si `VAGABOND_SECRET_KEY` n’existe pas encore en tant que variable Render stable, définis-la avant le premier enrôlement MFA. Ne change plus cette valeur après activation du MFA : elle sert au chiffrement des graines TOTP et à la validation des codes de secours.
4. `render.yaml` définit `pip install -r requirements.txt` et la commande Gunicorn de démarrage. Ne remplace pas la commande par une commande locale.
5. Vérifie que la branche déployée contient bien `app.py`, `templates/`, `static/`, `requirements.txt` et `render.yaml`.

## Déploiement

- Décompresse l’archive et publie le contenu du dossier `Campus_Numerique_1.6.1` dans le dépôt GitHub relié au service Render, sans ajouter un niveau de dossier imbriqué par erreur.
- Commit/push les fichiers puis attends que Render termine le build et que le service passe à **Live**.
- Consulte les logs de démarrage; aucune erreur d’import, de migration ou de connexion à la base ne doit subsister.
- Ouvre `/health` sur le domaine du site. Vérifie `status: ok` et que `database` indique `postgresql` lorsque `DATABASE_URL` est configurée. Si le service indique SQLite alors que tu attends PostgreSQL, arrête les essais commerciaux et corrige la configuration avant de continuer.
- Connecte-toi avec le propriétaire existant. Si la base a été remplacée ou est neuve, crée le compte propriétaire avec le code configuré, puis vérifie immédiatement la connexion et les rôles.

## Tests de fumée après déploiement

1. Inscription/connexion et déconnexion pour propriétaire, administrateur, tuteur et étudiant de test.
2. Autorisations : un utilisateur ne doit pas accéder aux pages, médias ou messages privés d’un autre compte.
3. Examen d’un cours avec ses médias, rejet et remboursement de frais de soumission.
4. Aperçu des médias autorisés puis achat d’un cours payant avec contrôle du solde, du journal et de l’accès accordé. Ne teste qu’avec des comptes et montants fictifs.
5. Portefeuille, demandes/transferts de jetons, chat individuel/général, notifications, Radar Live, retour navigateur et thèmes clair/sombre.
6. Vérifie les journaux Render et `/health` après redémarrage.
7. La double authentification est facultative et désactivée par défaut. Vérifie que le propriétaire conserve l’accès complet quand elle est désactivée. Si tu choisis de l’activer, ouvre `/owner/security`, suis l’enrôlement et sauvegarde les dix codes de secours.
8. Teste `/owner/trusted-tutors` avec un compte tuteur de test approuvé : attribue puis révoque le statut, et vérifie qu’une nouvelle soumission passe de l’auto-publication à la revue manuelle.
9. Teste le mode maintenance, le bouton de commerce, les exports CSV, une sauvegarde téléchargeable et, si MFA est activée, la revalidation sur une base de test avant de travailler sur des transactions réelles.

## Limites à ne pas ignorer

- Les tests isolés TOTP/chiffrement/codes de secours, les tests de contrat et l’analyse syntaxique Jinja sont passés. La suite complète d’intégration n’a pas pu être exécutée ici : Flask n’est pas installé et l’index de dépendances était inaccessible. Une validation sur un service Render de test est obligatoire avant l’ouverture publique.
- Les chemins de fichiers sous `/tmp` sont éphémères. Les médias, pièces jointes et preuves peuvent disparaître lors d’un redémarrage même si les lignes correspondantes sont conservées dans PostgreSQL. Configure un stockage de fichiers durable avant d’utiliser la plateforme avec de vrais documents ou paiements.
- Ne lance pas la réinitialisation du campus en production sans sauvegarde vérifiée : l’opération est destructive.
- Le fichier `render.yaml` peut déclarer des variables à renseigner manuellement (`sync: false`). Vérifie les variables dans le tableau de bord Render; ne partage aucune valeur secrète.
