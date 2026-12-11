# Campus Numérique 1.6.1 — Étape 2 : fiabilisation des cours payants

## Changements
- Le mode commercial est activé par défaut sur une nouvelle base ; le propriétaire peut toujours le désactiver dans la gestion commerciale. Les bases existantes conservent leur réglage enregistré.
- Les fiches de cours conservent la prévisualisation de la vidéo et du programme avant achat. Le bouton d’achat utilise le flux de jetons existant.
- Le serveur vérifie que le mode commercial est actif au moment de l’achat, en plus des vérifications de publication et d’approbation du tuteur.
- Un cours publié/validé est verrouillé pour le tuteur : les modifications POST sont refusées côté serveur, pas seulement dans l’interface.
- Un cours masqué du catalogue reste accessible aux étudiants déjà autorisés/acheteurs, tout en restant invisible dans le catalogue public.
- La vente existante est atomique (transaction immédiate) et protège le solde, l’inscription, le registre des jetons et la commission contre les doubles achats concurrents.

## À noter
- L’activation par défaut concerne uniquement les nouvelles bases de données ; le réglage d’une base Render existante n’est pas écrasé. Vérifier le commutateur « Mode commercial » dans le panneau du propriétaire.
- La vente interne est en jetons. Les jetons peuvent avoir une valeur indicative en FCFA, mais cela ne constitue pas un paiement mobile confirmé : les dépôts externes restent soumis à leur propre vérification.
- Les tests fonctionnels complets nécessitent l’environnement de dépendances et une base de test. Ne pas déployer sans test de connexion, soumission, validation, achat, accès après achat et remboursement.
