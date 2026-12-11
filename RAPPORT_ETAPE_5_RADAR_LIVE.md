# Étape 5 — Radar Live

Améliorations de l'interface de supervision propriétaire : filtre local du flux, consultation de jusqu'à huit événements affichés parmi les 30 derniers reçus, bouton de synchronisation manuelle, pause/reprise visuelle du flux et horodatage de la dernière synchronisation. Les événements restent limités aux métadonnées déjà fournies par le flux serveur. Le flux SSE déclenche un rafraîchissement dès réception d'un événement ; un secours périodique de 30 secondes ne tourne que lorsque SSE n'est pas connecté.

Limite : le serveur et le navigateur ne peuvent garantir un délai strict de zéro seconde. L'actualisation dépend de la réception SSE, du réseau et du traitement côté serveur.
