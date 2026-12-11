# KALYTRON Learning — édition rebrandée (ergonomie des devoirs et des profils)

## Affichages et ergonomie 1.6.1

- Cartes des tuteurs responsives ; biographies et qualifications longues sont enveloppées ou dépliables et restent dans leur conteneur.
- Devoirs plus lisibles : aperçu des consignes, détails de l’échéance et du barème, copies et corrections mieux hiérarchisées.
- Pièces jointes PDF/images affichées en tuiles avec nom enveloppé, y compris dans les séances de tutorat.
- Améliorations des petits écrans et contraste en mode sombre. Voir `RAPPORT_Affichages_1.6.1.md`.

## Fiabilisation globale 1.6.0

- Sécurité des comptes : expiration après 5 minutes d’inactivité, session unique par compte et limitation des tentatives de connexion.
- Inscription Étudiant/Tuteur en attente jusqu’à validation par le propriétaire ou un administrateur doté des droits ; suivi privé protégé par identifiant + mot de passe, sans ouvrir de session.
- Transition de fin de séance limitée aux créneaux échus, avec un point de maintenance privé et optionnel pour les rattrapages après sommeil de l’instance.
- Console de gestion actualisée toutes les 5 secondes, limites de requête différenciées (16 Mo standard, 55 Mo chats, 155 Mo ressources/cours, plafonnées par configuration) et diagnostic des risques de stockage éphémère.
- Le stockage des fichiers sur Render Free reste éphémère : la durabilité des documents privés nécessite un stockage persistant externe ou un plan/service adapté.

## Cycle de séance et règlement propriétaire 1.5.9
- Le propriétaire peut annuler une séance non clôturée à n’importe quel stade ouvert (demande en attente, séance en cours, questionnaire ou litige). Toute la caisse non réglée est rendue à l’élève, vers le portefeuille ou la caisse de son programme mensuel actif ; l’élève et le tuteur sont notifiés et l’opération est auditée.
- Les boutons « Payer partiellement (Bot Campus) », « Payer le tuteur en totalité », « Rembourser l’élève » et « Annuler la séance + remboursement intégral » sont présents dès qu’une séance est ouverte. Un paiement anticipé ou sans questionnaires complets nécessite une dérogation cochée et un motif renforcé ; une recommandation partielle n’est jamais exécutée par le bot seul.
- À l’échéance, la fin du créneau devient automatique : salon et appels fermés, ressources d’évaluation rendues disponibles, rapport préliminaire généré et questionnaires Oui/Non proposés aux deux participants. Aucun bouton « Terminer » n’est demandé.
- Une tâche périodique de fin de séance fonctionne lorsque le processus web est actif ; un contrôle déclenché par les requêtes rattrape les échéances après le réveil d’une instance Render qui aurait dormi. La transition est idempotente et le règlement verrouille l’état pour éviter les doublons de transfert.
- Le compte à rebours ne provoque plus de boucle de rechargement après l’échéance ; il ne demande qu’un rechargement de transition quand la page indique encore l’étape « live ».

## Correctifs d’interface 1.5.8
- Les changements en direct n’imposent plus de rechargement complet de la page : un bandeau discret permet d’actualiser à la demande et avertit avant de perdre un formulaire modifié.
- Le défilement est conservé lors d’une actualisation volontaire.
- Le déclencheur de fenêtre d’annonce en double a été supprimé ; les annonces en attente sont affichées dans une file unique avec déduplication.
- Le centre de notifications distingue annonces, alertes Bot Campus, actions de gestion, suivi pédagogique et notifications utilisateur, y compris en mode sombre.
- L’API de compteurs fournit les notifications arrivées depuis le dernier identifiant vu afin de ne pas ignorer plusieurs événements entre deux rafraîchissements. Les notifications natives du navigateur ne se superposent pas aux toasts lorsque l’onglet est au premier plan.


KALYTRON Learning est une plateforme académique Flask destinée aux élèves, aux tuteurs et au propriétaire du campus. Cette livraison prépare les fonctionnalités commerciales tout en laissant le **mode commercial désactivé par défaut**.


## Supervision professionnelle des appels (1.5.4 — version de travail)

- Le centre propriétaire `/owner/surveillance` affiche les appels audio/vidéo en cours et propose une mosaïque de trois fenêtres maximum. Le propriétaire doit sélectionner un motif et rejoindre explicitement le flux en mode réception seule.
- Le fait qu’un responsable rejoigne la supervision est annoncé aux participants, visible dans la liste des participants et journalisé. Aucun enregistrement audio/vidéo n’est créé. La console présente les événements de chat sous forme de métadonnées; elle n’affiche pas en continu le contenu des messages privés, qui reste accessible via les outils de modération appropriés.
- Les connexions de supervision utilisent la signalisation WebRTC existante. Certains réseaux mobiles / pare-feu peuvent nécessiter un serveur TURN, qui n’est pas inclus dans cette version.

