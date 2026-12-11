# Rapport de livraison — Campus Numérique 1.4.0

Date de préparation : 21 octobre 2026. Le déploiement reste volontairement en pause.

## Ajout principal

La version 1.4.0 ajoute un salon privé à chaque séance de tutorat payante. Il permet des échanges textuels et le partage d’images/vidéos pendant la séance. Le message et la pièce jointe sont conservés ensemble ; l’accès aux fichiers passe par une route authentifiée qui vérifie que l’utilisateur est un participant ou le propriétaire. Les médias sont visibles immédiatement par les deux participants et peuvent être examinés ensuite par le propriétaire. Celui-ci peut certifier un média avec un label explicite ou le refuser avec un motif. Les médias refusés sont masqués aux autres participants, la trace de contrôle étant conservée.

Le journal pédagogique garde sujet, activités réalisées, acquis/difficultés, devoirs, prochaines étapes et événements système. L’envoi d’un message/média de séance est également enregistré comme événement au journal. Un export CSV rassemble le journal et les échanges, avec la séance, ses dates, sa durée, son tarif, les auteurs et les pièces jointes.

## Fonctionnalités conservées

- Marque Campus Numérique, environnement Render gratuit et mode commercial désactivé par défaut.
- Paramétrage propriétaire du cours de base, jetons, tarif (1 jeton = 100 FCFA par défaut), numéro Orange Money et commissions/frais.
- Recharges par preuve et vérification manuelle, réserves de jetons, séances payantes avec double confirmation et résolution de litige.
- Inscription gratuite, suivi de demande sans connexion de campus, accueil guidé par rôle, session unique et durée forcée de cinq minutes.
- Création de cours permanents avec vidéo de présentation, aperçu du contenu et prix avant achat, circuit de certification et politique de non-suppression après publication.
- Dossiers tuteurs privés, réclamations, seuil de jugement et administration propriétaire.
- Dix laboratoires avec 100 expériences ajoutées.

## Contrôles réalisés

Les contrôles de cette préparation comprennent compilation Python, analyse Jinja, références de routes, vérification du fichier YAML et exécution du DDL SQLite sur une base en mémoire. Ils ne remplacent pas les tests fonctionnels en conditions réelles. Les tests d’intégration Flask n’ont pas pu être exécutés dans cet environnement, car Flask n’est pas installé et la connexion au dépôt de dépendances était indisponible. Il faudra exécuter `pip install -r requirements.txt` puis `python -m unittest discover -s tests -v` sur une machine avec réseau ou dans un environnement CI avant production.

## Limites et sécurité

1.4.0 ne prétend pas vérifier automatiquement Orange Money. La capture est une preuve déposée, et le propriétaire doit voir le crédit réel dans l’historique marchand avant d’octroyer des jetons. Une automatisation nécessitera un vrai accès API marchand et des callbacks signés.

Les pièces d’identité et diplômes sont très sensibles : accès propriétaire uniquement, pas de diffusion externe, suppression/retention à définir. Les chemins `/tmp` de l’offre gratuite Render sont éphémères ; les comptes, transactions, messages et médias peuvent être perdus au redémarrage/déploiement. Pour un lancement commercial réel, prévoir une base et un stockage durables avec sauvegardes.

Aucun déploiement ni push GitHub n’a été fait.
