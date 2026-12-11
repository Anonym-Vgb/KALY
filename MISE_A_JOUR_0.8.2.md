# Mise à jour 0.8.2 — Console de supervision

## Nouveautés
- `/admin/monitoring` : écran de surveillance réservé au propriétaire et aux administrateurs.
- `/api/admin/monitoring` : agrégats et événements pour rafraîchissement périodique protégé par les rôles.
- `/api/presence/heartbeat` : présence utilisateur, actualisée depuis les pages connectées toutes les 20 secondes. Une session est considérée en ligne si son dernier signal date de moins de 75 secondes.
- Présence stockée sans données de conversation : les chemins directs et plusieurs routes dynamiques sont agrégés pour ne pas révéler les identifiants privés dans la supervision.
- Navigation rapide pour l’administration, le chat général, la boîte de réception et la modération.
- Les propriétaires et administrateurs sont redirigés vers le centre de gestion lors de l’accès à `/dashboard`.

## Limites assumées
- Le flux s’actualise par interrogation périodique (polling toutes les 6 secondes), pas par WebSocket. Pour une application Flask de cette taille, cela évite d’introduire une nouvelle dépendance et reste simple à déployer.
- « En ligne » est une estimation basée sur le dernier signal navigateur ; ce n’est pas une preuve d’activité humaine continue.
- Aucun contenu de cours ni texte complet de messagerie n’est exposé dans l’API de surveillance.

## Vérifications recommandées
Exécuter `python -m unittest discover -s tests` et vérifier avec deux sessions navigateur que les signaux de présence, filtres, menus et restrictions de rôle fonctionnent comme prévu.
