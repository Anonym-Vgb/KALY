# Campus Numérique 1.5.1 — déploiement Render

## Avant de déployer

Le projet peut démarrer sur l’offre gratuite Render avec `render.yaml`, Gunicorn et HTTPS. Cette configuration est destinée aux essais et à la démonstration. Elle utilise `/tmp/vagabond_city`, car le plan gratuit ne permet pas de disque persistant.

**Base de données :** si la variable `DATABASE_URL` existe dans l’environnement Render, Campus Numérique utilise PostgreSQL et crée/complète son schéma au démarrage. SQLite reste le mode de secours pour le développement local lorsque `DATABASE_URL` est absente. Les données qui se trouvaient dans l’ancien fichier SQLite ne sont pas automatiquement copiées dans PostgreSQL ; une base PostgreSQL neuve démarre sans ces anciens comptes.

**Attention aux fichiers :** `VAGABOND_UPLOADS_DIR` et `VAGABOND_DATA_DIR` pointent toujours vers `/tmp` sur cette configuration gratuite. Les preuves de paiement, documents privés, médias et clés locales enregistrés comme fichiers restent éphémères, même si les lignes de la base PostgreSQL persistent. Pour lancer avec de vrais documents utilisateurs, il faudra ensuite prévoir un stockage persistant dédié et des sauvegardes privées.

## Déploiement avec GitHub

1. Décompresse l’archive de la version finale, puis envoie les fichiers du projet dans ton dépôt GitHub.
2. Dans Render, crée ou ouvre le Web Service relié à ce dépôt. Vérifie que la commande de build est `pip install -r requirements.txt` et la commande de démarrage `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --timeout 120`.
3. Dans **Environment**, vérifie ces valeurs :
   - `VAGABOND_DATA_DIR` = `/tmp/vagabond_city/data`
   - `DATABASE_URL` = l’Internal Database URL de la base PostgreSQL Render (à conserver dans les variables du service). Elle prend la priorité sur `VAGABOND_DB`.
   - `VAGABOND_DB` = `/tmp/vagabond_city/data/vagabond_city.sqlite3` (secours local uniquement si `DATABASE_URL` est absente).
   - `VAGABOND_UPLOADS_DIR` = `/tmp/vagabond_city/uploads`
   - `VAGABOND_HTTPS` = `1`
   - `VAGABOND_PRIVATE_ACCESS` = `0` pour que le site soit public
   - `VAGABOND_SECRET_KEY` = une clé secrète unique et longue ; ne la publie jamais
   - `VAGABOND_OWNER_REGISTRATION_PIN` = le PIN de création du propriétaire (version 1.4.0 : au moins 10 caractères/chiffres, configuré uniquement dans Render). Des valeurs courantes comme `0209` sont refusées.
4. Vérifie qu’aucun disque configuré avec `/var/data` ne reste dans le fichier Blueprint. Le `render.yaml` inclus correspond au plan gratuit.
5. Lance **Manual Deploy → Deploy latest commit**, puis vérifie les Logs. Le service doit répondre en HTTPS.
6. Si la base PostgreSQL est neuve, crée le compte propriétaire à nouveau à l’aide de `VAGABOND_OWNER_REGISTRATION_PIN`, puis vérifie la console, les inscriptions, la messagerie, les compétitions et les paiements. Teste ensuite un compte étudiant séparé.

## Connexion multi-appareils et synchronisation

- Définis `VAGABOND_SESSION_TTL_DAYS=30` dans Render (facultatif, valeur par défaut : 30 ; valeurs autorisées : 1 à 90). Il n’existe plus de verrou qui expulse un autre téléphone lorsqu’un même compte se connecte ailleurs.
- La migration vers `auth_sessions` est exécutée au démarrage ; les anciennes lignes `login_sessions` sont importées puis vidées afin de ne pas réactiver d’anciens cookies révoqués. Les comptes et contenus métier ne sont pas supprimés.
- La synchronisation concerne les données enregistrées dans PostgreSQL central. Les brouillons locaux, caches et données exclusivement conservées dans `localStorage` restent propres à l’appareil.
- Les pièces jointes et médias doivent utiliser un stockage fichier durable partagé. La configuration Render Free actuelle place encore `uploads/` et certains fichiers privés sous `/tmp` : ces octets peuvent disparaître au redémarrage ou au redéploiement. Ne considère pas les fichiers comme sauvegardés durablement tant que le stockage objet/disque persistant et sa restauration n’ont pas été configurés.

