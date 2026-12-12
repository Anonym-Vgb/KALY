# Rapport correctif — KALYTRON Learning 2.3.1

## Symptôme observé

L’appel pouvait être créé et les deux participants apparaissaient « Dans l’appel », mais le navigateur affichait ensuite « Signalisation de l’appel interrompue : Une erreur interne est survenue ». Ce message se produit dans le cycle de récupération des messages WebRTC et ne prouve pas à lui seul que la caméra ou le micro sont en cause.

## Cause logicielle identifiée

Le cycle de signalisation interroge l’API toutes les secondes. Chaque interrogation mettait à jour `live_call_participants.last_seen_at`. Dans le pilote PostgreSQL, toute modification d’une table `live_call_*` émettait un événement global `calls`. Les deux pages abonnées à ce sujet réinterrogeaient aussitôt l’API. On obtenait donc une boucle de rétroaction : sondage → heartbeat en base → notification globale → nouveau sondage. Sous charge, cette boucle pouvait provoquer une rafale de requêtes et des erreurs 500.

## Correctifs appliqués

1. Les seules mises à jour `last_seen_at` de `live_call_participants` sont maintenant exclues des notifications globales. Les entrées/sorties, changements de statut, invitations et insertions de signaux WebRTC continuent à émettre les événements `calls`.
2. Le heartbeat de signalisation est limité à une écriture toutes les 10 secondes. Le seuil de détection d’un participant inactif reste cinq minutes.
3. Les événements `CampusLive` qui arrivent en rafale sont regroupés côté navigateur avant de relancer la récupération des signaux.
4. Lorsqu’une réponse HTTP JSON échoue, l’interface conserve le code HTTP et affiche la référence de diagnostic renvoyée par le serveur. Cette référence peut être rapprochée des journaux Render.

## Vérifications effectuées

- Tests ciblés du bus live, du contrat d’appel et de l’interface : **17 réussis**.
- Syntaxe JavaScript vérifiée avec `node --check`.
- La logique de classification vérifie qu’un heartbeat reste silencieux, tandis qu’un changement de statut continue de publier `calls`.

## Validation qui reste nécessaire

Les appels réels ne peuvent pas être certifiés dans cet environnement : il ne dispose pas des dépendances Flask/PostgreSQL et ne possède pas les identifiants Render/Metered de production. Après déploiement, il faut appeler entre deux comptes sur deux appareils/réseaux et confirmer que chacun voit la vidéo et entend l’autre. Si l’API échoue encore, relever la référence affichée dans le panneau et l’heure correspondante dans Render → Logs.

## Déploiement

Déployer le contenu de l’archive 2.3.1 sur le service Render qui sert actuellement `kaly-s4rs.onrender.com`. Ne pas remplacer les secrets ni effacer les données PostgreSQL. Après le déploiement, faire un rechargement complet du navigateur sur les deux appareils.
