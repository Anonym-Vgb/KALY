# KALYTRON Learning 2.2.6 — Inscriptions sur approbation et TURN Metered

## A. Faire accepter les demandes d’inscription sans SMTP

Cette configuration sépare la création d’un compte Supabase de l’autorisation d’accès au campus.

1. Supabase → Authentication → Sign In / Providers → Email.
2. Laisser le fournisseur Email activé.
3. Désactiver **Confirm Email**. Les nouveaux comptes Auth sont ainsi créés sans exiger l’envoi du mail de confirmation.
4. Supabase → Authentication → General Configuration : laisser **Allow new users to sign up** activé.
5. Render → `kalytron-learning-origin` → Environment : supprimer `SUPABASE_REQUIRE_EMAIL_CONFIRMATION` ou la régler sur `false`.
6. Redéployer le service Render.

À chaque inscription Étudiant ou Tuteur, KALYTRON crée le compte Supabase puis une ligne `users` avec `status='pending'` (la colonne de statut du campus est donc `users.status='pending'`). Le compte ne peut pas ouvrir de session de campus tant que le propriétaire ne l’a pas approuvé. Seul le propriétaire peut accepter ou refuser une demande ; les administrateurs ne disposent pas de cette permission. Une notification interne est adressée au propriétaire. L’utilisateur peut vérifier son statut sur `/suivi-inscription`.

**Important :** ne pas désactiver `Allow new users to sign up` et ne pas désactiver le fournisseur Email. Le réglage Confirm Email est différent du statut d’approbation KALYTRON. La récupération de mot de passe continue d'envoyer un e-mail et peut être limitée par le mailer intégré tant qu'aucun SMTP personnalisé n'est configuré.

## B. Configurer Metered Open Relay TURN gratuit dans Render

Le code 2.2.6 utilise déjà le bon point d'accès Metered. Le relais reste signalé comme non configuré tant que ses deux variables n'existent pas dans Render.

1. Ouvrir le tableau de bord Render et choisir `kalytron-learning-origin`.
2. Ouvrir **Environment** → **Add Environment Variable**.
3. Ajouter :

| Key | Valeur | Type recommandé |
|---|---|---|
| `METERED_APP_NAME` | Nom d'application Metered, c'est-à-dire le préfixe avant `.metered.live` | Variable |
| `METERED_TURN_API_KEY` | API key du credential TURN/Open Relay créé dans Metered | Secret |

Ne pas saisir le domaine Render `kaly-s4rs.onrender.com` dans `METERED_APP_NAME`. Ne jamais placer la clé API dans GitHub, `static/` ou un fichier HTML/JavaScript.

4. Enregistrer les variables et attendre le redéploiement de Render.
5. Se connecter à KALYTRON, puis ouvrir directement `https://kaly-s4rs.onrender.com/api/live-calls/ice-servers` dans le même navigateur.
6. La réponse attendue contient `"turn_configured": true` et `iceServers` avec une URL `turn:` ou `turns:` et des champs `username` et `credential`.

Si `turn_configured` reste `false`, vérifier que l'app name est exactement celui utilisé dans le domaine Metered, et que la clé est l'API key générée pour le credential TURN. Un code HTTP 401 côté Metered signifie que la clé API est invalide. L'application continue d'utiliser les serveurs STUN en secours, mais les appels peuvent échouer derrière certains NAT/réseaux mobiles.

## C. Aucun changement de schéma

Cette mise à jour ne modifie pas les tables SQL et ne nécessite pas de migration Supabase. Les mécanismes d'approbation `users.status` et les notifications de demandes sont conservés. Depuis la version 2.3.0, les décisions d'approbation sont réservées au propriétaire.

Référence API officielle Metered : https://www.metered.ca/docs/turn-rest-api/get-credential/
