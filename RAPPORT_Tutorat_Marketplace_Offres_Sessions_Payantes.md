# Rapport — Optimisation de l’espace étudiant et marché du tutorat (1.5.2)

## Objectif

Améliorer les parcours élèves/tuteurs, rendre les offres commerciales compréhensibles, et relier la demande étudiante, les candidatures, la réservation payante, les sessions synchrones et les salons privés. Cette archive est une version intermédiaire pour tests, pas la version finale.

## Changements

### Contact direct
- Bouton « Contacter ce tuteur » depuis l’annuaire et les cartes d’offres, qui ouvre la conversation privée existante.
- Bouton « Contacter l’élève » depuis la candidature du tuteur, lorsqu’elle est liée à une demande étudiante.

### Marché des demandes étudiantes
- L’élève publie sa demande (matière, objectif, mode, durée, budget indicatif et disponibilités).
- Les tuteurs avec profil validé et pièces commerciales approuvées peuvent parcourir les demandes ouvertes et soumettre une candidature.
- Chaque candidature décrit tarif proposé, durée, mode et créneau/disponibilité. Un tuteur ne peut pas dupliquer sa candidature à la même demande ; le mode et le budget sont vérifiés côté serveur.
- L’élève garde la décision finale et peut comparer les propositions avant de sélectionner une candidature.

### Paiement et reprise du parcours
- Le choix crée une séance commerciale liée à la demande et met le tarif en séquestre sous forme de jetons ; le débit du solde est conditionnel, pour empêcher les soldes négatifs.
- La séance démarre par un état demandé : le tuteur doit accepter avant le commencement de l’activité synchrone.
- Si le tuteur refuse, la transaction est remboursée et la demande retourne à l’état ouvert. L’élève peut sélectionner une autre candidature sans recréer sa demande. L’annulation admissible suit également un flux de restitution.
- Les décisions déclenchent des notifications aux personnes concernées.

### Sessions et salons privés
- Les modes commerciaux incluent audio, vidéo, salon privé et combinaisons audio/vidéo avec salon privé. Les contrôles de sélection sont visibles sur les offres et les candidatures.
- Les appels audio/vidéo WebRTC précédemment ajoutés restent disponibles dans le contexte des séances synchrones ; l’application ne stocke pas l’audio ou la vidéo des appels. Elle conserve seulement les métadonnées de séance et la durée de participation.
- Un salon privé doit être lié à une séance commerciale en cours qui inclut ce service. Le tuteur associé crée le salon, et l’élève associé est invité automatiquement. Le salon est fermé quand la séance payante n’est plus active. Le nettoyage ferme aussi les anciens salons non rattachés à une séance payante.

### Accès et gouvernance commerciale
- Les demandes détaillées ne sont affichées dans le marché qu’aux tuteurs commercialement vérifiés.
- Le mode commercial reste désactivé par défaut et doit être activé par le propriétaire dans **Gestion commerciale**. Aucun nouveau paramètre d’environnement n’est ajouté.

## Vérifications exécutées

- `python -m py_compile app.py database.py generate_vapid_keys.py` : réussi.
- `python -m unittest discover -s tests -p 'test_database_adapter.py' -v` : 11 tests réussis.
- `python -m unittest discover -s tests -p 'test_tutor_market_sql.py' -v` : 3 tests réussis (unicité d’une candidature par tuteur/demande, sélection/réservation, remboursement/réouverture, garde salon payant/contact).
- Parsing Jinja : 90 gabarits HTML analysés, aucune erreur.
- Un test SQLite hors ligne du flux complet de candidature, sélection, débit en séquestre, refus par le tuteur, remboursement et réouverture a aussi été effectué pendant la préparation.

## Limites connues

- Les tests d’intégration Flask de l’application entière n’ont pas pu être lancés dans cet environnement, car Flask n’y est pas installé.
- La connexion à la base PostgreSQL Render et les appels WebRTC entre plusieurs appareils doivent encore être testés après déploiement. Il faut vérifier les logs Render, puis tester le parcours réel avec deux comptes de test.
- Les tarifs sont réglés en jetons par tuteur ; la valeur FCFA d’un jeton et les règles de commission restent déterminées par le paramétrage commercial existant du propriétaire. Les frais, les éventuelles taxes et le mécanisme de règlement réel au tuteur doivent être vérifiés avant exploitation commerciale publique.

## Déploiement de test

Remplacer le contenu du dépôt local avec les fichiers de l’archive tout en conservant `.git`, commit `Optimisation espace étudiant et marché du tutorat`, puis pousser vers GitHub. Render conserve la configuration existante ; aucune nouvelle variable d’environnement n’est requise.
