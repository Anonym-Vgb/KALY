# KALYTRON Learning — Journal des modifications

## 3.0.0 — Refonte de fiabilité et expérience multi-écran

- Correction du contrôle de lecture audio distant : une vidéo muette qui démarre ne masque plus le bouton d’activation du son lorsque le navigateur bloque l’audio.
- Le bouton d’activation audio vérifie les pistes distantes réellement actives et signale les pistes encore indisponibles.
- Les réunions dont l’identifiant n’existe plus redirigent vers le tableau de bord avec un message explicite au lieu d’une page 404 orpheline.
- Les styles partagés disposent d’un nouveau cache-busting 3.0.0 ; le viewport mobile prend en charge les zones de sécurité des écrans à encoche.
- La politique Permissions-Policy autorise explicitement le partage d’écran dans le contexte du site.
- Ajout d’une couche CSS responsive et accessible commune aux pages du campus.

# KALYTRON Learning 2.8.0 — 12 décembre 2026

- Réception audio distante isolée dans un élément audio dédié par participant ; la vidéo reste muette pour éviter les conflits de lecture et les doubles sorties sonores.
- Action « Activer le son des participants » affichée si le navigateur bloque l’autoplay audio ; le clic utilisateur relance explicitement la lecture.
- Vérification de la présence d’une piste microphone locale active avant d’entrer en appel ; seules les pistes actives sont ajoutées aux peer connections.
- Chargement des paramètres ICE avant qu’un invité confirme son entrée.
- Le bouton « Quitter la réunion » déclenche désormais la sortie WebRTC et la mise à jour serveur au lieu de suivre simplement un lien de retour.
- API de sortie idempotente pour les onglets périmés, doubles clics et appels déjà clôturés.
- Une ancienne réunion quittée ou terminée renvoie vers le tableau de bord au lieu d’afficher une page 404.
- Salle visio rééquilibrée : scène média prioritaire, vignettes plus propres, barre de commandes mobile compacte et défilante, panneau latéral adapté aux petits écrans et safe areas mobiles.
- Aucun changement de variable Render, aucun changement des identifiants ExpressTURN et aucune migration destructive.
- 19 tests de contrat/régression ciblés réussis ; compilation Python, vérification syntaxique JavaScript et équilibre des accolades CSS validés.
- La suite pytest complète n’a pas pu être collectée : Flask est absent de l’environnement de préparation. Aucun appel réel entre deux appareils n’a été exécuté.

# KALYTRON Learning 2.7.1 — 12 décembre 2026

- Accès immédiat aux salles de cours après création ; date facultative et accès par code privé pour les comptes approuvés.
- Les salles ne se ferment plus automatiquement à l'heure/durée prévue : le tuteur les termine explicitement.
- Script WebRTC chargé dans la salle de session test.
- Correction du remplacement de l'identifiant de réunion qui causait des liens 404.
- Correctif du compilateur C Judge0 : défaut actif C GCC 9.2.0 (ID 50).
- Assistant/radar harmonisés, mode sombre noir et navigation latérale repliable sur mobile.

## 2.7.0 — Parcours des réunions et programmation simple (12 décembre 2026)

- Accès direct « Programmer une séance » pour les tuteurs et le propriétaire dans l’en-tête, le menu Réunions & salles, le tableau de bord et les pages de tutorat.
- Accès « Mes invitations » pour les élèves ; messages privés avec lien d’accès converti en bouton « Rejoindre la séance » et notification associée.
- Clarification de la page de programmation : date/heure du Burkina Faso (UTC), sélection et recherche d’élèves, compteur et limites d’invitation.
- Harmonisation du libellé « Salle de session test » dans la navigation et les raccourcis.
- Rangement des modules propriétaire dans des sous-groupes et accès par ancres aux sections commerciales.
- Correctif de syntaxe dans la clôture automatique des séances, sans modification de logique métier.
- Aucune nouvelle variable Render, aucune migration destructive et aucune modification des identifiants ExpressTURN.
- Validation statique et tests de contrats ciblés ; aucun test d’appel réel à deux appareils ni exécution de l’application Flask dans cet environnement.

## 2.6.0 — 12 décembre 2026

- Réorganisation de la navigation en espaces explicites : Salles & visio, Apprendre, Communauté, Compétitions, Tutorat, Ressources et compte.
- Ajout des photos de profil : upload authentifié, validation réelle du format image, limites de taille/dimensions, conversion JPEG, stockage durable dans la base et affichage dans les profils, conversations et participants.
- Ajout du badge « Profil vérifié » attribué/révoqué exclusivement par le propriétaire, avec journal d’audit.
- Couleurs de chat stables par auteur, avec avatar et badge de vérification dans les conversations privées, le chat général et les groupes.
- Appels audio/vidéo déplacés vers une salle dédiée `/meeting/<id>` avec pré-connexion, vignette locale réduite/déplaçable, galerie/focus, panneau participants, commandes persistantes et partage d’écran.
- Correction du lien de retour après un appel direct afin de revenir vers la conversation de l’autre participant.
- Signalisation WebRTC et ExpressTURN gratuit conservés ; aucune nouvelle variable de relais TURN n’est requise.
- Migration SQL additive uniquement ; aucune donnée existante n’est supprimée.
- Tests de contrat 2.6.0 ajoutés et tests de l’atelier 2.5.0 actualisés.

## 2.5.0 — 12 décembre 2026

- Ajout d'une salle test ouverte aux comptes approuvés, sans paiement ni débit de jetons.
- Ajout d'un mini-ordinateur C/Python dans la salle test, les salles de tutorat, les séances en direct et les leçons.
- Python exécuté dans un Web Worker avec Pyodide ; C compilé via un service Judge0 compatible, côté serveur, avec limites de ressources.
- Brouillons sauvegardés localement par utilisateur, salle et langage ; téléchargement des fichiers source.
- Partage d'écran autorisé à tout participant ayant rejoint un appel vidéo dans la salle test ; règles de partage des séances commerciales inchangées.
- Aucun changement de schéma de base de données.

## 2.4.0 — 12 décembre 2026

### Correctif prioritaire des appels WebRTC
- Rétablissement du filtre `recipient_id` manquant dans la lecture des signaux ICE/SDP. La requête SQL reçoit désormais ses trois paramètres dans le bon ordre : `call_id`, destinataire courant, `after_id`.
- Ajout d'un test de régression autonome qui reproduit l'échange entre deux utilisateurs et vérifie qu'un destinataire ne reçoit que ses propres signaux.
- Les alertes de signalisation sont regroupées par type d'erreur afin d'éviter une notification à chaque nouvelle référence serveur lors d'une panne persistante.
- Conservation de la signalisation REST, des offres/réponses SDP, des candidats ICE, des annotations et du partage d'écran.
- ExpressTURN gratuit continue d'être configuré avec `EXPRESSTURN_USERNAME` et `EXPRESSTURN_PASSWORD` côté Render ; aucune Secret Key Premium n'est demandée.

### Interface propriétaire
- Remplacement du thème sombre/néon « hacker » du système commercial par un thème éditorial commun (ivoire, prune, vermillon, sauge et safran).
- Réduction du hero du centre de commandement et suppression des dégradés/glows décoratifs.
- Radar propriétaire replié par défaut pour ne plus masquer les cartes ou les actions.
- Harmonisation des cartes, tableaux, formulaires et boutons du système commercial.

### Données et déploiement
- Aucun schéma de base de données n'est modifié par cette version.
- Aucun secret ni identifiant TURN n'est ajouté aux fichiers du dépôt.
- Déploiement/rollback possibles en remplaçant uniquement le code ; conserver la base PostgreSQL et les variables Render existantes.

# 2.3.2 — Consolidation de la configuration ExpressTURN gratuite

- Consolidation et tests du chemin ExpressTURN déjà présent dans la base 2.3.1 : les variables `EXPRESSTURN_USERNAME` et `EXPRESSTURN_PASSWORD` pilotent l'authentification classique du forfait gratuit sur `free.expressturn.com:3478`.
- Le backend construit les URL TURN UDP et TCP et conserve les serveurs STUN comme chemin direct de secours ; la Secret Key et les identifiants temporaires Premium ne sont pas requis.
- Metered Open Relay reste une solution de repli facultative lorsque les identifiants ExpressTURN ne sont pas configurés.
- Les identifiants ExpressTURN restent dans les variables d'environnement Render et sont servis via une route authentifiée avec `Cache-Control: no-store`. Ils sont nécessaires au navigateur et doivent donc être considérés comme visibles par les utilisateurs connectés autorisés.
- Ajout de tests de contrat dédiés, d'un guide de configuration Render et d'un libellé réseau plus précis (« configuré » plutôt que « actif ») avant validation d'un candidat ICE relay.
- Les appels réels doivent toujours être validés sur deux appareils et réseaux distincts ; `turn_configured: true` confirme la configuration, pas la réussite d'un candidat relay.

# 2.3.1 — Correction de la signalisation WebRTC

- Correction d’une boucle de notifications en production : les mises à jour fréquentes de `live_call_participants.last_seen_at` ne déclenchent plus d’événements globaux `calls`, tout en conservant les notifications des invitations, entrées, sorties et signaux WebRTC.
- Limitation des battements de présence à une écriture toutes les 10 secondes, largement inférieure au délai de déconnexion des participants.
- Regroupement des notifications de signalisation côté navigateur pour éviter les sondages concurrents lors d’une rafale de candidats ICE.
- Les erreurs JSON du serveur exposent maintenant leur référence de diagnostic dans le panneau d’appel, afin de corréler le navigateur avec les journaux Render sans divulguer de détails internes.

# 2.3.0 — Refonte KALYTRON Learning

