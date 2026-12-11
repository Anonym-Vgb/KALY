# Correctif HTTP 500 — Sessions et gestion commerciale

## Cause identifiée

Les journaux Render du 22 octobre 2026 indiquaient `KeyError: 'duration_hours'` dans `session_pedagogy_check()`. La fonction utilisait `row['duration_hours']` pour calculer le seuil de présence du tuteur, alors que sa requête SQL ne sélectionnait que `tutor_id`, `student_id` et `lesson_started_at`.

Quand la page commerciale ou la page des sessions déclenchait la vérification du cycle de vie d'une séance arrivée à son terme, cette incohérence provoquait un HTTP 500.

## Correction

- La requête sélectionne désormais également `duration_hours`.
- Un test de régression vérifie que la colonne lue par le contrôle pédagogique est bien sélectionnée.
- Aucun changement de schéma ni de variable Render n'est requis.
- Les autres fonctions de la version 1.5.3 sont conservées.

## Vérifications réalisées

- Compilation Python de `app.py` et `database.py`.
- Analyse syntaxique des gabarits HTML/Jinja.
- Vérification de l'archive ZIP.
- Test de régression statique ajouté dans `tests/test_tutor_programs.py`.

## Limite

Flask n'est pas installé dans l'environnement de préparation, et je ne peux pas exécuter les routes contre la base PostgreSQL Render depuis ici. Après redéploiement, vérifier `/owner/commerce` et la page Sessions, puis confirmer que le journal ne reproduit plus `KeyError: 'duration_hours'`.
