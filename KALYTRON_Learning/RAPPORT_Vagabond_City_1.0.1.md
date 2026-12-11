# Rapport de correction — Vagabond City 1.0.1

## Corrections demandées

### 1. Création du compte propriétaire
- L'option **Créer le compte propriétaire du campus** s'affiche tant qu'aucun utilisateur ne porte le rôle `owner`, même si la clé de lancement n'a pas encore été définie.
- Le formulaire explique comment configurer `VAGABOND_OWNER_REGISTRATION_PIN` dans Render.
- Pour éviter un accès privilégié trop facile à deviner, la clé doit contenir au moins 16 caractères ; les valeurs faibles telles que `0209` sont refusées. Le serveur re-vérifie la disponibilité du rôle dans une transaction SQLite avant de créer le propriétaire.

### 2. Suivi d'inscription sans accès au campus
- Nouvelle route publique `/suivi-inscription`.
- Le demandeur saisit son identifiant et son mot de passe pour voir le statut de sa demande.
- La consultation ne crée pas de session authentifiée et ne donne accès ni aux cours, ni aux messages, ni à la console.
- Après une demande en attente, l'inscription redirige vers cette page. Le lien reste disponible sur les pages publiques et la connexion.

### 3. Une session à la fois par compte
- La table `login_sessions` conserve un unique jeton de session actif par compte.
- Toute nouvelle connexion remplace le jeton précédent. Lors de sa prochaine requête, l'ancienne session est invalidée et redirigée vers la connexion.
- La déconnexion retire le jeton actif correspondant.

### 4. Déconnexion forcée après 5 minutes
- La durée commence à la connexion et ne se prolonge pas par l'activité : déconnexion forcée à 300 secondes.
- Chaque requête authentifiée est vérifiée côté serveur ; un minuteur dans les pages connectées redirige le navigateur vers la page de connexion à l'échéance.

### 5. Liens partagés et confidentialité de session
- L'identifiant de session n'est pas placé dans l'URL ; le cookie possède un nom dédié, `HttpOnly` et `SameSite=Lax`.
- Les pages HTML et réponses authentifiées ne sont pas mises en cache ; ajout de `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff` et `X-Frame-Options: SAMEORIGIN`.
- Un lien ouvert sur un autre appareil/navigateur n'emporte pas la session de l'expéditeur. Si deux personnes utilisent exactement le même profil de navigateur déjà connecté, ce profil partage ses cookies : il faut se déconnecter sur les appareils partagés. Le délai de cinq minutes limite la durée de cette exposition.

## Contrôles effectués

- `py_compile` réussi pour `app.py`, `tests/test_app.py` et `generate_vapid_keys.py`.
- Analyse syntaxique Jinja réussie pour les 64 gabarits.
- `render.yaml` correctement analysé et confirmé sans chemin `/var/data`.
- Script de schéma SQL exécuté dans une base SQLite mémoire ; la table `login_sessions` est créée.
- Contrôle statique des `url_for` des gabarits : aucune référence de route manquante.
- `node --check static/sw.js` réussi.

## Tests d'intégration

Des tests ont été ajoutés pour : suivi d'inscription sans authentification, option propriétaire lorsque la clé manque, remplacement de session et expiration après cinq minutes. Ils n'ont pas pu être exécutés dans l'environnement de préparation : Flask/Werkzeug n'y sont pas installés et l'environnement n'a pas pu télécharger les dépendances faute d'accès réseau. Après installation de `requirements.txt`, exécuter :

```bash
python -m unittest discover -s tests -v
```

## Configuration avant déploiement

Dans Render → **Environment**, définir `VAGABOND_OWNER_REGISTRATION_PIN` avec une valeur aléatoire d'au moins 16 caractères. Exemple pour générer localement une clé forte :

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Ne jamais publier cette clé dans GitHub. Après remplacement des fichiers à la racine du dépôt, effectuer un nouveau déploiement Render.

**Limite persistante de l'offre gratuite :** `/tmp` est éphémère. Cette livraison ne rend pas la base SQLite, les comptes, les messages, les abonnements Push ni les fichiers persistants après redémarrage/redéploiement. Une base et un stockage externes durables sont nécessaires avant de garantir la conservation des données réelles.
