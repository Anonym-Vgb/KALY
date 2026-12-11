# Mise à jour vers Vagabond City 0.6.0 (Windows)

## Avant de commencer
1. Arrête le serveur de Vagabond City avec `Ctrl+C`.
2. Fais une copie de sauvegarde complète du dossier actuel `Vagabond_City_Complete_0.5.0`, notamment `data/` et `uploads/`.
3. Télécharge et extrais `Vagabond_City_Complete_0.6.0.zip` dans un nouveau dossier. Ne supprime pas l'ancienne version.
4. Copie depuis l'ancien dossier vers le nouveau les dossiers `data/` et `uploads/` en conservant leurs fichiers. Le dossier `data/` contient la base SQLite et la clé de session. Ne copie pas l'ancien `.venv`.
5. Lance `start_windows.bat` dans le nouveau dossier. La première exécution peut installer les dépendances si Internet est disponible.
6. Vérifie la connexion avec ton compte propriétaire, les cours, les ressources et un quiz. Les nouvelles tables sont créées automatiquement sans supprimer les tables existantes.

## Ce qui change
- Correction des requêtes du quiz et de son écran de résultat qui demandaient une colonne inexistante `quizzes.quiz_id`.
- Contraste renforcé du mode nuit.
- Auto-évaluation de repérage ajoutée aux cours qui n'avaient aucun quiz. Ces évaluations sont des amorces à compléter par les tuteurs ; elles ne remplacent pas des questions pédagogiques approfondies.
- Notifications et préférences, actualisation du chat général, fermeture du chat par le propriétaire.
- Évaluation des tuteurs, articles personnalisés de boutique, niveaux et badges XP, élections et classement d'activité des groupes.
- Les suspensions lancées depuis l'administration sont temporaires (24 heures par défaut, durée réglable de 1 à 720 heures). Le propriétaire est exclu de cette action.

## Limites connues de cette version
- Les notifications navigateur nécessitent l'autorisation de l'utilisateur et une page du site ouverte ; le comportement en arrière-plan dépend du navigateur et de l'hébergement.
- Le classement d'activité compte messages et documents ; il ne juge pas automatiquement la qualité du travail d'un groupe.
- Les évaluations automatiques ne doivent pas être considérées comme un remplacement de la réécriture pédagogique et de la validation des 27 cours.
- Exécuter les tests d'intégration sur l'environnement Windows après installation des dépendances : `\.venv\Scripts\python.exe -m unittest discover -s tests -v`.
