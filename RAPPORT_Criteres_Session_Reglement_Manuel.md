# Campus Numérique 1.5.6 — Critères de séance et règlement manuel

## Objectif

Cette mise à jour prolonge la version de travail 1.5.5 (actualisation live). Elle permet à l'élève de fixer les critères pédagogiques à respecter pour chaque demande de séance et conserve la décision financière finale au propriétaire.

## Fonctionnalités intégrées

- Le formulaire de demande de séance et les demandes du marché du tutorat permettent de définir le nombre d'évaluations (0 à 2), le nombre de devoirs (0 à 2), le seuil minimal de présence technique du tuteur sur la page de séance (0 à 100 %) et des critères complémentaires en texte libre.
- Les critères suivent la séance acceptée et sont conservés pour les séances issues du marché, les réservations directes et les séances d'un programme mensuel. Pour les demandes issues du marché, la durée acceptée est celle de la proposition du tuteur choisie par l'élève.
- Le contrôle avant START exige le mini-cours et les ressources correspondant exactement aux nombres choisis pour cette séance. Les exigences de qualité/minimum de questions restent réglables par le propriétaire via les paramètres commerciaux existants.
- À la clôture, le rapport de Bot Campus compare les ressources et les signaux techniques aux critères convenus. Les critères libres sont clairement marqués comme nécessitant un examen humain ; le bot ne prétend pas pouvoir vérifier automatiquement une phrase arbitraire.
- Dans **Gestion commerciale → Sessions**, les boutons **Payer le tuteur** et **Rembourser l'élève** sont proposés pour toute séance terminée en attente de règlement ou en litige, même si certaines conditions pédagogiques ou confirmations sont manquantes.
- Le propriétaire conserve la décision finale. Si le paiement déroge à un ou plusieurs critères ou à une confirmation absente/négative, le formulaire exige une case d'autorisation explicite et un motif d'au moins 10 caractères. Les remboursements restent possibles avec un motif. Les décisions sont inscrites au journal d'audit et une seconde opération de règlement est refusée.
- Les gels de portefeuille et les blocages de transaction restent prioritaires : les boutons n'autorisent pas à contourner un gel de portefeuille ou une suspension de transaction. Il faut d'abord lever ce blocage par les contrôles de gouvernance.
- Les notifications adressées au tuteur lors d'une réservation indiquent désormais les nombres d'évaluations et de devoirs réellement convenus, au lieu d'indiquer systématiquement « trois ressources » ou « deux évaluations et un devoir ».

## Contrôles réalisés localement

- `py_compile app.py database.py` : réussi.
- Analyse Jinja : 95 gabarits HTML analysés sans erreur de syntaxe.
- Vérification statique des requêtes : 916 appels SQL à chaîne et tuple littéraux comparés ; aucun décalage détecté entre le nombre de marqueurs `?` et celui des paramètres.
- Test isolé de `session_pedagogy_check` et `session_preparation_check` avec une séance test de 3 h, 1 évaluation et 1 devoir : l'application n'exige pas d'éléments supplémentaires au-delà des critères enregistrés ; le contrôle signale correctement une durée effective trop courte.
- Contrôle complémentaire : le texte libre reste une condition à vérifier explicitement par le propriétaire tant qu'il n'est pas marqué comme examiné.

## Limites

Flask n'est pas installé dans l'environnement de préparation. Les tests d'intégration complets, la connexion à la base PostgreSQL réelle sur Render, la publication complète d'une séance et un règlement réel n'ont donc pas été exécutés. Les résultats ci-dessus sont les vérifications statiques et les tests isolés réellement effectués ; ils ne garantissent pas à eux seuls l'absence de régression en production.

## Déploiement

1. Extraire l'archive cumulative.
2. Remplacer les fichiers du dépôt local `Documents\GitHub\-Academie-numerique`, sans supprimer `.git`.
3. Dans GitHub Desktop, créer un commit, puis Push origin.
4. Attendre que Render affiche `Live`.
5. Tester avec un compte étudiant et un compte tuteur : créer une séance avec 1 évaluation et 1 devoir, la préparer, la terminer, soumettre les confirmations et vérifier le rapport et les boutons du propriétaire.

Aucune nouvelle variable d'environnement n'est nécessaire pour cette mise à jour.