- Refonte de l’identité visuelle et de l’expérience responsive : palette prune/ivoire/vermillon/safran/sauge, nouvelle marque, transitions et notifications animées avec respect de `prefers-reduced-motion`.
- Page d’accueil recentrée sur les appels audio/vidéo/partage d’écran, les compétitions académiques et le tutorat rémunéré.
- Les nouveaux comptes Étudiant/Tuteur sont créés sans confirmation e-mail applicative et demeurent en attente jusqu’à la décision du propriétaire ; les routes d’approbation et de refus sont owner-only.
- Le fichier `render.yaml` et `.env.example` utilisent `SUPABASE_REQUIRE_EMAIL_CONFIRMATION=false` ; dans Supabase, `Confirm Email` doit également être désactivé et l’inscription publique activée.
- Catalogue initial réduit à trois parcours : algorithmique et programmation C, mathématiques fondamentales L1, physique — mécanique du point. Les autres cours sont archivés/masqués sans supprimer les historiques, ventes ou inscriptions.
- Reprise ICE automatique renforcée ; le mode actuel reste en maillage WebRTC P2P jusqu’à six personnes. TURN Metered doit être configuré et les appels réels validés sur plusieurs appareils/réseaux. Un SFU est nécessaire pour les salles plus grandes.
- Revenus de tutorat, jetons, séances, compétitions et classements existants conservés ; aucune règle financière nouvelle n’est activée sans validation complémentaire.

# 2.2.5 — Confirmation e-mail obligatoire et récupération de compte

- Confirmation e-mail imposée par défaut lors de l’authentification Supabase, contrôlée sur `email_confirmed_at` / `confirmed_at` avant toute connexion.
- Ajout des pages Mot de passe oublié, Renvoyer la confirmation, Réinitialiser le mot de passe et Sécurité du compte.
- Récupération par lien Supabase avec redirection vers `/reset-password` et mise à jour du mot de passe via l’endpoint Auth `PUT /user` avec un jeton temporaire ; le jeton reste côté navigateur puis est transmis par HTTPS, et n’est jamais journalisé.
- Ajout d’un changement de mot de passe depuis le compte avec vérification du mot de passe actuel, plus prise en charge des anciens comptes locaux.
- Ajout du paramètre `SUPABASE_REQUIRE_EMAIL_CONFIRMATION=true` dans Render et `.env.example`.
- Le message de limitation e-mail de Supabase conserve une consigne de configuration SMTP personnalisée ; aucun secret SMTP n’est stocké dans le dépôt.
- Configuration externe requise : activer Confirm Email / `mailer_autoconfirm=false`, configurer SMTP personnalisé et autoriser `/login` + `/reset-password` dans Supabase URL Configuration.

# 2.2.4 — TURN gratuit Metered Open Relay

# 2.2.0 — Tutorat live collaboratif et connexion multi-appareils

- Ajout du partage d’écran WebRTC dans les séances de tutorat vidéo (bouton réservé au formateur, aux administrateurs et au propriétaire).
- Ajout d’un calque d’annotation synchronisé : stylo libre, surligneur, gomme, ligne, flèche, texte placé sur la présentation, annulation du dernier élément et effacement global.
- Les annotations sont accessibles uniquement aux participants effectivement présents dans l’appel et sont supprimées à la clôture de l’appel ; aucun flux audio/vidéo n’est enregistré.
- Passage à des sessions d’authentification indépendantes par appareil : plusieurs téléphones, tablettes et ordinateurs peuvent utiliser le même compte sans se déconnecter entre eux.
- Durée standard d’inactivité de 30 jours, configurable avec `VAGABOND_SESSION_TTL_DAYS` (entre 1 et 90 jours).
- Migration automatique des anciennes sessions à usage unique vers `auth_sessions`, sans supprimer les comptes ni les données métier.
- Les données validées et enregistrées dans PostgreSQL sont communes à tous les appareils ; les brouillons non enregistrés, le stockage local du navigateur et les fichiers conservés dans le `/tmp` éphémère de Render ne sont pas garantis synchronisés/durables.

# Mise à jour — KALYTRON INFO BF et Web Push

- Ajout d’un fil d’actualités centré sur le Burkina Faso (LeFaso.net, Burkina24, Sidwaya, AIB et Editions Le Pays).
- Les flux sont récupérés en parallèle, filtrés par domaine, dédupliqués et triés par date de publication.
- Ajout d’un bandeau défilant « KALYTRON INFO BF » et renommage du carrousel « Actualités du Burkina Faso ».
- La route de configuration Web Push indique désormais les variables VAPID manquantes sans exposer la clé privée.
- La page Notifications donne le nom exact des variables Render à configurer.

## Correctif de gouvernance — MFA facultative et tuteurs de confiance (22 octobre 2026)
- La double authentification du propriétaire est désactivée par défaut et facultative. Tant qu’elle est désactivée, les routes du propriétaire restent accessibles normalement; si elle est activée par le propriétaire, le contrôle MFA à la connexion et la revalidation des opérations sensibles continuent de s’appliquer.
- Le centre de commandement inclut `/owner/trusted-tutors`, réservé au propriétaire, pour accorder/révoquer un statut de confiance avec motif et journal d’activité.
- Seuls les comptes tuteur approuvés avec un profil de tuteur approuvé sont éligibles. Le statut dispense de la revue manuelle ordinaire des nouvelles soumissions de cours uniquement, après contrôle technique des leçons, fichiers et médias attachés.
- Les frais de soumission, le contrôle du portefeuille, les restrictions de compte, les droits d’accès, la sécurité, les paiements, les documents privés et les signalements ne sont pas exemptés. Les cours déjà en attente ne sont pas publiés rétroactivement.
- Tests ciblés des contrats MFA/confiance, chiffrement TOTP et de secours exécutés; compilation Python et syntaxe Jinja vérifiées. Tests d’intégration en direct sur Render non exécutés dans l’environnement de préparation.

# Mise à niveau propriétaire — sécurité et pilotage (cumulative 1.6.1)

- Centre de pilotage `/owner/operations` : compteurs, événements du grand livre, périodes 7/30/90/365 jours, exports CSV du grand livre et du journal, diagnostics de stockage et de sauvegarde.
- Sécurité propriétaire `/owner/security` : MFA/TOTP, graines chiffrées, codes de secours à usage unique, validation du mot de passe et du code propriétaire pour l'enrôlement initial, verrouillage MFA persistant après cinq erreurs.
- MFA rendu obligatoire avant d'ouvrir les autres modules privilégiés; les actions de modification et les vues sensibles sont revalidées après dix minutes.
- Commandes d'urgence `/owner/system-control` : page 503 pour les utilisateurs ordinaires en mode maintenance et interrupteur de commerce général.
- Audits des opérations privilégiées conservés; codes MFA et codes de secours exclus des journaux. Migrations additives des champs sécurité pour les bases déjà créées.
- Dépendance `cryptography` ajoutée pour chiffrer les graines TOTP et la charge de codes de secours temporairement affichée. `VAGABOND_SECRET_KEY` doit être explicitement stable et ne doit pas être régénérée après activation du MFA.
- Guide de mise en route : `GUIDE_PRIORITES_PROPRIETAIRE.md`. Limite : tests isolés et statiques seulement, pas de test d'intégration Flask/Render dans l'environnement de préparation.

# 1.6.1 — Présentation des profils tuteurs et devoirs

- Refonte des cartes de l’annuaire tuteur et de la console de revue : bios et qualifications longues restent dans leur conteneur, avec affichage dépliable.
- Refonte visuelle des cartes de devoirs, des échéances, des notes et du tableau de gestion, avec comportement mobile.
- Fichiers de devoir/copie en tuile lisible, nom de fichier enveloppé, consignes avec aperçu et affichage complet.
- Styles de contraste mode sombre et cache CSS actualisé.
- Vérifications statiques des gabarits et de l’interface ; intégration réelle à tester sur Render.

# 1.6.0 — Fiabilisation globale et contrôles de production

- Expiration des sessions après 5 minutes d’inactivité, cohérente entre le serveur et le compte à rebours du navigateur ; une seule session active par compte est conservée.
- Limitation des tentatives de connexion après 5 échecs sur une fenêtre de 15 minutes ; les clés de restriction sont hachées et ne stockent ni identifiant brut ni adresse IP brute.
- Inscription Étudiant/Tuteur en statut « en attente » jusqu’à validation par le propriétaire ou un administrateur autorisé. Les demandeurs peuvent vérifier l’état avec identifiant + mot de passe, sans créer une session, et reçoivent une notification de décision.
- Le contrôleur de fin de séance ne recherche que les créneaux échus, et un endpoint de maintenance privé optionnel permet à un ordonnanceur externe de rattraper les échéances après sommeil de Render.
- Diagnostic propriétaire sur la durabilité des fichiers et la configuration de rattrapage ; le contrôle de santé ne révèle pas les chemins locaux ni les secrets.
- Limites de requête différenciées par fonctionnalité : 16 Mo par défaut, 55 Mo pour les chats/médias compatibles vidéo, 155 Mo pour les médias et ressources de cours. Les plafonds restent bornés par `VAGABOND_MAX_CONTENT_LENGTH_MB` (160 Mo par défaut), et l’erreur 413 indique la limite effective de la route.
- Contrôle de santé Render pointé vers `/health` afin de vérifier l’accès à la base et l’état du stockage, pas seulement le rendu de la page d’accueil.
- Actualisation toutes les 5 secondes des consoles de surveillance de gestion sans rechargement complet.
- Limite connue : Render Free ne conserve pas les fichiers sous `/tmp`. Une couche de stockage durable (disque persistant ou stockage objet) et la configuration PostgreSQL/ordonnanceur doivent être mises en place et validées en production ; elles ne peuvent pas être créées par l’archive seule.

# 1.5.9 — Fin automatique, annulation et décisions immédiates du propriétaire

- Annulation à tous les stades ouverts : restitution intégrale de la caisse non réglée (portefeuille ou caisse du programme actif), clôture du salon/appels, réouverture éventuelle de la demande au marché, notifications aux deux participants et audit.
- Les quatre décisions propriétaire (paiement partiel, paiement complet, remboursement, annulation intégrale) sont disponibles dès qu’une séance est ouverte. Les paiements anticipés ou sans questionnaires complets sont encadrés par une dérogation explicite ; les exceptions restent journalisées.
- Fin automatique de la séance à l’expiration du créneau : changement d’état vers les questionnaires, fermeture des appels, génération du rapport préliminaire, notifications et libération des ressources pédagogiques.
- Worker local au processus web + vérification déclenchée par les requêtes. Les modifications sont idempotentes ; le dossier est verrouillé pendant le règlement afin d’éviter une double distribution de jetons en cas de requêtes concurrentes.
- Retrait du bouton « Je termine » élève/tuteur et correction de la boucle de rechargement après l’heure de fin.
- **Vérifications réalisées dans l’environnement de préparation :** compilation Python et tests unitaires hors intégration réussis. Les tests Flask ne peuvent pas être importés dans cet environnement car le paquet Flask n’y est pas installé. L’application n’a pas été déployée sur Render.

