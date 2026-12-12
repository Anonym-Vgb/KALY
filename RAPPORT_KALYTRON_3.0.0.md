# KALYTRON Learning 3.0.0 — Audit et amélioration de fiabilité

Date : 12 décembre 2026  
Base de travail : archive KALYTRON Learning 2.8.0 retrouvée dans la bibliothèque du projet.

## 1. Résumé des changements

Cette version poursuit la stabilisation du produit. Elle corrige des défauts précis observés dans le code, améliore l'expérience multi-écran et évite de présenter comme validés des comportements qui nécessitent encore un véritable essai sur plusieurs appareils.

### Visioconférence

- La vidéo distante reste muette et le son distant utilise un élément audio dédié par participant.
- **Correction 3.0.0 :** la réussite de `video.play()` ne masque plus le bouton d'activation du son. Un lecteur vidéo muet pouvait auparavant démarrer alors que l'autoplay audio était refusé, puis masquer le contrôle permettant de réactiver le son.
- Le blocage de lecture audio est maintenant suivi séparément pour chaque élément audio distant. Le bouton reste visible tant qu'une piste audio active est bloquée.
- L'action « Activer le son des participants » tente de relancer les pistes audio réellement actives et signale les pistes qui ne sont pas encore disponibles.
- La fin d'une piste audio ne masque plus arbitrairement le contrôle si une autre piste distante reste bloquée.
- Les contrôles de caméra, microphone, partage d'écran, participants et chat restent dans le flux de réunion existant.

**Limite :** aucun appel audio réel entre deux appareils n'a été effectué dans cet environnement. La correction de code ne prouve donc pas encore le fonctionnement sur Chrome Android, Safari iOS et ordinateur.

### Sortie et erreurs 404

- La route de réunion redirige vers le tableau de bord avec un message clair lorsqu'un identifiant de réunion n'existe plus.
- Les sorties répétées et les appels déjà clôturés restent traités de manière idempotente par l'API de sortie existante.
- Le bouton de sortie reste une action de réunion, pas un simple lien qui abandonne la session côté serveur.

### Interface et accessibilité

- Les feuilles de style principales utilisent désormais un cache-busting `3.0.0`, afin que les navigateurs ne conservent pas indéfiniment une ancienne feuille de style sous la même URL.
- Le viewport prend en compte `viewport-fit=cover` pour les écrans avec encoche et les zones de sécurité.
- Ajout d'une couche CSS commune : débordements horizontaux, tables larges, formulaires, grilles, cibles tactiles, focus clavier, texte long et écrans étroits.
- Les pages autonomes de vérification MFA et de maintenance utilisent aussi la nouvelle version des styles.
- La politique `Permissions-Policy` autorise caméra, microphone et partage d'écran dans le contexte same-origin du site.

## 2. Contrôles effectués

| Contrôle | Résultat |
|---|---|
| Compilation Python (`compileall`) | Réussie |
| Syntaxe JavaScript WebRTC (`node --check`) | Réussie |
| Tests automatisés hors tests nécessitant Flask | **226 réussis**, 4 sous-tests réussis |
| Vérification du paquet ZIP source | Réussie avant modifications |
| Test complet de `tests/test_app.py` | Non exécuté : Flask n'est pas installé dans l'environnement de préparation |
| Test réel audio/vidéo entre deux appareils | Non exécuté |
| Test réel PostgreSQL/Render | Non exécuté |
| Test visuel sur téléphone physique | Non exécuté |

Les tests de contrat obsolètes qui attendaient l'ancien flux audio dans un seul élément média ont été actualisés pour vérifier la séparation audio/vidéo actuelle et le nouveau comportement de déverrouillage audio.

## 3. Constats structurels importants

L'inspection du code révèle les ordres de grandeur suivants :

- `app.py` : environ 11 669 lignes, 282 routes et 450 fonctions.
- `init_db()` : environ 827 lignes.
- L'application utilise un adaptateur SQLite/PostgreSQL personnalisé dans `database.py`.
- Les tests couvrent de nombreux contrats de sécurité, de tutorat, de paiements, de gouvernance et de collaboration, mais les tests d'intégration Flask n'ont pas pu être exécutés ici.

### Risques à traiter avant une exploitation à grande échelle

1. **Stockage des fichiers sur Render Free :** `render.yaml` place les fichiers de données et les téléversements sous `/tmp`. La base PostgreSQL peut être persistante tandis que les photos/documents/justificatifs stockés dans ce répertoire restent éphémères. Les fichiers peuvent disparaître lors d'un redéploiement ou d'un remplacement d'instance. La version 3.0.0 ne prétend pas résoudre ce problème : il faut un disque persistant compatible avec le plan choisi ou un stockage objet (R2/S3/Supabase Storage) configuré et testé.
2. **Appels collectifs :** l'architecture WebRTC actuelle fonctionne en maillage et limite les appels à six personnes. Pour des cours collectifs plus larges, prévoir un SFU tel que LiveKit ou mediasoup.
3. **Architecture Python :** `app.py` concentre encore beaucoup de routes, de logique métier et de migrations. Un découpage progressif en blueprints/services est recommandé, avec tests de non-régression à chaque extraction. Une réécriture massive en une seule opération présenterait un risque élevé.
4. **Validation production :** il reste à tester les scénarios avec la vraie base PostgreSQL Render, plusieurs navigateurs, plusieurs appareils et des réseaux mobiles/Wi-Fi différents.

## 4. Déploiement

- Remplacer les fichiers du dépôt GitHub par ceux de l'archive 3.0.0, puis commit/push pour déclencher Render.
- Conserver `DATABASE_URL`, `VAGABOND_SECRET_KEY`, les paramètres Supabase et les variables ExpressTURN existantes.
- Aucune nouvelle variable d'environnement ni migration SQL destructive n'est introduite par cette version.
- Ne pas supprimer ni recréer la base PostgreSQL.
- Après déploiement, vérifier `/health`, puis tester connexion, tableau de bord, cours, tutorat, portefeuille, et enfin une réunion entre deux appareils.

## 5. Conclusion

La version 3.0.0 corrige des défauts ciblés et améliore la présentation sur petits écrans. Elle n'est pas une certification de sécurité ni une validation complète de la production. Les limites liées au stockage éphémère, à la capacité des appels WebRTC et aux essais multi-appareils doivent rester visibles dans la décision de mise en production.
