# Étape 8 — Retour de navigation cohérent

## Changements
- Le bouton Retour mémorise une séquence de navigation propre à chaque onglet du navigateur.
- Il revient à la page applicative précédente plutôt que de renvoyer systématiquement vers le tableau de bord.
- Le curseur tient compte des navigations précédent/suivant du navigateur et tronque les anciennes branches lorsqu'on repart sur une nouvelle page.
- Les destinations sont limitées à des chemins locaux du même site pour éviter les redirections externes.
- Le jeton d'onglet `tab_session` est conservé lors du retour.
- En l'absence d'historique applicatif utilisable, le bouton garde une destination de secours selon le rôle.
