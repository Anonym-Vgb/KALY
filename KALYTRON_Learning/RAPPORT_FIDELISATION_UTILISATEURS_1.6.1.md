# Rapport — Fidélisation des utilisateurs Campus Numérique 1.6.1

## Parcours d’apprentissage
- Le tableau de bord apprenant met en évidence la prochaine action, les cours en cours et la reprise, les objectifs hebdomadaires, les devoirs/séances à surveiller et des suggestions de cours non suivis.
- Les objectifs pédagogiques restent configurables par l’apprenant ; les récompenses ne doivent pas pousser à maintenir une connexion artificielle.
- Le dashboard tuteur expose les accès vers ses séances, les demandes d’apprenants et ses tarifs lorsque le mode commercial est actif.

## Centre d’assistance
- `support_tickets` et `support_ticket_messages` stockent les dossiers et leur fil de discussion.
- Les utilisateurs ne peuvent consulter que leurs propres dossiers et ne peuvent répondre à un dossier clôturé.
- Seul le propriétaire peut consulter la file générale, changer le statut et répondre au demandeur.
- Une nouvelle demande ou une réponse de l’utilisateur déclenche une notification propriétaire si les notifications propriétaire sont activées.
- Une réponse du propriétaire déclenche une notification en application à l’utilisateur.
- Les dossiers ne doivent pas contenir de mots de passe, codes d’authentification ou informations bancaires complètes.

## Mesures propriétaire
- La page Fidélisation & activité comprend le nombre agrégé de dossiers d’assistance ouverts/en cours.
- Les métriques de présence sont des indicateurs de dernier contact, pas une analyse exhaustive par cohorte.

## Limites et vérifications
- Compilation Python réussie ; 13 tests ciblés passent (fidélisation, centre d’aide, radar et thèmes) ; analyse Jinja effectuée.
- Flask manque dans l’environnement de préparation : la suite complète ne peut pas être collectée et aucun test de requête Flask réel n’a pu être exécuté ici.
- Avant mise en production : sauvegarder la base PostgreSQL, déployer en préproduction, tester la création/réponse/clôture de ticket avec deux comptes fictifs et vérifier que les utilisateurs ne peuvent pas voir le dossier d’autrui.
