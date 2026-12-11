# Système commercial — Campus Numérique

## Mise en marche

Le mode commercial reste désactivé par défaut. Le propriétaire peut l’activer depuis **Gestion commerciale**. Tant qu’il est éteint, l’inscription reste gratuite ; l’étudiant demande l’accès à un nombre de cours de base et le propriétaire choisit/aléatoirise les cours publiés attribués.

## Jetons et Orange Money

- Taux initial : 1 jeton = 100 FCFA, modifiable par le propriétaire.
- Numéro de réception initial : `54513398`, modifiable.
- Les deux parcours de recharge existent : préparer une intention de paiement ou déposer une preuve après transfert. L’utilisateur indique le nombre de jetons ; le FCFA attendu est calculé automatiquement. La demande attend la vérification du propriétaire.
- Le propriétaire doit vérifier la réception effective dans l’historique officiel Orange Money, puis confirmer un montant et un nombre de jetons cohérents. Une capture d’écran ne déclenche jamais à elle seule le crédit automatique.
- Les demandes de conversion jetons→FCFA sont mises en file de règlement. Les frais élève et tuteur, la commission de plateforme et le prix en jetons de publication permanente sont paramétrables.
- Une intégration de paiement automatique nécessitera une API marchande officielle, des identifiants privés, des callbacks vérifiés et des tests de rapprochement ; elle n’est pas revendiquée dans cette version.

## Séance de tutorat

Lors de la réservation, les jetons de l’élève sont réservés en caisse. La séance possède un salon privé, un journal pédagogique et un historique exportable. Après la fin de séance, l’élève et le tuteur doivent chacun confirmer le résultat. Deux « oui » libèrent la somme vers le tuteur ; deux « non » déclenchent le remboursement ; des réponses contradictoires placent la transaction en litige à trancher par le propriétaire. Les cas d’annulation/refus ont leurs propres règles de remboursement prévues par le code.

## Cours permanents

Le tuteur doit joindre une vidéo de présentation, une description, un programme et un prix. L’élève voit l’aperçu et le prix avant l’achat. La mise en vente passe par le circuit de validation. Une vente permanente est distincte d’une séance à l’heure ; le cours publié ne peut être supprimé par le tuteur. Les changements de tarif sont soumis au délai paramétré/règle de trois jours.

## Documents et réclamations

Les dossiers CNIB/diplôme sont privés et accessibles au propriétaire seulement. Les demandes de retrait et réclamations sont historisées, et le propriétaire doit utiliser le journal d’audit pour vérifier les décisions. Ne considère pas cette version comme une solution comptable ou financière réglementaire sans vérification professionnelle des obligations applicables.


## Garantie pédagogique du tutorat (version 1.5.0)

Une séance acceptée utilise un créneau temporisé côté serveur. À la fin du créneau, le tuteur perd l’accès au chat/médias du salon et les ressources prévues deviennent visibles à l’élève, conservées pendant 72 heures par défaut. Le propriétaire peut consulter le journal et les conditions manquantes dans le suivi commercial.

Pour permettre le règlement, il faut : un mini-cours avec objectifs et contenu détaillé ; une entrée de journal du tuteur ; au moins un message du tuteur dans le salon ; une évaluation publiée avec réponses attendues et explications (5 questions par défaut, réglable entre 1 et 20) ; un devoir publié avec réponses attendues et explications pour au moins 10 questions (seuil réglable de 10 à 50). La confirmation Oui/Oui ne contourne pas ces exigences. Si elles manquent, le paiement est bloqué et le dossier est signalé au propriétaire ; le propriétaire ne peut pas forcer le paiement tant qu’un prérequis manque.

L’élève et le tuteur doivent chacun déclarer la fin de séance, puis répondre à la confirmation. Tant qu’un participant n’a pas répondu, le campus bloque les navigations internes et ramène vers la séance ; le navigateur demande confirmation avant fermeture de l’onglet. Le solde reste en caisse si la validation est incomplète ou contradictoire. Le journal de séance et les échanges sont conservés pour l’audit.

Le salon possède un chat asynchrone, le téléversement d’images/vidéos et un appel audio optionnel WebRTC durant le créneau en direct. Les médias n’attendent pas la certification pour circuler, mais le propriétaire peut les certifier avec une étiquette motivée ou les refuser. Le système n’affirme pas que WebRTC fonctionnera derrière tous les NAT/firewalls sans serveur TURN.
