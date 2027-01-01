# -*- coding: utf-8 -*-
"""Banc d'essai du chemin upload → seed : faux tracker, faux qBittorrent, lancement.

Tout tourne sur 127.0.0.1. Ce module n'importe rien du projet (importer ``common``
crée le dossier de configuration et fige son emplacement) : la CLI tourne dans un
sous-processus, voir ``lanceur_cli.py``.
"""
import hashlib
import json
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import bencode2

import serveur_fork

RACINE = Path(__file__).resolve().parents[2]
LANCEUR = Path(__file__).with_name("lanceur_cli.py")

#: Plafond imposé par le lanceur à toute requête HTTP de la CLI (secondes).
DELAI_HTTP = 1.5
#: Durée de la réponse « trop lente » : au-delà du plafond ci-dessus.
ATTENTE_LENTE = DELAI_HTTP * 2
#: Clé d'API factice que le faux tracker exige à l'envoi.
CLE_API = "cle_bidon"


class BancError(RuntimeError):
    """Panne du banc d'essai. N'est pas une AssertionError : un xfail ne la cache pas."""


def exiger(condition, message):
    """Condition préalable d'un scénario (à la place d'``assert``)."""
    if not condition:
        raise BancError(message)


def infohash(torrent: bytes) -> str:
    info = bencode2.bdecode(torrent)[b"info"]
    return hashlib.sha1(bencode2.bencode(info)).hexdigest()


def _parties(content_type: str, corps: bytes) -> list:
    """(champ, nom de fichier ou None) de chaque partie du formulaire, dans l'ordre."""
    message = BytesParser(policy=HTTP).parsebytes(
        b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + corps)
    return [(p.get_param("name", header="content-disposition"), p.get_filename())
            for p in message.iter_parts()]


def _multipart(content_type: str, corps: bytes):
    """Champs du formulaire, et contenus des parties envoyées comme fichiers.

    Les fichiers restent aussi dans les champs, sous leur nom de champ.
    """
    message = BytesParser(policy=HTTP).parsebytes(
        b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + corps
    )
    champs, fichiers = {}, []
    for partie in message.iter_parts():
        contenu = partie.get_payload(decode=True)
        champs[partie.get_param("name", header="content-disposition")] = contenu
        if partie.get_filename() is not None:
            fichiers.append(contenu)
    return champs, fichiers


