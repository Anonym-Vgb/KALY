# Rapport — MFA facultative et tuteurs de confiance

## Modifications

### Double authentification du propriétaire
- Le paramètre `owner_security_settings.enabled` reste désactivé par défaut.
- Le garde global n'interrompt plus l'accès au centre de commandement, aux pages privilégiées, aux commandes de maintenance ou aux opérations si MFA n'a pas été activée.
- Quand le propriétaire l'active volontairement depuis `/owner/security`, le challenge TOTP à la connexion et la revalidation des actions sensibles restent appliqués.
- Le diagnostic précise désormais que MFA est optionnelle (et recommandée pour les opérations financières), plutôt que de la présenter comme une condition d'accès au site.
- Les comptes qui avaient déjà activé MFA conservent cet état : aucune migration silencieuse ne désactive un facteur de sécurité précédemment activé. Il peut être désactivé depuis la page Sécurité avec le mot de passe et un code valide.

### Tuteurs de confiance
- Nouvelle table `trusted_tutors`, créée automatiquement via `CREATE TABLE IF NOT EXISTS` dans l'initialisation de la base existante.
- Nouvelle page propriétaire `/owner/trusted-tutors`, liée depuis le centre de commandement, avec attribution et révocation documentées.
- Seuls les utilisateurs dont le rôle est `teacher`, dont le compte est approuvé et dont le profil de tutorat est approuvé sont éligibles.
- Une nouvelle soumission d'un tuteur de confiance peut être publiée sans revue manuelle ordinaire, si la vidéo de présentation, les leçons et tous les médias associés existent et qu'aucun média n'est refusé. Les médias liés sont certifiés dans la même opération.
- La tarification de soumission en jetons reste applicable. Aucun contournement des autorisations, contrôles de portefeuille, paiements, vérification des documents privés, modération des signalements ou règles de sécurité n'est accordé.
- Les décisions d'attribution/révocation et publications automatiques sont consignées dans le journal d'activité. Les tuteurs reçoivent une notification en cas de changement de statut.

## Vérifications réalisées
- `python -m py_compile app.py owner_security_utils.py` : réussite.
- Tests ciblés MFA/confiance : 22 réussis. Suite de régression hors intégration Flask : 70 tests réussis.
- Syntaxe de 106 gabarits Jinja vérifiée avec le filtre de template personnalisé `fromjson` enregistré.
- L'environnement n'inclut pas Flask : le serveur complet ni une véritable session HTTP/PostgreSQL ne sont pas testés localement. Test de bout en bout sur l'instance Render encore nécessaire.

## Procédure de mise en service
1. Sauvegarder la base PostgreSQL Render.
2. Déployer cette archive comme commit complet, sans remplacer `DATABASE_URL` ni les secrets existants.
3. Après déploiement, ouvrir `/owner/security` : sans activation MFA, toutes les fonctions propriétaire doivent rester accessibles; vérifier que le panneau affiche `DÉSACTIVÉE`.
4. Ouvrir `/owner/trusted-tutors`, attribuer le statut à un compte tuteur de test approuvé, puis soumettre un cours avec des médias fictifs pour confirmer l'auto-publication et les frais de jetons normaux.
5. Révoquer le statut et vérifier que la prochaine soumission de ce compte est de nouveau placée en revue manuelle.

## Limite de sécurité et périmètre
Le « tuteur de confiance » est une exemption limitée de validation pédagogique manuelle ordinaire, pas un rôle administrateur. Ne jamais l'utiliser comme exception aux contrôles de paiement, aux restrictions de compte ou à la protection des données.