---

# 1.5.8 — Notifications cohérentes et navigation fluide (version de travail)

- **Aucune navigation forcée sur les événements live** : les changements remontent un bandeau discret ; l’utilisateur conserve sa position et peut actualiser à sa convenance. En cas de formulaire modifié, une confirmation explicite prévient la perte des changements.
- **Centre de notifications harmonisé** : catégories visuelles distinctes pour annonces officielles, Bot Campus, actions de gestion, suivi pédagogique et utilisateurs, avec contrastes adaptés au mode sombre.
- **Annonces sans double déclenchement** : suppression du script présent à tort dans le bloc `<title>`, déduplication par identifiant/contenu et file d’affichage pour les annonces reçues en rafale.
- **Historique incrémental des notifications** : l’API `/api/unread-counts` peut retourner les notifications postérieures à un curseur (20 éléments maximum par lot), et le client traite les événements dans l’ordre plutôt que d’ignorer toutes les notifications sauf la dernière.
- **Notifications natives sans doublon** : les toasts sont gérés par la page et les alertes OS par le service worker uniquement. Le service worker supprime l’alerte système lorsqu’une fenêtre de Campus Numérique est déjà visible.
- **Actualisation propriétaire toutes les 5 secondes** : la file de priorité du centre de gestion et la console de commandement se synchronisent périodiquement sans recharger toute la page ; les appels AJAX sont protégés contre les chevauchements.
- **Vérifications** : compilation Python, analyse des gabarits Jinja (avec enregistrement du filtre applicatif personnalisé `fromjson`), et analyse syntaxique Node.js des scripts touchés. Les tests d’intégration ne peuvent pas être rejoués ici, Flask n’étant pas installé et le dépôt de dépendances inaccessible depuis l’environnement.

---

# 1.5.7 — Suivi pédagogique structuré et règlement partiel contrôlé (version de travail)

- **Évaluations et devoirs structurés** : le parseur de préparation accepte les QCM/choix multiples, le glisser-déposer par réorganisation et les réponses courtes. Les anciens formats restent interprétables. Les évaluations sont interactives ; le dépôt d’un fichier est réservé aux devoirs.
- **Devoir PDF/image de bout en bout** : le tuteur peut publier un devoir composé uniquement d’un PDF ou d’une image sans fausse conversion en QCM. Il reste enregistré dans le bon emplacement `homework` et dans le bon numéro de devoir, pour que la préparation, le contrôle pédagogique et le calcul de paiement l’évaluent correctement. L’élève peut rendre sa copie en PDF/image ; le tuteur dispose de champs dédiés pour la note sur 100 et les explications. Une copie envoyée mais non corrigée ne compte pas comme une correction terminée. Les fichiers sont privés, soumis à validation du type, de la signature et à une limite de 12 Mo.
- **Journal remplacé par une confirmation simple** : les nouvelles séances demandent des réponses oui/non par boutons, via deux formulaires confidentiels indépendants. Le tuteur et l’élève répondent aux questions correspondant à leur rôle, sans voir les réponses de l’autre. Le propriétaire reçoit dans le rapport privé les deux séries de réponses et les éventuelles contradictions. Les anciens dossiers gardent leur workflow historique.
- **Bot Campus de recommandation de règlement** : barème transparent avec poids des devoirs à 60 % par défaut (réglable de 10 à 90 % dans Gestion commerciale). Le reste du score est divisé entre le mini-cours, les évaluations, les confirmations et les critères opérationnels/complémentaires. Si l’unique devoir requis n’a pas été fourni, mais tous les autres groupes sont remplis, 40 % de la caisse est recommandé : 4 jetons bruts sur 10 au tuteur et 6 rendus à l’élève. Si l’élève ne remet pas sa copie, cela ne sanctionne pas à soi seul le tuteur ; une copie remise doit en revanche être notée et expliquée.
- **Paiement partiel sur décision du propriétaire** : la recommandation n’entraîne jamais de transfert automatique. Après validation explicite par le propriétaire, le serveur recalcule le montant, applique les commissions, crédite le net du tuteur et retourne la fraction non gagnée à la caisse du programme mensuel actif de l’élève ou, à défaut, à son portefeuille. Le système empêche le double règlement, conserve les montants brut/net/remboursé, écrit les mouvements au grand livre et au journal, et notifie le tuteur comme l’élève. Les gels de portefeuille et de transaction restent applicables.
- **Console propriétaire high-tech** : style commandement sombre avec accents néon, présentation compacte des décisions et détails de rapport réservés au propriétaire. Notifications de Bot Campus, propriétaire et utilisateurs distinguées visuellement ; les annonces disposent d’une fenêtre d’affichage en plus de la notification.
- **Migrations additives** : champs pour pièces jointes et notes, workflow de questionnaire, montants de règlement, proportion payée/remboursée et table des réponses oui/non. Les insertions de séances nouvelles déclarent explicitement le nouveau workflow ; les dossiers existants ne sont pas supposés avoir répondu aux nouveaux questionnaires.
- **Contrôles effectués dans l’environnement de préparation** : `py_compile` réussi ; 95 gabarits Jinja analysés sans erreur ; 43 tests automatisés hors ligne réussis, couvrant le connecteur PostgreSQL, les parcours existants et les nouveaux cas de formats, paiements et inserts.
- **Limite** : les tests d’intégration Flask et la connexion à PostgreSQL de Render n’ont pas été exécutés, car Flask n’était pas installé et l’accès au dépôt de dépendances était indisponible dans cet environnement. `requirements.txt` conserve la dépendance Flask ; un test d’intégration après déploiement reste nécessaire. Cette archive n’a pas été poussée vers GitHub ni déployée sur Render.

---

# 1.5.6 — Critères de séance configurés par l’élève et règlement manuel du propriétaire (version de travail)

- Ajout de critères contractuels par séance : nombre d’évaluations, nombre de devoirs, seuil de présence technique et critères complémentaires en texte libre. Les valeurs sont propagées du formulaire de demande vers la séance issue du marché, de l’offre directe ou du programme mensuel.
- Le contrôle avant START et le rapport de fin de séance s’appuient sur les quantités choisies pour la séance, au lieu d’exiger toujours deux évaluations et un devoir. Les critères en texte libre requièrent explicitement une vérification du propriétaire.
- Dans Gestion commerciale, les actions « Payer le tuteur » et « Rembourser l’élève » sont disponibles pour les séances terminées en attente de règlement ou en litige, même si les critères ou confirmations ne sont pas complets. Une dérogation de paiement impose une case de confirmation explicite et un motif renforcé, et chaque décision est auditée. Les gels de portefeuille et de transaction ne sont pas contournés.
- Les notifications de réservation affichent les exigences propres à la séance, et non des valeurs pédagogiques codées en dur.
- Vérifications locales : compilation Python, analyse Jinja de 95 gabarits, contrôle de 916 requêtes SQL littérales et test isolé du calcul de conformité avec un exemple de 3 h, 1 évaluation et 1 devoir.
- Limite : les tests d’intégration Flask et la connexion à la base PostgreSQL de Render n’ont pas pu être exécutés dans l’environnement de préparation ; un test en ligne reste requis.

---

# 1.5.4 — Supervision professionnelle visible des appels en direct (version de travail)

- Nouvelle console propriétaire de supervision en direct : liste actualisée des appels audio/vidéo actifs, mosaïque multi-appels jusqu’à trois fenêtres, mise au premier plan, retrait indépendant et journal opérationnel de métadonnées.
- Le propriétaire rejoint explicitement un appel en mode réception seule. Le motif de supervision est requis, la présence du propriétaire apparaît aux participants, une notification est envoyée et chaque début/fin de supervision est journalisé. Aucun flux audio/vidéo n’est enregistré.
- Les participants voient le statut « Supervision visible » dans le roster et le texte des appels précise qu’un responsable peut rejoindre explicitement un appel. La page de supervision n’affiche pas le contenu des messages privés ; les contenus signalés restent accessibles dans les outils de modération dédiés.
- Ajout d’un contrôle serveur à trois appels supervisés simultanément maximum pour préserver le débit et les ressources ; le propriétaire peut ajouter une autre fenêtre ou quitter une surveillance sans raccrocher l’appel d’origine.
- Les appels se terminent toujours si aucun participant normal ne reste connecté : la présence du seul superviseur ne maintient pas artificiellement la session active.
- Ajout de tests hors ligne dédiés au journal de supervision, à l’exclusion du superviseur du comptage des participants actifs et à la divulgation de la politique de supervision.
- Vérifications disponibles : compilation Python ; analyse Jinja de tous les gabarits ; syntaxe JavaScript de la mosaïque ; tests hors ligne ciblés et régression de l’adaptateur de base de données.
- Limite : la connexion WebRTC entre plusieurs vrais navigateurs n’a pas pu être testée dans cet environnement ; après publication, tester sur deux comptes et vérifier que la notification et le badge de supervision s’affichent. Certains réseaux peuvent exiger un serveur TURN.

---

# 1.5.3 — Stabilisation des sessions, commerce et gouvernance propriétaire (version de travail)

- Renforcement du centre de commandement propriétaire : tableau de gouvernance pour suspendre/réactiver un compte, geler/dégeler son portefeuille et archiver/restaurer un compte avec motif obligatoire et journal d’audit. L’archivage est réversible et conserve les références comptables ; aucune suppression physique ne détruit les historiques de transactions.
- Ajout du gel temporaire de paiements entrants, de retraits et de sessions de tutorat, avec motif, responsable, dates de blocage/libération et journalisation. Les contrôles serveur empêchent le traitement de certaines opérations tant que le gel est actif.
- Ajout de contrôles de solde côté serveur pour les principaux parcours de dépense lorsque le portefeuille est gelé. Les remboursements entrants ne sont pas empêchés par le gel.
- Ajout d’un diagnostic propriétaire en lecture seule couvrant les structures principales des sessions, des rapports pédagogiques, des évaluations/devoirs, des programmes mensuels, du marché du tutorat, des paiements, des retraits, du grand livre, des salons privés et des appels.
- Ajout d’une page d’erreur 500 avec référence de support non sensible ; le traceback complet reste uniquement dans les journaux serveur pour permettre de diagnostiquer sans exposer de détails techniques aux utilisateurs.
- Ajout d’un assistant de navigation contextuel selon le rôle pour guider les utilisateurs vers les fonctions pertinentes.
- Vérifications locales : compilation Python ; 26 tests hors ligne couvrant l’adaptateur SQL, la gouvernance, les contrôles de schéma, le marché et les programmes de tutorat ; 94 gabarits HTML/Jinja analysés sans erreur ; tous les SQL du diagnostic exécutés sur un schéma SQLite de test après simulation des migrations additives.
- Limite importante : les tests d’intégration Flask n’ont pas été exécutés, car Flask n’est pas installé dans l’environnement de préparation. La cause précise du message HTTP 500 sur « Sessions » et « Commercial » n’est pas encore confirmée sans le traceback des journaux Render ; utiliser « Diagnostic système » après déploiement, puis relever l’erreur correspondante dans les logs si un écran échoue encore.

