# Étape 3 — Portefeuille et transferts internes de jetons

## Modifications

- Ajout d'un historique dédié aux transferts internes (`token_transfers`) avec références vers l'expéditeur et le destinataire.
- Ajout d'un formulaire de transfert depuis le portefeuille, disponible lorsque le mode commercial est activé pour les comptes élève et tuteur.
- Vérification serveur du destinataire, du rôle, de l'état du compte, de l'absence d'auto-transfert, du montant et du solde.
- Respect des restrictions/gels de portefeuille.
- Débit et crédit conditionnels dans une transaction atomique, avec deux écritures dans le grand livre et des notifications aux deux membres.
- Ajout de l'historique des transferts envoyés et reçus dans le portefeuille.
- Les demandes de jetons existantes et la recharge via vérification manuelle Orange Money sont conservées ; les transferts internes ne sont pas présentés comme des paiements en FCFA.

## Vérifications

- `python -m py_compile app.py` : réussi.
- Les tests fonctionnels n'ont pas pu être lancés car Flask n'est pas installé dans l'environnement de vérification (`ModuleNotFoundError: flask`).

## Limites à valider avant production

- Tester sur une copie de la base de données de Render et sur le moteur effectivement utilisé par le déploiement.
- Les transferts internes sont immédiats et ne peuvent pas être annulés depuis l'interface. En cas d'erreur, une correction doit passer par une procédure propriétaire auditée.
- Les paiements Orange Money restent vérifiés manuellement ; aucune intégration directe opérateur n'est prétendue.