## Outils de présentation des séances

Le bouton **Partager mon écran** apparaît au formateur dans une séance de tutorat en vidéo (pas en appel audio). Le navigateur doit être en HTTPS et autoriser le partage d’écran. Après le partage, active **Annoter** : stylo, surligneur, gomme, ligne, flèche et texte sont disponibles ; **Annuler** retire le dernier élément et **Effacer** nettoie le calque de tous les participants. Le calque est synchronisé par la route d’annotations authentifiée et les événements sont supprimés à la fin de l’appel. Aucun enregistrement du flux audio/vidéo n’est effectué.

## Activer les notifications hors application

Les notifications dans le site restent utilisables sans configuration supplémentaire. Pour que les notifications arrivent quand le site n’est pas ouvert, suis les instructions dans `NOTIFICATIONS_WEB_PUSH.md` : générer les clés localement avec `python generate_vapid_keys.py`, ajouter les variables VAPID dans Render, redéployer, puis activer les notifications depuis la page **Notifications**. L’autorisation est donnée séparément par chaque personne sur chaque appareil.

## Sécurité et exploitation

- Ne pousse jamais les clés privées, `.env`, une base réelle, `data/` ou `uploads/` sur GitHub.
- Vérifie les rôles et permissions côté serveur, et teste chaque rôle (propriétaire, administrateur délégué, enseignant/tuteur, étudiant).
- Les suppressions importantes sont définitives dans plusieurs écrans : garde des sauvegardes contrôlées avant de lancer une vraie activité.
- Les notifications push sont envoyées au mieux ; les notifications internes restent la source de référence si le service Push est indisponible ou si l’utilisateur refuse l’autorisation.
- L’activation Web Push ne corrige pas la perte des données causée par le système de fichiers éphémère de l’offre gratuite.


## Première création du propriétaire

Tant que le compte propriétaire n’existe pas, l’option apparaît sur la page **Inscription**. Pour l’activer, définis le PIN voulu dans **Render → Environment → `VAGABOND_OWNER_REGISTRATION_PIN`**, enregistre puis redéploie. La version 1.4.0 accepte un PIN d’au moins 10 caractères/chiffres, mais un code numérique fixe est moins robuste qu’une clé aléatoire. Utilise le même PIN dans le formulaire. Après la création du propriétaire, remplace-le par une valeur plus forte si la sécurité publique est prioritaire. Si la variable est vide ou absente, l’option reste visible mais le serveur refuse de créer ce compte. N’utilise jamais un code facile à deviner.

## Suivi d’inscription et sessions

Le demandeur peut consulter `/suivi-inscription` avec son identifiant et son mot de passe. Cette vérification ne crée pas de session et n’accorde pas accès au campus. Les comptes approuvés peuvent ensuite utiliser la page de connexion. Chaque appareil dispose de sa propre session : le même compte peut être utilisé simultanément sur téléphone, tablette et ordinateur. Les onglets d’un même navigateur partagent la connexion du navigateur. Une session expire après 30 jours d’inactivité et peut être révoquée par les actions de sécurité du propriétaire. Les informations enregistrées dans la base PostgreSQL centrale sont disponibles sur tous les appareils ; les brouillons non enregistrés et les données conservées uniquement dans le navigateur ne sont pas synchronisés. Sur un appareil partagé, déconnecte-toi après usage.


## Fonctions médias et salons de séance (version 1.4.0)

Les séances payantes incluent maintenant un salon privé par session, des messages et pièces jointes images/vidéos, un contrôle a posteriori du propriétaire et un export CSV du journal et des échanges. Les fichiers en attente de contrôle ne sont pas bloqués : les participants concernés peuvent les voir pendant la séance ; le propriétaire peut leur ajouter un label de certification ou les refuser.

Les nouveaux médias privés ne doivent pas être exposés par une URL publique directe ; les routes de lecture vérifient l’identité et la participation. Les photos et vidéos téléchargées restent soumises aux limites de taille et d’extension définies dans le code.

La base PostgreSQL permet de conserver les données relationnelles, mais la configuration de fichiers en `/tmp` reste temporaire. Avant une exploitation réelle, teste tous les parcours et prévois un stockage durable pour les justificatifs de paiement, médias et documents privés.


