# Catalogue public des professeurs et positionnement « professeur à domicile en ligne »

## Ajouts
- **`/professeurs`** : catalogue public (sans connexion) des professeurs dont le profil est validé et le compte approuvé. Recherche libre insensible aux accents et à la casse, filtre par matière (pastilles construites à partir des profils), tri (mieux notés, plus récents, alphabétique) et pagination (12 par page).
- **`/tutors`** (annuaire connecté) : mêmes recherche, filtres et tri ; les actions Contacter et Avis sont conservées.
- **Page d'accueil** : nouveau message (« Un vrai professeur, chez toi, en ligne »), bouton principal vers le catalogue, aperçu des trois professeurs les mieux notés, parcours en trois étapes orienté élève. L'aperçu ne peut pas faire échouer la page : en cas d'erreur il est simplement masqué.
- Lien « Professeurs » dans la navigation des visiteurs ; `<meta description>` propre à chaque page.

## Confidentialité
La carte publique n'affiche que : nom affiché, accroche, matières, extrait de présentation, note et nombre d'avis. Elle n'affiche ni qualifications, ni identifiant, ni documents ; `/profile/<id>` reste réservé aux comptes connectés.

## Fichiers
`app.py` (helpers `_tutor_directory_query`, routes `public_tutors`, `tutors_directory`, `index`), `templates/public_tutors.html`, `_tutor_public_card.html`, `_tutor_filters.html`, `tutors.html`, `landing.html`, `base.html`, `static/style.css`, `tests/test_public_tutors.py`.

## Vérifications
- 9 nouveaux tests (catalogue public, profils non validés/suspendus exclus, champs privés absents, accents, filtres, paramètres invalides, panne de l'aperçu, annuaire connecté avec vraie connexion).
- Suite complète : 141 tests ; 6 échecs déjà présents avant ces changements (`test_chat_text_retention…`, `test_assessment_parser_rejects_incomplete_questions`, `test_explicit_owner_claim_and_starter_content`, `test_owner_dashboard_exposes_logout…`, `test_role_aware_guide_is_reopenable…`, `test_tutor_payout_requires_complete_pedagogical_evidence`), non traités ici.
- Non vérifié : rendu dans un vrai navigateur (téléphone, mode sombre) et déploiement Render.

## Outil d'accès propriétaire : `manage_access.py`
Commandes : `status`, `reset-access` (sessions, verrouillages, MFA), `set-owner-password NOM`, `purge-users` (confirmation « EFFACER » ; annulé sans rien modifier si une contrainte bloque). Aucun identifiant n'est écrit dans le code ; le mot de passe est saisi au clavier. Sur Render/PostgreSQL, lancer depuis un Shell du service ou avec `DATABASE_URL` défini.
