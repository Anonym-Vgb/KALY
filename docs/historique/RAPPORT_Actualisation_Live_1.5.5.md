# Campus Numérique 1.5.5 — Actualisation en direct

## Objet
Remplacer les rafraîchissements fréquents par un flux Server-Sent Events (SSE) alimenté par PostgreSQL LISTEN/NOTIFY, avec une reconnection automatique et des intervalles plus longs comme filet de sécurité. Le contenu des messages, médias et données personnelles n'est jamais inclus dans les événements ; ils ne portent que des catégories (`chat`, `calls`, `commerce`, `tutoring`, etc.).

## Modifications
- Ajout de `/api/live/stream`, protégé par l'authentification et le contrôle d'onglet ; les flux se ferment lorsque la session serveur n'est plus valide.
- Un seul écouteur PostgreSQL par worker Gunicorn reçoit `LISTEN campus_live_changes` et diffuse les catégories vers les navigateurs connectés au même worker.
- Le connecteur publie `pg_notify` dans la transaction après les écritures réussies, donc les événements ne partent qu'après commit.
- Fallback SQLite local par diffusion des requêtes de mutation et maintien de pollers à 15–30 secondes suivant le module.
- Chats, messages de groupes, appels WebRTC, surveillance, file d'actions, indicateurs de notifications, actualités, compétitions et sessions déclenchent leur mise à jour à réception d'événements. Les abonnés écoutent aussi le topic générique `site` pour éviter qu'une mutation non classée reste invisible.
- Les pages opérationnelles rendues côté serveur (ex. paiements, sessions, offres) se rechargent automatiquement si aucun formulaire n'est modifié. En présence de modifications non enregistrées, elles affichent une bannière d'actualisation à la place pour éviter de perdre la saisie.
- Indicateur d'état « Live / Reconnexion » dans l'en-tête. Les événements ne transportent aucun texte de chat, aucune image ni aucun flux audio/vidéo.

## Configuration Render requise
Les réponses SSE sont longues. Le worker Gunicorn `sync` occuperait un worker par page ouverte et pourrait bloquer le site. Le `render.yaml` a donc été ajusté à :

```bash
gunicorn app:app --bind 0.0.0.0:$PORT --worker-class gthread --workers 2 --threads 24 --timeout 120
```

Si le champ Start Command est fixé directement dans le tableau de bord Render, applique cette commande une fois dans **Settings → Build & Deploy → Start Command**. Aucune nouvelle variable d'environnement n'est nécessaire.

## Limites
- PostgreSQL notifie tous les workers de changements confirmés ; SQLite local fonctionne en diffusion dans le processus courant seulement.
- Un event indique qu'une catégorie a changé ; le navigateur rappelle ensuite son API autorisée. Ce mécanisme ne donne pas accès aux données d'un autre compte.
- Les pages à formulaire ne se rechargent pas si l'utilisateur a modifié des champs ; une bannière préserve son travail.
- Le flux est « quasi instantané » (souvent sous une seconde après commit), non une garantie de latence dure : réseau, mise en veille Render et reconnexion peuvent retarder les événements.
- L'appel audio/vidéo et les signaux WebRTC restent sur leurs APIs ; le SSE déclenche les lectures de signal dès notification et garde un polling de secours. Le radar fixe du propriétaire est également piloté par les événements et garde un repli à 30 secondes.

## Contrôles effectués
- Compilation Python des modules de l'application.
- Analyse syntaxique Jinja sur l'ensemble des gabarits.
- Tests de classification de requêtes SQL en topics de mise à jour : 38 tests hors ligne de la suite disponible réussis (dont les tests de classification).
- Analyse Jinja des 95 gabarits HTML sans erreur.
- Contrôle de syntaxe JavaScript sur 16 blocs des modules modifiés, sans erreur.
- Compilation Python de `app.py` et `database.py` réussie.
- Intégrité ZIP contrôlée.

## Non vérifié ici
Le test d'import de l'application (`tests/test_app.py`) et les tests d'intégration Flask n'ont pas pu être exécutés, car Flask n'est pas installé dans l'environnement de préparation. La connexion à la véritable base Render n'a pas été testée non plus. Le comportement SSE réel doit être confirmé après déploiement dans Render.
