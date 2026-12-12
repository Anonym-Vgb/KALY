# KALYTRON Learning

Plateforme académique Flask destinée aux apprenants, formateurs et à l’administration. **Version 3.0.0.**

## 3.0.0 — Fiabilité audio, navigation et interface adaptative

- Correction du bouton d’activation audio distant : une vidéo muette qui démarre ne masque plus une piste audio bloquée.
- Gestion de l’état de lecture par participant pour conserver le contrôle audio tant qu’une piste distante est bloquée.
- Redirection vers le tableau de bord pour les réunions supprimées ou devenues indisponibles.
- Cache-busting global des feuilles de style, viewport mobile avec zones de sécurité et couche responsive/accessibilité partagée.
- Politique de permissions navigateur compatible avec caméra, microphone et partage d’écran same-origin.
- Voir `RAPPORT_KALYTRON_3.0.0.md` pour l’audit, les tests et les limites de validation. Utilise aussi `CHECKLIST_VALIDATION_3.0.0.md` pour les essais après déploiement.


## 2.8.0 — Audio WebRTC, sortie de réunion et ergonomie mobile

La réception audio utilise maintenant une piste de lecture dédiée par participant, séparée du flux vidéo, avec une action explicite pour déverrouiller la lecture lorsque le navigateur applique sa politique d’autoplay. La capture locale exige une piste microphone active et la signalisation initialise les serveurs ICE avant la réponse à une invitation. La sortie d’une réunion est idempotente : le bouton de sortie envoie la demande de départ, arrête les médias locaux puis revient au tableau de bord ; une réunion déjà clôturée ou une ancienne adhésion ne provoque plus de page 404. La salle de réunion a été rééquilibrée sur téléphone : scène média prioritaire, barre de commandes compacte et défilante, respect des zones de sécurité iOS/Android, panneau latéral dimensionné pour les petits écrans.

La correction audio est une amélioration de la gestion des pistes et de la lecture ; elle ne peut pas être certifiée sans essai réel sur deux appareils et deux réseaux. Le test de l’ensemble de l’application reste bloqué dans l’environnement de préparation faute de Flask installé.

## 2.7.1 — Accès aux salles, appels et atelier C

Les salles de cours sont accessibles dès leur création : la date est facultative et ne bloque plus l'entrée. Les membres approuvés peuvent entrer s'ils ont été invités ou s'ils possèdent le code privé. La salle reste ouverte jusqu'à sa clôture ou son annulation explicite par l'organisateur. La salle de session test charge maintenant le script WebRTC ; les URL d'appels remplacent correctement l'identifiant, y compris lorsque celui-ci se trouve en fin de chemin. Le compilateur C utilise par défaut le langage C/GCC actif (Judge0 CE, ID 50), avec une adaptation automatique de l'ancien ID 4 pour l'instance publique.

L'assistant et le radar reprennent la palette KALYTRON avec des contrastes renforcés. Le mode sombre utilise un fond noir/graphite. Sur mobile, le menu latéral est replié derrière le bouton « Navigation » et peut être ouvert ou refermé à la demande.

Voir `CORRECTIF_KALYTRON_2.7.1.md` pour les changements et les tests. Aucun secret ni identifiant de service n'est ajouté au dépôt ; les variables ExpressTURN existantes sont conservées.

## 2.7.0 — Organisation du campus et programmation des séances

La navigation met désormais l’action principale au premier plan : les tuteurs et le propriétaire disposent d’un accès direct « Programmer une séance » depuis l’en-tête, le menu Réunions & salles, leur tableau de bord et l’espace de tutorat. Les élèves retrouvent « Mes invitations ». La programmation crée une salle de cours, envoie un message privé à chaque élève sélectionné avec un lien d’accès et crée une notification. Aucun jeton ni contrat commercial n’est créé par cette action. La page de programmation précise le fuseau horaire du Burkina Faso (UTC), propose la recherche des élèves, la sélection visible et un compteur d’invitations.

La salle de session test est nommée de façon cohérente dans tous les menus et raccourcis. Le menu propriétaire conserve les modules avancés dans des sous-groupes afin de réduire la densité de navigation. Les zones commerciales sont repérées par des ancres de section. Les appels restent séparés dans une page de réunion dédiée et le chat de réunion est accessible dans un panneau latéral.

Cette version ne modifie pas les secrets Render et ne nécessite aucune nouvelle variable d’environnement. Les tables de programmation de séances existaient déjà ; aucun effacement ni migration destructive n’est requis. Les photos restent stockées en JPEG normalisé dans la base de données : une migration vers un stockage objet reste une amélioration d’échelle future. L’application conserve encore un grand `app.py` ; le découpage architectural complet est à planifier séparément après une couverture de tests d’intégration suffisante.

