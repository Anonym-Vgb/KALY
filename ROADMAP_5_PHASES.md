# Vagabond City — feuille de route en cinq phases

## Phase 1 — Audit et sécurisation du socle
- Préserver une copie du projet et des données avant chaque mise à jour.
- Vérifier les rôles, les permissions serveur, la validation des cours, la protection CSRF et les suppressions.
- Exécuter les tests automatisés et compléter les tests avec plusieurs comptes.
- Tester une sauvegarde et une restauration de la base et des fichiers envoyés.

## Phase 2 — Communauté complète
- Vérifier le chat global, les messages privés, les notifications, les discussions de groupe et les documents partagés.
- Tester les compteurs de messages non lus, les droits d’accès, la modération et les erreurs réseau.
- Informer clairement les utilisateurs des règles de modération et de la confidentialité.

## Phase 3 — Expérience académique et vidéo
- Lire les vidéos compatibles directement dans la leçon ou la médiathèque.
- Continuer à développer le contenu pédagogique : objectifs, prérequis, exemples, exercices corrigés, devoirs et retours des tuteurs.
- Tester progression, évaluations, historique et permissions de cours.
- Étape technique ultérieure : stockage vidéo privé, diffusion HTTP Range et suivi de progression vidéo plus fin.

## Phase 4 — Mise en ligne publique
- Déployer derrière HTTPS avec un serveur WSGI comme Gunicorn, jamais avec le serveur de développement Flask.
- Configurer les secrets, la persistance des données, les sauvegardes, la restauration, les limites de connexion et les journaux.
- Créer le compte propriétaire avant d’ouvrir les inscriptions et tester les permissions sur le site en ligne.
- Connecter un domaine personnalisé après validation de l’URL fournie par l’hébergeur.

## Phase 5 — Paiements et monétisation, plus tard
- Les paiements restent désactivés.
- Avant l’activation : valider le prestataire Mobile Money, les obligations légales et fiscales, les remboursements, les litiges, les commissions, la vérification des transactions et les versements aux tuteurs.
- Ne jamais marquer un paiement comme réussi sur la seule base d’une déclaration du navigateur ; confirmer via le prestataire et enregistrer les événements de manière idempotente.