## Séances temporisées — version 1.5.0

- Le tuteur accepte la séance ; l’heure de fin et l’expiration des ressources sont écrites en base. La fermeture du salon est appliquée côté serveur sur chaque action protégée et sur les lectures du fil, pas seulement par un minuteur visuel.
- L’élève voit le mini-cours, l’évaluation et le devoir à la fin du créneau. Les réponses attendues et explications apparaissent à l’élève après qu’il a soumis les réponses.
- Le seuil par défaut est de cinq questions d’évaluation, réglable par le propriétaire entre 1 et 20 ; le devoir impose un minimum de dix questions complètes (le propriétaire peut augmenter le seuil jusqu’à 50).
- Pour chaque question, une réponse attendue et une explication sont obligatoires. La correction est préparée par le tuteur ; une correction automatique ou une notation indépendante n’est pas revendiquée.
- Un appel audio vocal utilise WebRTC avec STUN public ; certains réseaux nécessitent un relais TURN. Aucun serveur TURN payant ou credentials TURN ne sont inclus.
- Ne pas activer le mode commercial avec de vrais fonds tant que la base et les médias ne sont pas dans un stockage durable. Le stockage temporaire `/tmp` sur l’offre gratuite de Render ne garantit pas la conservation de la caisse ou des dossiers.


## Verrouillage de production — version 1.6.0

- Configure `DATABASE_URL` avec l’URL interne du service PostgreSQL Render ; ne conserve pas SQLite dans `/tmp` comme base de production. La migration et la présence de cette variable doivent être vérifiées dans le tableau de bord Render avant bascule.
- Génère une valeur aléatoire d’au moins 32 caractères pour `VAGABOND_CRON_SECRET`. Elle n’est jamais exposée à l’interface. Si tu souhaites le rattrapage des échéances quand Render dort, configure un ordonnanceur externe qui envoie toutes les minutes un `POST` vers `/internal/maintenance` avec `Authorization: Bearer <secret>`. N’inscris jamais le secret dans un dépôt Git ou dans les journaux.
- La route `/health` expose seulement le type de base, l’état général du stockage et si le secret d’entretien est configuré. Le panneau `/owner/system-check` donne le diagnostic détaillé au propriétaire.
- Les fichiers de média, copies PDF/images, justificatifs privés et sauvegardes placés dans `/tmp` disparaissent lors d’un redéploiement ou du remplacement de l’instance Render Free. La version 1.6.0 signale ce risque mais ne peut pas rendre le stockage persistant sans disque persistant ou stockage objet durable correctement configuré. Ne traite pas le site comme prêt pour les données sensibles avant cette étape.
- Le formulaire de suivi d’inscription exige les deux identifiants et ne révèle aucun statut pour un mot de passe incorrect. Les tentatives de connexion sont limitées après cinq échecs par identifiant + origine réseau hachés.
- Les requêtes ordinaires sont limitées à 16 Mo ; les chats qui acceptent des vidéos à 55 Mo ; les ressources/vidéos de cours à 155 Mo, toujours bornés par `VAGABOND_MAX_CONTENT_LENGTH_MB`. Le service Render doit aussi conserver une marge mémoire suffisante pour les uploads et ne jamais traiter ces plafonds comme une garantie d’acceptation côté hébergeur.
- Vérifie que `VAGABOND_OWNER_REGISTRATION_PIN` et `VAGABOND_SECRET_KEY` sont gérés uniquement dans les variables d’environnement sécurisées de Render. Ne réinitialise pas la clé secrète en production, car cela invaliderait les cookies de session.

## Test de déploiement obligatoire

1. Vérifier `/health` et `/owner/system-check` avec un compte propriétaire.
2. Créer une demande Étudiant/Tuteur ; confirmer qu’elle reste en attente, qu’une notification arrive au propriétaire/aux administrateurs autorisés et que le suivi ne révèle rien sans mot de passe.
3. Refuser puis approuver des demandes de test et vérifier les notifications finales.
4. Faire 5 connexions ratées, vérifier le HTTP 429, puis attendre l’expiration du blocage.
5. Créer une séance à échéance courte dans une base de test ; vérifier que le créneau se ferme une seule fois, que les questionnaires sont privés et qu’un seul règlement est conservé.
6. Après validation de sauvegardes et stockage durable, effectuer un redéploiement test et vérifier que les copies et justificatifs restent accessibles.
