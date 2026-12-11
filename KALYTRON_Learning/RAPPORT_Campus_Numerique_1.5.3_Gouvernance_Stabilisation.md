# Campus Numérique 1.5.3 — Stabilisation, gouvernance et diagnostic

## Objectif

Cette archive est une version de travail cumulative, construite à partir de Campus Numérique 1.5.2. Elle conserve les fonctions actuelles (connexion et gestion des sessions, chats et médias, notifications/Bot Campus, cours et accès, marketplace et offres de tutorat, programmes mensuels négociés, séances synchrones, devoirs/évaluations, appels audio/vidéo non enregistrés, paiements/jetons, compétitions/duels, rétention des chats et centre de commandement propriétaire) et ajoute des contrôles d’administration plus explicites ainsi qu’un diagnostic de base de données.

## Contrôles et fonctions ajoutés

- Espace **Gouvernance & sécurité** réservé au propriétaire : recherche d’utilisateurs, suspension/réactivation d’un compte, gel/dégel du portefeuille, archivage/restauration réversible, motif obligatoire, notifications à l’utilisateur et journal de gouvernance.
- Le compte propriétaire ne peut pas se suspendre ni s’archiver via cette page.
- L’archivage est volontairement une suppression logique : on désactive l’accès sans détruire les références de comptabilité, les paiements, les séances ou les audits historiques.
- Contrôles temporaires sur les paiements entrants, retraits et séances. Une opération bloquée reste en attente jusqu’à ce que le blocage soit levé par le propriétaire. Les actions sensibles sont auditées.
- Contrôles de gel du portefeuille ajoutés aux principaux parcours de dépense. Les entrées de remboursement ne sont pas bloquées, afin d’éviter de conserver indûment des fonds en cas de remboursement.
- **Diagnostic système** en lecture seule qui vérifie les structures nécessaires aux sessions, rapports et évaluations pédagogiques, marketplace et abonnements, paiements et retraits, grand livre, salons privés, médias et appels audio/vidéo. Il affiche le module et le détail SQL non secret lorsque la structure n’est pas accessible.
- Gestion d’erreur HTTP 500 améliorée : un identifiant de support s’affiche à l’utilisateur et la trace complète reste dans les logs Render. Cela réduit les messages génériques et permet de corréler la page avec le journal serveur.
- Assistant de navigation contextuel, adapté au rôle ; refonte de la navigation propriétaire et ajout de raccourcis Gouvernance et Diagnostic.

## À propos des erreurs « Sessions » et « Commercial »

Le message générique signalé ne donne pas la trace de la cause réelle. Il serait incorrect de prétendre que la cause exacte est déjà identifiée ou corrigée sans traceback Render. La page `/owner/system-check` est donc étendue afin de mettre en évidence les tables/colonnes manquantes le plus directement liées aux deux sections. Si tous les contrôles passent et que l’erreur persiste, utiliser l’identifiant de support affiché à l’écran et le traceback associé dans les logs Render pour appliquer un correctif ciblé.

## Vérifications locales réalisées

- `py_compile` sur `app.py` et `database.py` : réussi.
- 26 tests hors ligne : réussis. Couverture : adaptation SQL SQLite/PostgreSQL, mécanismes de gouvernance et d’archivage, contrôles de transaction, schéma de diagnostic, marketplace du tutorat, négociations mensuelles et fin de séance/confirmations.
- 94 gabarits HTML/Jinja : 0 erreur de syntaxe.
- 39 blocs JavaScript extraits des gabarits : 0 erreur de syntaxe avec Node.js.
- Toutes les requêtes du diagnostic ont été exécutées avec succès sur un schéma SQLite isolé incluant la simulation des migrations additives prévues.
- Les références `url_for` des gabarits ont été contrôlées ; `owner_advanced_console` est un endpoint Flask explicite, pas une route manquante.

## Limites qui restent à vérifier

- Flask n’est pas installé dans l’environnement de préparation : le test d’intégration Flask complet n’a donc pas été exécuté ici.
- Aucune connexion à la base PostgreSQL privée de Render n’a été effectuée depuis cet environnement. Les tests ci-dessus ne remplacent pas une vérification sur la base déployée.
- Les actions de gouvernance ont besoin d’essais sur comptes de test. Les décisions financières doivent être testées avec de petites valeurs fictives avant usage réel.
- Une fois déployé, se connecter en propriétaire, ouvrir **Diagnostic système**, puis tester **Sessions** et **Gestion commerciale**. Si une section renvoie encore 500, copier l’identifiant de support, puis le traceback Render associé, sans communiquer `DATABASE_URL`, PIN, secrets ou mots de passe.

## Déploiement

Remplacer les fichiers du dépôt local avec cette archive en conservant `.git`, commit et push vers GitHub, puis attendre le déploiement Render. Aucune variable d’environnement nouvelle n’est introduite par cette version. Ne pas supprimer ou recréer la base PostgreSQL.
