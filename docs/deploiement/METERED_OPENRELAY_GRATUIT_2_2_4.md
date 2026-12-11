# KALYTRON Learning — TURN gratuit Metered Open Relay (2.2.4)

## Pourquoi ce choix

KALYTRON conserve sa signalisation WebRTC actuelle et utilise Metered Open Relay uniquement comme relais TURN lorsque la connexion directe STUN échoue. Le fournisseur annonce une allocation gratuite de 20 Go TURN par mois. Ce quota est limité et partagé selon les conditions Metered ; il ne faut pas le considérer comme illimité ni garanti par SLA.

Références officielles :
- https://www.metered.ca/tools/openrelay/
- https://www.metered.ca/docs/turn-rest-api/get-credential/

## Créer les identifiants

1. Créer un compte gratuit sur https://dashboard.metered.ca/.
2. Configurer une application Metered et activer/ouvrir la section Open Relay / TURN credentials.
3. Copier le nom de l'application (la partie avant `.metered.live`) et la clé API de l'identifiant TURN/Open Relay. Ne pas utiliser le `Secret Key` global si le tableau de bord fournit la clé API dédiée aux identifiants TURN.
4. Ajouter uniquement dans Render → kalytron-learning-origin → Environment :
   - `METERED_APP_NAME` : nom de l'application Metered, sans `https://` ni `.metered.live`.
   - `METERED_TURN_API_KEY` : clé API Open Relay associée au TURN.
5. Enregistrer et redéployer Render.

## Sécurité

La clé API est utilisée par Flask côté serveur pour obtenir la liste ICE. Elle n'est jamais intégrée dans le JavaScript public. Le navigateur ne reçoit que le tableau `iceServers` nécessaire à RTCPeerConnection. L'endpoint KALYTRON `/api/live-calls/ice-servers` exige une session authentifiée et retourne `Cache-Control: no-store`.

## Vérification

1. Se connecter à KALYTRON Learning.
2. Ouvrir le module d'appel audio/vidéo.
3. Vérifier l'état `Relais TURN gratuit Metered Open Relay actif`.
4. Tester un appel entre deux appareils, dont un sur réseau mobile.
5. Dans Chrome/Edge, ouvrir `chrome://webrtc-internals` pour vérifier qu'un candidat ICE de type `relay` est utilisé quand le réseau direct échoue.

Si le quota gratuit est atteint, le relais peut ne plus répondre selon les règles Metered ; les connexions STUN directes continueront à fonctionner lorsque les réseaux le permettent. Surveiller la consommation depuis le tableau de bord Metered.
