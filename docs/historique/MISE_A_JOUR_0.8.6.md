# Vagabond City 0.8.6 — Mise à jour

## Changements majeurs

### Console propriétaire et notifications
- Le bloc « À traiter en priorité » reste au sommet de la console et interroge l’API toutes les 5 secondes sans recharger la page.
- Les nombres de notifications et de messages non lus se mettent à jour toutes les 5 secondes. Les nouvelles activités peuvent afficher une notification temporaire à l’écran.
- Notifications du propriétaire pour les demandes d’accès, les soumissions pédagogiques, les modifications de ressources/leçons/évaluations dans des cours publiés, les profils de tuteurs, les demandes de jetons et de groupes, les signalements et la création d’espaces de travail.
- La section Actualités du monde est également visible dans la console de gestion, mais reste sous les actions prioritaires.

### Actualités et annonces générales
- Carrousel de titres RSS publics avec nom de la source et liens vers les articles originaux. Les images de l’éditeur sont utilisées lorsqu’elles sont disponibles ; un visuel de remplacement apparaît sinon.
- Les flux sont mis en cache côté serveur et côté navigateur, puis actualisés environ toutes les cinq minutes. Cela évite de recharger toute l’application toutes les cinq secondes.
- Les annonces générales peuvent être épinglées et diffusent une notification aux comptes approuvés.

### Espaces de travail privés élève–tuteur
- Création d’un salon avec nom, matière, objectif et invitations à un ou plusieurs apprenants. Le code d’accès est aléatoire et transmis aux invités par notification interne.
- Le salon contient une conversation, des émojis et des ressources temporaires.
- Si le tuteur quitte le salon ou que sa présence expire, le salon, ses fichiers et les sessions vérifiées sont invalidés/supprimés ; les membres sont informés.
- Le propriétaire ou un administrateur doté de la permission adéquate peut inspecter les métadonnées et fermer un salon. Le contenu des conversations privées et des fichiers n’est pas exposé par défaut dans la vue de supervision.

### Laboratoire de chimie virtuelle
- De 2 à 6 solutions configurables et ajoutables/supprimables, presets (neutralisation idéale, dilution, mélange multicomposant), volumes et concentrations, volume final, quantités de matière, concentration théorique, bilan regroupé des espèces, graphique de dilution, carnet expérimental et export CSV.
- Estimation idéale simplifiée du pH pour un excès théorique d’acide fort/base forte ou une équivalence modèle. Le calcul ne couvre pas les tampons, précipités, activités ioniques ou toutes les réactions possibles. Il s’agit d’une simulation pédagogique, jamais d’une recommandation pour mélanger réellement des substances.
- Le graphique se redessine quand le thème clair/sombre change.

### Autres améliorations
- Les rôles expéditeur restent visibles dans le chat général, direct, de groupe et les espaces de travail.
- Objectifs des cours : couleurs explicites pour le texte et le fond en mode sombre.
- Toute publication/modification d’une évaluation dans un cours déjà publié déclenche sa revalidation et une notification au propriétaire.
- Les routes ajoutées sont enregistrées aussi quand l’application est démarrée directement, grâce au déplacement du bloc `__main__` en fin de `app.py`.

## Contrôles réalisés
- `python -m py_compile app.py` : réussi.
- Compilation Jinja : 62 gabarits, aucune erreur.
- Contrôle syntaxique JavaScript : 28 blocs, aucune erreur.
- Contrôle des `url_for` : 126 noms détectés, aucun endpoint manquant.
- Initialisation du schéma SQLite : 54 tables vérifiées, tables requises présentes.
- Suite d’intégration Flask : non exécutée car le module Flask manque dans l’environnement de construction ; la commande à lancer dans l’environnement de déploiement est `python -m unittest discover -s tests -v`.

## Sources d’inspiration et références
- Flask-WTF, protection CSRF et appels AJAX : https://flask-wtf.readthedocs.io/en/latest/csrf/
- WCAG, contraste des couleurs : https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html
- PhET, simulations interactives de chimie : https://phet.colorado.edu/en/simulations/concentration
- Flux RSS d’éditeurs d’actualité : France 24, RFI et BBC World News. Les articles et images restent hébergés par leurs éditeurs et sont liés à la source.

## Installation prudente
1. Sauvegarder la base de données, les fichiers déposés et la configuration de l’hébergement.
2. Copier le code de la version 0.8.6 sans écraser les données et secrets déjà configurés.
3. Installer les dépendances de `requirements.txt` dans l’environnement de déploiement.
4. Lancer `python -m unittest discover -s tests -v`.
5. Tester manuellement les comptes owner/admin/tuteur/élève, les notifications, un salon temporaire et le labo de chimie avant ouverture publique.

**Attention :** les flux RSS et certaines bibliothèques scientifiques nécessitent une connexion Internet. Les images peuvent être absentes des items RSS et seront alors remplacées par un visuel neutre.
