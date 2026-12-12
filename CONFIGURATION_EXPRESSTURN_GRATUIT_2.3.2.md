# KALYTRON Learning 2.3.2 — Configuration ExpressTURN gratuite

## Le mode gratuit fonctionne sans Secret Key

ExpressTURN propose l'authentification TURN classique par identifiant et mot de passe (long-term credentials). La Secret Key sert à générer des identifiants temporaires et n'est pas nécessaire à cette intégration gratuite.

Cette version utilise les paramètres affichés dans le tableau de bord ExpressTURN :

- Serveur : `free.expressturn.com:3478`
- Nom d'utilisateur : variable Render `EXPRESSTURN_USERNAME`
- Mot de passe : variable Render `EXPRESSTURN_PASSWORD`

Le code construit les URL TURN sur UDP et TCP au port 3478 et ajoute les serveurs STUN de secours.

## Configuration Render

**Avant toute chose :** les identifiants visibles dans la capture partagée dans la conversation doivent être considérés comme exposés. Régénère-les dans le tableau de bord ExpressTURN et utilise les nouveaux identifiants ; ne les envoie pas dans le chat et ne les inscris pas dans les fichiers du dépôt.

1. Ouvrir Render → le service Web de KALYTRON → **Environment**.
2. Vérifier que `EXPRESSTURN_SERVER` vaut `free.expressturn.com:3478`.
3. Renseigner `EXPRESSTURN_USERNAME` avec le nom d'utilisateur du tableau de bord.
4. Renseigner `EXPRESSTURN_PASSWORD` avec le mot de passe du tableau de bord.
5. Enregistrer puis laisser Render redéployer le service.

Les deux variables sont déjà déclarées dans `render.yaml` avec `sync: false`. Elles ne doivent pas être inscrites dans `app.py`, un template HTML, un fichier JavaScript ou le dépôt GitHub.

**Sécurité :** un navigateur doit recevoir les paramètres ICE TURN pour établir le relais. Avec l'authentification statique de l'offre gratuite, les utilisateurs connectés autorisés peuvent donc retrouver ces identifiants depuis leur navigateur. Ne pas les publier dans un espace public ; régénérer les identifiants si une capture ou un dépôt public les a exposés. Pour une séparation plus forte, utiliser un mécanisme d'identifiants temporaires avec Secret Key (Premium) ou un fournisseur TURN qui émet des identifiants à durée limitée.

## Vérification après déploiement

1. Se connecter avec un compte KALYTRON approuvé.
2. Ouvrir une page qui contient le panneau d'appel.
3. Vérifier que le panneau indique **Relais ExpressTURN configuré**.
4. Faire un appel entre deux comptes, idéalement depuis deux réseaux différents.
5. Dans les outils développeur du navigateur, examiner `RTCPeerConnection.getStats()` ou les candidats ICE : un candidat `relay` confirme que TURN est effectivement utilisé.

`turn_configured: true` signifie que le serveur KALYTRON a chargé les paramètres ExpressTURN. Cela ne garantit pas à lui seul que le relais est joignable depuis tous les réseaux, ni que l'échange de signalisation ou la connexion WebRTC complète fonctionne.

## Dépannage

- Si le panneau dit **Relais TURN gratuit non configuré**, vérifier les deux variables d'environnement et redéployer.
- Si le panneau indique ExpressTURN configuré mais que l'appel ne se connecte pas, vérifier le candidat `relay`, les événements ICE et les journaux Render pour la signalisation.
- Garder la configuration STUN : ICE essaie le chemin direct et utilise TURN si nécessaire.
- Ne pas activer la Secret Key Premium pour faire fonctionner cette méthode classique.

## Architecture

La route `/api/live-calls/ice-servers` est protégée par `@login_required` et renvoie `Cache-Control: no-store, private`. Le navigateur reçoit seulement le tableau `iceServers` nécessaire à `RTCPeerConnection`; aucune Secret Key ExpressTURN n'est envoyée ou nécessaire. Metered Open Relay reste un fournisseur de repli facultatif lorsque les paramètres ExpressTURN ne sont pas renseignés.
