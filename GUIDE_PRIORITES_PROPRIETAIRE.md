# Guide propriétaire — sécurité, pilotage et reprise

Cette mise à niveau est construite sur l'archive cumulative finale Campus Numérique 1.6.1. Elle ajoute des commandes au centre de commandement existant et crée les tables nécessaires automatiquement au démarrage; les migrations ajoutent aussi les colonnes manquantes à une base déjà existante.

## 1. Configuration Render (uniquement si tu décides d’activer le MFA)

Dans Render → service web → **Environment**, vérifie les variables secrètes suivantes :

- `DATABASE_URL` : doit désigner la base PostgreSQL persistante utilisée par le site.
- `VAGABOND_SECRET_KEY` : configure une valeur secrète longue et stable si elle n'est pas déjà définie de manière durable. Si elle existe déjà et que les sessions fonctionnent, ne la régénère pas arbitrairement. Si elle manque, ajoute-la avant d'enrôler le MFA, redéploie puis reconnecte-toi. Cette même valeur protège les cookies de session, le chiffrement des graines TOTP et les condensats des codes de secours.
- `VAGABOND_OWNER_REGISTRATION_PIN` : code propriétaire secret d'au moins 10 caractères, qui ne doit être ni trivial ni public. Conserve-le en lieu sûr; il est demandé au premier enrôlement MFA et pour la réinitialisation du campus.

**Ne change pas `VAGABOND_SECRET_KEY` après avoir activé le MFA** sans plan de migration et procédure de récupération. Une valeur différente ne pourra pas déchiffrer les graines MFA déjà stockées et invalidera également les sessions/codes de secours dérivés de l'ancien secret. Ne mets aucune de ces valeurs dans GitHub.

La dépendance `cryptography` a été ajoutée à `requirements.txt`; Render doit donc refaire l'installation des dépendances lors du prochain déploiement.

## 2. Première mise en route MFA du propriétaire

