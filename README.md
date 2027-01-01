# G3MINI Uploader

Envoie tes films et tes séries sur le tracker Gemini, puis les met en seed dans ton client torrent. Tout se fait depuis une page web, chez toi.

![Page Jobs après une analyse](docs/captures/1-analyse.png)

## Ce que ça fait

- **Analyse ton dossier** et reconnaît les films, les épisodes, les saisons, les intégrales et les collections.
- **Cherche la fiche TMDB** de chaque release. Tu peux corriger le numéro, et il est retenu pour la prochaine fois.
- **Repère les doublons** déjà présents sur Gemini avant l'envoi.
- **Propose un nom d'upload** que tu vérifies et corriges avant de lancer.
- **Crée le torrent, l'envoie et le met en seed**, puis affiche le résultat de chaque release.
- **Garde un historique** et un **inventaire** de tes uploads Gemini, avec leur état dans qBittorrent.
- **Remet en seed** un ancien upload, si les fichiers sont toujours chez toi.
- **Envoie tout seul**, si tu le demandes, les releases de ton équipe.

L'interface existe en français, anglais, espagnol, italien et allemand.

## Ce qu'il te faut

- Une machine sous **Linux** (PC, serveur, NAS avec Docker).
- Un compte **Gemini** qui a le droit d'uploader, avec ta **clé API** et ton **passkey**.
- Une **clé API TMDB** (gratuite, dans les réglages de ton compte sur themoviedb.org).
- **qBittorrent** avec son interface web activée. Transmission et rTorrent sont proposés dans les réglages, mais la remise en seed et la vérification du seed ne marchent qu'avec qBittorrent.
- Facultatif : une clé **ImgBB**, pour héberger les captures d'écran des fiches.

## Installation avec Docker (conseillée)

Il faut Docker avec Docker Compose, et `git`.

**1. Récupère le projet**

```bash
git clone https://github.com/G3MINI-TR4CK3R/g3mini-uploader.git g3mini-uploader
cd g3mini-uploader
```

**2. Fais tes réglages dans `.env`**

```bash
cp .env.example .env
nano .env
```

| Réglage | Ce qu'il faut mettre |
|---|---|
| `MEDIA_DIR` | **obligatoire** : le dossier de tes médias, par exemple `/srv/medias` |
| `WEB_BIND` | l'adresse IP de ta machine sur ton réseau. Avec `127.0.0.1`, la valeur de départ, le dashboard ne s'ouvre que depuis la machine elle-même |
| `WEB_PORT` | le port du dashboard, `5000` au départ |
| `PUID` et `PGID` | l'utilisateur et le groupe qui possèdent tes médias. Les commandes `id -u` et `id -g` donnent les tiens |
| `TZ` | ton fuseau horaire, `Europe/Paris` au départ |

`MEDIA_DIR` ne peut pas être un dossier déjà utilisé par le conteneur, comme `/data`, `/config` ou `/app` : la liste est dans `.env`.

L'utilisateur choisi doit pouvoir lire et écrire dans ton dossier de médias : s'il n'y a pas déjà un fichier `.nfo`, un petit fichier temporaire y est créé pendant l'envoi.

**3. Lance**

```bash
docker compose up -d --build
```

**4. Ouvre** `https://ADRESSE-DE-TA-MACHINE:5000`, avec l'adresse et le port choisis dans `.env`.

Le navigateur affiche un avertissement : le certificat est créé par ta machine, c'est normal. Accepte et continue.

## Installation sans Docker

Pour Linux, avec Python 3.10 à 3.13. Sur Debian ou Ubuntu :

```bash
sudo apt install git python3 python3-venv ffmpeg mediainfo openssl
git clone https://github.com/G3MINI-TR4CK3R/g3mini-uploader.git g3mini-uploader
cd g3mini-uploader
bash start_web.sh
```

Le premier lancement installe ce qui manque et prend quelques minutes. Ouvre ensuite `http://ADRESSE-DE-TA-MACHINE:5000`.

