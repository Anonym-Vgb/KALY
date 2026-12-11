# Notifications Web Push — KALYTRON Learning

Les notifications internes de KALYTRON restent disponibles indépendamment du Web Push. Pour recevoir une alerte lorsque le navigateur n'a pas l'application ouverte, il faut configurer les trois variables VAPID sur Render, puis chaque utilisateur doit autoriser les notifications sur son appareil.

## Configuration dans Render

Dans Render → service `kalytron-learning-origin` → **Environment**, ajoute les trois variables suivantes :

- `VAGABOND_VAPID_PUBLIC_KEY` : clé publique VAPID.
- `VAGABOND_VAPID_PRIVATE_KEY_B64` : clé privée VAPID encodée en base64 (secret ; ne jamais la publier).
- `VAGABOND_VAPID_EMAIL` : adresse de contact réelle sous la forme `mailto:adresse-que-tu-contrôles@exemple.com`.

Un fichier séparé `KALYTRON_PUSH_RENDER_VARIABLES.txt` est fourni dans la livraison pour saisir les deux clés générées. Remplace le marqueur de l'adresse e-mail par une adresse que tu contrôles. Ce fichier est un secret de déploiement : ne le place pas dans GitHub, ne l'envoie pas dans un chat et ne le copie pas dans le ZIP du projet.

Après enregistrement, redéploie le service Render. La route authentifiée `/api/push/public-key` doit répondre `enabled: true` et fournir `publicKey`.

## Activation par chaque utilisateur

1. Ouvrir KALYTRON Learning via HTTPS.
2. Se connecter et ouvrir **Notifications**.
3. Cliquer sur **Activer les notifications hors application**.
4. Autoriser les notifications dans le navigateur.

L'abonnement est propre à l'utilisateur et à l'appareil. Il peut être retiré depuis la même page. Les abonnements expirés sont nettoyés automatiquement.

## Sécurité

- La clé privée reste exclusivement dans Render → Environment.
- La clé privée ne doit jamais apparaître dans `app.py`, les fichiers `static/`, les templates, `.env.example` ou GitHub.
- La clé publique est renvoyée par une route authentifiée et utilisée dans le navigateur pour l'abonnement.
- HTTPS, un navigateur compatible et l'autorisation explicite de l'utilisateur sont obligatoires.

## Générer une nouvelle paire

Dans un environnement Python de confiance, exécuter `python generate_vapid_keys.py`. Le script affiche les valeurs à configurer. Si une nouvelle paire est générée, remplacer ensemble la clé publique et la clé privée dans Render, puis redéployer.
