# KALYTRON Learning 2.6.0 — Rapport de livraison

Date : 12 décembre 2026  
Base de travail : archive KALYTRON Learning 2.5.0 fournie dans cette conversation.

## Résumé

La version 2.6.0 réorganise les espaces du produit, ajoute les photos de profil et le badge « Vérifié » contrôlé par le propriétaire, donne aux auteurs de chat des couleurs stables et met les appels dans une salle de réunion dédiée. Les mécanismes de signalisation WebRTC, la salle de test publique, l’atelier C/Python et les variables ExpressTURN des versions précédentes sont conservés.

Il ne s’agit pas d’une copie de Zoom ou Google Meet. La salle reprend des motifs d’usage courants : écran de pré-connexion, galerie de participants, vignette personnelle réduite, commandes réunies en bas, vue focus et panneau de participants.

## 1. Architecture de navigation

La navigation principale est regroupée par tâches :

- **Salles & visio** : salle de démonstration et salles de travail.
- **Apprendre** : catalogue, accès aux cours, résultats, devoirs, progression et laboratoires.
- **Communauté** : groupes, messages privés, forum et annonces.
- **Compétitions** : épreuves, défis/duels et classements.
- **Tutorat** : annuaire, marché, programmes et séances selon le rôle et le mode commercial.
- **Ressources** : médiathèque, profil, récompenses et vie du campus.

Les entrées d’administration restent regroupées sous **Gestion** pour les rôles autorisés. Les contrôles spécifiques au propriétaire restent filtrés côté serveur et ne sont pas accordés simplement en masquant un lien.

## 2. Photos de profil

### Fonctionnement

- Page de profil : formulaire pour ajouter, remplacer ou retirer une photo.
- Route d’upload : `POST /profile/photo` (authentification obligatoire et protection CSRF globale).
- Route de lecture : `GET /profile/<user_id>/photo` (authentification obligatoire ; comptes non approuvés masqués sauf au propriétaire et à l’utilisateur concerné).
- Formats acceptés par le lecteur d’image : JPEG, PNG, WEBP et GIF (la première image GIF est retenue).
- Limite à l’envoi : 4 Mo ; limite de dimensions : 6 000 px par côté et 20 mégapixels.
- Réorientation EXIF, réduction 640 × 640 max, conversion en JPEG et compression cible de 350 Ko.
- Nom de fichier fourni par l’utilisateur non utilisé ; le contenu normalisé est stocké en base dans `user_profile_photos` sous forme base64 et renvoyé comme image JPEG privée.

Cette version ne nécessite pas de bucket Supabase Storage ni de variable Render supplémentaire. Le stockage dans la base PostgreSQL rend les photos durables entre les redéploiements Render. Pour un très grand nombre d’utilisateurs, un stockage objet (par exemple Supabase Storage) sera préférable afin de ne pas faire grossir la base avec des blobs d’avatar.

Le contrôle suit les principes de la fiche OWASP sur les téléversements : liste blanche de formats, validation du contenu réel et pas seulement du type fourni par le navigateur, limite de taille, nom généré par l’application, et contrôle d’accès. Référence : https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html

## 3. Badge « Profil vérifié »

- Champs ajoutés à `users` : `is_verified`, `verified_at`, `verified_by`.
- Nouvelle table d’audit : `user_verification_audit` (cible, propriétaire ayant agi, action, note et date).
- Page propriétaire : `GET/POST /owner/verified-users`.
- Seul le rôle `owner` peut attribuer ou retirer le badge. Un propriétaire ne peut pas se l’attribuer via cette page ; les comptes non approuvés ne sont pas éligibles.
- Les changements sont journalisés et une notification est créée pour le membre concerné.
- Le statut de vérification est indépendant de l’approbation d’un compte et du contrôle de profil tuteur.

Le badge est affiché dans les profils, la navigation du compte, les listes de membres, les conversations et les vignettes de participants lorsqu’elles consomment les informations du participant.

## 4. Couleurs et identité des auteurs dans les chats