| Commande | Effet |
|---|---|
| `bash start_web.sh --host 127.0.0.1` | accessible seulement depuis cette machine |
| `bash start_web.sh --port 8080` | change le port |
| `bash start_web.sh --tls` | passe en HTTPS |
| `bash start_web.sh --daemon` | tourne en arrière-plan |
| `bash start_web.sh --stop` | arrête la version en arrière-plan |

## Premier réglage

Tout se règle dans le dashboard, page **Config**.

**1. Mot de passe** : à la première ouverture, le dashboard demande d'en créer un, 10 caractères au moins. Fais-le tout de suite : c'est le premier visiteur qui le choisit. Pour en changer ensuite : **Config › Sécurité**.

**2. Config › Tracker**

`no_key` et `no_path` veulent dire « pas de valeur ». Laisse-les là où tu n'as rien à mettre.

| Champ | Quoi mettre |
|---|---|
| URL Gemini | déjà rempli |
| Nom d'utilisateur Gemini | ton pseudo |
| API Key (Gemini) | ta clé API |
| PID / Passkey | ton passkey |
| TMDB API Key (v3 legacy) | ta clé TMDB |
| Clés hébergement d'images › ImgBB | ta clé, si tu en as une |

Une fois enregistrée, une clé n'est plus jamais affichée : le champ indique seulement **Enregistrée**. Utilise **Modifier** pour la remplacer, **Effacer** pour la retirer.

Sans clé d'hébergement d'images, active **Ignorer screenshots** dans **Préférences**.

![Réglages du tracker](docs/captures/6-configuration.png)

**3. Config › Client Torrent**

- **Client actif** : qBittorrent.
- **Host** : l'adresse IP ou le nom de la machine de qBittorrent, sans `http://` ni port. Avec Docker, ne laisse pas `127.0.0.1` : cette adresse désigne le conteneur lui-même. Mets l'adresse de ta machine sur ton réseau.
- **Port**, **User**, **Password** : ceux de l'interface web de qBittorrent.
- **Chemin partagé** : laisse `no_path` si qBittorrent voit tes fichiers au même chemin.

**4. Config › Scan & Règles › Dossier source** : le dossier à analyser, tel que le dashboard le voit. Si tes médias sont rangés dans des sous-dossiers (`Films`, `Séries`…), active **Scan récursif du dossier source**.

**5. Config › Tags de Teams** : l'équipe qui signe **tes** releases, c'est-à-dire ce qui suit le dernier tiret du nom (`EQUIPE` pour `Mon.Film.2020.1080p.WEB.H264-EQUIPE`). « Release perso » est alors cochée à l'envoi. Si tu ne signes pas tes releases, laisse cette liste vide.

**6. Config › Teams suivies** : les autres équipes que tu envoies d'habitude. À l'analyse, leurs releases sont cochées d'avance, comme les tiennes. Liste vide : tout est coché.

**7. Clique sur « Sauvegarder tout »** : c'est pris en compte tout de suite, sans redémarrer. Un envoi déjà lancé garde les anciens réglages. Si le dossier surveillé tourne, arrête-le et relance-le.

**8. Ouvre la page Status** : dossier source, tracker, client torrent et TMDB doivent être au vert. Pour le tracker, le vert dit que ta clé API est acceptée ; le rouge, qu'elle est refusée ; l'orange, qu'elle n'a pas pu être vérifiée.

### Les chemins et Docker

Le dashboard et qBittorrent doivent parler du même fichier avec le même chemin.

Exemple : `MEDIA_DIR=/srv/medias` dans `.env`. Le dashboard voit alors tes médias dans `/srv/medias`, comme ta machine. Monte `/srv/medias:/srv/medias` dans le conteneur de qBittorrent aussi. Le dossier source est `/srv/medias` ou un de ses sous-dossiers, et **Chemin partagé** reste à `no_path`.

