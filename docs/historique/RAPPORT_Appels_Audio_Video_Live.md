# Rapport — Appels audio/vidéo en direct pour Campus Numérique 1.5.1

## Fonctionnalités ajoutées

- Appels audio et vidéo WebRTC depuis le chat général, les conversations individuelles, les espaces de travail privés actifs et les séances de tutorat pendant le créneau pédagogique en direct.
- Sélection explicite des personnes à inviter (jusqu’à cinq invités plus la personne qui lance l’appel). Pour les appels directs et les séances de tutorat, l’autre personne est pré-sélectionnée.
- Chaque invité voit une invitation et choisit « Participer » ou « Remettre à plus tard ». Une invitation différée peut toujours être rejointe tant que l’appel reste ouvert. Les invitations sans réponse se terminent après dix minutes.
- Chronométrage côté serveur : heure de création/invitation, début réel (lorsqu’un deuxième participant rejoint), fin, durée de l’appel et durée individuelle de participation. L’historique affiche le mode audio/vidéo, les participants, les statuts et les durées.
- La connexion média utilise WebRTC entre navigateurs. L’application ne contient aucun `MediaRecorder` et ne conserve aucun fichier audio/vidéo de l’appel. Le serveur conserve seulement les métadonnées d’historique. Les signaux de connexion SDP/ICE sont des données techniques transitoires, supprimées à la fin de l’appel ou par le nettoyage périodique.
- Nettoyage en arrière-plan : les invitations non répondues expirent après 10 minutes ; les participants sans signal d’activité depuis cinq minutes sont marqués comme ayant quitté l’appel ; les appels sans participants actifs sont clôturés et leurs signaux transitoires purgés. Le worker réutilise le verrou/bail partagé existant pour éviter que plusieurs workers effectuent simultanément la tâche.
- En-tête de sécurité ajusté à `camera=(self), microphone=(self)`. La caméra et le micro ne sont accessibles qu’au sein du site et nécessitent l’accord du navigateur.
- Contrôle d’accès serveur par contexte et appartenance : les espaces de travail et les séances restent limités aux membres admissibles ; les signaux d’appel ne sont délivrés qu’aux participants de cet appel. Les appels simultanés qui se chevauchent sont refusés.

## Stockage et confidentialité

Les flux audio/vidéo ne sont pas enregistrés, transcrits ni envoyés comme fichiers au serveur applicatif. La base PostgreSQL conserve les lignes de l’appel et des participants pour permettre l’historique (identifiants, mode, statut, heures et durées). Les messages SDP/ICE sont stockés temporairement pour établir la connexion et sont supprimés dès la fin de l’appel ou lorsque le nettoyage ferme un appel abandonné.

## Vérifications réalisées

- `python -m py_compile app.py database.py` : réussi.
- Jinja : 88 gabarits HTML analysés, aucune erreur de syntaxe.
- Références de routes dans les gabarits : 192 références vérifiées, aucune route manquante détectée par l’analyse statique.
- Script JavaScript réutilisable des appels (`_live_call_script.html`) contrôlé par `node --check` : réussi.
- `python -m unittest tests.test_database_adapter -v` : 11 tests réussis.
- Schéma SQLite des appels : création des tables, insertion d’un appel et participants, clôture d’un appel sans réponse, conservation du statut « invité » et purge des signaux transitoires : réussis.
- Vérification statique : aucun usage de `MediaRecorder` détecté dans les gabarits et scripts de l’application.

## Limites et tests nécessaires sur Render

Flask n’est pas installé dans l’environnement de préparation et aucun accès direct à la base PostgreSQL Render n’est disponible ici. Les tests d’intégration Flask, le démarrage réel des caméras et un appel de bout en bout entre deux appareils n’ont donc pas pu être exécutés.

L’établissement WebRTC utilise actuellement des serveurs STUN publics. Cela suffit à de nombreuses connexions, mais certains réseaux d’entreprise, opérateurs mobiles ou NAT stricts peuvent nécessiter un serveur TURN ; aucune infrastructure TURN n’est configurée dans cette version. Les appels nécessitent un navigateur récent, une connexion HTTPS, une autorisation micro/caméra et que les utilisateurs restent dans le bon salon/page pour répondre à l’invitation.

Aucune variable d’environnement Render supplémentaire n’a été ajoutée. Le schéma des trois tables `live_calls`, `live_call_participants` et `live_call_signals` est créé automatiquement à l’initialisation de la base. L’application en ligne et le dépôt GitHub ne sont pas modifiés par cette archive de préparation.
