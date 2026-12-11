# Rapport de mise à niveau — Priorités propriétaire

## Base et objectif

- Base : archive cumulative `Campus_Numerique_1.6.1_VERSION_FINALE_DEPLOIEMENT.zip` fournie dans cette conversation.
- Les changements précédents restent présents : les modifications ci-dessous sont cumulatives et ne remplacent pas les modules métier existants.
- Objectif : renforcer les quatre axes décidés pour le propriétaire — sécurité, finances, centre de commandement, pilotage/automatisation — plus la reprise en incident.

## Changements intégrés

### Priorité 1 — Compte propriétaire et gouvernance

- Nouvelle table `owner_security_settings`, créée automatiquement, avec migration additive pour les installations déjà présentes.
- Activation MFA/TOTP depuis `/owner/security`; la première activation requiert le mot de passe propriétaire et le code de déploiement `VAGABOND_OWNER_REGISTRATION_PIN`.
- Graines TOTP chiffrées dans la base avec Fernet à partir de `VAGABOND_SECRET_KEY`, et déchiffrées uniquement pour la vérification.
- Dix codes de secours générés; seuls les condensats HMAC restent après l'affichage initial. La charge temporaire permettant une seule lecture est chiffrée dans la base et effacée avant la réponse HTML. Chaque code de secours est consommable une seule fois.
- Verrouillage persistant pendant environ 15 minutes après cinq échecs MFA consécutifs.
- Toute action POST privilégiée du propriétaire nécessite un MFA récent; les vues sensibles et exports financiers font aussi l'objet d'une revalidation après dix minutes.
- Tant que le MFA n'est pas activé, les routes privilégiées autres que le centre de commandement et le module de sécurité sont bloquées.
- Réaudit des actions sensibles et maintien de la session unique / expiration au bout de cinq minutes déjà présentes dans la base.
- Les codes, graines et codes de secours ne sont pas écrits dans le journal d'activité.

### Priorité 2 — Suivi financier

- Nouveau panneau `/owner/operations` avec comptes, cours, paiements, retraits, séances, présence, journal comptable et indicateurs de frais/flux enregistrés.
- Choix de période 7, 30, 90 ou 365 jours.
- Export CSV du grand livre et du journal d'activité; exports auditables et protégés par MFA récent.
- Précision explicite dans l'interface que le grand livre interne ne prouve pas la réception bancaire réelle.

### Priorité 3 — Contrôle opérationnel

- Nouvelle page `/owner/system-control` pour le mode maintenance et l'interrupteur commercial global.
- En maintenance, les utilisateurs ordinaires reçoivent une page HTTP 503 sans accès aux fonctions normales; le propriétaire et les administrateurs autorisés gardent un accès prévu.
- Avertissements dans le pilotage sur la clé de déploiement, le stockage et les sauvegardes.

### Priorité 4 — Pilotage / rapports

- Trois nouveaux accès depuis le centre de commandement : pilotage & rapports, sécurité du propriétaire, commandes d'urgence.
- Rapport des indicateurs et événements récents; export des informations disponibles selon les permissions du propriétaire.
- Conservation des modules de gestion existants : gouvernance, suivi commercial élève–tuteur, revue de cours/médias, signalements, supervision en direct et diagnostic.

### Autres corrections de sûreté

- Codes de secours non gardés dans la session-cookie Flask (celle-ci est signée mais pas chiffrée).
- Mot de passe actuel validé avant de consommer un code de secours pour modifier la configuration MFA.
- Tests autonomes pour le vecteur RFC 6238 TOTP, le chiffrement/déchiffrement, la consommation unique des codes de secours, l'URI TOTP et le contrat des routes/UI.
- Styles responsive des nouveaux écrans, contrastes clair/sombre, navigation depuis le tableau de bord et guide spécifique Render.

## Fichiers principaux

- `app.py`
- `owner_security_utils.py`
- `requirements.txt` (ajout de `cryptography`)
- `templates/owner_security.html`
- `templates/owner_mfa_verify.html`
- `templates/owner_mfa_reverify.html`
- `templates/owner_operations.html`
- `templates/owner_system_control.html`
- `templates/maintenance.html`
- `templates/owner_control_center.html`
- `templates/base.html`
- `static/style.css`
- `tests/test_owner_security_utils.py`
- `tests/test_owner_operations_contract.py`
- `GUIDE_PRIORITES_PROPRIETAIRE.md`

## Validation effectuée

- `python -m py_compile app.py owner_security_utils.py` : réussite.
- Tests ciblés exécutés par `pytest` sur MFA/chiffrement, contrats propriétaire, Radar Live et thèmes visuels : 21 réussis.
- Détail : 7 tests unitaires MFA, 10 tests de contrat propriétaire, 2 tests Radar Live et 2 tests thème.
- Analyse syntaxique Jinja des huit gabarits modifiés : réussite.
- Intégrité de l’archive ZIP : contrôlée après packaging.

## Limites connues

- L'environnement n'a pas Flask installé. Une tentative d'installation a échoué car l'index de dépendances était inaccessible. La suite de tests Flask existante, le rendu réel des routes, PostgreSQL et le comportement dans un navigateur n'ont donc pas pu être exécutés ici.
- Aucun déploiement Render n'a été fait depuis cette session.
- La bascule commerciale s'appuie sur le paramètre général `commercial_mode`; teste les parcours commerciaux concernés avant de considérer un arrêt de commerce comme complet.
- Le système fournit un téléchargement de sauvegarde mais pas de restauration one-click. La restauration doit être testée hors production.
- La durabilité des médias n'est pas créée par ces changements : configure un stockage persistant/dédié avant d'utiliser des fichiers de vrais élèves/tuteurs.