Si qBittorrent voit tes fichiers ailleurs, **Chemin partagé** doit contenir le dossier, vu par qBittorrent, où se trouvent directement tes releases. Il ne convient pas si elles sont réparties dans plusieurs sous-dossiers.

## Ton premier upload

Commence par une seule release.

1. Page **Jobs** : clique sur **Analyser le dossier**. Les releases s'affichent tout de suite, puis chacune est vérifiée (TMDB et doublons). Attends que **À vérifier** ait disparu de sa ligne.
2. Regarde la colonne **Statut** et le numéro **TMDB**. Corrige le numéro s'il est faux.
3. **Les releases à envoyer sont déjà cochées.** Décoche tout avec la case en haut du tableau (deux clics si elle affiche un tiret), puis coche une seule release.
4. Clique sur **Démarrer les uploads**. La fenêtre des noms ne doit montrer que ta release.
5. **Vérifie le nom d'upload.** Le nom proposé n'est pas toujours parfait : c'est lui qui apparaîtra sur le tracker. Corrige-le si besoin. Un nom douteux est signalé : confirme-le ou corrige-le, sinon la release ne part pas.
6. Clique sur **Lancer les jobs** et suis l'envoi dans **Jobs en cours**.

![Vérification des noms](docs/captures/2-noms.png)

![Envoi en cours](docs/captures/3-envois.png)

Si le programme pose une question pendant l'envoi, réponds dans le champ sous la console.

## Comprendre les résultats

| Résultat | Ce que ça veut dire | Que faire |
|---|---|---|
| **En seed** | en ligne et partagée par ton client | rien |
| **En ligne, pas en seed** | envoyée, mais pas en seed | **ne la renvoie pas**, remets-la en seed |
| **Envoi incertain** | le tracker n'a pas répondu clairement | **ne la renvoie pas**, regarde sur le tracker |
| **Refusée par le tracker** | le tracker a dit non | la raison et ce qu'il faut faire sont affichées. Si c'est le nom, relance le job : la fenêtre des noms se rouvre |
| **À confirmer** | le nom est douteux, rien n'a été envoyé | vérifie le nom et relance |
| **Doublon** | déjà sur le tracker | rien |
| **Ignorée** | rien n'a été envoyé | lis le détail |
| **Erreur** | l'envoi n'a pas abouti | lis le détail |
| **Résultat inconnu** | le programme n'a pas pu conclure | regarde sur le tracker avant de relancer |

Un envoi incertain est revérifié tout seul, 6 fois au plus sur environ 17 heures. Ensuite, regarde toi-même sur le tracker. Le bouton **Vérifier maintenant**, dans l'Historique, relance la vérification.

Dans le tableau d'analyse, une release marquée **Envoi en cours** ou **Déjà envoyé** ne peut pas être cochée : elle ne part pas deux fois.

![Historique](docs/captures/4-historique.png)

## Inventaire et remise en seed

La page **Inventaire** liste tes uploads Gemini et leur état dans qBittorrent. Elle se remplit lors d'une analyse, ou avec **Synchroniser maintenant** dans **Config › Scan & Règles**. La liste est gardée 24 heures : si une release récente n'y est pas, clique sur **Forcer la re-synchronisation**, au même endroit.

Le bouton **Remettre en seed** apparaît pour les torrents absents de qBittorrent. Le programme cherche les fichiers dans ton dossier source et tes dossiers favoris, puis vérifie qu'ils sont identiques à ceux du torrent avant de l'ajouter. Ne renomme donc pas les fichiers après l'envoi. S'il manque quelque chose ou si le contenu diffère, il ne met rien en seed. Sur de gros fichiers, la vérification prend du temps. **Tout remettre en seed** fait la même chose pour toutes les releases retrouvées, après t'avoir montré la liste.

![Inventaire](docs/captures/5-inventaire.png)

## Envoi automatique

Il est éteint au départ. Fais d'abord quelques envois à la main, pour vérifier tes réglages.

**Pour l'activer**

