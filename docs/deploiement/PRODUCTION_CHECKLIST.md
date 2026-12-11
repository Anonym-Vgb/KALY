# Checklist avant ouverture publique

- [ ] Installer sur une machine de test propre et lancer les tests d’intégration Flask.
- [ ] Tester inscription du propriétaire, comptes en attente, approbation, suspension et rôles.
- [ ] Tester les contrôles d’accès en essayant d’ouvrir directement les URLs de cours, leçons, fichiers, messages et copies d’autres utilisateurs.
- [ ] Vérifier les tentatives d’évaluation, le temps côté serveur et la soumission de duel à la sortie de page. Tester aussi perte de réseau et fermeture brutale.
- [ ] Tester XP, conversion 100 XP → 10 jetons, récompenses de duel, récompenses de compétition, et absence de double récompense.
- [ ] Tester la création de groupe et son approbation par le propriétaire.
- [ ] Tester les conversations, les journaux de modération et la politique de confidentialité.
- [ ] Vérifier les fichiers téléversés, taille maximale, extensions, téléchargements et sauvegardes.
- [ ] Tester la restauration de la base, de la clé secrète et du dossier uploads.
- [ ] Ajouter limitation de débit, politique de mots de passe, récupération de compte, authentification multifacteur, scan antivirus et tests d’intrusion.
- [ ] Préparer un serveur WSGI de production, HTTPS, stockage privé, surveillance et sauvegardes automatisées.
- [ ] Préparer les conditions d’utilisation, confidentialité, propriété intellectuelle et règles de modération.
- [ ] Garder les abonnements, encaissements Mobile Money et versements désactivés jusqu’à validation juridique et contractuelle.
- [ ] Précréer/sécuriser le compte propriétaire avant toute ouverture publique ; ne pas laisser le premier compte public devenir propriétaire.


## Vérifications ajoutées avant publication
- [ ] Lecteur intégré testé avec une vidéo MP4/WebM et des liens YouTube/Vimeo ; URL externe invalide traitée proprement.
- [ ] La console propriétaire « Modération contenus » n’est pas accessible aux administrateurs, tuteurs ou étudiants.
- [ ] Le propriétaire peut supprimer chaque catégorie de publication ; les fichiers associés sont supprimés du stockage et les suppressions sont journalisées.
- [ ] Suppression d’un cours vérifiée avec évaluations, tentatives, devoirs, rendus et ressources associés ; sauvegarde restaurée dans un environnement de test.
- [ ] Déploiement Gunicorn + HTTPS vérifié ; base et téléversements conservés après redémarrage/redéploiement.
- [ ] Politique de confidentialité expliquant la modération, notamment l’accès aux messages privés.
- [ ] Suppression propriétaire testée pour évaluations, devoirs, compétitions, profils de tuteurs et demandes de groupes.

- [ ] Vérifier le masquage/réaffichage de cours par le propriétaire et l’inaccessibilité publique d’un cours masqué.
- [ ] Tester les aperçus PDF, DOCX, XLSX, image, texte et vidéo avec des fichiers de test non sensibles.
- [ ] Tester l’association d’une ressource à une leçon et vérifier que les contrôles d’accès sont appliqués à la page d’aperçu et à l’URL du fichier.
- [ ] Tester le quiz de compétition : barème, correction, explications, tentative unique et récompense non dupliquée.
- [ ] Tester mode nuit, menu mobile et compteurs de messages/notifications sur téléphone et ordinateur.
- [ ] Vérifier les quotas d’upload vidéo de l’hébergeur ; configurer stockage durable pour `uploads/`.


## Version 1.5.0 — vérifications avant activation commerciale
- [ ] Exécuter `python -m unittest discover -s tests -v` dans un environnement avec les dépendances de `requirements.txt`.
- [ ] Tester acceptation de séance, minuteur serveur, perte des droits du tuteur à l’échéance et accès 72 heures de l’élève.
- [ ] Tester paiement bloqué lorsque mini-cours, journal, message tuteur, évaluation ou devoir sont absents.
- [ ] Tester les trois issues Oui/Oui, Non/Non et réponses contradictoires, en vérifiant le grand livre de jetons.
- [ ] Tester photo, vidéo, refus et certification des médias, appel vocal sur plusieurs réseaux et casque.
- [ ] Choisir une base persistante et un stockage de médias durable ; ne pas utiliser le stockage `/tmp` éphémère pour des transactions réelles.