Consulte `RAPPORT_KALYTRON_2.7.0.md` pour les parcours, les limites et la procédure de déploiement.

## 2.6.0 — Navigation, profils et salles de réunion

La navigation est maintenant organisée par espaces (Salles & visio, Apprendre, Communauté, Compétitions, Tutorat, Ressources et compte). Les utilisateurs peuvent ajouter une photo de profil normalisée ; le propriétaire peut attribuer ou retirer un badge « Vérifié » avec journal d’audit. Les noms d’auteurs des conversations privées, du chat général et des groupes sont différenciés par une couleur stable et des avatars.

Les appels entrants et sortants ouvrent `/meeting/<id>`, un espace dédié avec aperçu local réduit et déplaçable, vue mosaïque/focus, panneau participants et commandes micro/caméra/partage/quitter. Le système WebRTC et ExpressTURN configuré dans les versions précédentes sont conservés. Le transport média reste pair-à-pair et limité à six personnes par appel ; cette livraison ne constitue pas une certification de qualité réseau ni une validation d’appel réel sur plusieurs appareils.

Les photos sont validées côté serveur puis redimensionnées et enregistrées comme JPEG dans la base de données pour rester disponibles après redéploiement. Cette approche évite de dépendre d’un répertoire local éphémère de Render ; prévoir une migration vers un stockage objet si le volume de profils augmente fortement.

Consulte `RAPPORT_KALYTRON_2.6.0.md` pour les détails d’implémentation, les migrations, les références UX, les limites connues et la procédure de déploiement/retour arrière.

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

Le livrable 2.3 utilise exclusivement l’application située à la racine (`app.py`, `templates/`, `static/`). La copie imbriquée `KALYTRON_Learning/` et le fichier de curriculum de 24 parcours présents dans l’archive source étaient une branche historique non utilisée par cette application ; ils sont exclus de l’archive de livraison pour éviter toute confusion et tout réimport accidentel.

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

Les inscriptions Supabase créent une demande locale au statut `pending`. La connexion et l’accès au campus restent bloqués jusqu’à approbation par le propriétaire. Les routes serveur de validation et de refus sont réservées au rôle `owner`; les administrateurs ne peuvent pas valider les nouvelles inscriptions. Pour éviter le blocage du mailer intégré Supabase (limite d’envoi), la confirmation d’e-mail n’est pas exigée par défaut : dans Supabase, activer « Allow new users to sign up » et le fournisseur Email, mais désactiver « Confirm Email ». Dans Render, supprimer `SUPABASE_REQUIRE_EMAIL_CONFIRMATION` ou la régler sur `false`. Le contrôle d’accès du campus demeure obligatoire même après création du compte Auth. Le serveur accepte `SUPABASE_ANON_KEY` ou `SUPABASE_PUBLISHABLE_KEY`.

Les appels WebRTC utilisent en priorité ExpressTURN (offre gratuite) lorsque `EXPRESSTURN_USERNAME` et `EXPRESSTURN_PASSWORD` sont configurés dans Render. Le mode gratuit utilise l'authentification TURN classique par identifiant/mot de passe : **aucune Secret Key Premium n'est nécessaire**. Le serveur Flask transmet les paramètres ICE via une route authentifiée ; les identifiants doivent rester dans les variables Render, jamais dans GitHub ni dans le JavaScript. Metered Open Relay reste disponible en solution de repli si ExpressTURN n'est pas configuré. Sans TURN, le site conserve le mode STUN direct, qui peut échouer sur certains réseaux mobiles ou NAT restrictifs. Le transport média actuel est un maillage pair-à-pair limité à six personnes, pas un SFU : prévoir un SFU pour des salles plus grandes ou une meilleure tenue sur les réseaux difficiles. Voir `CONFIGURATION_EXPRESSTURN_GRATUIT_2.3.2.md` pour ExpressTURN et `RAPPORT_CORRECTIF_2.4.0.md` pour le correctif des appels.


## Inscriptions sur approbation — version 2.3.0 (conservé en 2.3.1)

Les nouvelles demandes Étudiant/Tuteur sont créées dans Supabase Auth puis inscrites dans la base du campus avec `users.status='pending'`. Elles restent sans accès aux pages protégées, cours, messages et appels jusqu'à leur approbation par le propriétaire. L'utilisateur peut consulter l'état de sa demande depuis `/suivi-inscription` ou après une tentative de connexion avec les identifiants valides.

Sans SMTP personnalisé, désactiver **Confirm Email** dans Supabase Authentication → Sign In / Providers → Email pour que la création de compte ne dépende pas d'un envoi d'e-mail. Garder **Allow new users to sign up** et le fournisseur Email activés. Le paramètre `SUPABASE_REQUIRE_EMAIL_CONFIRMATION` doit être absent ou égal à `false`. La récupération de mot de passe continue d'utiliser les e-mails Auth Supabase et dépend donc des limites d'envoi configurées côté Supabase.

