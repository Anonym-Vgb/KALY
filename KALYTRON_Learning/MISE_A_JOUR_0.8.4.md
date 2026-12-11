# Mise à jour 0.8.4 — Permissions, chat et laboratoires avancés

## Correctifs prioritaires

- Le chat général et le chat privé renouvellent leur jeton CSRF avant l’envoi, transmettent `X-CSRFToken` et traitent les réponses JSON sans recharger toute la page.
- Les pages HTML n’utilisent pas de cache intermédiaire afin de réduire les jetons CSRF périmés.
- Le menu vertical de gauche est adapté au rôle et aux droits autorisés. Les accès rapides aux devoirs, compétitions, ressources et outils de gestion ne s’affichent que si les permissions correspondantes sont accordées.
- Les notifications visuelles disparaissent automatiquement. Les compteurs de messages non lus sont actualisés périodiquement.
- La position de défilement est préservée sur les soumissions de formulaire quand le navigateur peut la restaurer sans interférer avec la navigation.

## Gouvernance et permissions

- Le rôle administrateur est distinct du propriétaire et reste sous son contrôle.
- Le propriétaire peut régler les autorisations par fonctionnalité : inscriptions, surveillance, examens des cours, gestion des cours, groupes, jetons, devoirs, compétitions, ressources, profils de tuteurs, modération et paramètres.
- Les permissions sont vérifiées côté serveur. Les droits `manage_assignments` et `manage_resources` permettent des opérations ciblées sans donner automatiquement les droits complets `manage_courses`.
- Une demande pour devenir administrateur doit être approuvée par le propriétaire. Un administrateur ne peut pas nommer ou modifier un autre administrateur ni approuver la nomination d'un administrateur.
- L’inscription propriétaire nécessite la clé `0209` par défaut. En production, définir `VAGABOND_OWNER_REGISTRATION_PIN` via l’environnement, limiter l’accès à cette phase d’installation et ne pas publier la clé. Un mécanisme limite les tentatives (5 échecs dans une fenêtre de 15 minutes déclenchent un blocage temporaire de 30 minutes pour l’adresse source, dont seul un condensat est conservé).
- Une fois le propriétaire créé, l’option correspondante disparaît du formulaire d’inscription. La transaction SQLite et la re-vérification préviennent deux revendications simultanées.

## Laboratoires

- **Mathématiques :** saisie d’une fonction, préréglages, visualisation 2D interactive, calcul numérique de dérivée et d’intégrale, recherche approchée de racines et export CSV.
- **Physique :** trajectoire d’un projectile, oscillateur harmonique, loi d’Ohm, puissance et associations de résistances, avec paramètres et graphiques.
- **Python scientifique :** exécution Pyodide dans le navigateur avec exemples NumPy/Matplotlib, sortie texte et téléchargement du graphique généré.
- Les bibliothèques de visualisation/calcul sont chargées depuis des CDN ; les fonctionnalités correspondantes ont besoin d’une connexion Internet. Le code saisi dans le laboratoire Python s’exécute dans le navigateur : ne pas y saisir de mots de passe, clés API ou secrets.

## Références officielles étudiées

- Flask-WTF — protection CSRF et en-tête `X-CSRFToken` pour les requêtes AJAX : https://flask-wtf.readthedocs.io/en/latest/csrf/
- Desmos — expression, points et courbes interactives : https://help.desmos.com/hc/en-us/articles/4406040715149-Getting-Started-Desmos-Graphing-Calculator
- GeoGebra — graphique, tables, calcul formel et calcul intégral/différentiel : https://help.geogebra.org/hc/en-us/articles/10445800380957-GeoGebra-Tools-and-Features-An-Overview
- Plotly.js — visualisations interactives et scientifiques : https://plotly.com/javascript/scientific-charts/
- Pyodide — Python dans le navigateur, incluant des bibliothèques scientifiques portées : https://pyodide.org/en/stable/index.html
- PhET — simulations scientifiques interactives et exploration par paramètres : https://phet.colorado.edu/
- Slack — sélection d’émojis et réactions de conversation : https://slack.com/help/articles/202931348-Use-emoji-and-reactions
- Bootstrap — notifications temporaires/toasts accessibles : https://getbootstrap.com/docs/5.2/components/toasts/
- W3C WCAG — recommandations de contraste : https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html

Les références ont servi à orienter les choix de conception et ne signifient pas que tous les outils ou fonctionnalités des sites cités sont reproduits intégralement.

## Contrôles et limites

Contrôles statiques réalisés pour cette révision : compilation syntaxique Python, analyse Jinja des 56 gabarits, audit des références de routes `url_for`, vérification syntaxique de scripts JavaScript intégrés ciblés, initialisation du schéma SQLite en mémoire et contrôle d’intégrité SQLite.

**La suite d’intégration Flask n’a pas pu être exécutée dans l’environnement de travail**, car Flask n’y est pas installé et le dépôt de paquets n’est pas accessible. Les contrôles statiques ne remplacent pas un essai du site lancé dans l’environnement réel.

Avant mise à jour : sauvegarder la base SQLite, `data/.secret_key`, les variables d’environnement et `uploads/`. Après installation, tester sur un environnement de préproduction : inscription propriétaire, blocage de PIN, approbation des comptes, chaque combinaison de permissions administrateur, envoi dans les deux chats, notifications, affichage sombre et chaque laboratoire.
