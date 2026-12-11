# Vagabond City 0.8.0 — Campus Pro

## Intention de cette version

Cette version vise à rendre le campus plus compréhensible et plus professionnel, sans casser le noyau fonctionnel de la version 0.7.2. Elle conserve les rôles, les cours, les leçons, les évaluations, les devoirs, les profils de tuteurs, la communauté, les laboratoires et les outils d'administration existants.

## Expérience utilisateur

- L'accueil présente les grands usages, les rôles, un parcours en trois étapes et une FAQ sur les inscriptions et la validation des comptes.
- Le tableau de bord adapte le contenu au rôle : étudiant, tuteur/enseignant, administrateur ou propriétaire.
- Les tuteurs/enseignants disposent d'indicateurs sur leurs cours, les apprenants inscrits et les travaux restant à corriger.
- Les responsables ont des raccourcis vers l'administration, la validation et la modération.
- La navigation conserve les contrôles d'accès existants ; masquer un lien dans l'interface ne remplace jamais les contrôles côté serveur.
- Un lien de saut au contenu, des états de focus clavier visibles et un favicon améliorent l'accessibilité et la finition.

## Démarrage sur Windows

1. Extraire le ZIP dans un dossier normal, par exemple `Documents\Vagabond City`.
2. Double-cliquer sur `DEMARRER_VAGABOND_CITY.bat`.
3. Au premier démarrage, le script crée `.venv` et installe Flask depuis Internet si nécessaire.
4. Le navigateur s'ouvre sur `http://127.0.0.1:5000`.
5. Laisser la fenêtre de commande ouverte ; `Ctrl+C` arrête le serveur.

Le script démarre un serveur local. Il ne crée pas à lui seul d'adresse HTTPS publique. Pour publier le site, suivre `DEPLOYMENT_WEB.md` et conserver une sauvegarde indépendante de la base et des fichiers.

## Vérifications de cette livraison

- Syntaxe Python vérifiée avec `compileall`.
- Les 54 modèles Jinja ont été analysés avec le filtre applicatif `fromjson` enregistré dans l'environnement de validation.
- Les références d'endpoints ajoutées au tableau de bord ont été vérifiées dans le code.
- La suite de tests d'intégration n'a pas pu être exécutée dans l'environnement de préparation, car Flask n'était pas installé et l'accès réseau à PyPI était indisponible. Exécuter `python -m unittest discover -s tests -v` sur une machine avec les dépendances installées avant tout déploiement.

## Avant un lancement public

- Exécuter les tests et parcourir chaque rôle dans un navigateur.
- Vérifier les permissions, les téléversements, la modération et les sauvegardes/restaurations.
- Définir les secrets d'environnement sur l'hébergeur et ne pas inclure `data/`, `uploads/`, `.secret_key` ou une base réelle dans un dépôt public.
- Compléter les pages légales, la politique de confidentialité et les procédures de récupération de compte.
- Les paiements, abonnements et versements sont toujours désactivés.