1. Déploie le ZIP et vérifie les logs de démarrage ainsi que `/health`.
2. Connecte-toi avec le compte propriétaire existant. La double authentification est désactivée par défaut : sans l’activer, tu gardes l’accès à tous les modules et commandes du propriétaire.
3. Si tu souhaites ajouter cette protection, ouvre **Sécurité du propriétaire** (ou visite `/owner/security`).
4. Saisis le mot de passe actuel et `VAGABOND_OWNER_REGISTRATION_PIN` pour démarrer l'enrôlement.
5. Ouvre une application TOTP compatible (par exemple une application d'authentification avec prise en charge TOTP), ajoute un compte manuellement et copie la clé affichée. Le secret est chiffré dans la base; la page d'enrôlement est réservée au propriétaire.
6. Saisis le code à six chiffres pour activer le MFA.
7. **Enregistre immédiatement les 10 codes de secours.** Ils ne sont révélés qu'une fois; leur charge utile temporaire est chiffrée dans la base et effacée avant l'affichage. Chaque code ne sert qu'une fois. Si tu as fermé/actualisé la page avant de les sauvegarder, régénère-les depuis la même page en fournissant le mot de passe et un code de sécurité valide.
8. Déconnecte-toi puis reconnecte-toi pour vérifier que la connexion demande bien le code MFA.

Après cinq codes MFA incorrects consécutifs, la vérification est verrouillée pendant environ 15 minutes. En cas d'échec de configuration, ne supprime pas les tables MFA manuellement; consulte d'abord les logs, puis utilise la procédure contrôlée de récupération.

## 3. Centre de commandement et quatre priorités

### Sécurité et données
- MFA TOTP, graines chiffrées avec Fernet, codes de secours à usage unique et hachés HMAC.
- Vérification MFA à renouveler pour les modifications privilégiées et les vues/exports financiers sensibles après dix minutes.
- Si MFA est désactivée, le propriétaire conserve son accès complet. Si elle est activée volontairement, le challenge à la connexion et la revalidation des actions sensibles s’appliquent.
- Tentatives MFA limitées de manière persistante côté base.
- Journal des événements de gouvernance, avec auteur, cible, motif et détails pertinents; pas de code TOTP/codes de secours dans le journal.
- Réinitialisation existante conserve les paramètres de sécurité du propriétaire.

### Finances et commerce
- `/owner/operations` fournit le tableau de pilotage, les demandes à traiter, les compteurs de transactions et les flux comptabilisés du grand livre sur 7, 30, 90 ou 365 jours.
- Export CSV du grand livre : `/owner/operations/finance.csv`.
- Export CSV du journal d'activité : `/owner/operations/activity.csv` (jusqu'à 10 000 entrées, sans champ d'adresse IP).
- Les exports sont journalisés et nécessitent un MFA récent quand celui-ci est activé.
- Les totaux du grand livre sont des événements comptables enregistrés par l'application, pas une preuve de réception bancaire ni nécessairement le solde bancaire réel.

### Contrôle opérationnel
- `/owner/system-control` permet d'activer/désactiver le mode maintenance et de couper/réactiver le mode commercial général.
- Le mode maintenance présente une page 503 aux utilisateurs ordinaires; le propriétaire garde l'accès, de même qu'un admin explicitement autorisé à gérer les paramètres.
- La bascule commerciale commande les parcours qui vérifient le paramètre `commercial_mode`. Après bascule, vérifie les parcours pertinents (publication, accès/achat de cours, jetons et demandes de paiement) avec des comptes de test avant de réouvrir.
- Le panneau de pilotage affiche les avertissements sur le stockage, la clé secrète et les sauvegardes locales.

### Pilotage et rapports
- Compteurs d'utilisateurs, cours en attente/publiés, paiements et retraits en attente, séances ouvertes, événements comptables et activité récente.
- Liens depuis le centre de commandement vers les trois modules nouveaux.
- Les contrôles existants d'alerte, de gouvernance, de suivi élève–tuteur, de surveillance et de diagnostic sont conservés, plutôt que dupliqués.

## 4. Tuteurs de confiance

- Ouvre `/owner/trusted-tutors` depuis le centre de commandement.
- Le statut ne peut être accordé qu’à un compte tuteur approuvé dont le profil tuteur est approuvé. Chaque attribution doit avoir un motif.
- Les nouvelles soumissions de cours peuvent être publiées automatiquement après vérification des leçons, de la présence des fichiers et de l’absence de médias refusés. Les médias liés au cours sont certifiés dans la même opération.
- Les frais de soumission restent dus. Le statut ne donne ni rôle administrateur, ni jetons, ni exemption des contrôles de paiement, d’accès, de compte, de documents privés, de sécurité ou des signalements.
- Pour enlever l’exemption, clique sur **Révoquer**. Les prochaines soumissions repassent alors par la revue manuelle. Les soumissions déjà publiées ne sont pas rétroactivement retirées.

## 5. Sauvegarde, maintenance et retour en service

- Le bouton de sauvegarde crée un export téléchargeable. Télécharge-le puis conserve-le ailleurs que sur Render.
- Les copies repérées dans le disque local du service sont informatives : elles ne garantissent pas la persistance en cas de remplacement de l'instance.
- Cette version ne restaure pas automatiquement la base depuis l'interface. La restauration PostgreSQL doit suivre une procédure de restauration adaptée et testée sur une base séparée.
- Active la maintenance avant une opération risquée ou un incident; ajoute un motif. Une fois le correctif validé, vérifie `/health`, les logs et les parcours essentiels, puis désactive la maintenance.
- Ne lance jamais la réinitialisation du campus dans le but de réparer un incident de production. Elle est destructive et vise uniquement les jeux de données de test, après sauvegarde vérifiée.

## 6. Tests de fumée après déploiement

1. `/health` et logs Render sans exception de migration/import; vérifier que le stockage et `DATABASE_URL` sont ceux attendus.
2. Enrôlement MFA, déconnexion/reconnexion avec TOTP, essai d'un code de secours et confirmation qu'un code de secours ne peut pas être réutilisé.
3. Vérifier qu’un propriétaire sans MFA peut ouvrir les modules privilégiés; après activation explicite de MFA, vérifier que la connexion demande le TOTP et que la désactivation nécessite le mot de passe et un code valide.
4. Export CSV sur base de test, caractères accentués, horodatages, mouvements positifs/négatifs, puis vérification de l'entrée de journal d'audit.
5. Activer puis désactiver le mode maintenance; vérifier une page 503 pour un compte ordinaire et l'accès maintenu pour le propriétaire.
6. Désactiver/réactiver le mode commercial et tester avec de faux comptes, soldes de test et aucun transfert réel.
7. Sauvegarder puis vérifier séparément qu'un fichier téléchargé est lisible et exploitable par la procédure de restauration de la base utilisée.

## 7. Limites

Les contrôles ci-joints comprennent compilation Python, tests unitaires isolés des fonctions TOTP/chiffrement/codes de secours, tests de contrat et analyse syntaxique Jinja des gabarits modifiés. L'environnement de préparation ne disposait pas de Flask et n'a pas pu télécharger ce paquet depuis l'index de dépendances; aucun test d'intégration Flask, aucune vérification réelle dans un navigateur et aucun déploiement Render n'ont été exécutés ici. Il faut effectuer ces essais sur un service Render de test avant d'utiliser la plateforme avec de vrais paiements ou des données sensibles.
