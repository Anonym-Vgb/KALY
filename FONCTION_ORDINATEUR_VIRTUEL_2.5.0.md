# KALYTRON Learning 2.5.0 — Ordinateur virtuel et salle de session test

## Ce qui est ajouté

- **Salle de session test** (`/session-test`) : disponible à tout compte approuvé et connecté. Les appels restent sur invitation, avec un maximum de six participants. La salle n'ouvre aucune séance commerciale, ne débite aucun jeton et ne crée pas de faux tuteur.
- **Mini-ordinateur de programmation** dans les salles privées, les séances payantes en direct, la salle test et les pages de leçon. Le panneau peut être ouvert/fermé et agrandi sans quitter le cours.
- Deux langages : **C** et **Python**, avec éditeur, entrée standard, console, sauvegarde locale et téléchargement du fichier source.
- **Python** s'exécute dans un Web Worker du navigateur à l'aide de Pyodide/WebAssembly. Le premier lancement télécharge le moteur depuis le CDN Pyodide ; l'appareil doit donc avoir accès à Internet. Une limite de 10 secondes arrête le worker en cas d'exécution trop longue.
- **C** est envoyé depuis le backend KALYTRON à une API Judge0 compatible. Le binaire n'est jamais exécuté directement sur Render. Les limites demandées à l'exécuteur sont de 1 seconde CPU, 5 secondes murales et 128 Mo de mémoire, avec limites de pile/processus/fichier.

## Salle test : règles d'accès

L'URL est `/session-test`. Elle passe par `login_required` : « accessible à tous » signifie ici tous les utilisateurs dont le compte est **approuvé** et qui sont connectés, conformément à la règle d'approbation des comptes de KALYTRON. Les utilisateurs en attente ne peuvent pas accéder aux espaces privés ni aux appels.

Les participants se choisissent explicitement dans la liste avant de lancer un appel. Il n'y a pas de diffusion audio/vidéo publique automatique. Les appels sont limités à six personnes. La salle utilise le contexte `workspace` avec l'identifiant réservé `0` ; les espaces tutoriels réels possèdent un identifiant positif. Cela réutilise les tables et contraintes d'appel déjà présentes et **ne requiert pas de migration SQL**. Aucun enregistrement de séance payante n'est créé.

Dans cette salle test, tout participant qui a rejoint un appel vidéo peut démarrer le partage d'écran. Dans les séances commerciales, la règle existante — partage piloté par le formateur autorisé — reste inchangée.

## Confidentialité et données

- Les brouillons et les données d'entrée de l'éditeur sont stockés dans le `localStorage` du navigateur, par compte, salle et langage. Ils ne sont pas synchronisés entre les participants et ne sont pas enregistrés dans PostgreSQL.
- Le code Python est exécuté localement dans le navigateur. Les bibliothèques additionnelles doivent être installées explicitement dans le code (et peuvent ne pas être disponibles dans le runtime WebAssembly).
- Le code C et l'entrée standard sont envoyés au service de compilation configuré. Ne jamais saisir de mots de passe, clés API, données personnelles ou secrets dans l'éditeur C. Les sorties affichées sont limitées en taille.
- La session Flask garde uniquement les jetons de compilation nécessaires à la récupération des résultats. Chaque jeton est lié à la session de l'utilisateur. Le code source n'est pas ajouté aux journaux KALYTRON.
- Les fonctions audio/vidéo restent celles de la signalisation WebRTC existante. La salle test ne signifie pas que les appels sont enregistrés ; KALYTRON ne stocke pas les pistes média.

## Configuration C sur Render

L'atelier est utilisable avec la configuration par défaut de l'instance publique Judge0 :

```text
KALYTRON_CODE_RUNNER_URL=https://ce.judge0.com
KALYTRON_C_LANGUAGE_ID=50
```

Variable facultative :

```text
KALYTRON_CODE_RUNNER_TOKEN=
```

- `KALYTRON_CODE_RUNNER_URL` : URL HTTPS de toute instance Judge0 compatible. Si elle est absente, KALYTRON prend `https://ce.judge0.com`.
- `KALYTRON_CODE_RUNNER_TOKEN` : jeton facultatif transmis dans l'en-tête `X-Auth-Token`, à utiliser avec une instance privée qui le prend en charge.
- `KALYTRON_C_LANGUAGE_ID` : identifiant du langage C côté instance Judge0 ; valeur par défaut `50` pour C (GCC 9.2.0) dans la liste des langages actifs Judge0 CE consultée en décembre 2026. Les identifiants peuvent différer sur un service autohébergé.

**Limite importante :** l'API publique Judge0 n'a pas de garantie de disponibilité et sa documentation la destine aux petits projets/tests. Elle peut être soumise à des quotas ou à des changements. Avant une ouverture à grande échelle, déployer une instance Judge0 dédiée, la protéger par un jeton et régler les limites de ressources. Ne pas promettre un quota public fixe.

Documentation technique :
- Pyodide : https://pyodide.org/en/stable/
- API Judge0 : https://ce.judge0.com/

## Déploiement

1. Sauvegarder le dépôt et garder l'archive précédente `2.4.0` comme retour arrière.
2. Remplacer les fichiers du dépôt par le contenu de l'archive `2.5.0` et pousser le commit.
3. Conserver les variables Render existantes, notamment `DATABASE_URL`, `VAGABOND_SECRET_KEY`, `EXPRESSTURN_SERVER`, `EXPRESSTURN_USERNAME` et `EXPRESSTURN_PASSWORD`. Ne pas remplacer ou publier les valeurs secrètes.
4. `KALYTRON_CODE_RUNNER_URL`, `KALYTRON_CODE_RUNNER_TOKEN` et `KALYTRON_C_LANGUAGE_ID` sont configurables ; aucune nouvelle variable n'est obligatoire pour le fonctionnement par défaut.
5. Déployer, ouvrir `/session-test` avec deux comptes approuvés et contrôler l'éditeur Python puis C.

Aucune migration de base de données n'est incluse. Pour revenir en arrière, redéployer le code 2.4.0 en conservant la base et les variables Render. Les brouillons de code demeurent dans le navigateur et ne sont pas supprimés par un redéploiement.

## Recette manuelle indispensable

- Ouvrir une leçon et vérifier que le mini-ordinateur reste accessible pendant la lecture.
- Ouvrir une salle de travail privée et une séance payante en direct : vérifier la même interface et l'isolation du brouillon par salle.
- Ouvrir `/session-test` avec deux comptes approuvés ; inviter le second compte.
- Lancer le code Python d'exemple avec une entrée `Awa`, puis tester une boucle et une erreur de syntaxe.
- Lancer le programme C d'exemple, puis tester `scanf` avec une entrée.
- Vérifier le téléchargement `.c` et `.py`, le changement de langage, la fermeture et la réouverture du panneau.
- Dans un appel vidéo test, vérifier caméra, micro, partage d'écran et réception de la présentation par le deuxième appareil.
- Vérifier qu'un compte en attente est redirigé et ne peut ni ouvrir la salle ni appeler l'API.

Les tests locaux de syntaxe/contrat ne remplacent pas cette recette en production avec deux appareils et deux réseaux.
