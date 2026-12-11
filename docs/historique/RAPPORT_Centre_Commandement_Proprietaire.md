# Rapport — Centre de commandement propriétaire

## But

Refonte de l’espace propriétaire de Campus Numérique autour d’un tableau de pilotage mieux organisé. Cette version est cumulative et conserve les améliorations précédentes du projet.

## Modifications apportées

- `/admin` redirige désormais le propriétaire vers `/owner/control-center`.
- L’ancien écran détaillé de gestion reste accessible sous `/owner/advanced-console` ; il n’est pas supprimé.
- Nouveau centre de commandement : indicateurs de comptes, présence agrégée, demandes en attente, paiements à vérifier, médias à certifier et appels actifs.
- Nouvelle navigation propriétaire, regroupée par opérations, finances, pédagogie, confiance/modération, bots et communauté.
- Nouveau radar fixe « RADAR CAMPUS », réductible et adapté aux petits écrans. Il actualise les événements et les indicateurs toutes les cinq secondes.
- Les priorités pointent vers les outils métier détaillés afin que les formulaires existants restent accessibles.
- Les contrôles propriétaires et les liens existants vers la console détaillée ont été conservés.

## Portée et confidentialité du radar

Le radar montre exclusivement des métadonnées opérationnelles : compteurs, événements résumés et répartition agrégée des zones de présence. Il ne montre pas le contenu des messages privés ou collectifs, les adresses IP, les mots de passe, ni les flux audio/vidéo des appels. Ce n’est pas une caméra réelle et il ne constitue pas un outil pour espionner les utilisateurs.

## Contrôles effectués

- Compilation Python réussie pour `app.py`, `database.py` et les fichiers de test.
- Analyse de syntaxe Jinja : 89 gabarits analysés, aucune erreur détectée.
- Recherche statique des références `url_for` dans les gabarits : 527 occurrences, aucune référence d’endpoint manquante détectée.
- Vérification syntaxique JavaScript avec Node.js : scripts du modèle de base et du centre de commandement vérifiés.
- Tests hors ligne du connecteur PostgreSQL : 11 tests réussis.

## Limites connues

- Les tests Flask d’intégration n’ont pas été exécutés ici : Flask n’est pas installé dans l’environnement de préparation et le téléchargement de dépendances n’est pas accessible.
- Aucune connexion réelle à la base PostgreSQL hébergée sur Render n’a été réalisée depuis cet environnement.
- Le fonctionnement réel du radar en production, les compteurs issus de données réelles et les permissions doivent être confirmés après déploiement.
- Le radar se met à jour toutes les cinq secondes quand la page et le service sont disponibles ; ce n’est pas un flux WebSocket ni une surveillance vidéo.

## Déploiement

Aucune nouvelle variable d’environnement n’est requise pour cette refonte. Après examen du ZIP, remplacer les fichiers du dépôt local sans supprimer `.git`, publier avec GitHub Desktop, puis attendre le statut `Live` sur Render. Vérifier le rôle propriétaire, le centre de commandement, les liens vers les outils avancés et les autorisations de l’API `/api/owner/live-feed`.