---

# 1.5.2 — Marché du tutorat, offres étudiantes et sessions payantes (version de travail)

- Correction du contact direct depuis l’annuaire des tuteurs et les offres : les élèves peuvent ouvrir la conversation privée avec le tuteur choisi. Les tuteurs peuvent également contacter l’élève qui a publié une demande.
- Nouveau marché des demandes de tutorat : un élève publie sa matière, son objectif, son format souhaité, sa durée, son budget indicatif et ses disponibilités ; les tuteurs vérifiés peuvent candidater avec leur tarif, leur durée, leur format et une proposition d’horaire.
- Le choix final appartient à l’élève. Les candidatures d’un même tuteur à une même demande sont uniques ; les contrôles serveur vérifient le format et le budget indiqué.
- Réservation commerciale et séquestre de jetons lors du choix : débit conditionnel du solde, création d’une séance liée à la demande et notification des parties. Le tuteur doit accepter avant le démarrage de la séance.
- En cas de refus par le tuteur ou d’annulation autorisée, les jetons sont remboursés et la demande est rouverte afin que l’élève puisse choisir une autre candidature sans recommencer sa demande.
- Les offres tutorales affichent les tarifs, la durée, le mode de séance (audio, vidéo, salon privé ou combinaison) et les disponibilités. Les appels audio/vidéo existants peuvent être utilisés dans une séance synchronisée ; ils ne sont pas enregistrés par l’application et l’historique conserve uniquement des métadonnées et durées.
- Les salons privés sont associés à une séance commerciale payante qui inclut le salon. Seul le tuteur lié à la séance peut créer le salon et l’élève correspondant est invité automatiquement. Les anciens salons actifs non liés à une séance payante sont fermés au cours du nettoyage ; aucune nouvelle salle gratuite n’est créée par le flux de tutorat.
- Les demandes étudiantes détaillées sont visibles dans le marché par les tuteurs dont le profil commercial et les documents requis sont validés. Les utilisateurs non vérifiés ne peuvent pas candidater. Le mode commercial reste désactivé par défaut et se contrôle depuis la gestion commerciale du propriétaire.
- Vérifications locales : `py_compile` sur les modules Python concernés ; 11 tests hors ligne du connecteur PostgreSQL réussis ; 3 tests SQL hors ligne du cycle candidature/réservation/remboursement réussis ; 90 gabarits HTML/Jinja analysés sans erreur.
- Limite : l’application complète n’a pas été exécutée dans ce conteneur car Flask n’y est pas installé ; les tests d’intégration sur PostgreSQL Render, ainsi que les appels synchrones entre plusieurs navigateurs, restent à confirmer après déploiement.

---

# 1.5.1 — Centre de commandement propriétaire (version de travail)

- Refonte de l’arrivée propriétaire : `/admin` redirige vers un centre de commandement séparé ; les outils de gestion détaillés restent accessibles depuis `/owner/advanced-console`.
- Nouveau tableau de bord opérationnel avec priorités en direct, indicateurs de comptes, paiements, médias, appels actifs et liens regroupés par domaines métier.
- Nouvelle navigation propriétaire organisée en sections : commandement, finances, pédagogie, confiance/modération, bots et communauté.
- Ajout d’un radar fixe « RADAR CAMPUS » sur les pages du propriétaire, actualisé toutes les cinq secondes, réductible et adapté aux petits écrans.
- Le radar expose seulement des métadonnées opérationnelles (compteurs, zone agrégée et événements résumés). Il ne retourne ni contenu des messages privés, ni adresses IP, ni détails sensibles, ni flux audio/vidéo.
- Ajout d’un journal d’événements propriétaire et de compteurs pour appels actifs / utilisateurs présents / actions en attente, avec indication claire que ce n’est pas un flux de caméra.
- La file des actions prioritaires conserve les liens vers les écrans de gestion détaillés et évite de perdre l’accès aux formulaires complets.
- Vérifications effectuées : compilation Python, analyse Jinja des 89 gabarits, contrôle des 195 références `url_for`, syntaxe JavaScript du centre et du radar avec Node.js, et 11 tests hors ligne du connecteur PostgreSQL.
- Limite : les tests d’intégration Flask n’ont pas été exécutés dans l’environnement de préparation car Flask n’y est pas installé ; l’affichage réel sur Render et l’utilisation simultanée du radar restent à confirmer après déploiement.

---

# 1.5.1 — Appels audio/vidéo en direct sans enregistrement (version de travail)

- Ajout des appels audio et vidéo WebRTC dans le chat général, les conversations individuelles, les espaces de travail actifs et les séances de tutorat pendant leur créneau en direct.
- Interface d’invitation par participants : chaque invité choisit « Participer » ou « Remettre à plus tard » ; les invitations expirent après 10 minutes sans réponse. Maximum de 6 personnes par appel pour limiter la charge de connexions pair-à-pair.
- Chronométrage serveur : heure de début, heure de fin, durée globale et durée de présence de chaque participant, avec historique privé pour les participants de l’espace concerné.
- Les flux audio/vidéo passent directement entre navigateurs avec WebRTC et ne sont ni envoyés comme fichiers ni enregistrés par l’application. Seuls les signaux techniques nécessaires à la connexion (SDP/ICE) sont temporairement inscrits en base, puis supprimés en fin d’appel ou par le nettoyeur des appels abandonnés. Les métadonnées d’historique restent disponibles.
- Ajout d’un contrôle périodique des appels abandonnés : fermeture des invitations sans réponse après 10 minutes, détection des participants inactifs depuis 5 minutes, purge des signaux temporaires d’appels terminés.
- Correction de l’en-tête `Permissions-Policy` pour autoriser caméra et microphone dans le site lui-même ; le navigateur demande toujours une autorisation explicite.
- Renforcement des contrôles d’accès aux appels : seuls les membres approuvés et habilités dans le contexte peuvent être invités ; une personne ne peut pas participer à plusieurs appels actifs en même temps ; les signaux sont limités aux participants de l’appel.
- Vérifications : compilation Python, 88 gabarits Jinja, 192 références de routes sans référence manquante, syntaxe JavaScript avec Node, 11 tests hors ligne du connecteur PostgreSQL, scénario SQLite de création/fin d’appel et suppression des signaux temporaires.
- Limites de test : les tests Flask intégrés et l’appel réel entre deux appareils n’ont pas pu être exécutés dans l’environnement de préparation. L’ICE utilise des serveurs STUN publics ; certains réseaux stricts peuvent nécessiter un serveur TURN pour établir une connexion fiable.

---

# 1.5.1 — Rétention automatique configurable des chats (version de travail)
- Ajout d’un nettoyage serveur périodique des pièces jointes des chats : délai initial de 15 minutes, réglable depuis Paramètres de Bot Campus.
- Le nettoyage cible uniquement les médias associés aux messages de chat général, conversations individuelles, groupes, espaces de travail et chats de séances de tutorat ; les médias des salons, enregistrements et journaux pédagogiques indépendants restent préservés.
- Les images et vidéos de cours, ressources pédagogiques, documents de groupe/espace de travail, comptes, inscriptions, progression, résultats, paiements, notifications, journal d’activité et autres données système ne sont pas visés par la rétention de chat.
- Ajout d’une politique distincte de conservation des messages écrits, activée par défaut avec une durée initiale de 30 jours, réglable de 1 à 3650 jours.
- Ajout d’un bouton propriétaire « Exécuter le nettoyage selon les paramètres », de compteurs d’éléments candidats et de traces Bot Campus.
- Un contrôleur d’arrière-plan vérifie environ toutes les 60 secondes, avec bail partagé dans la base pour éviter l’exécution simultanée par plusieurs travailleurs Gunicorn ; le contrôle avant requête sert de secours.
- Limite d’hébergement : lorsque l’instance Render est en veille, le contrôleur s’arrête et reprend au réveil ; le délai ne peut pas être garanti à la seconde près pendant la veille.
- Contrôles : compilation Python, 11 tests du connecteur PostgreSQL, 2 tests isolés de rétention, analyse des gabarits Jinja avec filtre applicatif. Les tests d’intégration Flask et une connexion réelle à PostgreSQL Render restent à exécuter après déploiement.

## Correctif cumulatif — aperçu et téléchargement des médias (2026-10-21)

- Cause identifiée : le contrôle d’authentification impose `tab_session` sur les routes protégées, mais les URL d’images/vidéos dans les chats n’incluaient pas ce marqueur. Le navigateur recevait donc une redirection vers la connexion au lieu des octets du média, ce qui empêchait l’aperçu avant certification comme la lecture après certification.
- Ajout d’assistants d’URL pour les médias du chat et des séances de tutorat. Les aperçus, images, vidéos, ouvertures dans un nouvel onglet et liens de téléchargement transmettent désormais le marqueur de l’onglet authentifié.
- Ajout d’un mode `download=1` aux routes médias protégées. Le mode normal envoie le fichier en lecture intégrée avec prise en charge des requêtes conditionnelles/ranges ; le mode téléchargement renvoie `Content-Disposition: attachment` avec le nom original.
- Ajout de commandes visibles « Ouvrir le média » et « Télécharger l’original » dans la file de certification du propriétaire, et « Télécharger le média » dans le chat général, les messages privés, les groupes, les espaces de travail et les salons de séance.
- Le lecteur de prévisualisation de la file du propriétaire affiche des contrôles natifs et prend en charge la lecture intégrée sur navigateur mobile ; les boutons d’ouverture/téléchargement restent disponibles si le codec vidéo n’est pas pris en charge.
- Ajout de tests d’intégration pour vérifier les URL marquées par onglet, le chargement inline, le téléchargement et les commandes de la page de certification.
- Vérifications effectuées : compilation Python réussie ; 86 gabarits Jinja analysés sans erreur ; syntaxe JavaScript des quatre blocs inline concernés vérifiée avec Node.js ; 11 tests hors ligne du connecteur PostgreSQL réussis. Les tests d’intégration Flask n’ont pas pu être exécutés ici, car Flask n’est pas installé dans l’environnement de préparation.

