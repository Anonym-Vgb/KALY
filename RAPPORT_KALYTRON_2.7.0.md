# KALYTRON Learning 2.7.0 — Revue produit et programmation des séances

Date : 12 décembre 2026

## Résumé

La version 2.7.0 consolide les améliorations de navigation et de réunion introduites dans les versions précédentes, puis corrige le parcours de programmation d'un cours en visio. L'objectif est que le tuteur ou le propriétaire sache immédiatement où créer une séance, que les élèves reçoivent une invitation directement dans leur messagerie privée, et que la salle ouverte soit clairement identifiée comme un cours gratuit, distinct des espaces commerciaux.

## 1. Programmation d'une séance — parcours simplifié

### Accès tuteur et propriétaire

Le point d'entrée « Programmer une séance » est disponible depuis :

- l'en-tête de navigation ;
- le groupe « Réunions & salles » dans la barre latérale ;
- le tableau de bord tuteur ;
- le tableau de bord / centre de commandement propriétaire ;
- la page des séances de tutorat du tuteur ;
- la page des espaces privés, qui distingue désormais explicitement les séances de cours gratuites des salles liées à une prestation payante.

Les comptes `teacher` et `owner` peuvent créer une séance. Les comptes élèves voient « Mes invitations » au même emplacement de navigation.

### Formulaire

Le formulaire existant est conservé mais rendu plus explicite : titre, matière, objectif facultatif, date et heure au fuseau du Burkina Faso (UTC), durée, recherche d'élèves, sélection des résultats visibles, effacement rapide et compteur (30 élèves maximum). Le créateur doit sélectionner au moins un élève pour envoyer les invitations.

### Invitation par message

Pour chaque élève sélectionné, le serveur :

1. l'ajoute comme membre invité de la salle ;
2. lui envoie un message privé contenant le nom du cours, la matière, la date, la durée et le lien d'accès ;
3. crée une notification avec le même lien.

Dans la conversation privée, l'URL interne valide est transformée en bouton « Rejoindre la séance ». Le lien passe par une route authentifiée qui vérifie l'invitation et les fenêtres d'accès. L'élève peut donc rejoindre par le message reçu, sans chercher le code d'accès dans le site.

### Fenêtres d'accès

- L'organisateur peut entrer jusqu'à 30 minutes avant le début.
- L'élève invité peut entrer jusqu'à 10 minutes avant le début.
- La programmation n'effectue aucun débit de jetons et ne crée pas de contrat commercial.
- La limite serveur de 30 élèves est maintenue, indépendamment des contrôles JavaScript du formulaire.

## 2. Salle de cours après l'invitation

La salle de cours réutilise le salon de collaboration existant, avec l'appel audio/vidéo, le partage d'écran, le chat de salle, les documents et l'ordinateur C/Python déjà intégré.

La page `workspace_detail.html` distingue désormais les deux cas :

- séance de cours planifiée : libellé « Séance de cours · sans paiement », retour vers « Séances programmées », informations de date et durée, discussion de séance, documents du cours et action « Terminer la séance » ;
- espace de travail commercial : conserve ses libellés et son retour vers « Mes espaces de travail ».

Cela évite qu'un cours gratuit soit présenté comme une salle de tutorat payante ou que le bouton Retour renvoie vers une liste dans laquelle le cours n'apparaît volontairement pas.

## 3. Organisation et cohérence générale conservées

- Navigation groupée par usages : apprentissage, réunions, compétitions, tutorat, communauté/messages, administration et compte.
- Accès principal de programmation dans l'en-tête et dans l'assistant contextuel selon le rôle.
- Sous-groupes d'administration propriétaire pour diminuer la densité de liens.
- Modules du centre de commandement avancés repliés par défaut.
- Navigation par ancres dans le système commercial pour séparer paramètres, paiements, retraits, accès aux cours et séances/litiges.
- Salle de réunion indépendante du chrome général ; le chat de réunion reste dans un panneau latéral.
- Les photos de profil, le badge vérifié propriétaire et les couleurs de chat déterministes de la version 2.6.0 sont conservés.

## 4. Fichiers principaux modifiés dans cette livraison

- `app.py` : correction de syntaxe dans la fermeture automatique des séances ; conservation des contrôles de création, de validation et d'invitation existants.
- `templates/base.html` : accès directs aux séances programmées/invitations depuis l'en-tête, la barre latérale et l'assistant contextuel ; libellé uniforme « Salle de session test ».
- `templates/class_sessions.html` : clarification du fuseau horaire et des indications d'invitation.
- `templates/dashboard.html` : libellé de la salle de test cohérent.
- `templates/session_test_room.html` : description plus précise des appels audio/vidéo.
- `templates/workspace_detail.html` : salle gratuite/privée distinguée, bon lien de retour et actions/labels contextuels.
- `static/session_planner.css` : style du contexte de séance planifiée.
- `tests/test_kalytron_270_scheduling.py` : nouveaux tests de contrat sur l'accès tuteur/propriétaire, les messages privés, le contrôle d'accès et le retour de salle.
- `tests/test_kalytron_270_contract.py` : contrat de régression des fonctions de profil, vérification, chat et réunion.
- `README.md`, `CHANGELOG.md`, `VERSION.txt` : documentation de la livraison.

