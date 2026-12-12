> **Document historique obsolète depuis la version 2.3.0.** La confirmation e-mail n’est plus exigée pour créer un compte KALYTRON ; les comptes Étudiant/Tuteur restent en attente d’approbation par le propriétaire. Pour la configuration actuelle, suivre les sections « Inscriptions sur approbation » du `README.md` et le rapport `REFONTE_KALYTRON_2.3.md`.

# KALYTRON Learning 2.2.5 — Authentification, confirmation et e-mails

## Ce que fait l'application

- La confirmation d'adresse e-mail est obligatoire par défaut (`SUPABASE_REQUIRE_EMAIL_CONFIRMATION=true`). Au moment de la connexion, KALYTRON vérifie la présence du champ de confirmation renvoyé par Supabase Auth. Un compte non confirmé ne peut pas ouvrir de session KALYTRON.
- `Mot de passe oublié` appelle Supabase Auth `/recover` et redirige le lien vers `/reset-password`.
- `Renvoyer la confirmation e-mail` appelle Supabase Auth `/resend` avec le type `signup`.
- La page `/reset-password` récupère le jeton temporaire fourni dans le fragment d'URL par Supabase, puis demande au serveur de mettre le mot de passe à jour via `PUT /auth/v1/user`. Le jeton n'est ni enregistré dans la base ni ajouté aux journaux.
- `Sécurité` dans la barre supérieure permet de modifier le mot de passe depuis un compte connecté. Le mot de passe actuel est vérifié avant la modification.
- Les messages de récupération et de renvoi ne révèlent pas si une adresse est associée à un compte.

## 1. Rendre la confirmation obligatoire dans Supabase

Dans le projet Supabase utilisé par KALYTRON :

1. **Authentication → Sign In / Providers → Email** : activer le fournisseur Email.
2. Activer **Confirm email**. Ne pas activer l'auto-confirmation.
3. **Authentication → Settings / General Configuration** : activer **Allow new users to sign up** si les inscriptions publiques doivent être ouvertes.
4. Conserver `SUPABASE_REQUIRE_EMAIL_CONFIRMATION=true` dans Render → `kalytron-learning-origin` → Environment. Le dépôt et `render.yaml` définissent déjà cette valeur par défaut.
5. Définir une longueur minimale de mot de passe de 10 caractères ou davantage.
6. Recommandé : activer **Secure email change** pour demander la confirmation lors d'un changement d'adresse e-mail.
7. Régler l'expiration des liens/OTP de confirmation et récupération à 3600 secondes (1 heure) ou moins, selon le niveau de sécurité souhaité.

Le contrôle côté application est une protection supplémentaire ; la valeur autoritative de la confirmation reste celle de Supabase. Si Confirm email est désactivé dans le tableau de bord, le serveur Supabase peut auto-confirmer l'adresse : il faut donc impérativement laisser ce réglage activé.

## 2. Autoriser les redirections

Dans **Authentication → URL Configuration** :

- **Site URL** : `https://kaly-s4rs.onrender.com`
- Ajouter aux **Redirect URLs** :
  - `https://kaly-s4rs.onrender.com/login`
  - `https://kaly-s4rs.onrender.com/reset-password`

Dans Render, vérifier que `SUPABASE_REDIRECT_URL` contient uniquement l'origine, sans chemin :

`https://kaly-s4rs.onrender.com`

L'application ajoute `/login` pour la confirmation et `/reset-password` pour la récupération. Si un domaine Cloudflare personnalisé est mis en service plus tard, ajouter aussi ses deux chemins dans Supabase et remplacer l'origine dans Render par l'origine réellement visitée par les utilisateurs.

## 3. SMTP personnalisé — supprimer la limite d'envoi de test

Le SMTP par défaut de Supabase est limité à **2 e-mails par heure sur chaque plan** et peut envoyer uniquement à des adresses autorisées de l'organisation. Un plan payant Supabase ne relève pas cette limite. Pour envoyer les confirmations et récupérations à tous les utilisateurs, configure un SMTP personnalisé.

### Option gratuite proposée : Resend

Le forfait gratuit Resend annonce actuellement **3 000 e-mails par mois**, avec un plafond de **100 e-mails par jour** et jusqu'à **3 domaines vérifiés**. Le compte Resend n'a pas besoin d'être payé pour ce quota, mais il faut posséder ou contrôler un domaine d'envoi et publier les enregistrements DNS demandés par Resend (DKIM et SPF ; DMARC est recommandé). Le sous-domaine `onrender.com` de l'application ne t'appartient pas et ne doit pas être utilisé comme domaine d'expédition.

