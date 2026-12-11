# Configuration Supabase Auth et appels WebRTC — KALYTRON 2.2.4

## Supabase Auth

Dans le projet Supabase utilisé par KALYTRON :

1. Authentication → Settings / General Configuration : activer **Allow new users to sign up**.
2. Authentication → Sign In / Providers → Email : activer le fournisseur Email/password.
3. Authentication → URL Configuration : définir le Site URL avec l'origine publique utilisée par les utilisateurs ; ajouter également `https://kaly-s4rs.onrender.com/login` à Redirect URLs (ainsi que l'origine si nécessaire).
4. Si le site est servi ensuite par un domaine/Worker Cloudflare, ajouter aussi l'URL publique finale, puis mettre à jour `APP_ORIGIN` et `SUPABASE_REDIRECT_URL` dans Render.

Dans Render → Environment, vérifier `SUPABASE_URL` et `SUPABASE_ANON_KEY` (la clé publishable `sb_publishable_...` convient), ou utiliser `SUPABASE_PUBLISHABLE_KEY`. Ajouter `SUPABASE_REDIRECT_URL` avec **l'origine seulement**, par exemple `https://kaly-s4rs.onrender.com`, sans `/login`. L'application ajoute `/login`.

L'option Confirm Email peut rester activée : l'utilisateur doit alors cliquer le lien de confirmation envoyé par Supabase avant de pouvoir se connecter. Pour la production, configurer un SMTP personnalisé si les limites d'envoi du service de test empêchent les messages.

## WebRTC : relais TURN gratuit Metered Open Relay

KALYTRON conserve sa signalisation WebRTC et utilise Metered Open Relay uniquement lorsque STUN direct ne suffit pas. Le fournisseur annonce **20 Go de relais TURN gratuits par mois**. Ce quota est limité et doit être surveillé depuis le tableau de bord Metered ; ce n'est pas une offre illimitée ni un SLA.

1. Créer un compte sur https://dashboard.metered.ca/.
2. Créer/configurer une application Metered et accéder à Open Relay / TURN credentials.
3. Récupérer le nom de l'application (la partie avant `.metered.live`) et la clé API dédiée à l'identifiant TURN/Open Relay. Ne pas utiliser une clé secrète générale si le tableau de bord fournit une clé API dédiée aux identifiants TURN.
4. Dans Render → service `kalytron-learning-origin` → Environment, ajouter :
   - `METERED_APP_NAME` = nom d'application seulement, sans `https://` et sans `.metered.live` ;
   - `METERED_TURN_API_KEY` = clé API de l'identifiant TURN/Open Relay.
5. Enregistrer et redéployer.
6. Connecté au site, ouvrir une page contenant le panneau Appels audio et vidéo. Le statut doit indiquer **Relais TURN gratuit Metered Open Relay actif**.

La clé API reste côté serveur Render : Flask appelle l'API Metered et ne transmet au navigateur que la liste ICE et les identifiants nécessaires à la session WebRTC. Ne jamais ajouter la clé API dans GitHub, `static/`, un template ou un fichier `.env` publié.

Sans ces deux variables, les appels gardent le mode STUN direct. Ils peuvent fonctionner directement, mais peuvent échouer sur certains réseaux mobiles, NAT et Wi-Fi restrictifs. Si le quota gratuit est atteint, les appels qui nécessitent un relais peuvent échouer ; vérifier la consommation Metered avant les usages intensifs.

## Contrôle rapide

- L'inscription doit indiquer une cause précise si Supabase la refuse (au lieu de « demande refusée » générique).
- Appeler `/api/live-calls/ice-servers` sans connexion doit renvoyer 401 ; après connexion, le JSON doit inclure `turn_configured: true` et une liste `iceServers` contenant des URL `turn:` ou `turns:`.
- Tester un appel réel entre deux comptes sur deux réseaux différents (par exemple Wi-Fi et données mobiles), en donnant les autorisations microphone/caméra aux deux appareils.