1. Remplis **Config › Tags de Teams** : seules ces équipes partent toutes seules.
2. Dans **Config › Auto-scan planifié**, coche **Activer le scan automatique** et choisis l'intervalle, puis **Sauvegarder tout**.
3. Au même endroit, choisis le **Maximum par vague** (1 à 50 envois) et active **Envoyer automatiquement sur Gemini**.
4. Une fenêtre résume ce qui va partir : dossier, fréquence, maximum, équipes. Rien n'est activé sans ton accord.

La première vague part après un intervalle complet. Si tu changes de dossier source ou l'analyse des sous-dossiers, l'envoi est suspendu et l'accord est redemandé. **Envoyer aussi les Teams suivies** ajoute l'autre liste, avec un nouvel accord.

**Ce qui ne part jamais tout seul**

- un doublon, certain ou possible, ou une release dont les doublons n'ont pas pu être vérifiés ;
- une release sans numéro TMDB, ou au nom à confirmer ;
- un fichier en cours de copie ou de téléchargement ;
- une saison incomplète selon TMDB, ou dont le dernier épisode a moins de 10 jours ;
- une collection dont un seul film n'a pas de numéro TMDB sûr ;
- ce que tu as annulé, ou ce qui a échoué (sauf un refus passager du tracker, réessayé 5 fois au plus).

La raison est affichée sur la ligne de la release. Tu peux toujours l'envoyer à la main.

Un numéro TMDB que tu donnes à la main est **retenu** pour ce titre quand le tracker accepte l'envoi. La liste est dans **Config › Scan & Règles › Numéros TMDB retenus**.

## Dossier surveillé

Le **watcher** envoie tout ce que tu déposes dans un dossier, **de n'importe quelle équipe et sans te demander d'accord**, puis range la release dans un autre dossier. Il se règle dans **Config › Watcher & Chemins**, où se trouve aussi son bouton de démarrage.

- Le dossier surveillé et la destination doivent exister, et ne pas être l'un dans l'autre. Avec Docker, crée-les dans `MEDIA_DIR`.
- Il attend que les fichiers soient entiers et que les saisons soient complètes.
- Une release au nom douteux reste sur place.
- S'il ne trouve pas une fiche TMDB, il attend ta réponse dans sa console, au même endroit.
- Ne lance pas le service `unit3dup-watcher` de Docker en même temps que celui du dashboard.

Si tu veux seulement envoyer les releases de ton équipe, préfère l'envoi automatique.

## Notifications

Dans **Config › Scan & Règles**, colle l'**adresse d'un webhook** pour recevoir un message à la fin de chaque envoi. Pour Discord, choisis **Discord embed**. **Essayer** envoie un message de test.

## Sauvegarde et mise à jour

**Avec Docker**, tout est dans le dossier `docker-data` (réglages, historique, clés) et le fichier `.env`. Sauvegarde-les avant chaque mise à jour :

```bash
docker compose stop
mkdir ../g3mini-sauvegarde-$(date +%F)
sudo cp -a docker-data .env ../g3mini-sauvegarde-$(date +%F)/
git pull
docker compose up -d --build
```

**Sans Docker**, arrête le dashboard, sauvegarde le dossier `~/Unit3Dup_config`, le dossier `web` du projet et son fichier `valid_tags.json` s'il existe, fais `git pull`, puis relance `bash start_web.sh`.

## Sécurité

- **Le mot de passe est obligatoire** : sans lui, toute personne sur ton réseau pourrait voir tes clés et lancer des envois. Si un autre système de connexion protège déjà le dashboard, `U3D_AUTH_DISABLED=true` dans `.env` le retire (sans Docker, c'est une variable d'environnement).
- **N'expose pas le dashboard sur Internet.** Pour y accéder de loin, passe par un VPN.
- **Derrière un reverse proxy**, mets `U3D_PROXY=true` dans `.env` : les mots de passe refusés sont alors comptés par visiteur. Sans proxy, laisse vide, sinon cette protection se contourne. Le port du dashboard ne doit plus être joignable qu'à travers le proxy.
- Si la page dit qu'elle ne reconnaît pas son adresse, mets-la dans `U3D_CORS_ORIGINS`, par exemple `https://uploader.exemple.fr`.
- **Ne partage pas tes journaux ni tes sauvegardes** : les sauvegardes contiennent tes clés, les journaux tes chemins et tes noms de fichiers.
- Si ton passkey ou ta clé API a fuité, change-les sur Gemini, puis dans **Config › Tracker**.

