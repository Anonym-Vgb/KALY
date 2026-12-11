# Vagabond City 0.8.1 — Gouvernance, jetons et administration

## Changements
- Le premier compte public ne reçoit plus automatiquement le rôle propriétaire. L’inscription comporte une option propriétaire explicite, affichée uniquement tant qu’aucun propriétaire n’est enregistré. Le serveur revalide ce choix dans une transaction pour éviter deux propriétaires créés simultanément.
- L’administration est réorganisée comme un centre de pilotage : indicateurs, comptes à valider, cours effectivement soumis, demandes de jetons, réglage du coût de soumission et journal repliable. Le catalogue des cours n’est plus présenté comme une page d’élève dans l’administration.
- Le propriétaire fixe le coût en jetons d’une soumission de cours. Chaque enseignant paie ce coût lors de la soumission à validation ; les rôles propriétaire et administrateur sont exemptés. Le débit est inscrit au journal des jetons.
- Les enseignants peuvent envoyer une demande de jetons avec montant et motif. Le propriétaire peut refuser ou attribuer un montant différent, ce qui met à jour le solde et le registre des opérations et notifie l’enseignant. Une seule demande en attente par enseignant est autorisée par le flux applicatif.
- Enrichissement des suggestions de matières dans le studio de cours.

## À savoir
- Le coût initial de soumission est de 10 jetons et peut être réglé dans Administration. Un coût de 0 désactive le débit tout en conservant le flux de validation.
- La soumission est débitée à chaque nouvel envoi en validation. En cas de refus, les jetons ne sont pas remboursés automatiquement. Le propriétaire peut adapter sa politique de contribution.
- Avant de remplacer une installation existante, sauvegarder `data/`, `uploads/` et conserver `data/.secret_key`.
- Exécuter les tests sur un environnement où les dépendances du fichier `requirements.txt` sont installées : `python -m unittest discover -s tests -v`.
