# Rapport de mise à jour — Campus Numérique 1.5.2

## Périmètre

Cette archive cumulative poursuit les corrections et évolutions du marché du tutorat, des séances payantes, du programme mensuel négocié et de la supervision propriétaire. Elle reste une version de travail destinée aux tests, pas la version finale.

## Séances synchrones et paiement

- Le tuteur peut accepter une séance et programmer son heure de départ.
- Après acceptation, il peut préparer le mini-cours, deux évaluations indépendantes et un devoir avant l'heure de séance.
- Le bouton START est contrôlé côté serveur : il ne démarre pas avant l'heure prévue et la préparation obligatoire doit être complète.
- Chaque participant doit explicitement terminer sa séance. Après le clic « Terminer », son accès au salon en direct, à l'écriture au journal et à l'envoi/récupération de messages est fermé côté modèle de page et dans les routes concernées.
- Lorsque les deux participants ont terminé, Bot Campus crée immédiatement un rapport préliminaire et envoie une notification au propriétaire. Les deux participants reçoivent ensuite une demande individuelle de confirmation « Oui, séance réalisée » ou « Non, problème / non réalisée ».
- Quand les deux réponses sont disponibles, le rapport est régénéré avec les réponses et les contrôles pédagogiques.
- Aucun paiement au tuteur n'est automatique. La libération des jetons requiert les deux confirmations positives, les exigences pédagogiques complètes et la décision explicite du propriétaire. Dans les autres cas, le propriétaire peut rembourser l'élève après examen.

## Contrôle pédagogique du bot

- Existence d'un mini-cours avec objectifs et contenu suffisamment détaillé.
- Au moins une entrée de journal et un message du tuteur pendant le créneau en direct.
- Deux évaluations distinctes, chacune avec les questions requises, réponses attendues et explications.
- Au moins un devoir avec les questions requises, réponses attendues et explications.
- Présence technique sur la page de séance, mesurée par les signaux périodiques pendant que l'onglet est visible et actif.
- Nouveau réglage propriétaire dans **Bot Campus → Paramètres** : « Présence minimale du tuteur (% du créneau) », réglé à 30 % par défaut. Une valeur de 0 désactive ce seuil, mais les autres règles et les journaux restent actifs.

La mesure de présence indique uniquement que la page de séance était ouverte, visible et active selon les signaux du navigateur. Elle ne prouve pas l'attention réelle et ne capture ni caméra ni microphone. Le rapport est une synthèse de règles déterministes et de données enregistrées, pas une validation par modèle d'IA.

## Programme mensuel négocié

- L'élève publie ses paramètres de tutorat ; les tuteurs déposent leur proposition avec les horaires, le volume de séances, le format, la durée et le tarif mensuel.
- L'élève peut contre-proposer ; le tuteur peut accepter sa contre-proposition ou déposer de nouvelles conditions.
- L'historique conserve chaque proposition et ses conditions en base.
- L'élève accepte les dernières conditions du tuteur ; le premier mois est mis en caisse sous forme de jetons. La réservation de séances s'impute sur ce solde.
- Le renouvellement reste explicite et manuel. Les remboursements de fin de cycle restituent le solde mensuel non utilisé.
- Le règlement au tuteur pour une séance reste soumis au processus de confirmation, au rapport pédagogique et au contrôle du propriétaire.

## Tests réalisés localement

- `python -m py_compile app.py database.py` : réussi.
- `PYTHONPATH=. python -m pytest -q tests/test_database_adapter.py tests/test_tutor_market_sql.py tests/test_tutor_programs.py` : **19 tests réussis**.
- Analyse Jinja : **91 gabarits, 0 erreur**.
- Analyse des références de routes dans les gabarits : **570 références, aucune route manquante détectée**.
- Vérification syntaxique des scripts JavaScript des quatre gabarits de contrôle pertinents : **7 blocs, 0 erreur**.

## Limites de vérification

Flask n'est pas installé dans l'environnement de préparation, donc les tests de routes Flask complets n'ont pas été exécutés ici. La connexion à la vraie base PostgreSQL Render et les appels audio/vidéo entre appareils ne peuvent pas être validés depuis cet environnement. Ils devront être testés après déploiement. Aucune nouvelle variable d'environnement n'est requise pour les modifications décrites ici.
