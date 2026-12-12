# Correctif KALYTRON Learning 2.7.1 — 12 décembre 2026

## Problèmes corrigés

### Accès aux séances de cours
- Suppression de la fenêtre bloquante « 30 minutes pour le tuteur / 10 minutes pour l'élève ».
- Le champ date/heure devient facultatif. Sans date, la séance est créée avec la date/heure courante.
- La date et la durée servent à planifier et informer ; elles ne ferment pas automatiquement la salle.
- Une salle reste accessible tant qu'elle n'est pas explicitement annulée ou terminée par l'organisateur.
- Ajout d'un accès par code privé depuis la page « Réunions & salles ». Le code ajoute l'utilisateur approuvé comme membre invité, puis le redirige vers la salle.
- L'accès direct reste limité à l'organisateur, aux personnes invitées ou aux comptes approuvés détenteurs du code.

### Appels
- La salle de session test charge maintenant `_live_call_script.html`, qui raccorde les actions des boutons aux routes de signalisation WebRTC.
- Correction du remplacement des IDs dans les URL de réunion et d'API : le remplacement fonctionnait seulement lorsque l'identifiant sentinelle était suivi d'un slash. Les chemins qui se terminaient par l'ID produisaient des URL `/999999/...` ou un mauvais identifiant et pouvaient retourner 404.
- Les identifiants de session restent générés par les routes existantes ; aucun changement de schéma d'appel n'est requis.

### Compilation C
- Le défaut `KALYTRON_C_LANGUAGE_ID` passe à `50`, correspondant à C (GCC 9.2.0) dans la liste des langages actifs de Judge0 CE consultée pour cette livraison.
- Si la valeur historique `4` est encore définie et que l'URL est exactement l'instance publique `https://ce.judge0.com`, KALYTRON la convertit en `50`.
- Pour une instance Judge0 différente, vérifier les IDs via son endpoint `/languages/` et définir explicitement `KALYTRON_C_LANGUAGE_ID` dans Render.

### Interface
- Harmonisation assistant/radar avec les couleurs KALYTRON et des contrastes explicites.
- Mode sombre noir/graphite au lieu du bleu nuit.
- Menu latéral replié sur mobile, accessible par un bouton « Navigation » avec état ARIA ; il se replie après sélection d'une page ou touche Échap.

## Variables Render

Aucune nouvelle variable n'est obligatoire. Conserver les variables existantes, notamment `DATABASE_URL`, `VAGABOND_SECRET_KEY`, `EXPRESSTURN_SERVER`, `EXPRESSTURN_USERNAME` et `EXPRESSTURN_PASSWORD`.

Variables facultatives du compilateur C :

```env
KALYTRON_CODE_RUNNER_URL=https://ce.judge0.com
KALYTRON_C_LANGUAGE_ID=50
KALYTRON_CODE_RUNNER_TOKEN=
```

Ne pas remplacer une valeur de `KALYTRON_CODE_RUNNER_URL` par une URL différente sans vérifier l'ID du langage correspondant. Ne pas publier de secrets dans GitHub.

## Tests exécutés

- `41 passed, 4 subtests passed` pour les tests de régression des corrections d'accès aux salles, sessions WebRTC, navigation mobile, thème sombre et atelier de code.
- Syntaxe Python vérifiée avec `compileall` pour `app.py`, `class_session_service.py` et `database.py`.
- 115 templates Jinja analysés sans erreur.
- 8 feuilles CSS analysées sans erreur par `tinycss2`.
- Script d'appel JavaScript passé à `node --check`.
- Test manuel du remplacement d'URL : `/meeting/999999` devient `/meeting/481` ; les chemins d'API `respond` et `signals` conservent leurs suffixes et reçoivent l'ID réel.

## Limites de validation

Flask n'était pas installé dans l'environnement de préparation ; l'application serveur complète et sa suite d'intégration n'ont donc pas pu être lancées ici. Aucun vrai appel WebRTC sur Render, à deux appareils et deux réseaux, ni exécution distante effective de C sur Judge0, n'a été certifié dans cet environnement. Après déploiement, vérifier l'accès par invitation/code, le lancement de l'appel sur la salle test et dans le chat, le transport audio/vidéo et la compilation C.

## Déploiement et retour arrière

1. Sauvegarder le dépôt Git ou créer un tag de la version actuellement en production.
2. Remplacer le contenu du dépôt par cette version 2.7.1 et pousser le commit.
3. Laisser Render redéployer et vérifier les journaux de démarrage.
4. Conserver la base PostgreSQL et toutes les variables Render existantes. Aucune migration destructive ni suppression de table n'est incluse.
5. Pour revenir en arrière, redéployer le commit précédent (2.7.0) en conservant la base et les variables.