## Correctif Bot Campus — certification des médias et paramètres propriétaire (2026-10-21)

- Ajout d’un accès direct « Certifier les médias » et « Paramètres Bot » depuis le chat général, la console et la navigation du propriétaire.
- Les médias en attente dans le chat général affichent un lien direct vers leur dossier de vérification ; la file prioritaire du propriétaire compte les médias partagés et ceux des séances.
- Nouvelle page propriétaire `/owner/bot-settings` pour gérer les alertes, la priorité des médias, les signalements heuristiques de messages, les notifications aux auteurs et le contrôle technique automatique des médias du chat général.
- La validation automatique est désactivée par défaut. Si elle est activée, elle vérifie la présence du fichier, la taille et la signature binaire déclarée, ainsi que quelques motifs de prudence dans le texte lié. Elle ne fait aucune analyse sémantique des images/vidéos ; les contrôles qui échouent restent en attente d’un examen humain. Les salons de tutorat, messages privés, groupes et ressources de cours restent exclus de cette automatisation.
- Ajout d’un journal explicite des actions automatiques de Bot Campus, avec un acteur système plutôt qu’un faux utilisateur propriétaire.
- Ajout de tests d’intégration pour l’accès du propriétaire à la page de certification/paramètres, la priorité des médias et la restriction de la page aux propriétaires.
- Vérifications statiques : compilation Python, analyse Jinja des gabarits et syntaxe des scripts. Les tests Flask et PostgreSQL en conditions réelles restent à exécuter après déploiement ; Flask n’est pas installé dans l’environnement de préparation et le réseau d’installation des dépendances est indisponible.

---

## Journal des versions — Campus Numérique

## Correctif 1.5.1 — Chat individuel sur PostgreSQL (2026-10-21)

- Correction de l’erreur HTTP 500 sur `/messages` : PostgreSQL n’autorise pas l’utilisation d’un alias de colonne (`last_at`) à l’intérieur d’une expression `COALESCE` dans le `ORDER BY` du même niveau de requête.
- Le tri des conversations privées et de groupes est maintenant effectué à partir d’une table dérivée, où `last_at` est une colonne disponible ; le tri des groupes utilise le nom exposé par cette table dérivée.
- Ajout d’un test de régression statique pour les deux requêtes et exécution directe de ces requêtes sur une base SQLite de test avec des exemples de message privé et de groupe.
- Vérifications : compilation Python réussie, 11 tests hors ligne du connecteur réussis, requêtes privées/groupes exécutées sur SQLite avec résultats attendus. Le test PostgreSQL réel et l’intégration Flask complète restent à confirmer après déploiement, car l’environnement de préparation ne dispose pas des dépendances Flask ni d’un accès réseau pour les installer.

---

## 1.5.1 — Sécurité, duels live, paiements et connecteur PostgreSQL (2026-10-21)

### Base de données PostgreSQL via `DATABASE_URL`
- L’application utilise PostgreSQL via `psycopg` 3 lorsque `DATABASE_URL` existe ; SQLite reste disponible pour le développement local sans cette variable.
- Ajout de la couche de compatibilité `database.py` pour les schémas, requêtes et identifiants auto-générés existants.
- Ajout de `psycopg[binary]` à `requirements.txt`. Aucune nouvelle variable Render n’est nécessaire si `DATABASE_URL` est déjà configurée.
- Ajout d’un contrôle `/health` qui indique le moteur de base actif.
- Les données du vieux fichier SQLite ne sont pas automatiquement migrées. Recréer le propriétaire et les comptes de test sur la base PostgreSQL neuve.
- Les fichiers dans `/tmp` restent éphémères même lorsque les tables PostgreSQL sont persistantes.
- Tests hors ligne de l’adaptateur : 10 réussis ; compilation Python et analyse de 85 gabarits Jinja réussies. Test PostgreSQL réel et tests Flask complets à effectuer après déploiement, car le serveur et les dépendances ne sont pas accessibles depuis l’environnement de préparation.

### Paiements, compétitions et sessions conservés
- Cette archive garde les correctifs précédents : Service Worker sans redirection, sessions de 30 minutes et une session active par compte, refus des demandes de paiement sans preuve, salons privés de duels/compétitions et classement par note puis vitesse.

---


## 1.5.1 — Sessions renforcées, notifications bot et priorités en direct (2026-10-21)

### Correctif d’authentification — en cours de test (2026-10-21)
- Durée d’inactivité réglée à 30 minutes, avec compte à rebours navigateur et vérification autoritaire côté serveur.
- Nouvelle colonne `login_sessions.last_activity_at` ajoutée avec migration automatique des bases SQLite déjà existantes.
- Une seconde connexion avec un identifiant déjà actif sur un autre appareil/navigateur est refusée sans remplacer ni déconnecter la première session. Après déconnexion sur le premier appareil, ou après 30 minutes d’inactivité, une nouvelle connexion est possible.
- Une nouvelle session ne peut pas remplacer une session active par une simple connexion concurrente ; la vérification est atomique via `BEGIN IMMEDIATE` SQLite.
- Si l’identifiant est déjà utilisé lors de l’inscription, le message demande de choisir un autre identifiant, sans inciter à se connecter. Les identifiants distincts peuvent toujours s’inscrire depuis le même appareil, et la page de suivi reste accessible avec l’identifiant de la demande.
- Tests automatiques actualisés pour la session unique, l’expiration à 30 minutes et les identifiants d’inscription. Les tests Flask d’intégration restent à exécuter dans un environnement disposant de Flask ; le réseau de préparation ne permet pas d’installer cette dépendance.

### Correctif de test — Service Worker (2026-10-21)
- Exclusion de `/sw.js` du contrôle du marqueur d’onglet : le navigateur télécharge ce script séparément et ne transmet pas le jeton propre à l’onglet.
- Ajout d’un test de non-redirection vers la connexion lorsque le navigateur possède déjà une session authentifiée.
- Renforcement du contrôle d’accès par onglet : seuls les clics ordinaires dans l’onglet courant transmettent son marqueur. Les clics modifiés, téléchargements, formulaires externes et liens ouverts dans un nouvel onglet ne récupèrent plus ce marqueur.
- Les redirections internes après un formulaire conservent le marqueur de l’onglet, afin que les actions classiques continuent de fonctionner dans leur onglet après la réponse du serveur.
- Correctif d’authentification : une connexion depuis un autre appareil/navigateur est refusée lorsque le compte possède une session active ; la première session reste intacte. La session serveur expire après 30 minutes d’inactivité et l’activité réelle est horodatée côté serveur. Les pages authentifiées restent désactivées du cache navigateur.
- Détection complémentaire des marqueurs de session clonés entre onglets lorsque `BroadcastChannel` est disponible. Cette mesure renforce le contrôle d’onglet sans prétendre remplacer la session unique imposée côté serveur.
- La file prioritaire du propriétaire expose les demandes d’accès aux cours, et le centre de surveillance en direct affiche leur nombre. La console et la surveillance suspendent leurs interrogations périodiques lorsque l’onglet est en arrière-plan, puis actualisent au retour.
- Le Bot Campus notifie l’étudiant et le propriétaire lors d’une demande d’accès ; le résultat de la décision est notifié à l’étudiant sous une signature cohérente de bot.
- Le tableau de bord de gestion présente également un accès direct et permanent aux demandes d’accès aux cours.
- Simplification des messages utilisateur lors de l’indisponibilité du compte propriétaire : les noms de variables de déploiement ne sont plus affichés à l’utilisateur final.
- Tests statiques ciblés ajoutés pour le maintien du marqueur après redirection, les notifications de demande d’accès et la mesure des demandes en attente.
- Contrôles statiques réalisés : compilation Python réussie, analyse Jinja des 83 gabarits réussie et analyse syntaxique JavaScript des 7 blocs modifiés réussie avec Node.js. Les tests Flask d’intégration n’ont pas pu s’exécuter dans l’environnement de préparation car Flask n’y est pas installé ; ils restent à lancer dans l’environnement de déploiement ou un environnement disposant des dépendances.

## 1.5.0 — Séances de tutorat temporisées et verrouillage pédagogique (2026-10-21)
- Le démarrage d’une séance crée côté serveur l’heure de début, la fin calculée selon la durée réservée et l’expiration des ressources de l’élève 72 heures après la fin du créneau.
- À l’échéance, le serveur retire au tuteur l’accès au salon en direct, ferme l’envoi des messages et des médias, arrête les signaux d’appel WebRTC et rend visibles à l’élève le mini-cours, l’évaluation et le devoir qui ont été préparés.
- Le mini-cours de séance doit comporter des objectifs précis et au moins 120 caractères de contenu ; une entrée de journal par le tuteur et une intervention du tuteur dans le salon sont également requises.
- Un devoir publié doit contenir au moins 10 questions complètes, chacune avec réponse attendue et explication. Une évaluation publiée est requise ; son seuil est réglable par le propriétaire (5 questions par défaut). Les seuils sont configurables dans Gestion commerciale, avec plancher de 10 questions pour le devoir.
- Le paiement automatique reste bloqué tant que les exigences pédagogiques ne sont pas satisfaites, même lorsque les deux parties répondent Oui. Le dossier est alors mis en litige et le propriétaire ne peut pas forcer le paiement tant que les conditions sont manquantes ; le remboursement reste possible.
- Les élèves et tuteurs doivent déclarer la fin de séance et confirmer Oui/Non. Le campus les redirige vers une confirmation sans réponse avant de permettre la navigation interne. Une réponse contradictoire laisse les jetons en caisse jusqu’à décision ; les confirmations et décisions sont consignées dans le journal.
- Ajout de journalisation des cours préparés, des devoirs/évaluations et des soumissions. L’élève peut consulter le corrigé préparé après soumission. Les historiques du salon et les journaux restent conservés pour audit.
- Ajout de la conversation asynchrone du salon (sondage temps réel), d’un contrôle de durée, et d’un appel vocal audio WebRTC entre élève et tuteur pendant le créneau en direct. La voix nécessite HTTPS et peut nécessiter un serveur TURN selon les réseaux ; aucun TURN géré n’est inclus.
- Le délai de session unique est maintenant une expiration après cinq minutes d’inactivité, afin de permettre les séances de plusieurs heures. Dans un salon de tutorat en direct, la présence est prolongée jusqu’à la fin de la durée programmée ; un second appareil connecté remplace toujours l’ancienne session du compte.
- La gestion du propriétaire affiche aussi les séances en cours et les exigences manquantes avant toute décision de paiement.
- Tests ciblés ajoutés pour la barrière pédagogique et l’analyse des questions. Les tests d’intégration ne sont pas exécutables dans l’environnement de préparation, car Flask n’y est pas installé et le réseau ne permet pas d’obtenir les dépendances.

