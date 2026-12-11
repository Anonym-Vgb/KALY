# Rapport — Campus Numérique 1.5.0

## Changements effectués

- Séances de tutorat avec début, fin calculée côté serveur et échéance de ressources 72 heures après la séance. À l’échéance, l’accès d’écriture du tuteur est fermé ; les évaluations et le devoir deviennent visibles à l’élève. Les contrôles côté serveur priment sur le minuteur du navigateur.
- Mini-cours de séance requis (objectifs et contenu détaillé), entrée de journal et intervention du tuteur dans le salon exigées, évaluation publiée et devoir publié avec au moins 10 questions complètes. Les questions comportent toutes une réponse attendue et une explication. Seuil d’évaluation : 5 par défaut, modifiable par le propriétaire de 1 à 20 ; le devoir peut être réglé de 10 à 50.
- Le règlement automatique est bloqué si un seul prérequis pédagogique manque, même avec deux confirmations positives. En cas de carence, le dossier devient un litige ; le code du propriétaire interdit le paiement forcé lorsque les exigences manquent.
- Confirmation de fin de séance exigée des deux parties ; en attendant une réponse, les navigations internes renvoient vers la séance et le navigateur avertit avant une tentative de fermeture.
- Chat asynchrone avec photos/vidéos, journal d’activités exportable, ressources de l’élève en accès limité à 72 h, appel vocal WebRTC audio pendant le créneau actif.
- Une seule session d’authentification par compte, expiration après 5 minutes d’inactivité hors séance. Un salon de séance active maintient la session afin d’éviter une coupure au milieu d’un créneau de plusieurs heures.
- Gestion commerciale du propriétaire enrichie pour afficher les séances en cours et les critères pédagogiques manquants ; ajout de tests ciblés dans `tests/test_app.py` et d’un guide pédagogique.

## Contrôles exécutés

- `python -m py_compile app.py` : réussi.
- Compilation syntaxique de 83 gabarits Jinja (filtre `fromjson` enregistré) : 0 erreur.
- Analyse AST Python : 190 déclarations de routes littérales, sans doublon de chemin littéral ; les nouveaux points d’entrée sont présents.
- Base de données : les quatre scripts `executescript` du schéma passent sur SQLite en mémoire ; 76 tables sont créées, dont les nouvelles tables du journal de séance, de cours de séance, d’évaluations/soumissions et de signalisation vocale.
- `node --check static/sw.js` et vérification syntaxique des scripts intégrés dans `base.html` et `tutor_sessions.html` : réussis.
- `node --check static/sw.js` : réussi.
- Les tests `python -m unittest discover -s tests -v` ont été tentés, mais l’import échoue parce que Flask n’est pas installé dans l’environnement de préparation (`ModuleNotFoundError: No module named 'flask'`). L’environnement ne pouvait pas télécharger les dépendances. Il faut donc exécuter la suite dans un environnement Python avec `requirements.txt` installé avant production.

## Limites et précautions

- **Aucun commit GitHub et aucun redéploiement Render n’ont été effectués** ; le déploiement reste en pause comme demandé.
- Le mode commercial reste désactivé par défaut. Les paiements Orange Money continuent d’être validés manuellement ; l’API marchande automatique n’est pas raccordée.
- Le WebRTC audio utilise un STUN public et peut nécessiter un serveur TURN selon le réseau.
- Render gratuit avec SQLite et médias sous `/tmp` ne garantit pas la conservation des données. Ne pas recevoir de fonds réels avant migration vers une base et un stockage persistants et avant les tests de bout en bout.

## Livraison

Archive complète : `Campus_Numerique_1.5.0_Final.zip`. Lire également `PEDAGOGIE_SEANCES.md`, `COMMERCIAL_SYSTEME.md`, `CONFIGURATION_AVANT_REDEPLOIEMENT.md` et `PRODUCTION_CHECKLIST.md`.
