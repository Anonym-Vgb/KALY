# Guide — séances pédagogiques Campus Numérique 1.5.0

## Parcours

1. L’élève réserve une offre de tutorat : les jetons passent en caisse et ne sont pas immédiatement attribués au tuteur.
2. Le tuteur accepte la demande. Le serveur fixe les bornes de la séance selon le nombre d’heures prévu et enregistre une expiration des ressources 72 heures après la fin.
3. Pendant le créneau, tuteur et élève utilisent le chat, peuvent partager des photos et vidéos, tenir le journal et activer l’appel vocal. Le tuteur remplit le mini-cours, puis publie une évaluation et un devoir. L’évaluation a cinq questions par défaut (paramètre modifiable) ; le devoir a au moins dix questions complètes. Chaque question doit préciser la réponse attendue et la méthode/explication.
4. Les devoirs et l’évaluation restent invisibles pour l’élève jusqu’à l’heure de fin. À l’échéance, le serveur ferme le salon du tuteur, le salon de l’élève passe en lecture seule et les ressources sont dévoilées. La séance et l’accès aux ressources expirent à 72 heures par défaut côté participant.
5. Les deux participants enregistrent la fin, puis répondent Oui ou Non. Oui/Oui libère le paiement seulement si tous les critères pédagogiques sont satisfaits ; Non/Non rembourse l’élève ; toute autre combinaison crée un litige et conserve les jetons en caisse. Le propriétaire examine les litiges et peut consulter le journal.

## Journal de séance

Les entrées contiennent l’auteur, le type, le sujet, les activités, les acquis/difficultés, le travail à faire et les prochaines étapes. Les événements système gardent la trace de l’acceptation, du dépassement du temps, des confirmations et de la décision de règlement. L’export CSV sert de trace de contrôle, pas de preuve financière bancaire.

## Appel vocal

Le navigateur demande la permission du microphone. L’élève lance l’appel et le tuteur le rejoint. La page doit être servie en HTTPS. WebRTC utilise un STUN public pour essayer d’établir une connexion directe ; des réseaux mobiles, NAT stricts ou pare-feu peuvent demander un serveur TURN, qui n’est pas inclus dans cette livraison. Le chat écrit reste le moyen de secours.

## Limites connues avant production

- Un test d’intégration complet doit être exécuté après `pip install -r requirements.txt` avec `python -m unittest discover -s tests -v`. L’environnement de préparation ne disposait pas de Flask et ne pouvait télécharger les dépendances ; on ne prétend donc pas avoir exécuté les tests Flask ici.
- Sur l’offre gratuite Render, le stockage local `/tmp` est temporaire. Déplacer la base et les médias vers un stockage durable avant de traiter des fonds réels.
- Les paiements Orange Money sont confirmés manuellement à partir de l’historique du compte, sauf raccordement ultérieur à une API marchande officielle vérifiée. Une capture d’écran seule n’est jamais considérée comme une confirmation de réception.
