# Mise à jour vers Vagabond City 0.7.0 (Windows)

## Installation en conservant tes données
1. Arrête le serveur avec `Ctrl+C`.
2. Fais une copie complète de l’ancienne installation, surtout `data/` et `uploads/`.
3. Extrais `Vagabond_City_Complete_0.7.0.zip` dans un nouveau dossier. Ne supprime pas l’ancienne version.
4. Copie les dossiers `data/` et `uploads/` de l’ancienne version vers le nouveau dossier. Ne copie pas `.venv`.
5. Lance `start_windows.bat`. La première exécution peut installer les dépendances si Internet est disponible.
6. Connecte-toi avec le compte propriétaire. Les migrations ajoutent les tables de badges/sanctions et la colonne de liaison quiz-devoir sans supprimer les données existantes.

## Nouveautés principales
- Évaluation formative auto-corrigée pour chacun des 27 cours de départ. Les questions proposées sont une base par domaine ; les tuteurs doivent les compléter et vérifier qu’elles correspondent précisément à chaque chapitre.
- Les nouveaux devoirs se construisent comme des quiz. Après création, ajoute les questions, vérifie les réponses attendues, puis publie l’évaluation. Les anciens devoirs libres sont conservés pour compatibilité.
- Questions d’ordre par glisser-déposer, corrigées côté serveur.
- Profils publics, badges de rôle/contribution, XP, niveaux, domaines d’activité et classements par matière. Une fin complète de cours donne un bonus de 25 XP une seule fois.
- Actions groupées, sanctions de groupe avec durée, alertes de modération assistée et actualisation plus rapide des conversations.

## Contrôles après mise à jour
- Tester l’ouverture d’un ancien quiz et l’envoi d’une nouvelle tentative.
- Créer un devoir, ajouter au moins deux questions, publier le quiz, puis vérifier qu’il apparaît aux étudiants autorisés.
- Tester une question à remettre dans l’ordre et vérifier que le résultat affiche la bonne correction.
- Vérifier le mode nuit, les profils, les classements, les notifications et les signalements.
- Vérifier que les décisions de suppression/sanction restent réservées au propriétaire.

## Limites à connaître
- Les évaluations générées sont des quiz de départ par domaine, pas une validation professorale exhaustive des 27 cours. Les réponses rédigées ouvertes ne sont pas notées automatiquement de façon fiable ; privilégie les formats structurés.
- L’assistant de modération repose sur des heuristiques simples et peut produire des faux positifs ou manquer un problème. Il signale uniquement ; le propriétaire décide.
- Le classement de groupe mesure des traces d’activité, pas la qualité réelle des apprentissages. Les sanctions doivent être justifiées et examinées par une personne.
- Les notifications navigateur nécessitent une autorisation et une page ouverte ; les alertes en arrière-plan ne sont pas garanties sans service push dédié.
- Les tests d’intégration Flask doivent être exécutés dans l’environnement Windows avec les dépendances installées ; ils n’ont pas pu être lancés dans l’environnement de préparation.