## Problèmes fréquents

**Le dashboard ne s'ouvre pas.** Avec Docker, l'adresse commence par `https://`. Depuis un autre appareil, `WEB_BIND` ne doit pas être `127.0.0.1` dans `.env`. Après un changement dans `.env`, relance `docker compose up -d`. Si rien n'y fait, regarde `docker compose logs unit3dup-web`.

**Mot de passe oublié.** Lance cette commande sur le serveur, attends une dizaine de secondes, puis recharge la page : elle demande d'en créer un nouveau. Tes réglages et ton historique restent en place.

```bash
docker compose exec -u unit3dup unit3dup-web python start_web.py --reset-password
```

Sans Docker : `python3 start_web.py --reset-password`, avec l'utilisateur qui lance le dashboard.

**Docker s'arrête en parlant de `MEDIA_DIR`.** Ce réglage est vide, ou le fichier `.env` n'existe pas.

**« Dossier introuvable: … ».** Avec Docker, le dossier source doit être celui de `MEDIA_DIR`, ou un de ses sous-dossiers.

**Tous les envois échouent tout de suite.** Regarde la console du job : `Please Fix '…'` donne le nom du réglage à corriger dans **Config**. Pour `QBIT_HOST`, le champ **Host** ne doit contenir ni `http://`, ni port, ni espace. Si la console parle de connexion ou de `login`, qBittorrent est injoignable ou refuse le mot de passe : regarde sa carte dans la page **Status**.

**« En ligne, pas en seed ».** qBittorrent était injoignable ou ne voit pas les fichiers au même chemin. Corrige, clique sur **Forcer la re-synchronisation** dans **Config › Scan & Règles**, puis utilise **Remettre en seed** dans l'Inventaire.

**Une release n'apparaît pas dans l'analyse.** Elle est sans doute déjà dans l'historique : coche **Afficher l'historique**. Si tes releases sont rangées dans des sous-dossiers, vérifie que **Scan récursif du dossier source** est activé. Seuls les fichiers `.mkv`, `.mp4`, `.avi` et `.m2ts` sont reconnus.

**Une release n'est pas cochée.** Si son statut est **À uploader**, son équipe n'est ni dans **Config › Teams suivies** ni dans **Tags de Teams** : coche-la à la main, ajoute l'équipe, ou vide les Teams suivies pour tout cocher. Si c'est **Non vérifié**, la recherche de doublons n'a pas abouti : clique sur **Doublons** pour recommencer. Si c'est **Doublon** ou **Doublon ?**, regarde d'abord sur Gemini avant de la cocher. Quand tu lances un envoi, les **Doublon** non cochés passent dans l'historique ; les **Doublon ?** restent proposés aux analyses suivantes.

**L'envoi automatique est « Suspendu ».** La raison est affichée sous l'interrupteur, avec ce qu'il faut corriger.

**Le tracker demande d'attendre.** Trop de demandes en peu de temps. L'analyse attend et reprend toute seule ; pour un envoi, recommence quelques minutes plus tard.

## Limites connues

- Pensé pour **Gemini** seulement.
- La mise en seed vérifiée et la remise en seed demandent **qBittorrent**.
- Les **disques complets** (Blu-ray, DVD) ne sont pas pris en charge.
- **Le nom proposé peut être faux**, surtout pour les séries. Relis-le à chaque fois.
- L'interface web ne tourne pas directement sous Windows.

## Licence

Licence MIT, voir [LICENSE](LICENSE).