class _Serveur:
    def __init__(self):
        service = self

        class Requete(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def repondre(self, code, corps=b"", type_="application/json", entetes=()):
                if isinstance(corps, (dict, list)):
                    corps = json.dumps(corps).encode()
                elif isinstance(corps, str):
                    corps = corps.encode()
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", type_)
                    self.send_header("Content-Length", str(len(corps)))
                    for nom, valeur in entetes:
                        self.send_header(nom, valeur)
                    self.end_headers()
                    self.wfile.write(corps)
                except OSError:
                    pass  # le client n'attend plus

            def lire(self) -> bytes:
                return self.rfile.read(int(self.headers.get("Content-Length") or 0))

            def do_GET(self):
                service.get(self)

            def do_POST(self):
                service.post(self)

        class Http(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                pass

        self.http = Http(("127.0.0.1", 0), Requete)
        self.port = self.http.server_port
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.http.serve_forever, args=(0.05,), daemon=True).start()

    def fermer(self):
        self.http.shutdown()
        self.http.server_close()


class FauxTracker(_Serveur):
    """Se comporte comme UNIT3D. ``pannes`` associe un repère du nom à un mode.

    Modes : ``lent`` et ``500`` (après enregistrement), ``dl500`` et ``html``
    (téléchargement du .torrent), ``type_id`` (envoi refusé), ``nom_pris``
    (la release est déjà sur le tracker avant l'envoi), ``401`` et ``429`` (envoi
    rejeté), ``dl500_une_fois`` (seul le premier téléchargement échoue),
    ``autre_contenu`` (le .torrent servi n'est pas celui envoyé),
    ``500_invisible`` (500, et la recherche ne la montre jamais : modération),
    ``500_tard`` (500, et la première recherche est vide : cache du tracker),
    ``500_429`` (500, puis la recherche répond 429), ``dl429`` (429 au téléchargement).
    Envoi rejeté encore : ``banni`` (200 sans « success »), ``contenu`` (409),
    ``redirection`` (302), ``maintenance`` et ``maintenance_html`` (503).
    ``corrige`` : accepté sous un nom corrigé. ``illisible`` : enregistré, mais la
    réponse 200 est une page web.
    ``429_delai`` : comme ``429``, avec l'attente demandée par le tracker.
    ``cle_refusee`` : 401 à toute demande, dès l'accueil.
    ``journal`` : journal du moteur, relu à chaque envoi reçu (``notes_avant_envoi``).
    ``comptes`` : {clé d'API: pseudo}. ``panne_recherche`` : (code, en-têtes).
    ``ferme`` : le tracker cesse d'écouter après le test d'accueil.
    """

    def __init__(self, pannes=None, ferme=False):
        self.ferme = ferme
        self.telechargements = []  # numéro de release, un par GET de .torrent
        self.pannes = dict(pannes or {})
        self.envois = []      # noms reçus, un par POST
        self.formulaires = []  # (champs texte, fichiers joints), un par POST
        self.releases = []    # releases enregistrées pendant ce lancement
        self.deja_presentes = []  # releases présentes avant l'envoi (« nom déjà pris »)
        self.recherches = 0   # appels à /api/torrents/filter
        self.pannes_servies = []
        self.comptes = {CLE_API: "banc"}
        self.panne_recherche = None
        self.posts = []       # chemin de chaque POST reçu
        self.cles_envoi = []  # clé d'API de chaque POST, même rejeté
        self.cles_dans_l_adresse = []
        self.acces = []       # (« recherche », « compte » ou « torrent », clé)
        self.noms_cherches = []
        self.lectures = set()  # (genre, clé) de toutes les lectures, accueil compris
        self.parties = []     # (champ, nom de fichier) de chaque formulaire
        self.cle_refusee = False
        self.journal = None
        self.notes_avant_envoi = []  # étapes déjà dans le journal, à chaque envoi reçu
        self.panne_lecture = None   # (code, en-têtes) sur GET /api/torrents/{id}
        self.enveloppe = False      # réponse de lecture sous « data »
        self.sans_fichiers = False  # la recherche ne donne pas attributes.files
        self._verrou = threading.Lock()
        super().__init__()

    def _panne(self, nom):
        return next((mode for repere, mode in self.pannes.items() if repere in nom), None)

    def release(self, repere):
        return next((r for r in self.releases if repere in r["nom"]), None)

    def nb_envois(self, repere):
        return sum(repere in nom for nom in self.envois)

    def _lien(self, numero):
        return f"{self.url}/torrent/download/{numero}.CLEBIDON"

    def _toutes(self):
        return self.releases + self.deja_presentes

    def _nouvelle(self, nom, envoye: bytes, tmdb, envoyeur="quelqu_un") -> dict:
        torrent = bencode2.bdecode(envoye)
        numero = len(self._toutes()) + 1
        # UNIT3D ajoute une valeur aléatoire : l'infohash change.
        torrent[b"info"][b"entropy"] = f"alea-{numero}-{time.time_ns()}".encode()
        servi = bencode2.bencode(torrent)
        info = torrent[b"info"]
        return {
            "id": numero, "nom": nom, "torrent": servi, "tmdb": tmdb,
            "envoyeur": envoyeur, "cree": datetime.now(timezone.utc).isoformat(), "caches": 0,
            "taille": sum(f[b"length"] for f in info.get(b"files", [info])),
            "hash_local": infohash(envoye), "hash_tracker": infohash(servi),
        }

    def _filtrer(self, criteres):
        """Recherche par ``name`` (mots dans l'ordre) et ``tmdbId``, comme UNIT3D."""
        nom = criteres.get("name", [""])[0]
        motif = ".*".join(re.escape(mot) for mot in nom.split())
        tmdb = criteres.get("tmdbId", [None])[0]
        return [
            {"type": "torrent", "id": str(r["id"]),
             "attributes": {"name": r["nom"], "size": r["taille"], "tmdb_id": int(r["tmdb"]),
                            "download_link": self._lien(r["id"]),
                            "media_info": None, "bd_info": None,
                            "uploader": r["envoyeur"], "created_at": r["cree"],
                            **({} if self.sans_fichiers else {"files": self._fichiers(r)})}}
            for r in self._toutes()
            if re.search(motif, r["nom"], re.IGNORECASE) and tmdb in (None, r["tmdb"])
            and not self._cachee(r, nom)
        ]

    @staticmethod
    def _fichiers(release) -> list:
        info = bencode2.bdecode(release["torrent"])[b"info"]
        fichiers = info.get(b"files") or [{b"path": [info[b"name"]], b"length": info[b"length"]}]
        return [{"name": b"/".join(f[b"path"]).decode(errors="replace"), "size": f[b"length"]}
                for f in fichiers]

    def _cachee(self, release, nom) -> bool:
        """Seule la recherche par nom complet vieillit le « cache »."""
        if not release["caches"] or nom != release["nom"]:
            return bool(release["caches"])
        release["caches"] -= 1
        return True

    def _cle(self, req) -> str:
        """La clé, dans l'en-tête seulement : une adresse qui en porte une est notée."""
        if "api_token" in req.path:
            self.cles_dans_l_adresse.append(req.path)
        return (req.headers.get("Authorization") or "").removeprefix("Bearer ")

    def get(self, req):
        chemin = urlsplit(req.path)
        criteres = parse_qs(chemin.query)
        cle = self._cle(req)
        genre = ("recherche" if "name" in criteres else "accueil" if chemin.path.endswith("/filter")
                 else "torrent" if "/download/" in chemin.path else chemin.path)
        self.lectures.add((genre, cle))
        if self.cle_refusee:
            self.recherches += genre in ("recherche", "accueil")
            return req.repondre(401, {"message": "Unauthenticated."})
        if chemin.path == "/api/user":
            self.acces.append(("compte", cle))
            if cle not in self.comptes:
                return req.repondre(401, {"message": "Unauthenticated."})
            return req.repondre(200, {"username": self.comptes[cle]})
        lue = re.fullmatch(r"/api/torrents/(\d+)", chemin.path)
        if lue:
            self.acces.append(("lecture", cle))
            if self.panne_lecture:
                code, entetes = self.panne_lecture
                if code == "html":
                    return req.repondre(200, "<html><body>Connexion</body></html>", "text/html")
                return req.repondre(code, {"message": "panne"}, entetes=entetes)
            release = next((r for r in self._toutes() if r["id"] == int(lue[1])), None)
            if release is None:
                return req.repondre(404, {"message": "No Torrent Found"})
            corps = {"type": "torrent", "id": str(release["id"]), "attributes": {
                "name": release["nom"], "size": release["taille"],
                "download_link": self._lien(release["id"])}}
            return req.repondre(200, {"data": corps} if self.enveloppe else corps)
        if chemin.path.startswith("/api/torrents/filter"):
            self.recherches += 1
            if "name" in criteres:
                self.acces.append(("recherche", cle))
                self.noms_cherches.append(criteres["name"][0])
                if self.panne_recherche:
                    code, entetes = self.panne_recherche
                    return req.repondre(code, {"message": "panne"}, entetes=entetes)
                if self._panne(criteres["name"][0]) == "500_429":
                    return req.repondre(429, {"message": "Too Many Attempts."},
                                        entetes=[("Retry-After", "900")])
            data = self._filtrer(criteres)
            if self.ferme:
                self.fermer()  # avant de répondre : l'envoi trouvera porte close
            return req.repondre(200, {"data": data, "meta": {"total": len(data)}})
        if chemin.path.startswith("/torrent") and "/download/" in chemin.path:
            numero = int(chemin.path.rsplit("/", 1)[1].split(".")[0])
            release = next((r for r in self._toutes() if r["id"] == numero), None)
            if release is None:
                return req.repondre(404, {"message": "Not Found"})
            self.telechargements.append(numero)
            self.acces.append(("torrent", cle))
            mode = self._panne(release["nom"])
            if mode == "dl500_une_fois" and self.telechargements.count(numero) == 1:
                self.pannes_servies.append(mode)
                return req.repondre(500, {"message": "Server Error"})
            if mode == "dl429":
                self.pannes_servies.append(mode)
                return req.repondre(429, {"message": "Too Many Attempts."},
                                    entetes=[("Retry-After", "120")])
            if mode == "autre_contenu":
                self.pannes_servies.append(mode)
                torrent = bencode2.bdecode(release["torrent"])
                torrent[b"info"][b"pieces"] = bytes(len(torrent[b"info"][b"pieces"]))
                return req.repondre(200, bencode2.bencode(torrent), "application/x-bittorrent")
            if mode in ("dl401", "dl403", "dl404"):
                self.pannes_servies.append(mode)
                return req.repondre(int(mode[2:]), {"message": "refus"})
            if mode == "dl500":
                self.pannes_servies.append(mode)
                return req.repondre(500, {"message": "Server Error"})
            if mode == "html":
                self.pannes_servies.append(mode)
                return req.repondre(200, "<html><body>Ratio trop bas</body></html>", "text/html")
            return req.repondre(200, release["torrent"], "application/x-bittorrent")
        return req.repondre(404, {"message": "Not Found"})

    def post(self, req):
        corps = req.lire()
        adresse = urlsplit(req.path)
        self.posts.append(adresse.path)
        if adresse.path != "/api/torrents/upload":
            return req.repondre(404, {"message": "Not Found"})
        cle = self._cle(req)
        self.cles_envoi.append(cle)
        self.parties.append(_parties(req.headers["Content-Type"], corps)
                            if req.headers.get("Content-Type") else [])
        if self.journal:
            lignes = self.journal.read_text().splitlines() if self.journal.exists() else []
            self.notes_avant_envoi.append([json.loads(ligne)["etape"] for ligne in lignes])
        if cle not in self.comptes:
            return req.repondre(401, {"message": "Unauthenticated."})
        champs, _ = _multipart(req.headers["Content-Type"], corps)
        nom = champs["name"].decode()
        tmdb = champs.get("tmdb", b"0").decode() or "0"
        mode = self._panne(nom)

        def refus(champ, texte):
            return req.repondre(404, {"success": False, "message": "Validation Error.",
                                      "data": {champ: [texte]}})

        with self._verrou:
            self.envois.append(nom)
            joints = {n: champs[n] for n in ("torrent", "nfo") if n in champs}
            self.formulaires.append(
                ({n: v.decode() for n, v in champs.items() if n not in joints}, joints))
            autres = {
                "banni": (200, {"message": "Ce compte est banni !"}),
                "contenu": (409, {"success": False, "message": "Doublon.",
                                  "data": [{"id": 77, "name": "Film.Deja.La-AAA"}]}),
                "redirection": (302, ""),
                "maintenance": (503, {"message": "Service Unavailable"}),
                "maintenance_html": (503, "<html>Maintenance</html>"),
            }
            if mode in ("type_id", "nom_pris", "401", "429", "429_delai", "corrige", *autres):
                self.pannes_servies.append(mode)
            if mode in autres:
                entetes = [("Location", f"{self.url}/login")] if mode == "redirection" else []
                return req.repondre(*autres[mode], entetes=entetes)
            if mode == "401":
                return req.repondre(401, {"message": "Unauthenticated."})
            if mode == "429":
                return req.repondre(429, {"message": "Too Many Attempts."})
            if mode == "429_delai":
                return req.repondre(429, {"message": "Too Many Attempts."}, entetes=[("Retry-After", "120")])
            if mode == "type_id":
                return refus("type_id", "The selected type id is invalid.")
            if mode == "nom_pris" and not any(r["nom"] == nom for r in self._toutes()):
                self.deja_presentes.append(self._nouvelle(nom, champs["torrent"], tmdb))
            if any(r["nom"] == nom for r in self._toutes()):
                return refus("name", "The name has already been taken.")
            anonyme = champs.get("anonymous") == b"1"
            release = self._nouvelle(nom, champs["torrent"], tmdb,
                                     "Anonymous" if anonyme else self.comptes[cle])
            release["caches"] = {"500_invisible": 99, "500_tard": 1}.get(mode, 0)
            self.releases.append(release)

        if mode == "lent":
            self.pannes_servies.append(mode)
            time.sleep(ATTENTE_LENTE)
        if mode in ("500", "500_invisible", "500_tard", "500_429"):
            self.pannes_servies.append(mode)
            return req.repondre(500, {"message": "Server Error"})
        if mode == "illisible":
            self.pannes_servies.append(mode)
            return req.repondre(200, "<html><body>Bienvenue</body></html>", "text/html")
        corrige = {}
        if mode == "corrige":
            corrige = {"original_name": nom, "name": f"{nom}.Corrige",
                       "name_corrections": ["ajout de Corrige"]}
        return req.repondre(200, {"success": True, "data": self._lien(release["id"]),
                                  "message": "Torrent uploaded successfully.", **corrige})


class FauxQbit(_Serveur):
    """API Web de qBittorrent. Modes : ``ok``, ``fails`` (refus d'ajout),
    ``perdu`` (ne répond plus dès que le tracker a reçu un envoi), ``deja_la``
    (« Fails. » mais le torrent est présent), ``conflit`` (409, torrent présent).
    ``etat`` : état et progression annoncés pour les torrents présents.

    Un torrent ajouté arrêté suit le cycle réel : « recheck » lit vraiment les fichiers
    sous ``savepath`` (``aveugle`` : il ne les voit pas, comme sous Docker), après
    ``lenteur`` consultations sans changement, puis « resume » le démarre."""

    def __init__(self, tracker, mode="ok", etat=None):
        self.tracker = tracker
        self.mode = mode
        self.etat = {"state": "uploading", "progress": 1, **(etat or {})}
        self.torrents = {}    # infohash -> {"name", "savepath", "tags"}
        # infohash de chaque demande d'ajout, même refusée ; « illisible:… » si
        # ce qui a été envoyé n'est pas un .torrent.
        self.ajouts = []
        self.coupures = 0
        self.appels = []      # (chemin d'API, champs texte) dans l'ordre
        self.demandes = []    # tout ce qui peut changer le client, avec tous ses champs
        self.aveugle = False
        self.lenteur = 2      # consultations avant que la vérification commence
        self.ignore_arret = False
        self.v5 = False       # qBittorrent 5 : états « stopped », start et stop
        self.etapes = None    # états joués après « recheck », à la place du cycle
        self.etapes_demarrage = None  # idem après le démarrage
        self.surgit = None    # état du torrent ajouté par un autre entre deux contrôles
        self.consultes = 0
        self.casse_apres_demarrage = False  # ne répond plus après le démarrage
        super().__init__()

    def _verifie(self, torrent) -> float:
        """Part des pièces réellement présentes sous ``savepath``."""
        info = bencode2.bdecode(torrent["octets"])[b"info"]
        base = Path(torrent["savepath"]) / info[b"name"].decode()
        chemins = ([base.joinpath(*[p.decode() for p in f[b"path"]]) for f in info[b"files"]]
                   if b"files" in info else [base])
        if self.aveugle or not all(c.is_file() for c in chemins):
            return 0
        octets = b"".join(c.read_bytes() for c in chemins)
        pas, pieces = info[b"piece length"], info[b"pieces"]
        nombre = len(pieces) // 20
        bonnes = sum(hashlib.sha1(octets[i * pas:(i + 1) * pas]).digest() == pieces[i * 20:i * 20 + 20]
                     for i in range(nombre))
        return bonnes / nombre

    def _avancer(self, torrent):
        """Une consultation : la revérification demandée progresse."""
        etapes = torrent.get("etapes")
        if etapes:
            torrent["etat"] = etapes.pop(0)

    def get(self, req):
        self._api(req, parse_qs(urlsplit(req.path).query))

    def post(self, req):
        corps = req.lire()
        type_ = req.headers.get("Content-Type", "")
        if type_.startswith("multipart/"):
            self._api(req, *_multipart(type_, corps))
        else:
            self._api(req, parse_qs(corps.decode()))

    def _api(self, req, champs, fichiers=()):
        demarre = any(a in ("torrents/resume", "torrents/start") for a, _ in self.appels)
        if self.casse_apres_demarrage and demarre:
            return req.repondre(500, "panne", "text/plain")
        if self.mode == "perdu" and self.tracker.envois:
            self.coupures += 1
            req.close_connection = True  # connexion fermée sans réponse
            return
        chemin = urlsplit(req.path).path.removeprefix("/api/v2/")

        def texte(cle):
            valeur = champs.get(cle, "")
            if isinstance(valeur, list):
                valeur = valeur[0]
            return valeur.decode() if isinstance(valeur, bytes) else valeur

        def ok(corps="Ok.", type_="text/plain", entetes=()):
            req.repondre(200, corps, type_, entetes)

        self.appels.append((chemin, {
            cle: texte(cle) for cle in ("paused", "stopped", "contentLayout", "useDownloadPath",
                                        "hashes", "savepath") if cle in champs}))

        if chemin.startswith("torrents/") and chemin not in ("torrents/info", "torrents/properties"):
            self.demandes.append((chemin, {
                c: texte(c) for c, v in champs.items() if v not in fichiers}))

        def vises():
            voulus = texte("hashes").split("|")
            return [t for h, t in self.torrents.items() if h in voulus]

        if chemin == "auth/login":
            return ok(entetes=[("Set-Cookie", "SID=bidon; path=/")])
        if chemin == "app/version":
            return ok("v5.0.0" if self.v5 else "v4.6.0")
        if chemin == "app/webapiVersion":
            return ok("2.11.2" if self.v5 else "2.9.3")
        if chemin == "torrents/add":
            lus = []
            for contenu in fichiers:
                try:
                    lus.append((infohash(contenu),
                                bencode2.bdecode(contenu)[b"info"][b"name"].decode()))
                except Exception:
                    self.ajouts.append("illisible:" + hashlib.sha1(contenu).hexdigest())
            if not fichiers:
                self.ajouts.append("illisible:aucun-fichier")
            self.ajouts.extend(empreinte for empreinte, _ in lus)
            if self.mode == "fails" or not fichiers or len(lus) != len(fichiers):
                return ok("Fails.")
            for empreinte, nom in lus:
                self.torrents[empreinte] = {
                    "name": nom, "savepath": texte("savepath"), "tags": texte("tags"),
                }
                if texte("paused") or texte("stopped"):
                    arrete = texte("paused") == "True" or texte("paused") == "true"
                    self.torrents[empreinte].update(
                        octets=fichiers[0],
                        etat={"state": "stoppedDL" if self.v5 else "pausedDL", "progress": 0}
                        if arrete and not self.ignore_arret
                        else {"state": "downloading", "progress": 0})
            if self.mode == "conflit":
                return req.repondre(409, "Conflict", "text/plain")
            return ok("Fails." if self.mode == "deja_la" else "Ok.")
        if chemin == "torrents/info":
            voulus = texte("hashes")
            if voulus and self.surgit:
                self.consultes += 1
                if self.consultes == 2:
                    self.torrents[voulus] = {"name": "autre", "savepath": "", "tags": "",
                                             "etat": {"state": self.surgit, "progress": 1}}
            for h, t in self.torrents.items():
                if voulus and h in voulus.split("|"):
                    self._avancer(t)
            return ok([
                {"hash": h, "name": t["name"], "save_path": t["savepath"], "tags": t["tags"],
                 **t.get("etat", self.etat)}
                for h, t in self.torrents.items() if not voulus or h in voulus.split("|")
            ], "application/json")
        if chemin == "torrents/properties":
            torrent = self.torrents.get(texte("hash"))
            if not torrent:
                return req.repondre(404, "Not Found", "text/plain")
            return ok({"save_path": torrent["savepath"]}, "application/json")
        if chemin == "torrents/recheck":
            for t in vises():
                part = self._verifie(t)
                arret = "stopped" if self.v5 else "paused"
                fin = {"state": arret + ("UP" if part == 1 else "DL"), "progress": part}
                t["etapes"] = ([dict(t["etat"])] * self.lenteur
                               + [{"state": "checkingResumeData", "progress": 0}] * self.v5
                               + [{"state": "checkingDL", "progress": 0.5}]
                               + [{"state": "checkingUP", "progress": 1}] * (self.v5 and part == 1)
                               + [fin])
                if self.etapes is not None:
                    t["etapes"] = [dict(e) for e in self.etapes]
            return ok("")
        if chemin in ("torrents/resume", "torrents/start"):
            for t in vises():
                t["etapes"] = [dict(e) for e in self.etapes_demarrage or []]
                if not t["etapes"]:
                    t["etat"] = {"state": "stalledUP" if t["etat"]["progress"] == 1
                                 else "downloading", "progress": t["etat"]["progress"]}
            return ok("")
        if chemin in ("torrents/pause", "torrents/stop"):
            for t in vises():
                fini = t["etat"]["progress"] == 1
                arret = "stopped" if self.v5 else "paused"
                t["etat"] = {"state": arret + ("UP" if fini else "DL"),
                             "progress": t["etat"]["progress"]}
            return ok("")
        if chemin == "torrents/setLocation":
            for t in vises():
                t["savepath"] = texte("location")
            return ok("")
        if chemin == "torrents/addTags":
            return ok("")
        return req.repondre(404, "Not Found", "text/plain")


class QbitInjoignable:
    """Port réservé mais sans écoute : toute connexion est refusée dès le départ."""

    def __init__(self):
        self._prise = socket.socket()
        self._prise.bind(("127.0.0.1", 0))
        self.port = self._prise.getsockname()[1]
        self.torrents, self.ajouts = {}, []

    def fermer(self):
        self._prise.close()


def ecrire_config(dossier: Path, url_tracker: str, port_qbit: int, preferences=None,
                  client=None, compte=None, equipe=None):
    """Écrit une configuration factice complète dans ``dossier`` (temporaire)."""
    archive = dossier / "archive"
    archive.mkdir(parents=True, exist_ok=True)
    cles = ["TMDB_APIKEY", "IMGBB_KEY", "FREE_IMAGE_KEY", "LENSDUMP_KEY", "PTSCREENS_KEY",
            "IMGFI_KEY", "PASSIMA_KEY", "IMARIDE_KEY", "YOUTUBE_KEY", "IGDB_CLIENT_ID",
            "IGDB_ID_SECRET"]
    config = {
        "tracker_config": {
            "Gemini_URL": url_tracker, "Gemini_APIKEY": CLE_API, "Gemini_PID": "pid_bidon",
            "MULTI_TRACKER": ["gemini"], "TMDB_ACCESS_TOKEN": None, "Gemini_USERNAME": None, **{c: "no_key" for c in cles},
        },
        "torrent_client_config": {
            "QBIT_USER": "admin", "QBIT_PASS": "mot_bidon", "QBIT_HOST": "127.0.0.1",
            "QBIT_PORT": port_qbit, "SHARED_QBIT_PATH": "no_path",
            "TRASM_USER": "admin", "TRASM_PASS": "no_pass", "TRASM_HOST": "127.0.0.1",
            "TRASM_PORT": 9, "SHARED_TRASM_PATH": "no_path",
            "RTORR_USER": "admin", "RTORR_PASS": "no_pass", "RTORR_HOST": "127.0.0.1",
            "RTORR_PORT": 9, "SHARED_RTORR_PATH": "no_path",
            "TORRENT_CLIENT": "qbittorrent", "TAG": "BANC",
        },
        "user_preferences": {
            "PTSCREENS_PRIORITY": 0, "LENSDUMP_PRIORITY": 1, "FREE_IMAGE_PRIORITY": 2,
            "IMGBB_PRIORITY": 3, "IMGFI_PRIORITY": 4, "PASSIMA_PRIORITY": 5,
            "IMARIDE_PRIORITY": 6, "NUMBER_OF_SCREENSHOTS": 4,
            "YOUTUBE_FAV_CHANNEL_ID": "no_key", "YOUTUBE_CHANNEL_ENABLE": "False",
            "DUPLICATE_ON": "false", "SKIP_DUPLICATE": "false", "SKIP_TMDB": "false",
            "SKIP_YOUTUBE": "true", "SKIP_SCREENSHOTS": "true", "SIZE_TH": 10,
            "WATCHER_INTERVAL": 60, "WATCHER_PATH": "no_path",
            "WATCHER_DESTINATION_PATH": "no_path", "TORRENT_ARCHIVE_PATH": str(archive),
            "CACHE_PATH": "no_path", "COMPRESS_SCSHOT": 3, "RESIZE_SCSHOT": "False",
            "TORRENT_COMMENT": "no_comment", "PREFERRED_LANG": "all", "ANON": "False",
            "WEBP_ENABLED": "False", "CACHE_SCR": "False", "CACHE_DBONLINE": "False",
            "PERSONAL_RELEASE": "False", "FAST_LOAD": 0,
        },
        "options": {
            "PW_API_KEY": "no_key", "PW_URL": "http://127.0.0.1:9/api/v1",
            "PW_TORRENT_ARCHIVE_PATH": "no_path", "PW_DOWNLOAD_PATH": "no_path",
            "FTPX_USER": "user", "FTPX_PASS": "pass", "FTPX_IP": "127.0.0.1", "FTPX_PORT": 9,
            "FTPX_LOCAL_PATH": ".", "FTPX_ROOT": ".", "FTPX_KEEP_ALIVE": "False",
        },
        "console_options": {
            "NORMAL_COLOR": "blue bold", "ERROR_COLOR": "red bold", "WELCOME_MESSAGE": "Banc",
            "WELCOME_MESSAGE_COLOR": "blue", "WELCOME_MESSAGE_BORDER_COLOR": "yellow",
            "PANEL_MESSAGE_COLOR": "blue", "PANEL_MESSAGE_BORDER_COLOR": "yellow",
            "QUESTION_MESSAGE_COLOR": "yellow",
        },
        "uploader_tag": {"TAGS_TEAM": [], "PID_OTHER": None, "APIKEY_OTHER": None},
    }
    config["user_preferences"].update(preferences or {})
    config["torrent_client_config"].update(client or {})
    config["tracker_config"].update(compte or {})
    config["uploader_tag"].update(equipe or {})
    (dossier / "Unit3Dbot.json").write_text(json.dumps(config), encoding="utf-8")


def environnement(base: Path) -> dict:
    """Environnement neuf : ni variables U3D_*, ni proxy, HOME temporaire."""
    home, temporaires = base / "home", base / "tmp"
    home.mkdir(parents=True, exist_ok=True)
    temporaires.mkdir(exist_ok=True)
    return {
        "PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(temporaires), "LANG": "C.UTF-8", "COLUMNS": "200",
        # Compilé une fois par session, hors du dépôt (sinon à chaque lancement)
        "PYTHONPYCACHEPREFIX": _cache_compile(),
    }


_cache = None


def _cache_compile() -> str:
    global _cache
    if _cache is None:
        _cache = tempfile.TemporaryDirectory(prefix="banc-pyc-", ignore_cleanup_errors=True)
    return _cache.name


class Lancement:
    """Résultat d'une exécution de la CLI contre les faux services."""

    def __init__(self, base, tracker, qbit, proc, rapport, medias):
        self.base, self.tracker, self.qbit, self.proc = base, tracker, qbit, proc
        self.rapport, self.medias = rapport, medias
        self.code = proc.returncode

    def en_seed(self, repere) -> bool:
        """Le client a le torrent de cette release, avec l'infohash du tracker."""
        release = self.tracker.release(repere)
        return bool(release) and release["hash_tracker"] in self.qbit.torrents


def nom_release(repere: str) -> str:
    return f"{repere}.2020.VFF.1080p.WEB.H264-BANC"   # VFF écrit : rien à confirmer


def lancer_cli(base: Path, reperes, *, option="-scan", pannes=None, mode_qbit="ok",
               tmdb_exit="", etat=None, dossier=None, preferences=None, deja=(),
               saisie="", archives=None, options=(), panne_cli="", ferme=False,
               client=None, variables=None, preparer=None, cible=None, depuis=None,
               envoi_attendu=True, equipe=None, moteur=LANCEUR, comptes=None,
               faux_client=None, cle_refusee=False) -> Lancement:
    """Lance la CLI sur un fichier (``-u``) ou un dossier (``-f``, ``-scan``, ``-watcher``).

    ``dossier`` : les fichiers sont rangés dans ce sous-dossier, visé par la CLI.
    ``deja`` : releases déjà sur le tracker. ``archives`` : contenu préexistant des
    .torrent archivés. ``panne_cli`` : « point:repère » (voir ``lanceur_cli.py``).
    ``preparer(medias, config)`` : fichiers propres au scénario. ``cible`` (relative à
    ``medias``) et ``depuis`` (dossier de travail, idem) remplacent le chemin visé.
    ``moteur`` : script lancé, avec les arguments et variables de ``lanceur_cli.py``.
    ``comptes`` : clés d'API acceptées, en plus de la principale ({clé: pseudo}).
    ``faux_client`` : classe de ``faux_clients.py`` à la place de qBittorrent.
    ``cle_refusee`` : voir ``FauxTracker``.
    """
    medias = base / "medias"
    medias.mkdir(parents=True)
    contenu = medias / dossier if dossier else medias
    contenu.mkdir(parents=True, exist_ok=True)
    for repere in reperes:
        fichier = contenu / f"{nom_release(repere)}.mkv"
        fichier.write_bytes(repere.encode() * 8192)
        # Un NFO présent évite que la CLI en génère un à partir d'une vraie vidéo.
        fichier.with_suffix(".nfo").write_text("nfo factice", encoding="utf-8")
    if cible is None:
        cible = contenu / f"{nom_release(reperes[0])}.mkv" if option == "-u" else contenu
    elif depuis is None:
        cible = medias / cible
    cibles = [str(cible)]
    if option == "-watcher":     # une destination absente est refusée
        (base / "termines").mkdir(exist_ok=True)
        cibles.append(str(base / "termines"))

    tracker = FauxTracker(pannes, ferme)
    tracker.comptes.update(comptes or {})
    tracker.cle_refusee = cle_refusee
    if (variables or {}).get("U3D_RESULT_FILE"):
        tracker.journal = Path(variables["U3D_RESULT_FILE"])
    for repere in deja:
        nom = nom_release(repere)
        envoye = {b"info": {b"name": f"{nom}.mkv".encode(), b"length": len(repere) * 8192,
                            b"piece length": 16384, b"pieces": bytes(20)}}
        tracker.deja_presentes.append(tracker._nouvelle(nom, bencode2.bencode(envoye), "1"))
    if faux_client:
        qbit = faux_client()
        client = {**(client or {}), **qbit.reglages}
    else:
        qbit = (QbitInjoignable() if mode_qbit == "injoignable"
                else FauxQbit(tracker, mode_qbit, etat))
    try:
        config = base / "config"
        ecrire_config(config, tracker.url, qbit.port, preferences, client, equipe=equipe)
        if preparer:
            preparer(medias, config)
        for repere, octets in (archives or {}).items():
            archive = config / "archive" / "GEMINI" / f"{nom_release(repere)}.mkv.torrent"
            archive.parent.mkdir(parents=True, exist_ok=True)
            archive.write_bytes(octets)
        env = environnement(base)
        env.update(
            UNIT3DUP_CONFIG_ROOT=str(config),
            BANC_RACINE=str(RACINE),
            BANC_RAPPORT=str(base / "rapport.json"),
            BANC_PORTS=f"{tracker.port},{qbit.port}",
            BANC_DELAI=str(DELAI_HTTP),
            BANC_TMDB_EXIT=tmdb_exit,
            BANC_PANNE=panne_cli,
            BANC_UN_CYCLE="1" if option == "-watcher" else "",
            **(variables or {}),
        )
        try:
            proc = serveur_fork.lancer(
                [moteur, option, *cibles, *options], env=env,
                cwd=medias / depuis if depuis is not None else base, saisie=saisie,
            )
        except subprocess.TimeoutExpired as exc:
            raise BancError(f"La CLI n'a pas rendu la main : {exc}") from None
    finally:
        if not ferme:
            tracker.fermer()
        qbit.fermer()

    sortie = proc.stdout + proc.stderr
    rapport_json = base / "rapport.json"
    exiger(rapport_json.is_file(), f"Le lanceur n'a pas écrit son rapport :\n{sortie}")
    rapport = json.loads(rapport_json.read_text(encoding="utf-8"))
    exiger(rapport["main_appele"], f"main() n'a pas été appelé :\n{sortie}")
    exiger(not tracker.cles_dans_l_adresse, "Clé API dans une adresse du tracker")
    exiger(not rapport["sorties_reseau"], f"Sortie réseau tentée : {rapport['sorties_reseau']}")
    exiger("ModuleNotFoundError" not in sortie and "ImportError" not in sortie,
           f"Import en échec :\n{sortie}")
    aucun_envoi = (not envoi_attendu or ferme or "-noup" in options
                   or bool(deja) and set(reperes) <= set(deja))
    if panne_cli.startswith("accueil"):
        exiger(not tracker.envois, f"Envoi inattendu :\n{sortie}")
    elif mode_qbit == "injoignable" or aucun_envoi:
        # La CLI teste le tracker avant le client : elle est allée jusque-là.
        exiger(tracker.recherches, f"La CLI n'a pas contacté le tracker :\n{sortie}")
    else:
        exiger(tracker.envois, f"Le tracker n'a reçu aucun envoi :\n{sortie}")
    # Chaque panne demandée doit avoir été réellement servie.
    for mode in (pannes or {}).values():
        exiger(mode in tracker.pannes_servies, f"Panne « {mode} » jamais servie :\n{sortie}")
    if mode_qbit in ("fails", "deja_la", "conflit"):
        exiger(qbit.ajouts, f"Le client n'a reçu aucune demande d'ajout :\n{sortie}")
    if mode_qbit == "perdu":
        exiger(qbit.coupures, f"Le client n'a pas été sollicité après l'envoi :\n{sortie}")
    if tmdb_exit:
        exiger(rapport["tmdb_exit"], f"L'arrêt pendant TMDB n'a pas eu lieu :\n{sortie}")
    if panne_cli:
        exiger(rapport["panne_cli"], f"La panne « {panne_cli} » n'a pas eu lieu :\n{sortie}")
    return Lancement(base, tracker, qbit, proc, rapport, medias)