Les autres fonctions du projet (paiements, portefeuille, offres, cours, compétitions, modération, vérification de profils, chat, WebRTC, ExpressTURN et laboratoire de programmation) sont conservées.

## 5. Déploiement

Aucune nouvelle variable Render n'est obligatoire pour la version 2.7.0. Conserver les variables déjà configurées, notamment les variables ExpressTURN (`EXPRESSTURN_USERNAME`, `EXPRESSTURN_PASSWORD`, et l'hôte de relais défini dans le projet).

Aucune migration destructive n'est ajoutée par cette livraison. Les tables `class_sessions`, `tutor_workspaces`, `tutor_workspace_members` et `direct_messages` sont celles du modèle existant. Ne pas supprimer la base PostgreSQL.

Procédure :

1. sauvegarder le dépôt et la base de données selon la procédure habituelle ;
2. remplacer le code du dépôt avec les fichiers de cette archive ;
3. pousser les changements sur la branche reliée à Render ;
4. attendre le déploiement et contrôler les journaux Render ;
5. tester une séance avec un compte propriétaire ou tuteur et deux comptes élèves de test.

Retour arrière : redéployer le commit précédent sans restaurer une base plus ancienne, puisqu'aucune migration destructive n'est ajoutée par cette version.

## 6. Recette à effectuer après déploiement

1. Connexion avec un compte `teacher` : bouton « Programmer une séance » visible dans l'en-tête et la barre latérale.
2. Connexion avec le compte `owner` : bouton visible dans le centre de commandement et dans le menu.
3. Créer une séance de test avec un élève approuvé, une date au moins cinq minutes dans le futur et une durée de 30 à 60 minutes.
4. Vérifier que l'élève reçoit un message privé et une notification.
5. Ouvrir la conversation de l'élève et cliquer sur le bouton « Rejoindre la séance ».
6. Vérifier le comportement avant la fenêtre d'accès, puis l'accès à partir de 10 minutes avant l'heure.
7. Vérifier que l'organisateur peut ouvrir la salle jusqu'à 30 minutes avant.
8. Vérifier le chat de séance, les documents, l'ordinateur virtuel et le bouton de retour vers « Séances programmées ».
9. Démarrer l'appel depuis la salle, puis contrôler audio bidirectionnel, vidéo, partage d'écran et déconnexion sur deux appareils et deux réseaux.
10. Terminer la séance et vérifier que les notifications et l'historique ne sont pas perdus.

## 7. Limites connues et dette technique

- L'application conserve un fichier `app.py` volumineux. Sa modularisation complète est souhaitable, mais doit être conduite par étapes avec une couverture d'intégration avant de déplacer les routes et les services.
- Les photos de profil de la version précédente sont normalisées en JPEG et conservées en base. Un stockage objet (Supabase Storage ou R2) reste recommandé quand le volume d'utilisateurs et de photos augmentera ; cette livraison ne crée pas de bucket ni de variable fictive.
- Les appels restent sur l'architecture pair-à-pair actuelle et sont limités à six participants. Un SFU est à considérer avant les conférences plus larges.
- Le code C est envoyé à un runner Judge0 configuré ; Python s'exécute localement dans le navigateur. Le runner C externe doit être choisi et dimensionné en fonction des exigences de confidentialité et de disponibilité.
- L'environnement de préparation ne contient pas Flask. La compilation Python, l'analyse Jinja, les vérifications CSS/JavaScript et les tests de contrats ci-dessous sont réalisables, mais la suite d'intégration Flask et les appels réels multi-appareils doivent être exécutés après déploiement.

## 8. Vérifications réalisées

- `python -m py_compile app.py class_session_service.py` : réussi.
- Analyse Jinja : 115 modèles analysés.
- Analyse CSS avec tinycss2 : 7 feuilles, aucune erreur de parsing.
- `node --check` : trois scripts JavaScript statiques et le script d'appel analysés.
- Tests ciblés : 66 réussis, 4 sous-tests réussis.
- Application Flask complète : non exécutée dans l'environnement de préparation, Flask n'étant pas installé.
- Appel réel entre deux appareils/réseaux Render : non exécuté ; doit être validé dans la recette de production.