## Correctif 2.3.1 — Signalisation WebRTC

La signalisation HTTP utilise un heartbeat de présence distinct des événements temps réel. Les simples écritures `live_call_participants.last_seen_at` sont silencieuses dans le bus CampusLive et limitées à une toutes les 10 secondes ; les changements d’état et les paquets offre/réponse/candidat continuent d’émettre des événements. Cela évite une boucle de notifications qui pouvait relancer les sondages de signalisation des deux côtés à chaque heartbeat.

Après déploiement, tester un appel entre deux comptes et vérifier que le panneau passe à « Connexion audio/vidéo établie ». En cas d’erreur serveur, le panneau affiche désormais la référence à rechercher dans Render → Logs.

## Relais TURN ExpressTURN gratuit (2.3.2)

Dans Render → service KALYTRON → Environment, renseigner `EXPRESSTURN_USERNAME` et `EXPRESSTURN_PASSWORD` avec les identifiants affichés par le tableau de bord ExpressTURN. Garder `EXPRESSTURN_SERVER=free.expressturn.com:3478`. Le projet construit automatiquement les deux URL `turn:` (UDP et TCP) et conserve les serveurs STUN en secours. **La Secret Key ExpressTURN est réservée au mécanisme d'identifiants temporaires Premium ; elle n'est pas utilisée par cette intégration gratuite.** Ne jamais placer le nom d'utilisateur ou le mot de passe dans les fichiers du dépôt. Les identifiants TURN classiques doivent être considérés comme visibles par les utilisateurs connectés autorisés, puisque le navigateur doit les recevoir pour négocier ICE : régénérer les identifiants s'ils ont été publiés.

Après avoir enregistré les variables, déclencher un redéploiement. Connecté à KALYTRON, ouvrir le panneau d'appel : il doit indiquer « Relais ExpressTURN configuré ». Pour diagnostiquer la connectivité réelle, vérifier ensuite qu'un candidat ICE de type `relay` est obtenu ; l'affichage « configuré » confirme la lecture des paramètres mais ne garantit pas que le réseau de l'utilisateur autorise le relais.

Metered Open Relay demeure une solution de repli facultative : renseigner `METERED_APP_NAME` et `METERED_TURN_API_KEY` uniquement si ExpressTURN n'est pas utilisé. Les deux variables restent côté serveur.


## Refonte 2.3.0 — identité, admissions et catalogue (base de la 2.3.1)

La page publique et les surfaces principales utilisent désormais une identité « atelier académique » (ivoire, prune, vermillon, safran et sauge), des transitions discrètes et des animations de notifications adaptées aux préférences de mouvement. La page d’accueil met en avant les appels, les compétitions et les revenus des tuteurs.

Les inscriptions publiques Étudiant/Tuteur ne demandent aucune confirmation e-mail : activer « Allow new users to sign up » et le fournisseur Email dans Supabase, puis désactiver « Confirm Email ». Le champ e-mail reste l’identifiant Supabase. Chaque compte est créé avec `users.status='pending'`; seul le propriétaire peut accepter ou refuser la demande. La création initiale du propriétaire demeure protégée par `VAGABOND_OWNER_REGISTRATION_PIN`.

Le catalogue public de départ comporte trois cours : Algorithmique et programmation C, Mathématiques fondamentales — L1, et Physique — Mécanique du point. Lors de la première initialisation 2.3, les anciens cours et contenus associés sont archivés et masqués ; ils ne sont pas supprimés physiquement afin de préserver les inscriptions et l’historique des notes/ventes.

Voir `REFONTE_KALYTRON_2.3.md` pour les limites WebRTC, les secrets TURN requis et la liste de validation post-déploiement.


## Correctif 2.4.0 — Appels et interfaces propriétaire

La version 2.4.0 corrige une erreur SQL dans la lecture des signaux WebRTC : le filtre `recipient_id` n'était plus associé à son paramètre. Cette erreur provoquait des HTTP 500 lors du polling et empêchait l'échange des offres/réponses SDP et des candidats ICE. La requête reprend le triplet de paramètres de l'ancienne application. Un test SQLite autonome vérifie le filtre de destinataire.

Le centre de commandement et le système commercial utilisent maintenant une seule feuille `static/owner_suite.css` : ivoire, prune, vermillon, sauge et safran, avec des cartes et formulaires sobres. Le thème « hacker » n'est plus chargé sur ces pages et le radar propriétaire est replié au premier affichage.

Aucune migration de base de données n'est nécessaire. Conserver les variables Render et la base PostgreSQL. Le diagnostic complet, les fichiers modifiés et la procédure de recette sont dans `RAPPORT_CORRECTIF_2.4.0.md`.
