# KALYTRON Learning 2.7.1 — Correctifs de salles, appels, thème et mobile

## Correctifs livrés

### Salles de cours
- L'accès n'est plus conditionné par une fenêtre de 30 minutes pour l'organisateur et 10 minutes pour les élèves.
- La date/heure devient facultative ; si elle est vide, la séance est enregistrée à l'heure courante.
- La date et la durée restent des informations de planning et ne ferment plus automatiquement la salle.
- L'organisateur peut accéder à la salle dès sa création ; les élèves invités peuvent la rejoindre immédiatement.
- Ajout d'un formulaire « Rejoindre avec le code privé ». Le code permet à un compte approuvé de rejoindre une salle active.
- La salle reste ouverte jusqu'à son annulation ou sa clôture explicite par l'organisateur.

### Appels audio/vidéo
- Le panneau de la salle de session test charge maintenant le script WebRTC, auparavant absent de cette page.
- Correction du remplacement de l'identifiant d'appel dans les URL. L'ancien code ne remplaçait l'identifiant sentinelle que si un slash suivait ; les chemins qui se terminaient directement par l'ID étaient mal construits et pouvaient retourner 404.
- Le mécanisme SDP/ICE et la configuration ExpressTURN sont conservés.

### Compilateur C
- La valeur par défaut du compilateur C sur Judge0 CE public passe à `KALYTRON_C_LANGUAGE_ID=50` (C/GCC 9.2.0 dans la liste active consultée pour cette version).
- Une ancienne valeur `4` est automatiquement convertie en `50` uniquement lorsque le service utilisé est exactement `https://ce.judge0.com`.
- Avec une instance Judge0 différente, vérifier l'ID actif dans `/languages/` et le définir explicitement.

### Interface
- L'assistant et le radar adoptent les couleurs prune/ivoire/sauge/vermillon de KALYTRON et un contraste plus lisible.
- Le mode sombre utilise désormais le noir/graphite au lieu du bleu nuit.
- Sur mobile, la barre latérale est repliée par défaut derrière un bouton « Navigation », avec ouverture/fermeture accessible au clavier et repli automatique après navigation.

## Fichiers importants modifiés
- `app.py` : dates optionnelles, accès par code, suppression de la barrière horaire, conservation des salles jusqu'à clôture, ID Judge0 C.
- `templates/class_sessions.html` : code privé et date facultative.
- `templates/session_test_room.html` : chargement du script d'appel.
- `templates/_live_call_script.html` : correction de construction d'URL d'appel.
- `templates/base.html` : commande de navigation mobile et chargement du thème complémentaire.
- `templates/workspaces.html` : libellé explicite de prestation payante.
- `static/release_271_polish.css` : palette, contrastes, mode sombre noir, panneau mobile.
- `.env.example`, `README.md`, `VERSION.txt`, `CHANGELOG.md` et guides : actualisation de version et configuration.
- `tests/test_kalytron_271_fixes.py` et tests de contrats concernés : régressions ajoutées et assertions versionnées.

## Variables Render
Aucune nouvelle variable n'est requise. Conserver les variables déjà présentes, notamment `DATABASE_URL`, `VAGABOND_SECRET_KEY`, `EXPRESSTURN_SERVER`, `EXPRESSTURN_USERNAME` et `EXPRESSTURN_PASSWORD`.

Pour le compilateur C public, ces paramètres facultatifs sont recommandés :

```env
KALYTRON_CODE_RUNNER_URL=https://ce.judge0.com
KALYTRON_C_LANGUAGE_ID=50
KALYTRON_CODE_RUNNER_TOKEN=
```

Ne jamais mettre les secrets ExpressTURN ou les tokens Judge0 dans GitHub. Ne pas remplacer les secrets existants par des valeurs vides.

## Vérifications
- `python -m pytest -q --ignore=tests/test_app.py` : **210 passed, 4 subtests passed**.
- `python -m compileall -q app.py class_session_service.py database.py` : réussi.
- Analyse de **115 templates Jinja** : aucune erreur de syntaxe.
- Analyse de **8 feuilles CSS** avec `tinycss2` : aucune erreur.
- `node --check` sur le script WebRTC : réussi.
- Vérification du remplacement des URL : `/meeting/999999` devient `/meeting/481` ; les URL d'API conservent correctement leurs suffixes `respond` et `signals`.

## Limites connues
- `tests/test_app.py` n'a pas été exécuté : Flask n'est pas installé dans l'environnement de préparation. La suite d'intégration de l'application complète reste donc à exécuter dans un environnement disposant des dépendances du projet.
- Aucun appel WebRTC réel sur Render entre deux appareils/réseaux n'a été certifié ici.
- Aucun appel au service Judge0 distant n'a été effectué depuis l'environnement de préparation ; la compatibilité du langage C est basée sur l'ID actif annoncé par l'API Judge0 CE consultée pour cette livraison.

## Déploiement
1. Créer un commit/tag de la version actuellement en production.
2. Remplacer le contenu du dépôt avec cette archive et pousser le commit.
3. Laisser Render redéployer.
4. Ne pas supprimer PostgreSQL et conserver toutes les variables Render actuelles.
5. Tester : création d'une salle sans date, invitation, accès par code, salle de test, appel depuis le chat, compilation C, navigation mobile et mode sombre.

## Retour arrière
Redéployer le commit/tag précédent (2.7.0) en conservant la même base PostgreSQL et les variables Render. Aucun effacement de données ni migration destructive n'est inclus dans ce correctif.