## Version 1.4.0 — Salons de tutorat, médias et journal exportable (2026-10-21)

- Ajout d’un salon privé propre à chaque séance de tutorat payante. Élève et tuteur peuvent échanger des messages, joindre des photos d’exercices et des vidéos courtes pendant les statuts de séance compatibles.
- Ajout d’un examen a posteriori par le propriétaire des pièces jointes de séance. Les médias ne sont pas bloqués pendant le travail ; une certification affiche un motif/label du propriétaire et un refus masque le média aux autres participants tout en préservant la trace de contrôle.
- Ajout d’un export CSV du journal pédagogique et du fil d’échanges, avec horodatages, sujet, activités, acquis, devoirs, prochaines étapes et références de pièces jointes.
- Les entrées du journal recensent les thèmes étudiés, exercices, acquis, devoirs, incidents et prochaines étapes. La fin de séance demeure soumise aux règles de journal et aux confirmations des deux participants.
- Conservation des parcours de cours avec vidéo de présentation requise, aperçu du contenu et du prix avant achat, ainsi que du circuit de certification du propriétaire avant publication commerciale.
- Le stockage des fichiers de séance reste protégé par contrôle d’accès côté serveur, et les événements importants sont tracés.
- La configuration de déploiement est maintenue pour l’offre gratuite Render. Aucune action de déploiement ou publication sur GitHub n’a été effectuée.

### Contrôles

- Compilation Python : passée.
- Analyse syntaxique Jinja de 83 gabarits : passée.
- Vérification des références de routes : à refaire après la dernière mise à jour documentaire (voir rapport).
- Schéma SQL : tests statiques à refaire avec les nouvelles tables des salons de séance.
- Les tests d’intégration Flask n’ont pas pu être exécutés dans l’environnement de préparation, où Flask était absent et l’accès réseau à PyPI indisponible.

---

## Version 1.0.2 — Admission, jugement et lecteurs intégrés (2026-10-21)

- Le formulaire conserve la case de création du propriétaire tant que le rôle n’est pas occupé ; le PIN demandé est configuré dans Render, jamais dans le code source. La valeur demandée est documentée comme une configuration de lancement, avec avertissement qu’elle est faible et doit être remplacée après initialisation.
- L’assistant d’admission accepte automatiquement uniquement les inscriptions publiques Étudiant/Tuteur dont les champs sont valides. Les rôles propriétaire et administrateur ne sont jamais accordés par l’inscription publique. L’acceptation ne connecte pas l’utilisateur automatiquement.
- Le statut de demande se consulte avec le seul identifiant sur `/suivi-inscription`, sans session de campus, cours, messages ni espace de gestion. Recherche limitée par adresse IP.
- Les signalements ne sont plus proposés ou acceptés contre les messages du propriétaire. Les anciens signalements visant le propriétaire sont neutralisés au démarrage.
- Nouvelle section de jugement réservée au propriétaire : ouverture possible après au moins cinq signalements humains recevables provenant d’au moins trois personnes ; les motifs sont copiés dans le dossier afin de rester disponibles si le message original est supprimé ; la personne convoquée peut répondre ; la décision n’est jamais automatique.
- Aperçus de modération pour cours, leçons, devoirs, quiz, compétitions, groupes, demandes de groupe, profils de tuteur, liens média et documents uploadés. Lecteurs intégrés pour PDF, images, audio, vidéo, texte/CSV, DOCX, XLSX et extraction textuelle des présentations PPTX ; formats bureautiques anciens restent téléchargeables. Les tableaux XLSX sont assainis avant affichage.
- Le catalogue des laboratoires est étendu à dix domaines (quatre existants et six nouveaux), dix expériences supplémentaires par domaine, soit cent modules numériques additionnels. Les calculs refusent les valeurs non finies et les valeurs numériques extrêmes ; aucun code arbitraire n’est exécuté par ces nouveaux modules.
- Ajout de `target_user_id` aux signalements et migration des signalements existants pour conserver la cible même après suppression du contenu. Les motifs sont figés dans les dossiers de jugement.
- Contrôles statiques : `py_compile` réussi, 72 gabarits Jinja analysés sans erreur, deux blocs SQL initialisés dans SQLite mémoire, 100 calculs d’expérience échantillonnés, toutes les références `url_for` résolues. Les tests d’intégration Flask n’ont pas pu être exécutés dans l’environnement de préparation faute de Flask installé.

**Limite persistante de l’offre gratuite :** `/tmp` est éphémère. La base, les comptes, les messages et fichiers peuvent disparaître après un redémarrage ou un redéploiement.

---

## 0.8.6 — Notifications prioritaires, actualités, annonces et espaces de travail

- Centre d’actions de gestion priorisé en tête du tableau de bord, actualisé sans rechargement de page toutes les 5 secondes.
- Notifications temporaires et compteur de messages non lus conservés avec interrogation toutes les 5 secondes.
- Le propriétaire reçoit des notifications pour les demandes de compte, de cours/ressources/évaluations, de profil de tuteur, de jetons, de groupes, de signalements et de création d’espaces de travail.
- Flux d’actualités du monde en carrousel visuel sur l’accueil, le tableau de bord et maintenant la console d’administration, avec attribution aux sources et liens HTTPS. Les flux se rafraîchissent toutes les 5 minutes afin d’éviter des requêtes inutiles.
- Annonces générales avec épinglage, date d’expiration facultative et notifications envoyées aux membres approuvés.
- Espaces de travail temporaires élève–tuteur : code aléatoire, invitations privées, dépôt de ressources temporaires, présence du tuteur et suppression des fichiers/salon à la fermeture ou à l’expiration. La supervision propriétaire/administrateur montre des métadonnées et commandes de fermeture, pas le contenu privé des échanges.
- Laboratoire virtuel de chimie : de 2 à 6 solutions ajoutables/supprimables, presets de neutralisation/dilution, bilans regroupés par espèce, dilution graphique, estimation idéale simplifiée du pH, carnet et export CSV. Il ne remplace pas un protocole expérimental réel.
- Contraste sombre des objectifs du cours et rafraîchissement du graphique de chimie lors d’un changement de thème.
- Les modifications d’une évaluation rattachée à un cours déjà publié re-déclenchent la validation et notifient le propriétaire.
- Le bloc de lancement Flask a été déplacé à la fin du fichier pour que toutes les routes supplémentaires soient enregistrées même lors d’un lancement direct avec `python app.py`.
- Références d’interface et de pédagogie : documentation Flask-WTF sur CSRF, flux d’actualités RSS d’éditeurs, WCAG sur le contraste, PhET pour l’exploration scientifique interactive.

**Vérification :** `py_compile`, compilation des 62 gabarits Jinja, `node --check` sur 28 scripts intégrés, contrôle des références `url_for` et initialisation SQLite réussis. Les tests applicatifs Flask ne sont pas exécutables dans l’environnement de production de l’archive de travail car Flask n’y est pas installé ; lancer `python -m unittest discover -s tests -v` sur l’environnement du déploiement avant mise en production.

# Journal des modifications

## Version 1.0.1 — Correctifs de propriété, suivi et sessions sécurisées (2026-10-21)

- L’option « Créer le compte propriétaire du campus » reste visible tant que le rôle propriétaire n’est pas attribué. La création reste protégée : le serveur exige `VAGABOND_OWNER_REGISTRATION_PIN` configuré dans Render avec au moins 10 caractères/chiffres ; des valeurs courantes comme `0209` sont refusées. N’inscris pas le PIN dans le dépôt. Si elle manque ou est trop faible, la page explique comment l’activer au lieu de masquer l’option.
- Ajout d’une page publique `/suivi-inscription` qui permet au demandeur de consulter l’état de sa demande avec son identifiant et son mot de passe, sans ouvrir de session ni donner accès au campus.
- Après une inscription en attente, l’utilisateur est redirigé vers le suivi. Une demande acceptée lui propose ensuite de se connecter.
- Un seul jeton de session actif est conservé par compte : toute nouvelle connexion remplace les connexions précédentes.
- Déconnexion forcée après cinq minutes à partir de la connexion, même si l’utilisateur reste actif. La règle est contrôlée côté serveur et un minuteur côté navigateur redirige vers la connexion.
- Renforcement des cookies de session (`HttpOnly`, `SameSite=Lax`, nom dédié), désactivation du cache des pages authentifiées et en-têtes `Referrer-Policy`, `X-Content-Type-Options` et `X-Frame-Options`.
- Les URL partagées ne contiennent pas d’identifiants de session. Une session dépend du cookie privé du navigateur ; un lien ouvert sur un autre navigateur/appareil ne connecte pas l’expéditeur. En revanche, un navigateur partagé où l’expéditeur est encore connecté reste le même profil : le délai de cinq minutes limite cette exposition.
- Tests d’intégration ajoutés pour le suivi sans authentification, l’option propriétaire lorsque la clé est absente, le remplacement de session et l’expiration après cinq minutes.

**Vérification :** compilation syntaxique Python effectuée. Les tests Flask d’intégration n’ont pas pu être exécutés dans l’environnement de préparation, car Flask n’y est pas installé et l’accès réseau nécessaire à son installation est indisponible. Lancer `python -m unittest discover -s tests -v` après installation de `requirements.txt`.