1. Créer un compte sur <https://resend.com/>.
2. Dans **Domains**, ajouter un domaine que tu contrôles (ou un sous-domaine dédié aux e-mails, par exemple `auth.ton-domaine.tld`).
3. Ajouter chez le fournisseur DNS les enregistrements SPF et DKIM affichés par Resend. Attendre le statut **Verified**. Ajouter un DMARC quand c'est possible.
4. Dans **API Keys**, créer une clé API dédiée à KALYTRON et la conserver comme secret.
5. Dans Supabase, ouvrir la configuration SMTP personnalisée (dans les réglages Authentication / SMTP Settings ; l'intitulé peut varier selon la version du tableau de bord) et saisir :

| Champ Supabase | Valeur Resend |
|---|---|
| Enable Custom SMTP | Activé |
| Sender email | Adresse sur le domaine vérifié, par ex. `no-reply@auth.ton-domaine.tld` |
| Sender name | `KALYTRON Learning` |
| Host | `smtp.resend.com` |
| Port | `465` (SSL) |
| Username | `resend` |
| Password | Ta clé API Resend (`re_...`) |

Ne place pas la clé Resend dans Render, GitHub, `app.py`, un template ou un fichier `.env`. Elle se configure uniquement dans le champ mot de passe SMTP de Supabase.

Après activation du SMTP personnalisé depuis le tableau de bord Supabase, la limite Auth initiale annoncée est de 30 e-mails par heure ; tu peux ensuite l'ajuster dans **Authentication → Rate Limits**, dans les limites imposées par le fournisseur SMTP. Le quota Resend (100/jour) reste également applicable.

Sans domaine vérifié, Resend ne peut pas être utilisé pour envoyer en production depuis une adresse arbitraire. Dans ce cas, garde la confirmation obligatoire et termine la vérification du domaine avant d'ouvrir les inscriptions au public.

## 4. Modèles d'e-mails Supabase

Dans **Authentication → Email Templates** :

### Confirm signup

Sujet : `Confirme ton adresse e-mail — KALYTRON Learning`

```html
<h2>Bienvenue sur KALYTRON Learning</h2>
<p>Confirme ton adresse e-mail pour terminer la création de ton compte.</p>
<p><a href="{{ .ConfirmationURL }}">Confirmer mon adresse e-mail</a></p>
<p>Si tu n'as pas demandé de compte, ignore ce message.</p>
```

### Reset password

Sujet : `Réinitialisation de ton mot de passe — KALYTRON Learning`

```html
<h2>Réinitialiser ton mot de passe</h2>
<p>Tu as demandé à choisir un nouveau mot de passe KALYTRON Learning.</p>
<p><a href="{{ .ConfirmationURL }}">Choisir un nouveau mot de passe</a></p>
<p>Si tu n'es pas à l'origine de cette demande, ignore ce message.</p>
```

Garder `{{ .ConfirmationURL }}` dans ces deux modèles : Supabase construit le lien à jeton et applique la redirection autorisée configurée dans URL Configuration.

## 5. Notifications de sécurité supplémentaires

Dans **Authentication → Email Templates / Security notifications** (si ces options sont proposées dans ton projet), activer au minimum :

- Password changed — prévenir l'utilisateur après un changement/réinitialisation du mot de passe.
- Email address changed — prévenir l'utilisateur quand son adresse est modifiée.
- MFA factor enrolled / unenrolled — prévenir après ajout ou retrait d'une méthode MFA.
- Sign-in method linked / unlinked — prévenir après liaison ou retrait d'un fournisseur de connexion.

Conserver la confirmation sécurisée des changements d'adresse e-mail. Vérifier les modèles associés afin qu'ils indiquent clairement l'action et comment contacter le support en cas d'activité inconnue.

## 6. Test final

1. Utiliser une adresse de test qui n'est pas membre de l'organisation Supabase.
2. Créer une demande de compte sur KALYTRON.
3. Vérifier que la page indique que la confirmation e-mail est obligatoire et que le compte ne peut pas se connecter avant confirmation.
4. Ouvrir le message et cliquer sur le lien : la destination doit être `/login`.
5. Se connecter, puis aller dans **Sécurité** et modifier le mot de passe.
6. Se déconnecter, cliquer **Mot de passe oublié**, récupérer le message et ouvrir le lien : la destination doit être `/reset-password`.
7. Choisir un nouveau mot de passe et vérifier que la connexion avec le nouveau mot de passe fonctionne.
8. Tester **Renvoyer la confirmation e-mail** pour une adresse non confirmée.

Ne jamais coller les clés SMTP, clé API Resend, mot de passe Supabase ou jeton d'accès dans un message de support.