## Rétention des chats et de leurs médias

La page propriétaire **Paramètres de Bot Campus** permet de configurer la durée de conservation :

- **Médias des chats : 15 minutes par défaut**, réglables de 1 minute à 30 jours. Le nettoyage concerne uniquement les pièces jointes des chats (général, privé, groupes, espaces de travail et messages de séance), quelle que soit leur décision de certification.
- **Messages textuels : 30 jours par défaut**, réglables de 1 à 3650 jours. Cette option est indépendante de la durée de rétention des médias.
- Un bouton propriétaire permet de lancer manuellement le nettoyage selon les paramètres enregistrés.

Les comptes, les données système, les données d’apprentissage, les vidéos et ressources des cours, les paiements, les résultats, les journaux d’activité, les documents de groupe et les fichiers pédagogiques ne sont pas ciblés par le nettoyage des chats. Lorsque les messages anciens sont supprimés, leurs pièces jointes associées sont également nettoyées pour éviter les fichiers orphelins.

Le contrôleur s’exécute périodiquement environ chaque minute lorsque le processus Render fonctionne. Si l’instance gratuite passe en veille, aucun code ne peut s’exécuter pendant cette période ; le nettoyage reprend après le réveil. Le délai est donc approximatif, pas garanti à la seconde près.

## Fonctions principales

- Inscription gratuite pour les rôles Élève et Tuteur, avec suivi de statut séparé de la session connectée.
- Accès aux cours de base après demande ; le propriétaire peut attribuer un nombre défini de cours parmi les cours de base publiés.
- Vérification confidentielle des dossiers tuteurs (dernier diplôme et CNIB) accessible au propriétaire uniquement.
- Guides de prise en main par rôle, notifications internes et notifications Web Push facultatives.
- Mode commercial activable par le propriétaire : portefeuille en jetons, recharges Orange Money à vérification manuelle, caisses de séances de tutorat, ventes de cours permanents, demandes de conversion en FCFA et réclamations.
- Suivi confidentiel des transactions et journal interne d’audit accessible uniquement au propriétaire.
- Salon privé pour chaque séance de tutorat payante, avec messages, pièces jointes photo/vidéo, appel vocal WebRTC pendant le créneau réservé, certification du propriétaire et export CSV du journal pédagogique et des échanges. Le tuteur perd ses droits de salon à l’échéance ; les ressources de l’élève restent accessibles pendant 72 heures.
- Cours permanents avec vidéo de présentation obligatoire, prévisualisation du contenu et du prix avant achat ; les contenus payants doivent être certifiés avant publication.
- Dépôt de réclamations, dossiers de jugement à partir de signalements multiples et examen réservé au propriétaire.
- Préparation de séances avec évaluations QCM/choix multiple, glisser-déposer (réordonner des éléments) et réponses courtes, en conservant l’ancien format pour compatibilité.
- Les évaluations sont interactives ; seuls les devoirs acceptent aussi un énoncé PDF/image sans questions interactives. Les élèves peuvent rendre une copie PDF/image pour un devoir. Le tuteur attribue une note sur 100 et doit fournir une explication avant que cette copie soit considérée comme corrigée.
- En fin de séance, le tuteur et l’élève répondent séparément à des questions oui/non par boutons. Chacun voit ses propres réponses, jamais celles de l’autre ; Bot Campus envoie un rapport privé au propriétaire, avec les écarts et critères non remplis.
- Barème transparent de paiement partiel Bot Campus : pondération des devoirs à 60 % par défaut, réglable par le propriétaire entre 10 et 90 %. Exemple : sur une caisse de 10 jetons, si l’unique devoir exigé n’a pas été fourni et que tous les autres groupes de critères sont remplis, le bot recommande 4 jetons bruts au tuteur et 6 jetons de remboursement à l’élève. Une copie non remise par l’élève n’est pas, à elle seule, considérée comme un manquement du tuteur.
- Le bot ne transfère jamais l’argent/les jetons de sa propre initiative : le propriétaire examine le rapport et valide le paiement complet, partiel ou le remboursement. Après validation d’un paiement partiel, le solde est automatiquement rendu à la caisse du programme mensuel actif de l’élève ou à son portefeuille, selon le cas ; l’élève et le tuteur reçoivent des notifications, et la décision est journalisée.
- Console commerciale du propriétaire avec thème high-tech sombre, accents néon et rapport de règlement détaillé.
- Laboratoires numériques et expériences pédagogiques.