## 0.8.4 — Permissions fines, CSRF robuste et laboratoires scientifiques
- Correction du flux AJAX de chat : récupération d’un jeton CSRF frais, transmission par en-tête `X-CSRFToken`, réponses JSON explicites et prévention de pages HTML périmées par le cache.
- Ajout du rôle administrateur délégué sous contrôle du propriétaire, avec matrice de permissions par fonctionnalité et restrictions côté serveur pour les actions sensibles.
- Inscription propriétaire protégée par une clé de lancement `0209` par défaut ; elle peut être surchargée par la variable d’environnement `VAGABOND_OWNER_REGISTRATION_PIN`. L’option propriétaire disparaît une fois le poste attribué.
- Menus verticaux adaptés aux rôles, accès directs aux devoirs, compétitions, ressources et modération selon les autorisations.
- Notifications toast temporaires, compteurs de messages non lus et restauration prudente de la position de défilement après soumission.
- Laboratoire de mathématiques : graphe de fonctions, échantillonnage, dérivée et intégrale numériques, recherche approchée de racines, export CSV.
- Laboratoire de physique : trajectoire de projectile, oscillateur harmonique et réseaux de résistances, avec graphiques.
- Laboratoire Python en navigateur via Pyodide, calcul NumPy et graphiques Matplotlib exportables.
- Inspirations d’interface et de calcul vérifiées dans les documentations officielles de Flask-WTF, Desmos, Plotly, SymPy et Bootstrap.
- Limite de vérification : les contrôles statiques peuvent être exécutés localement, mais les tests d’intégration Flask nécessitent l’installation des dépendances du projet et restent à exécuter avant mise en production.

## 0.8.3 — Chat UX, dark-mode contrast and owner sign-out
- Added a persistent, CSRF-protected sign-out button in the global header for owner/admin accounts.
- Redesigned the general and direct message screens around a bounded, scrollable message timeline and a composer directly underneath.
- Added quick emoji insertion, keyboard send (Enter) and newline (Shift+Enter), and a message length counter.
- Collapsed message-reporting controls behind per-message details to reduce clutter.
- Added a broad dark-mode contrast pass for cards, tables, forms, chips, admin panels, status labels and chat surfaces.
- Added responsive layouts and focus indicators for the new controls.

## 0.8.2 — Console de supervision et accès rapides
- Ajout d’un suivi de présence côté serveur par signaux périodiques, avec délai d’expiration et zone du site assainie.
- Ajout d’un écran d’administration dédié à la supervision, actualisé toutes les 6 secondes : sessions actives, activité récente, messages des dernières 24 heures, alertes et échecs de connexion.
- Ajout de filtres pour les personnes en ligne et le journal d’audit.
- Ajout d’un menu de gestion rapide vers la surveillance, le chat général, les messages individuels et la modération.
- Les rôles propriétaire et administrateur arrivent maintenant sur le centre de gestion plutôt que sur le fil de cours étudiant.
- Le contenu des cours et des messages privés n’est pas exposé dans l’écran de supervision.

## Historique des versions

## 0.5.0 — Studio de cours, laboratoires et confort
- Ajout du masquage réversible des cours dans le catalogue public et d'une page « Mes cours ».
- Studio de création structuré : fiche pédagogique, leçons, ressources, association de documents aux leçons, quiz et accès aux laboratoires.
- Aperçus intégrés : PDF natif, DOCX via Mammoth + DOMPurify, première feuille XLSX, images, texte/code et vidéos MP4/WebM/OGG.
- Laboratoires interactifs de mathématiques et physique, en complément du laboratoire Python.
- Constructeur de compétitions avec questions, bonne réponse, points, explication, score et correction finale.
- Mode nuit mémorisé dans le navigateur, menu de navigation compact et badges de messages/notifications actualisés toutes les 30 secondes.
- Augmentation de la limite applicative d’envoi à 300 Mo pour les ressources vidéo ; les limites de l’hébergeur peuvent être inférieures.

## 0.4.0
- Préparation au déploiement web, lecteur vidéo de cours et outils de modération du propriétaire.

## 0.6.0 — 2026-10-20
- Correctif SQL du parcours de quiz (suppression de la référence invalide q.quiz_id).
- Création idempotente d’une auto-évaluation de repérage pour chaque cours sans quiz existant. Ces quiz sont des bases à enrichir par les tuteurs, pas des examens de maîtrise complets.
- Contraste du mode nuit renforcé pour les panneaux, formulaires, tableaux et textes secondaires.
- Chat général actualisé par polling léger, défilement automatique, notifications navigateur configurables et contrôle de fermeture réservé au propriétaire.
- Système d’évaluation des tuteurs, catalogue d’articles ajoutables par le propriétaire, niveaux et badges XP visibles, bannissement temporaire configurable avec protection du propriétaire.
- Élections publiques « professeur de la semaine » et « meilleur élève » avec un vote par compte.
- Classement des groupes par activité observable (messages et documents partagés).
- Notifications en base de données pour les messages généraux et privés, avec actualisation périodique rapide.


## 0.7.0 — 2026-10-20
- Chaque cours disposant d’un contenu publié reçoit une évaluation formative de trois QCM adaptés à son domaine (81 questions pour les 27 cours de départ). Les anciens quiz de repérage sans tentative sont remplacés par ces évaluations ; les tentatives existantes sont conservées.
- Les devoirs créés désormais sont liés à un quiz : QCM, réponse numérique, réponse courte exacte et remise en ordre par glisser-déposer, avec correction serveur. La publication du quiz rend le devoir disponible. Les anciens devoirs à réponse libre restent identifiés comme historiques.
- Les questions à remettre dans l’ordre sont mélangées à l’ouverture et corrigées côté serveur.
- Ajout de profils publics avec badges, niveau, XP, domaines de prédilection calculés par matière et classement par matière dynamique.
- Bonus de 25 XP lors de la première fin complète d’un cours ; XP de contribution pour les cours et quiz validés ; badges de tuteur vérifié et tuteur apprécié.
- Ajout d’actions groupées propriétaire pour masquer/afficher/archiver des cours et suspendre/réactiver des comptes, avec journalisation et exclusion du propriétaire.
- Ajout de sanctions de groupe avec durée, motif, levée manuelle et signal d’activité faible sur les 30 derniers jours ; aucune sanction automatique sur la seule base de l’activité.
- Assistant heuristique de modération pour signaler certains messages généraux et privés, avec file de signalements et décisions réservées au propriétaire.
- Actualisation en direct des conversations privées et du chat général toutes les deux secondes environ, avec possibilité de signaler les messages.
- Renforcement supplémentaire du contraste des composants informatifs en mode nuit.
- Correction de l’achat d’articles gratuits dans la boutique (coût de zéro jeton).
- Vérifications effectuées : syntaxe Python, compilation des 54 templates Jinja, résolution des références de routes utilisées par les templates, création des tables SQLite et test de génération des 27 quiz / 81 questions. Les tests Flask complets restent à exécuter dans l’environnement Windows avec les dépendances du projet.


## 0.7.2 — Refonte professionnelle de l’interface
- Refonte de la page d’accueil avec une présentation plus claire, une hiérarchie visuelle plus forte et des sections dédiées aux fonctionnalités et aux publics.
- Réorganisation de la navigation en catégories : Apprendre, Communauté, Ressources, Enseigner et Gestion. Les outils existants restent accessibles selon les permissions du compte.
- Refonte du tableau de bord avec un accueil personnalisé, des indicateurs lisibles, des accès rapides et une meilleure mise en avant du catalogue.
- Harmonisation des boutons, cartes, formulaires, tableaux et états vides ; amélioration de la mise en page mobile et du mode nuit.
- Actualisation des notifications non lues toutes les 10 secondes plutôt que toutes les 2 secondes.
- Le lanceur Windows n’essaie plus de mettre à jour pip à chaque lancement et ouvre le navigateur automatiquement après le démarrage local.
- Le fonctionnement métier et la base de données existants sont conservés ; cette version ne constitue pas encore une publication HTTPS publique.

## 0.8.0 — Campus Pro (2026-10-20)
- Refonte du tableau de bord avec espaces adaptés aux étudiants, tuteurs/enseignants et responsables.
- Ajout d'indicateurs pédagogiques pour les enseignants : cours, publications, apprenants inscrits et travaux à corriger.
- Accès rapide différencié selon le rôle, avec un espace de pilotage administratif dédié.
- Ajout d'une section « Comment ça marche » et d'une FAQ à l'accueil pour mieux expliquer l'inscription, la validation des comptes et les rôles.
- Amélioration de l'accessibilité : lien de saut vers le contenu, focus clavier visible et favicon SVG.
- Démarrage Windows plus robuste : création d'environnement virtuel, installation des dépendances uniquement lorsque Flask manque, ouverture du navigateur et messages d'erreur explicites.
- Les fonctions commerciales/paiements restent désactivées ; aucune mise en ligne publique n'est créée automatiquement.


## Version 1.0.0 — Finalisation, accueil guidé et Web Push
- Ajout d’un guide de démarrage adapté au rôle (propriétaire, administrateur, tuteur/enseignant, étudiant), présenté à la première visite et réouvrable à tout moment.
- Ajout des notifications Web Push avec service worker, activation explicite et gestion des abonnements par compte.
- Toutes les notifications applicatives courantes passent désormais par un point d’entrée commun qui tente également la livraison Web Push si les clés sont configurées.
- Le fichier Render est aligné sur le plan gratuit, le site public et le stockage temporaire accessible ; aucune fausse promesse de persistance locale n’est faite.
- Suppression du code PIN propriétaire par défaut « 0209 » : la clé doit être configurée explicitement dans l’environnement.