Les messages privés, le chat général et les conversations de groupe affichent l’avatar ou une initiale, un badge de vérification et un accent de couleur calculé de façon stable à partir de l’identifiant utilisateur. La couleur ne change donc pas à chaque message ou rechargement. La couleur sert d’indice secondaire (bordure/accent) et n’est pas le seul moyen d’identifier l’auteur : le nom et l’avatar restent présents.

## 5. Appels audio/vidéo et salle dédiée

### Parcours utilisateur

- Le lancement d’un appel depuis un espace source crée le salon et redirige vers `/meeting/<id>`.
- Accepter un appel rejoint le participant puis redirige vers la même route dédiée.
- La route est protégée : utilisateur authentifié et présent dans `live_call_participants` avec un état `invited`, `postponed` ou `joined` uniquement.
- La page de réunion masque l’en-tête et la navigation globale du campus pour dégager l’écran d’appel.
- Une étape de pré-connexion donne accès à l’autorisation du micro/de la caméra ; les médias ne sont démarrés qu’après action explicite de l’utilisateur.
- La vignette locale est réduite et peut être déplacée ; la galerie s’adapte à la taille de l’écran.
- Vue focus et mosaïque ; le focus met en avant une vignette distante lorsqu’elle existe.
- Barre de commande fixe : micro, caméra, partage, participants, vue, chat/retour au contexte et quitter.
- Panneau participants latéral ; avatars, noms et badge vérifié y sont repris.
- Le partage d’écran existant et la synchronisation des annotations restent raccordés au même moteur d’appel.

### Transport et limites

Cette livraison ne remplace pas le mécanisme de négociation SDP/ICE conservé de la 2.4.0 et les correctifs suivants. Les appels restent en maillage pair-à-pair et le produit limite un appel à six participants. ExpressTURN gratuit continue d’utiliser `EXPRESSTURN_USERNAME`, `EXPRESSTURN_PASSWORD` et `EXPRESSTURN_SERVER` déjà configurés. Aucune Secret Key Premium n’est requise. STUN et les mécanismes de repli existants sont conservés.

La signalisation et le transport des médias sont deux parties distinctes : l’existence de la salle et des signaux ne garantit pas la disponibilité d’un chemin média. Il faut valider la connexion sur deux appareils et réseaux réels. Un TURN relay configuré ne prouve pas à lui seul qu’un candidat ICE `relay` sera sélectionné ; le navigateur peut utiliser une route directe si celle-ci fonctionne.

### Motifs UX étudiés

- Zoom documente les vues intervenant actif/galerie et les ajustements de présentation lors du partage d’écran : https://support.zoom.com/hc/en/article?id=zm_kb&sysparm_article=KB0063672
- Google Meet décrit une fenêtre Picture-in-Picture redimensionnable et déplaçable, et des commandes accessibles pendant l’appel : https://support.google.com/meet/answer/13665919?hl=en
- Google Meet documente le déplacement de l’aperçu personnel : https://support.google.com/meet/answer/10550593?hl=en

Ces documents ont servi à sélectionner des conventions de réunion et non à reproduire leur identité visuelle.

## 6. Correction complémentaire

Le lien de retour d’un appel direct utilise maintenant l’identifiant du correspondant (`context_id`) plutôt que l’identifiant du participant courant. Cela évite de revenir vers sa propre conversation, qui est interdite par la route `direct_chat`.

## 7. Migrations et données

Migrations additives exécutées par le mécanisme d’initialisation existant :

- ajout conditionnel des trois colonnes de vérification à `users` ;
- création de `user_profile_photos` ;
- création de `user_verification_audit` et de son index.

Aucune table existante n’est supprimée ; aucune donnée utilisateur, conversation, transaction ou séance n’est effacée. Pas de migration destructive à lancer manuellement. L’initialisation de l’application applique les ajouts lorsqu’elle démarre.

## 8. Variables d’environnement

Aucune nouvelle variable d’environnement n’est ajoutée pour la version 2.6.0.

Conserver les variables déjà définies, notamment :

- `EXPRESSTURN_USERNAME`
- `EXPRESSTURN_PASSWORD`
- `EXPRESSTURN_SERVER` (valeur existante : `free.expressturn.com:3478`)
- les paramètres déjà utilisés pour PostgreSQL/Supabase et les sessions.

