# Configuration Supabase Auth et appels WebRTC — KALYTRON 2.2.3

## Supabase Auth

Dans le projet Supabase utilisé par KALYTRON :

1. Authentication → Settings / General Configuration : activer **Allow new users to sign up**.
2. Authentication → Sign In / Providers → Email : activer le fournisseur Email/password.
3. Authentication → URL Configuration : définir le Site URL avec l'origine publique utilisée par les utilisateurs ; ajouter également `https://kaly-s4rs.onrender.com/login` à Redirect URLs (ainsi que l'origine si nécessaire).
4. Si le site est servi ensuite par un domaine/Worker Cloudflare, ajouter aussi l'URL publique finale, puis mettre à jour `APP_ORIGIN` et `SUPABASE_REDIRECT_URL` dans Render.

Dans Render → Environment, vérifier `SUPABASE_URL` et `SUPABASE_ANON_KEY` (la clé publishable `sb_publishable_...` convient), ou utiliser `SUPABASE_PUBLISHABLE_KEY`. Ajouter `SUPABASE_REDIRECT_URL` avec **l'origine seulement**, par exemple `https://kaly-s4rs.onrender.com`, sans `/login`. L'application ajoute `/login`.

L'option Confirm Email peut rester activée : l'utilisateur doit alors cliquer le lien de confirmation envoyé par Supabase avant de pouvoir se connecter. Pour la production, configurer un SMTP personnalisé si les limites d'envoi du service de test empêchent les messages.

## WebRTC : relais TURN Cloudflare

La version précédente utilisait STUN seulement. STUN suffit dans certains réseaux, mais ne traverse pas tous les NAT/pare-feu. Le TURN relaie le média quand la connexion directe ne fonctionne pas.

1. Dans Cloudflare Dashboard, ouvrir **Realtime → TURN Server**.
2. Créer une clé TURN et sauvegarder immédiatement son `uid` et son `secret` : le secret n'est montré qu'à la création.
3. Dans Render → service `kalytron-learning-origin` → Environment, ajouter :
   - `TURN_KEY_ID` = UID de la clé TURN ;
   - `TURN_KEY_API_TOKEN` = secret de la clé TURN.
4. Enregistrer et redéployer.
5. Connecté au site, ouvrir une page contenant le panneau Appels audio et vidéo. Le statut doit indiquer **Relais réseau TURN actif**.

Le serveur KALYTRON échange ces secrets contre des identifiants ICE temporaires, via l'API Cloudflare, après vérification de la session authentifiée. Aucun secret durable n'est exposé dans le code JavaScript ou les pages.

**Coût :** le TURN Cloudflare utilisé seul avec le système WebRTC pair-à-pair peut être facturé selon les données relayées (voir la page de tarification Realtime Cloudflare avant une utilisation à grande échelle). Sans clés TURN, les appels restent possibles en STUN direct mais peuvent échouer sur certains réseaux mobiles et Wi-Fi.

## Contrôle rapide

- L'inscription doit indiquer une cause précise si Supabase la refuse (au lieu de « demande refusée » générique).
- Appeler `/api/live-calls/ice-servers` sans connexion doit renvoyer 401 ; après connexion, le JSON doit inclure `turn_configured: true` et une liste `iceServers` contenant des URL `turn:` ou `turns:`.
- Tester un appel réel entre deux comptes sur deux réseaux différents (par exemple Wi-Fi et données mobiles), en donnant les autorisations microphone/caméra aux deux appareils.