## 1.5.1 — Compétitions et duels Arena Live (version de test)
- Refonte de l’organisation des duels : Versus 1 contre 1 ou affrontement par équipes, durée configurable, horaire programmé, noms d’équipe et capacité maximale.
- Création d’un salon privé par duel ; seuls les participants enregistrés peuvent ouvrir le salon, lire l’état en direct ou envoyer des messages.
- Le responsable créateur dispose d’un bouton START réservé à son compte. Le démarrage est refusé avant l’heure programmée et les tentatives des joueurs reçoivent la même heure de départ officielle.
- Chronomètre serveur commun avec durée du match, classement actualisé toutes les deux secondes environ et finalisation automatique à l’expiration.
- Le classement priorise le meilleur score ; la rapidité départage les scores égaux. En équipe, la note moyenne des joueurs ayant terminé est utilisée, puis leur temps moyen.
- Refonte des compétitions individuelles et par équipes : horaires et durées, capacité générale, taille d’équipe, règles et récompenses configurables, console responsable avec ouverture des inscriptions et bouton START.
- Salon de compétition privé réservé aux inscrits, fil de discussion, participants et classement actualisés périodiquement.
- Les limites de participants et de joueurs par équipe sont contrôlées côté serveur. Les inscriptions concurrentes utilisent une transaction SQLite immédiate afin d’éviter de dépasser la capacité.
- Migrations SQLite additives et idempotentes ; corrections précédentes de Service Worker et sessions conservées.
- Vérifications : compilation Python, analyse de 85 gabarits Jinja, syntaxe de 5 blocs JavaScript, initialisation SQLite répétée, test de création des objets compétition/duel et test de départage d’un duel à scores égaux.
- Limite connue : les tests complets d’intégration Flask n’ont pas été exécutés dans l’environnement de préparation ; cette archive reste destinée aux tests du site en ligne.

## Version 1.5.2 — Gouvernance du tutorat, présence et négociation (version intermédiaire)
- Lorsqu'une séance est terminée par les deux participants, Bot Campus crée immédiatement un rapport préliminaire et notifie le propriétaire avant la collecte finale des confirmations.
- Le propriétaire voit le rapport préliminaire pendant que les confirmations sont encore en attente, puis le rapport consolidé après les deux réponses.
- Le bouton Terminer ferme l'accès individuel au salon : le participant qui a terminé ne peut plus suivre le fil en direct, envoyer de messages, modifier le journal ni modifier les ressources de préparation.
- Ajout d'un seuil de présence technique du tuteur configurable depuis Bot Campus → Paramètres (30 % par défaut, 0 pour désactiver ce seuil). Le seuil contribue à la conformité pédagogique et au rapport, mais ne prétend pas prouver l'attention réelle.
- Conservation du paiement en caisse jusqu'à une décision explicite du propriétaire ; les confirmations positives seules ne déclenchent jamais un versement automatique.
- Renforcement des tests hors ligne du programme mensuel négocié, des deux évaluations, du devoir, des confirmations, des décisions propriétaire et de la fermeture d'accès après la fin de séance.

## Version 1.5.9 — cycle de séance et règlements anticipés
- Le propriétaire peut annuler toute séance non réglée/en cours et restituer intégralement la caisse à l’élève, avec notification aux deux parties et audit.
- Les boutons annuler, rembourser, payer intégralement et payer partiellement sont visibles pour toute séance ouverte, dès la demande.
- Un règlement anticipé ou basé sur des questionnaires incomplets requiert une dérogation explicite et un motif journalisé.
- Fin du créneau entièrement automatique : fermeture du salon et des appels, libération des ressources, génération d’un rapport préliminaire et ouverture des questionnaires privés Oui/Non.
- Retrait de l’action « Je termine » pour élève et tuteur ; correction d’une boucle potentielle de rechargement à échéance.


## Étape 4 — Sessions et onglets (2026-10-22)
- Documente les contrôles de session unique, expiration après cinq minutes, jeton d’onglet et interdiction de cache des pages authentifiées.
- Clarifie l’isolation attendue lorsqu’un lien est partagé.
- Ajoute un test de contrat statique.
- Limite connue : plusieurs identités indépendantes simultanées dans deux onglets du même profil navigateur nécessitent une refonte d’authentification par onglet ; ce point n’est pas déclaré terminé.

## Étape 7 — Réinitialisation sécurisée (2026-10-22)
- Ajout d'un outil de réinitialisation réservé au propriétaire, avec code secret d'environnement et phrase de confirmation explicite.
- Préservation du compte propriétaire et des paramètres globaux ; purge des données opérationnelles, sessions et médias téléversés.
- Ajout d'un avertissement irréversibilité et d'un accès depuis le centre de commandement.

## Étape 8 — Navigation Retour (2026-10-22)
- Le bouton Retour s'appuie sur une pile de navigation par onglet et non uniquement sur le tableau de bord.
- Sécurisation des destinations locales et conservation du jeton de session d'onglet.

## 1.6.1 — Parcours utilisateur & fidélisation (22 octobre 2026)
- Tableau de bord élève personnalisé : prochaine action, reprise des cours, devoirs et séances de tutorat.
- Objectifs hebdomadaires persistants avec suivi des leçons terminées.
- Suggestions de cours publiés adaptées aux matières déjà suivies.
- Nouveau tableau propriétaire `/owner/retention` pour analyser l'activation, la présence et l'activité pédagogique de manière agrégée.
- Styles adaptatifs pour mobile et mode sombre.


## Fidélisation utilisateurs — mise à jour cumulative

- Tableau de bord élève axé sur la prochaine action, les objectifs hebdomadaires, la reprise de cours, les devoirs à rendre et les cours recommandés.
- Raccourcis et parcours d’action pour les tuteurs, avec suivi des séances et des demandes.
- Nouvel espace Centre d’aide : demandes privées, réponses en fil de discussion, statut suivi par l’utilisateur et notifications au propriétaire.
- File de traitement propriétaire accessible depuis le centre de commandement, avec filtres, réponse directe et indicateurs des demandes ouvertes sur la page Fidélisation & activité.
- Styles responsive et prise en charge du thème sombre pour l’assistance.
- Limite de validation : tests statiques/Jinja et compilation Python réalisés ; tests d’intégration Flask et test navigateur réel restent à effectuer avant ouverture publique.

## 2.2.0 — Sessions multi-appareils et classe virtuelle collaborative

- Autorisation de connexions simultanées du même compte sur plusieurs téléphones, tablettes et ordinateurs.
- Sessions indépendantes par appareil, cookies persistants et expiration après 30 jours d’inactivité.
- Suppression du contrôle qui forçait une reconnexion après une connexion sur un autre appareil ou un nouvel onglet.
- Les données enregistrées dans PostgreSQL restent communes à tous les appareils.
- Ajout du partage d’écran pour le formateur pendant les sessions de tutorat en mode vidéo.
- Ajout d’un tableau d’annotation partagé : stylo, surligneur, gomme, couleur, épaisseur et effacement synchronisé.
- Les annotations sont limitées aux participants authentifiés de l’appel et sont purgées à la fin de la session.


## 2.2.1 — Correctif Request Line et synchronisation multi-appareils (11 décembre 2026)

- Suppression complète du contrôle de session par onglet utilisant `sessionStorage` et `BroadcastChannel`, responsable de redirections de connexion répétées.
- Fin de l’ajout automatique du paramètre `tab_session` aux liens, appels, médias et redirections.
- Conservation des sessions serveur individuelles par appareil dans `auth_sessions`; plusieurs appareils et onglets sont autorisés.
- Nettoyage des anciens marqueurs dans les URL de retour et rejet des destinations de plus de 1 800 caractères ou pointant vers une boucle de connexion.
- Aucun changement au schéma SQL, aux secrets Render ou aux données enregistrées.
- Validation : compilation Python, JavaScript du Service Worker et 127 tests automatisés statiques réussis. Les tests d’intégration Flask n’ont pas pu être lancés dans l’environnement de préparation, où Flask n’est pas installé.


## 2.2.2 — Correctif boucle de reconnexion (11 décembre 2026)

- Correction du minuteur de session de 30 jours : les navigateurs imposent une limite d’environ 24,8 jours aux appels `setTimeout`; les durées longues sont maintenant planifiées par tranches sûres.
- La durée restante affichée est calculée à partir de l’enregistrement serveur PostgreSQL, et non d’un cookie qui peut être périmé après des requêtes parallèles.
- Les activités authentifiées et le ping d’activité sont explicitement validés en base pour conserver un temps d’inactivité cohérent entre appareils.
- Une visite de `/login` avec une session déjà authentifiée renvoie au tableau de bord au lieu d’afficher la connexion au-dessus de l’application.
- Les redirections de réauthentification sont centralisées et protégées contre les déclenchements multiples.
- Aucun changement de schéma SQL ni de secret d’environnement requis.


## 2.2.3 — Auth Supabase diagnostiquée et WebRTC avec TURN

- Les refus d'inscription Supabase distinguent les causes courantes et exposent le code/détail non sensible au lieu d'un message générique. La clé `SUPABASE_PUBLISHABLE_KEY` est aussi acceptée en remplacement de `SUPABASE_ANON_KEY`. La redirection d'inscription est normalisée vers `/login`.
- Ajout d'une route authentifiée `/api/live-calls/ice-servers`. Elle génère côté serveur des identifiants Cloudflare Realtime TURN temporaires et ne transmet jamais la clé TURN permanente au navigateur.
- L'interface appelle l'API ICE avant une session, utilise les relais TURN si disponibles, signale quand TURN n'est pas configuré et améliore les messages d'état.
- Les pistes audio et vidéo distantes sont assemblées dans un seul MediaStream par participant ; une commande « Activer le son » est proposée si le navigateur bloque la lecture automatique.
- Aucun changement de schéma SQL. Ajouter `TURN_KEY_ID` et `TURN_KEY_API_TOKEN` dans Render après création d'une clé dans Cloudflare Realtime > TURN Server.


## 2.2.4 — Relais TURN gratuit
- Remplacement du connecteur Cloudflare TURN payant par Metered Open Relay, qui annonce 20 Go gratuits par mois.
- Clé API conservée côté serveur Render ; seuls les paramètres ICE sont transmis au navigateur.
- Configuration : `METERED_APP_NAME` et `METERED_TURN_API_KEY`.
- Signalisation, STUN direct, interfaces d'appel et permissions existantes conservés.


## 2.2.6 — Inscriptions sur approbation et configuration Metered

- Désactive par défaut l'exigence de confirmation e-mail Supabase pour ne pas bloquer les demandes sur la limite du mailer intégré.
- Conserve l'approbation KALYTRON obligatoire (`users.status='pending'`) avant tout accès au campus.
- Après authentification avec un compte en attente, affiche directement l'état de la demande sans créer de session campus.
- Clarifie les écrans inscription et suivi : demande reçue, en attente de validation, sans lien de confirmation e-mail obligatoire.
- Documente les deux variables Render Metered (`METERED_APP_NAME`, `METERED_TURN_API_KEY`) et le test `turn_configured`.
- Aucune migration SQL.
