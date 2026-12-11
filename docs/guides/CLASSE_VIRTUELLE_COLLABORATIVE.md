# Classe virtuelle collaborative — KALYTRON Learning 2.2.0

## Partage d’écran

1. Ouvre une séance de tutorat dont le statut autorise le direct.
2. Démarre ou rejoins un appel **vidéo**. Le partage d’écran ne se trouve pas dans l’appel audio uniquement.
3. Le formateur clique sur **Partager mon écran**, puis choisit l’écran, la fenêtre ou l’onglet à partager dans la boîte de dialogue du navigateur.
4. Pour arrêter, clique sur **Arrêter le partage** ou utilise la barre de partage native du navigateur.

Le navigateur doit être à jour et la page servie en HTTPS. Sur ordinateur, Chrome, Edge et Firefox récents prennent en charge la capture d’écran via `getDisplayMedia`. Le navigateur exige toujours un geste explicite de l’utilisateur et affiche son propre sélecteur de source.

## Écrire et annoter sur la présentation

1. Clique sur **Annoter** pour activer le calque.
2. Choisis **Stylo libre**, **Surligneur**, **Ligne droite**, **Flèche**, **Gomme** ou **Texte**.
3. Ajuste la couleur et l’épaisseur/taille.
4. Pour l’outil Texte, saisis d’abord le texte dans le champ **Texte à placer**, sélectionne **Texte**, puis clique à l’endroit où tu veux le déposer sur la présentation.
5. **Annuler** retire le dernier élément synchronisé ; **Effacer les annotations** nettoie tout le calque pour les personnes présentes.
6. Désactive **Annoter** pour reprendre les contrôles habituels sans dessiner.

Les annotations sont échangées par l’API authentifiée entre les membres qui ont rejoint l’appel. Elles restent propres à l’appel et sont supprimées à sa clôture. Le site ne stocke pas les flux audio/vidéo.

## Connexion et données sur plusieurs appareils

Le même compte peut rester connecté sur plusieurs appareils. Chaque téléphone, tablette et ordinateur dispose de son propre cookie/session. La durée par défaut est de 30 jours d’inactivité (`VAGABOND_SESSION_TTL_DAYS`, réglable de 1 à 90).

Toutes les données enregistrées en base PostgreSQL centrale sont accessibles après connexion sur un autre appareil : profils, cours, inscriptions, messages, résultats, progression, séances et paramètres gérés en base. Les formulaires non envoyés, le cache et les données exclusivement locales du navigateur ne se synchronisent pas avant enregistrement.

**Attention aux fichiers :** le code de cette version utilise le dossier `uploads/` et un dossier privé sur le serveur. La configuration Render Free connue utilise `/tmp`, qui est éphémère lors des redéploiements/remplacements d’instance. Les pièces jointes sont communes quand elles existent encore sur l’instance, mais leur durabilité nécessite un stockage persistant partagé (stockage objet ou disque persistant) et des sauvegardes.
