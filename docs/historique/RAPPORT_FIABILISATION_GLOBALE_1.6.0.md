# Campus Numérique 1.6.0 — Rapport de fiabilisation globale

## Résumé

La version 1.6.0 consolide les parcours existants (pédagogie, suivi des séances, recommandations Bot Campus, règlement partiel, remboursement, annonces et notifications) et renforce plusieurs contrôles transversaux. Elle est préparée localement et **n'a pas été déployée sur GitHub ou Render**.

## Changements livrés

### Comptes et sécurité
- Une seule session active par compte ; expiration après cinq minutes d'inactivité, contrôlée côté serveur et reflétée dans le compte à rebours de l'interface.
- Limitation des connexions après cinq échecs sur une fenêtre de quinze minutes. La table de limite stocke une clé hachée, pas le nom d'utilisateur ni l'adresse IP en clair.
- Les inscriptions Étudiant/Tuteur restent en attente jusqu'à une décision explicite. Le propriétaire et les administrateurs approuvés qui possèdent les autorisations correspondantes reçoivent une notification de demande à traiter.
- Le suivi public d'inscription demande identifiant et mot de passe, ne révèle pas le statut si la vérification échoue, est limité en fréquence et ne crée jamais de session authentifiée.
- La vérification de santé n'expose pas les chemins, mots de passe ou secrets internes.

### Séances et règlements
- Conservation du cycle de fin automatique, des questionnaires privés Oui/Non, du rapport Bot Campus et des quatre décisions de propriétaire : payer, payer partiellement, rembourser, ou annuler avec remboursement.
- Le paiement garde une décision explicite du propriétaire ; un dossier clos n'accepte pas de second règlement.
- Le contrôleur automatique parcourt un lot borné d'échéances arrivées à terme au lieu de scanner tous les cours futurs à chaque cycle.
- L'endpoint de maintenance privée permet à un ordonnanceur externe de rattraper les échéances et le nettoyage de rétention après le sommeil d'une instance. Il est désactivé sans `VAGABOND_CRON_SECRET` aléatoire d'au moins 32 caractères.

### Performance, notifications et fichiers
- Les consoles de gestion se rafraîchissent toutes les cinq secondes sans rechargement complet de la page.
- Les correctifs de navigation et de notifications des versions précédentes sont conservés, notamment l'élimination du déclencheur d'annonce en double, l'affichage en file, la distinction des types de notification et la prévention des pertes de formulaires modifiés.
- Limites de requête par fonctionnalité : 16 MiB standard, 55 MiB pour les salons qui acceptent les vidéos et 155 MiB pour les ressources/vidéos de cours. Chaque limite est bornée par `VAGABOND_MAX_CONTENT_LENGTH_MB`; le message HTTP 413 indique la limite effective.
- Le contrôle Render utilise désormais `/health`, qui vérifie l'accès à la base et indique si le stockage de fichiers est temporaire ou non vérifié.

### Préservation pédagogique
- Les évaluations et les devoirs structurés conservent les formats QCM, glisser-déposer et réponse courte.
- L'envoi de PDF/images reste réservé aux devoirs ; le système conserve le type de ressource et son numéro. Le tuteur peut corriger une copie remise et consigner note et explications.
- Le calcul Bot Campus conserve la pondération configurable et fournit une recommandation ; il ne paie pas de lui-même.

## Vérifications effectuées

- `python -m py_compile app.py database.py tests/*.py` : réussi.
- Tests hors intégration sélectionnés : **57 réussis**.
- Analyse Jinja : **95 gabarits analysés, aucune erreur** (avec le filtre applicatif personnalisé `fromjson` enregistré pour le contrôle).
- Analyse syntaxique JavaScript avec Node.js : **7 blocs inline contrôlés** dans les gabarits critiques.
- `render.yaml` : YAML valide ; `healthCheckPath` vaut `/health`.
- Intégrité de l'archive ZIP : vérifiée à la livraison.

## Limites de vérification

La suite complète `pytest -q` ne peut pas être collectée dans cet environnement, car **Flask n'y est pas installé** (`ModuleNotFoundError: No module named 'flask'`). Les tests d'intégration qui importent l'application, ainsi que les tests réels multi-comptes avec PostgreSQL, n'ont donc pas été exécutés ici. La syntaxe compilée et les tests hors intégration ne prouvent pas à eux seuls que tous les parcours fonctionnent en production.

## Bloqueurs à lever avant une exploitation réelle

1. **Stockage persistant des fichiers.** La configuration fournie conserve `VAGABOND_DATA_DIR` et `VAGABOND_UPLOADS_DIR` sous `/tmp`. Sur Render Free, les fichiers locaux peuvent disparaître lors d'un redéploiement ou d'un remplacement d'instance. Cela concerne notamment les copies de devoirs, justificatifs, documents privés et médias. Avant d'utiliser de vrais documents personnels, configurer un disque persistant compatible ou un stockage objet privé, migrer les fichiers et tester leur restauration. Le code de cette archive ne crée pas un service de stockage externe.
2. **Base de données de production.** Configurer `DATABASE_URL` avec l'URL interne de PostgreSQL Render et vérifier les migrations et les données. Ne pas exploiter des paiements réels avec un SQLite éphémère.
3. **Rattrapage lorsque le service dort.** Générer `VAGABOND_CRON_SECRET` dans les variables sécurisées et configurer un ordonnanceur externe si les échéances doivent être traitées même quand l'instance Render Free dort. Le fichier de déploiement ne crée pas cet ordonnanceur externe.
4. **Déploiement et tests réels.** Après envoi des fichiers dans le dépôt GitHub, déployer sur Render et tester avec des comptes distincts : inscription en attente, décision d'admission, expiration d'une session, échéance automatique, devoir PDF/image, notifications, annulation, règlement complet et partiel, double clic simultané, accès privé aux fichiers, sauvegarde et restauration.
5. **Paiements.** La caisse interne manipule des jetons selon le processus d'approbation du propriétaire ; elle n'est pas une intégration automatique à un fournisseur Orange Money/mobile money. Les encaissements réels doivent rester contrôlés manuellement tant qu'une intégration et sa réconciliation n'ont pas été testées.

## Déploiement

Cette archive n'a pas été poussée vers GitHub ni déployée sur Render. Les secrets doivent être définis dans le tableau de bord de l'hébergeur, jamais ajoutés au ZIP ou au dépôt. Ne pas déclarer la plateforme pleinement prête pour des données sensibles avant la levée des bloqueurs ci-dessus.