Ne jamais mettre d’identifiants TURN, secrets Supabase ou clé Flask dans GitHub.

## 9. Tests et limites de validation

Tests exécutés dans l’environnement de préparation :

- 17 tests de contrat `test_kalytron_260_contract.py` réussis ;
- tests de contrat de l’atelier virtuel mis à jour pour 2.6.0 ;
- compilation Python (`compileall`) réussie ;
- analyse Jinja : 114 templates analysés, aucune erreur de syntaxe ;
- `node --check` réussi pour les scripts d’appel et de chat actifs ;
- analyse CSS réussie avec tinycss2 pour les feuilles globales, propriétaire et réunion ;
- vérification statique des références `url_for` : 247 noms examinés, référence spéciale `owner_advanced_console` confirmée comme endpoint explicite sur une route.

Limites : Flask n’est pas installé dans cet environnement de préparation, donc les tests d’intégration qui chargent l’application complète n’ont pas été exécutés ici. Aucun appel réel n’a été établi entre deux navigateurs/appareils sur Render dans cet environnement. La qualité de la connexion média, le changement de périphérique, la sortie/réentrée et le partage écran doivent être validés en production après déploiement.

## 10. Déploiement et retour arrière

1. Sauvegarder la base PostgreSQL avant le déploiement par précaution.
2. Remplacer le code du dépôt par les fichiers de cette archive, sans publier `.env` ni secrets.
3. Conserver les variables Render actuelles ; aucune variable nouvelle n’est nécessaire.
4. Faire un commit et pousser pour déclencher Render.
5. Vérifier la page profil, la gestion des profils vérifiés, les chats et la route de salle dédiée.
6. Recette d’appel à deux comptes sur deux appareils et deux réseaux : accepter/refuser, audio bidirectionnel, vidéo bidirectionnelle, micro/caméra marche-arrêt, vue mosaïque/focus, panneau participants, partage/arrêt du partage, raccrochage, retour au chat et nouvel appel sans alertes répétées.

Retour arrière : redéployer le code 2.5.0 précédent si une régression bloquante apparaît. Garder les nouvelles colonnes et tables en base : elles sont additives et le code 2.5.0 ne les utilise pas. Ne pas supprimer les tables pour revenir en arrière.

## 11. Fichiers modifiés ou ajoutés

**Serveur et schéma**
- `app.py` — migration additive utilisateurs/photos/audit, upload et lecture sécurisés, page propriétaire de vérification, route de réunion dédiée, métadonnées avatar/badge pour les chats et participants, lien de retour direct corrigé.
- `requirements.txt` — dépendance Pillow pour la validation et normalisation des images.

**Navigation, profil et réunion**
- `templates/base.html` — navigation regroupée, photo et badge du compte, entrée propriétaire vers les profils vérifiés, chargement du style de réunion.
- `templates/profile.html` — présentation du profil et formulaires photo.
- `templates/owner_verified_users.html` — nouvelle interface propriétaire d’attribution/révocation et historique.
- `templates/meeting_room.html` — nouvelle page de réunion isolée.
- `templates/_live_call_panel.html`, `templates/_live_call_script.html` — données de navigation, contrôles de salle, participants, redirection vers la réunion et retour au contexte.
- `templates/direct_chat.html`, `templates/community.html`, `templates/group_detail.html` — avatars, badge et accent stable par auteur.
- `static/meeting.css` — interface réunion autonome, responsive, vignette locale et panneaux.
- `static/style.css` — styles communs profil, badges et conversations.

**Version et tests**
- `VERSION.txt`, `README.md`, `CHANGELOG.md` — version et documentation actualisées.
- `test_kalytron_260_contract.py` — 17 tests de contrat propres à la version 2.6.0.
- `tests/test_virtual_coding_lab.py` — assertion de version mise à jour pour garder la suite de tests de l’atelier cohérente.
- `RAPPORT_KALYTRON_2.6.0.md` — présent rapport.

Au total, 19 fichiers sont modifiés ou ajoutés par rapport à l’archive de base, sans fichier applicatif supprimé.
