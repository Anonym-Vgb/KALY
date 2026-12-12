# KALYTRON Learning — refonte 2.3 (12 décembre 2026)

## Ce qui a été refondu

- Direction artistique « atelier académique » : ivoire, prune encre, vermillon, safran et vert sauge ; nouvelle icône de marque ; hiérarchie éditoriale, cartes, boutons, navigation, formulaires et espaces de cours harmonisés.
- Landing page recentrée sur les trois piliers du produit : salles audio/vidéo et partage d’écran, compétitions académiques, marché du tutorat.
- Transitions plus cohérentes, apparition discrète des contenus et notifications toast animées. La préférence `prefers-reduced-motion` est respectée.
- Palette claire et sombre retouchée, layouts responsive conservés et retravaillés sur les pages principales.

## Inscription et approbation

- La confirmation de l’adresse e-mail n’est plus une condition de connexion dans l’application ; l’ancien drapeau `SUPABASE_REQUIRE_EMAIL_CONFIRMATION` n’est volontairement plus consulté.
- Les comptes Étudiant et Tuteur restent enregistrés avec `users.status='pending'` ; ils n’obtiennent aucun accès aux fonctions protégées avant une décision du propriétaire. Les routes d’approbation et de refus sont réservées au rôle `owner`, sans délégation aux administrateurs.
- Les notifications internes à l’équipe sur les nouvelles demandes sont conservées.
- L’adresse e-mail reste demandée lorsqu’un compte Supabase est utilisé, car elle sert d’identifiant Auth ; elle n’a pas à être confirmée. La configuration Supabase doit aussi avoir « Allow new users to sign up » activé et « Confirm Email » désactivé pour que l’inscription soit créée sans envoi de mail.

## Catalogue pédagogique

Trois parcours de départ sont conservés :

1. Algorithmique et programmation C.
2. Mathématiques fondamentales — L1.
3. Physique — Mécanique du point.

Chaque parcours contient trois leçons et une évaluation de base. La migration archive et masque les autres cours au lieu de les supprimer physiquement : les notes, inscriptions, ventes et historiques anciens restent cohérents. Les nouvelles créations ultérieures de cours restent disponibles selon les permissions définies par le propriétaire.

## Visioconférence : état et limites

Le code existant utilise WebRTC en maillage pair-à-pair, avec un plafond applicatif de six personnes par appel, la signalisation via Flask et le partage d’écran via `getDisplayMedia()`. La refonte renforce la reprise ICE après perte de connexion et accélère légèrement l’échange de signalisation.

**Ce qui est déjà présent :** microphone, caméra, audio/vidéo, invitations, signaux SDP/ICE, présentation d’écran, annotations collaboratives et récupération des paramètres ICE depuis le serveur.

**À configurer pour une connectivité fiable :** `EXPRESSTURN_USERNAME` et `EXPRESSTURN_PASSWORD` dans les variables secrètes de Render (offre gratuite, sans Secret Key Premium). Metered Open Relay reste facultatif en solution de repli. Le navigateur doit utiliser le site en HTTPS et l’utilisateur doit autoriser caméra/micro ; le partage d’écran doit être lancé depuis un navigateur compatible sur ordinateur. Supabase ne transporte pas les flux média.

**Limite d’architecture :** le maillage P2P n’est pas un SFU et n’est pas adapté à de grandes salles. Une conférence de grande taille ou une qualité homogène sur des réseaux difficiles exige un SFU (par exemple LiveKit, mediasoup ou Jitsi) et un serveur TURN exploité/contrôlé. La fiabilité réelle doit être vérifiée entre plusieurs appareils, navigateurs et réseaux mobiles ; aucun succès « parfait » ne peut être déclaré sans ces essais.

## Revenus des tuteurs et compétitions

Les modules existants de marché de tutorat, jetons, séances, caisse, règlement propriétaire, compétitions, duels et classements sont conservés. Cette refonte ne change pas les règles financières ni les paiements : la configuration commerciale, la vérification des transactions et les tests des flux de règlement restent à valider avant ouverture au public.

## Vérifications faites / à faire

- `python -m py_compile app.py database.py` : réussi.
- Manifeste PWA JSON, configuration Render YAML et 110 modèles Jinja : validés.
- CSS : 2 252 règles analysées, aucune erreur de parsing top-level.
- JavaScript du module d’appel : `node --check` réussi.
- Suite de contrats/UI ciblée : **140 tests réussis**. Les tests d’intégration (`tests/test_app.py` et `tests/test_session_delivery_payment.py`) n’ont pas été exécutés : Flask n’est pas installé dans l’environnement d’édition et l’accès réseau nécessaire à son installation n’était pas disponible.
- Migration testée sur une base SQLite simulée : trois cours visibles, trois leçons et trois questions par cours, archivage des autres cours, conservation des identifiants des trois premières leçons, et exécution idempotente.
- Les tests réels avec Flask, Supabase/PostgreSQL, TURN, permissions système et vrais périphériques audio/vidéo restent à exécuter après déploiement, sur plusieurs terminaux et réseaux. Le succès des appels ne peut pas être certifié sans ces essais.

## Déploiement

Conserver la configuration Render, PostgreSQL/Supabase et Cloudflare existante. Après remplacement du code : vérifier les variables d’environnement, confirmer la configuration Email de Supabase sans confirmation, redéployer, puis tester dans cet ordre : inscription étudiant, inscription tuteur, approbation propriétaire, connexion, cours, compétition, appel audio, appel vidéo, partage d’écran, invitations et reconnexion après coupure réseau.
