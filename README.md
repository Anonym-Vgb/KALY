# KALYTRON Learning

Plateforme académique Flask destinée aux apprenants, formateurs et à l’administration. Version 2.2.5.
Cette livraison conserve les modules applicatifs et organise la documentation sans déplacer
les fichiers utilisés à l'exécution.

## Démarrage local

```bash
python -m venv .venv
# Windows : .venv\Scripts\activate
# Linux/macOS : source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

En production, utiliser la commande WSGI déclarée dans `render.yaml` / `Procfile`.
Ne jamais publier de fichier `.env` ou de secret réel dans GitHub.

## Déploiement

- Render, variables et base de données : `docs/deploiement/CONFIGURATION_AVANT_REDEPLOIEMENT.md`
- Cloudflare Worker et Supabase : `docs/deploiement/CLOUDFLARE_SUPABASE_DEPLOY_FR.md`
- Liste de contrôle : `docs/deploiement/PRODUCTION_CHECKLIST.md`

## Comptes sur plusieurs appareils et synchronisation

Le même compte peut être connecté en même temps sur plusieurs téléphones, tablettes et ordinateurs. Chaque appareil reçoit sa propre session, qui expire après 30 jours d’inactivité par défaut (`VAGABOND_SESSION_TTL_DAYS`, valeur autorisée 1 à 90). Les onglets d’un même navigateur partagent les cookies de ce navigateur. Aucun jeton de session n’est ajouté aux URL.

Les données enregistrées dans la base PostgreSQL centrale (profil, cours, messages, inscriptions, progression, notes, séances et paramètres stockés en base) sont communes aux appareils. Un élément encore dans un formulaire, un cache ou le stockage local du navigateur n’est pas encore synchronisé. Sur Render Free, les fichiers sous `/tmp` restent éphémères : les médias et documents doivent être déplacés vers un stockage objet durable avant un usage de production.

## Séances de tutorat en direct

Les séances vidéo permettent au formateur de partager son écran. Les participants peuvent utiliser le calque partagé : stylo libre, surligneur, gomme, ligne, flèche, texte positionné, annulation et effacement. L’annotation est synchronisée par le serveur avec les participants présents ; les événements sont effacés à la clôture de l’appel. Le média audio/vidéo n’est pas enregistré.

## Organisation

- `app.py`, `database.py`, `requirements.txt` : application et dépendances.
- `templates/` : modèles HTML Flask (à conserver à la racine).
- `static/` : CSS, JavaScript, icônes et ressources web.
- `cloudflare/` : Worker Cloudflare.
- `tests/` : tests automatisés.
- `docs/deploiement/` : procédures de publication et configuration.
- `docs/guides/` : guides métier et pédagogiques.
- `docs/historique/` : anciens rapports et notes de versions.
- `docs/planning/` : feuille de route.

## Fichiers importants à conserver à la racine

`app.py`, `database.py`, `requirements.txt`, `render.yaml`, `Procfile`, `wrangler.toml`,
`templates/`, `static/`, `cloudflare/` et `tests/`.

## Configuration

Utiliser `.env.example` comme modèle local. Les valeurs réelles (`DATABASE_URL`, clés Supabase,
clés Push et secrets propriétaire) doivent être ajoutées dans les variables d'environnement
de l'hébergeur, jamais dans le dépôt.

## Correctif 2.2.1 — URL trop longue et redirections

Cette version retire le contrôle historique par onglet qui pouvait renvoyer plusieurs fois vers la connexion en imbriquant le paramètre `next`. Les URL ne contiennent plus de marqueur `tab_session`; les médias et les API reposent sur le cookie de session sécurisé et sur leurs contrôles d’accès serveur. Les destinations de retour sont nettoyées des anciens marqueurs et plafonnées à 1 800 caractères pour rester sous la limite de ligne de requête de l’hébergeur.

Aucune migration SQL ni nouvelle variable Render n’est requise. Remplacer les fichiers de l’application, conserver `.git`, faire un commit puis pousser vers GitHub. Après le redéploiement, ouvrir l’adresse racine du site (par exemple `https://kaly-s4rs.onrender.com/`) dans un nouvel onglet, et non l’ancienne longue adresse contenant `?next=`.


## Correctif 2.2.2 — Boucle de reconnexion

Le minuteur d’inactivité est désormais planifié en tranches compatibles avec la limite JavaScript des navigateurs ; la durée restante est lue depuis le registre serveur des sessions. Une navigation vers `/login` pendant qu’un compte possède encore une session valide revient au tableau de bord. Les mises à jour de dernière activité sont validées immédiatement dans PostgreSQL. Remplacer les fichiers, conserver `.git`, créer un commit puis pousser vers GitHub. Aucun SQL supplémentaire ni variable Render n’est nécessaire.


## Authentification Supabase et appels audio/vidéo

Les erreurs d'inscription Supabase sont affichées avec leur cause exploitable (inscriptions désactivées, fournisseur e-mail désactivé, URL de redirection non autorisée, limite d'envoi d'e-mail, mot de passe faible, etc.). Le serveur accepte `SUPABASE_ANON_KEY` ou `SUPABASE_PUBLISHABLE_KEY`. Pour les confirmations, `SUPABASE_REDIRECT_URL` doit contenir uniquement l'origine publique du site ; l'application construit `/login`. Cette URL doit aussi figurer dans Authentication → URL Configuration → Redirect URLs. Dans Supabase, activer « Allow new users to sign up » et le fournisseur Email si l'inscription par e-mail est souhaitée.

Les appels WebRTC peuvent utiliser le relais gratuit Metered Open Relay (quota annoncé de 20 Go TURN par mois) si `METERED_APP_NAME` et `METERED_TURN_API_KEY` sont configurés dans Render. Flask récupère les paramètres ICE côté serveur ; la clé API ne part jamais dans le navigateur. Sans configuration TURN, le site conserve le mode STUN direct, qui peut échouer sur certains réseaux mobiles ou NAT restrictifs. Consulter le tableau de bord Metered pour suivre le quota gratuit.


## Authentification e-mail — version 2.2.5

La confirmation de l’adresse e-mail est obligatoire par défaut (`SUPABASE_REQUIRE_EMAIL_CONFIRMATION=true`) et vérifiée au moment de chaque connexion avec le champ de confirmation renvoyé par Supabase Auth. Les écrans `Mot de passe oublié`, `Renvoyer la confirmation e-mail`, `Réinitialiser mon mot de passe` et `Sécurité du compte` sont ajoutés. Les liens de récupération redirigent vers `/reset-password`; les mots de passe sont mis à jour directement dans Supabase Auth avec le jeton temporaire, sans les stocker dans KALYTRON.

Pour que les e-mails soient livrés à tous les utilisateurs, un SMTP personnalisé doit être configuré dans Supabase. Le guide `docs/deploiement/AUTH_EMAIL_SMTP_RECOVERY_2_2_5.md` décrit les paramètres Resend gratuits, les URL de redirection, les modèles de confirmation/récupération et les notifications de sécurité.
