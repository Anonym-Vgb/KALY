# Correctif mode sombre — Campus Numérique 1.6.1

## Objet
Cette version repart de l'archive cumulative précédant l'essai de stockage externe. L'intégration Cloudflare R2 / Filebase n'est pas incluse. La connexion PostgreSQL existante via `DATABASE_URL` reste le mécanisme prévu pour les données structurées ; aucune modification de base ni migration de données n'est effectuée par ce correctif CSS.

## Corrections visuelles
- Renforcement des variables de thème sombres (`--surface`, `--surface-soft`, `--panel`, `--card`, `--text`, `--muted`, bordures et couleurs de fond).
- Contraste de labels et légendes de formulaires, menus déroulants de navigation, cartes, consoles de gestion, pages d'aide, éléments de progression et panels de gouvernance.
- Lecture plus contrastée des textes d'aide, descriptions, liens et boutons dans les surfaces sombres.
- Correctifs ciblés pour QCM, questions interactives, listes glisser-déposer, annonces et bannières de mise à jour.
- Incrément de la version CSS dans `base.html` pour forcer le navigateur à récupérer la feuille de style à jour.

## Stockage et Render
- Les variables R2/Filebase `CAMPUS_R2_*` et `CAMPUS_STORAGE_*` ne sont pas ajoutées par cette version.
- `DATABASE_URL` n'est ni remplacée ni altérée.
- Important : sur Render Free, le système de fichiers local reste éphémère. Cette version reporte le stockage objet externe ; elle ne rend donc pas les téléversements locaux durables après redéploiement ou remplacement d'instance. Conserver les fichiers importants hors du service avant un nouveau déploiement.

## Validation
Des tests statiques vérifient la présence des règles de contraste, le cache-busting et l'absence de variables de stockage externe dans le code actif. La compilation Python et l'intégrité de l'archive sont contrôlées. Aucun navigateur réel ni compte Render n'est disponible ici : un contrôle visuel en ligne reste nécessaire.
