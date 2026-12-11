# Étape 7 — Réinitialisation sécurisée du campus

Cette étape ajoute un écran de réinitialisation réservé au propriétaire. L’opération exige le code propriétaire configuré dans `VAGABOND_OWNER_REGISTRATION_PIN` et la phrase exacte `REINITIALISER LE CAMPUS`. Elle est destructive et doit être utilisée uniquement après sauvegarde.

Le compte propriétaire et les paramètres globaux sont préservés. Les données opérationnelles ciblées (utilisateurs non propriétaires, cours, messages, salons, transactions, notifications et demandes, selon les relations disponibles dans la base) sont purgées; les sessions sont invalidées. Les fichiers téléversés sont également concernés.

Avant usage réel, effectuer un test sur une copie de la base et vérifier que toutes les tables métier attendues sont bien vidées. La fonction ne remplace pas une stratégie de sauvegarde/restauration.
