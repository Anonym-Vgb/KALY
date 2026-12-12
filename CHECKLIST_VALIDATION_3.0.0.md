# KALYTRON Learning 3.0.0 — Validation après déploiement

Cette liste distingue les contrôles locaux des essais qui nécessitent le site déployé et au moins deux appareils.

## A. Avant le déploiement

- [ ] Télécharger et conserver une copie de la version actuellement déployée.
- [ ] Vérifier que le dépôt GitHub contient les fichiers de l'archive 3.0.0.
- [ ] Ne pas supprimer/recréer la base PostgreSQL Render.
- [ ] Conserver les variables `DATABASE_URL`, `VAGABOND_SECRET_KEY`, `SUPABASE_*` et `EXPRESSTURN_*` déjà configurées.
- [ ] Vérifier que Render termine le build et le démarrage sans erreur.

## B. Contrôles après déploiement

- [ ] Ouvrir `/health` : le statut doit être `ok`.
- [ ] Se connecter avec un compte étudiant.
- [ ] Se connecter avec un compte tuteur.
- [ ] Vérifier les menus, le tableau de bord, les cours et les pages de profil.
- [ ] Vérifier que le thème clair et le thème sombre restent lisibles.
- [ ] Vérifier les pages sur un téléphone en portrait puis en paysage.
- [ ] Ouvrir la page de vérification MFA propriétaire si cette protection est activée.

## C. Essai visio obligatoire sur deux appareils

Utiliser deux comptes approuvés distincts, idéalement un ordinateur et un téléphone, sur deux réseaux différents si possible.

- [ ] Démarrer un appel audio depuis l'appareil A.
- [ ] Accepter l'appel depuis l'appareil B.
- [ ] Vérifier que A entend B.
- [ ] Vérifier que B entend A.
- [ ] Vérifier que le bouton « Activer le son des participants » apparaît si l'autoplay est bloqué, et qu'il rétablit réellement le son après un clic.
- [ ] Couper puis rétablir le microphone de A ; vérifier le résultat sur B.
- [ ] Répéter le test dans le sens B vers A.
- [ ] Démarrer un appel vidéo et vérifier caméra + audio dans les deux sens.
- [ ] Tester le changement de microphone/caméra dans l'aperçu avant de rejoindre.
- [ ] Partager l'écran, arrêter le partage, puis recommencer.
- [ ] Ouvrir et utiliser le chat de réunion.
- [ ] Quitter depuis A ; vérifier que A revient au tableau de bord et que B reçoit l'état de fin.
- [ ] Refaire un appel, puis quitter depuis B.
- [ ] Recharger une ancienne URL de réunion terminée ; vérifier la redirection vers le tableau de bord, sans page 404.
- [ ] Vérifier l'historique des appels et les durées.

## D. Stockage — point bloquant avant les fichiers importants

Le fichier `render.yaml` actuel place les téléversements et le répertoire de données sous `/tmp`. Sur Render Free, ce stockage n'est pas durable. Avant d'utiliser les fichiers de cours, justificatifs, documents privés ou médias comme seule copie :

- [ ] Choisir un stockage persistant compatible avec le plan Render ou un stockage objet (R2/S3/Supabase Storage).
- [ ] Configurer le fournisseur et ses secrets côté hébergeur.
- [ ] Migrer les fichiers existants si nécessaire.
- [ ] Tester l'envoi, l'accès autorisé, le téléchargement, la suppression et la restauration après redéploiement.

## E. Rapport d'incident à conserver

En cas d'échec, noter : date/heure UTC, appareil, navigateur/version, réseau (Wi-Fi/4G), compte A/B, action effectuée, message affiché et journaux Render correspondants. Ne jamais partager les mots de passe, clés Supabase, secrets ExpressTURN ou cookies de session.