## Base de données

Sur Render, l’application utilise PostgreSQL automatiquement si `DATABASE_URL` est configurée. Cette version exploite la variable déjà présente dans le service ; aucune nouvelle variable n’est requise. En local, si `DATABASE_URL` est absente, l’application conserve SQLite. Les données de l’ancien fichier SQLite ne sont pas copiées automatiquement dans PostgreSQL. Sur Render, vérifie `/health` : le JSON doit indiquer `"database":"postgresql"` après le déploiement.

Les données relationnelles PostgreSQL persistent, mais les fichiers uploadés restent éphémères tant que `VAGABOND_DATA_DIR` et `VAGABOND_UPLOADS_DIR` pointent vers `/tmp`. Prévoir un stockage de fichiers durable avant d’utiliser des preuves de paiement, médias ou documents d’identité avec de vrais utilisateurs.

## Développement local

Installer les dépendances :

```bash
python -m venv .venv
# Windows : .venv\\Scripts\\activate
# Linux/macOS : source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Ne lance pas `python app.py` en production. Utilise un serveur WSGI (par exemple Gunicorn) et les instructions du fichier `CONFIGURATION_AVANT_REDEPLOIEMENT.md`.

## Mode commercial

Le paramètre `commercial_mode` est à `0` par défaut. Le propriétaire peut l’activer dans **Gestion commerciale**. Le taux par défaut est de 1 jeton = 100 FCFA ; les frais de conversion par défaut sont de 0 % pour les élèves et de 5 % pour les tuteurs. Ces valeurs sont modifiables.

Les recharges demandent l’un des deux parcours : préparer un transfert puis joindre le reçu, ou joindre immédiatement la preuve d’un transfert déjà effectué. Une capture d’écran n’est jamais traitée comme une confirmation bancaire : le propriétaire doit contrôler le crédit réel dans l’historique officiel Orange Money avant d’attribuer les jetons. L’intégration automatique de paiement n’est pas active dans cette livraison.

Lors d’une séance, les jetons de l’élève sont réservés en caisse. Après la séance, le tuteur et l’élève répondent individuellement aux questionnaires pédagogiques oui/non. Leurs réponses ne sont pas divulguées l’un à l’autre ; Bot Campus compare les déclarations et adresse le rapport au propriétaire. Dans les nouvelles séances, un règlement reste une décision explicite du propriétaire : paiement complet, paiement partiel recommandé par le barème, ou remboursement. Le paiement partiel crédite le tuteur après commission et rend le solde non gagné à l’élève ; les deux personnes sont notifiées et le journal d’audit conserve la recommandation, la décision et les montants. Les séances anciennes conservent leur parcours historique de confirmation.

## Version et tests

Voir `CHANGELOG.md`, `COMMERCIAL_SYSTEME.md` et `CONFIGURATION_AVANT_REDEPLOIEMENT.md`. Les contrôles statiques Python, Jinja, références de routes, scripts du service worker et schéma SQL sont documentés dans le rapport. Les tests d’intégration Flask n’ont pas été exécutés dans l’environnement de préparation où Flask et l’accès réseau aux dépendances ne sont pas disponibles.


## Marché du tutorat et séances synchrones (1.5.2 — version de travail)

- L’élève peut contacter directement un tuteur depuis l’annuaire et publier une demande de suivi.
- Les tuteurs commerciaux vérifiés peuvent répondre avec une candidature tarifée ; l’élève compare et choisit la proposition qui lui convient.
- Le tarif, la durée, le mode (audio, vidéo, salon privé ou combinaison) et les disponibilités font partie de la proposition.
- Le montant est placé en séquestre lors de la sélection, la séance est créée, puis le tuteur doit accepter. Un refus par le tuteur ou une annulation admissible restitue les jetons et rouvre la demande.
- Les salons privés sont disponibles uniquement dans une séance payante qui les inclut. Les appels audio/vidéo WebRTC existants ne sont pas enregistrés ; la plateforme conserve les données opérationnelles de session et la durée de participation.
- Le marché est accessible lorsque le propriétaire active le mode commercial depuis la gestion commerciale. Les candidatures sont réservées aux tuteurs dont le profil et les documents commerciaux ont été approuvés.


## Personnalisation KALYTRON Learning et Supabase

Cette édition conserve les fonctionnalités métier existantes et adopte le nom KALYTRON Learning. Les nouveaux comptes peuvent être reliés à Supabase Auth avec `SUPABASE_URL` et `SUPABASE_ANON_KEY`. Les anciens comptes restent compatibles. Pour le point d’entrée Cloudflare et la procédure Supabase, lire `CLOUDFLARE_SUPABASE_DEPLOY_FR.md`.
