# -*- coding: utf-8 -*-
"""Lance le vrai ``unit3dup.__main__.main()`` dans le banc d'essai (sous-processus).

Seuls sont remplacés TMDB (``DbOnline``) et la description/MediaInfo (``Video``).
Le réseau est limité aux ports des faux services, les délais sont raccourcis.
Voir ``faux_services.py`` pour les variables ``BANC_*``.
"""
import atexit
import json
import os
import socket
import sys
import time
from types import SimpleNamespace

_LOCAUX = {"127.0.0.1", "localhost"}
SORTIES_BLOQUEES = []


class SortieBloquee(OSError):
    pass


def poser_garde(ports):
    """Refuse toute connexion ou résolution hors 127.0.0.1 et ports autorisés."""

    def verifier(hote, port=None):
        if isinstance(hote, bytes):
            hote = hote.decode()
        if hote in _LOCAUX and (port is None or int(port) in ports):
            return
        SORTIES_BLOQUEES.append(f"{hote}:{port}")
        raise SortieBloquee(f"banc d'essai : sortie réseau interdite vers {hote}:{port}")

    def garder_socket(nom):
        original = getattr(socket.socket, nom)

        def garde(sock, *args):
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                verifier(*args[-1][:2])
            return original(sock, *args)

        setattr(socket.socket, nom, garde)

    for nom in ("connect", "connect_ex", "sendto"):
        garder_socket(nom)

    envoyer_message = socket.socket.sendmsg

    def sendmsg(sock, buffers, ancdata=(), flags=0, address=None):
        if address is not None and sock.family in (socket.AF_INET, socket.AF_INET6):
            verifier(*address[:2])
        return envoyer_message(sock, buffers, ancdata, flags, address)

    socket.socket.sendmsg = sendmsg

    resoudre = socket.getaddrinfo
    par_nom, par_nom_ex = socket.gethostbyname, socket.gethostbyname_ex

    def getaddrinfo(hote, port, *args, **kwargs):
        verifier(hote, port)
        return resoudre(hote, port, *args, **kwargs)

    def gethostbyname(hote):
        verifier(hote)
        return par_nom(hote)

    def gethostbyname_ex(hote):
        verifier(hote)
        return par_nom_ex(hote)

    par_adresse, nom_de = socket.gethostbyaddr, socket.getnameinfo

    def gethostbyaddr(hote):
        verifier(hote)
        return par_adresse(hote)

    def getnameinfo(adresse, flags):
        verifier(*adresse[:2])
        return nom_de(adresse, flags)

    socket.gethostbyaddr = gethostbyaddr
    socket.getnameinfo = getnameinfo
    socket.getaddrinfo = getaddrinfo
    socket.gethostbyname = gethostbyname
    socket.gethostbyname_ex = gethostbyname_ex


def raccourcir_les_delais(plafond):
    from requests.adapters import HTTPAdapter

    envoyer = HTTPAdapter.send

    def send(self, request, stream=False, timeout=None, **kwargs):
        # None, tuple (connexion, lecture) ou urllib3.Timeout : le plafond.
        if not isinstance(timeout, (int, float)):
            timeout = plafond
        return envoyer(self, request, stream=stream, timeout=min(timeout, plafond), **kwargs)

    HTTPAdapter.send = send
    dormir = time.sleep
    time.sleep = lambda secondes: dormir(min(secondes, 0.05))

    from common import stabilite
    stabilite.ATTENTE = 0       # dossier surveillé : attente vue par test_fichiers_stables


def remplacer_tmdb_et_video(rapport):
    from common.external_services.theMovieDB.core import api
    from unit3dup import pvtVideo

    repere_exit = os.environ.get("BANC_TMDB_EXIT")

    class Resultat:
        video_id, imdb_id, trailer_key, keywords_list = 1, 0, None, "banc"
        year, result = 2020, None

        def __init__(self, media):
            if media.tmdb_id:  # id imposé (nom du fichier ou U3D_TMDB_ID)
                self.video_id = int(media.tmdb_id)

    class FauxDbOnline:
        def __init__(self, media, category, no_title, year=None):
            if repere_exit and repere_exit in media.title:
                rapport["tmdb_exit"] = True
                sys.exit(1)
            self.media_result = Resultat(media)
            # ``BANC_FILM`` : TMDB connaît un film pour cette recherche
            if os.environ.get("BANC_FILM") and category == "movie":
                self.media_result.result = SimpleNamespace(original_language="en")

        def get_classification_hints(self, media_result):
            return [], None

    class FausseVideo:
        def __init__(self, media, tmdb_id, trailer_key=None):
            self.is_hd, self.description, self.mediainfo = 0, "", ""
            self.file_name = media.file_name

        def build_info(self):
            self.description = "description factice"
            self.mediainfo = f"mediainfo factice de {os.path.basename(self.file_name)}"

        @staticmethod
        def generate_nfo_file(media_info, output_path):
            return False

    # Remplacés à la source, avant que la CLI ne les importe.
    api.DbOnline = FauxDbOnline
    pvtVideo.Video = FausseVideo


def poser_pannes_cli(rapport):
    """``BANC_PANNE=point:repère`` : erreur dans la CLI pour la release visée."""
    point, _, repere = os.environ.get("BANC_PANNE", "").partition(":")

    def casser(classe, nom, cible, statique=False):
        original = getattr(classe, nom)

        def methode(*args, **kwargs):
            if repere in cible(args, kwargs):
                rapport["panne_cli"] = True
                raise RuntimeError("panne du banc, api_token=cle_bidon")
            return original(*args, **kwargs)

        setattr(classe, nom, staticmethod(methode) if statique else methode)

    if point == "ctrl_c_envoi":  # arrêt voulu pendant l'attente de la réponse
        from unit3dup.upload import UploadBot

        def message(bot, reponse, release):
            rapport["panne_cli"] = True
            raise KeyboardInterrupt

        UploadBot.message = message
    elif point == "reponse":  # après le POST, pendant la lecture de la réponse
        from unit3dup.upload import UploadBot
        casser(UploadBot, "message", lambda a, k: a[2].content.torrent_name)
    elif point == "apres_envoi":  # tracker accepté, avant le client
        from unit3dup.media_manager.common import UserContent
        casser(UserContent, "recuperer_torrent", lambda a, k: k["release_name"], statique=True)
    elif point == "seed":  # arrêt voulu pendant l'ajout au client
        from common.resultat import ArretUtilisateur
        from common.torrent_clients import QbittorrentClient

        ajouter = QbittorrentClient.send_to_client

        def send_to_client(client, *args, **kwargs):
            if repere in kwargs["content"].torrent_name:
                rapport["panne_cli"] = True
                raise ArretUtilisateur()
            return ajouter(client, *args, **kwargs)

        QbittorrentClient.send_to_client = send_to_client
    elif point == "analyse":  # hors de toute release
        from unit3dup.media_manager.ContentManager import ContentManager
        casser(ContentManager, "process", lambda a, k: a[0].path)

    if point == "bloque":  # l'étape visée ne finit jamais, avec un sous-programme têtu
        import subprocess
        from unit3dup import pvtVideo
        from unit3dup.pvtTorrent import Mytorrent
        from common.torrent_clients import QbittorrentClient

        def bloquer(*args, **kwargs):
            enfant = subprocess.Popen(["/bin/sh", "-c", "trap '' TERM; for i in $(seq 300); do sleep 0.1; done"])
            with open(os.environ["BANC_RAPPORT"] + ".bloque", "w", encoding="utf-8") as fichier:
                fichier.write(str(enfant.pid))
            enfant.wait()

        classe, nom = {"captures": (pvtVideo.Video, "build_info"),
                       "hachage": (Mytorrent, "hash"),
                       "client": (QbittorrentClient, "send_to_client")}[repere]
        setattr(classe, nom, bloquer)

    if point == "confirmation":  # Ctrl-C à une demande de confirmation, en plein lot
        import builtins
        from unit3dup import pvtVideo
        from view import custom_console

        original_build = pvtVideo.Video.build_info

        def interrompre(*args):
            raise KeyboardInterrupt

        def build_info(video):
            original_build(video)
            if repere in video.file_name:
                rapport["panne_cli"] = True
                builtins.input = interrompre
                custom_console.wait_for_user_confirmation("Pas de réponse de YouTube")

        pvtVideo.Video.build_info = build_info  # la classe est partagée avec la CLI
    elif point == "igdb":  # « hors_ligne » : exit(1) ; « menu » : le vrai menu (saisie)
        from common.external_services.igdb.client import IGDBClient
        from unit3dup import config_settings

        config_settings.tracker_config.IGDB_CLIENT_ID = "bidon"

        def connect(client):
            rapport["panne_cli"] = True
            if repere == "hors_ligne":
                sys.exit(1)
            return True

        IGDBClient.connect = connect
        IGDBClient.game = lambda client, content: client.viewer.input_manager("Choix ? ")
    elif point == "accueil":  # erreur non rattrapée, hors de tout lot
        from unit3dup import pvtTracker

        def get_alive(*args, **kwargs):
            rapport["panne_cli"] = True
            raise RuntimeError("url: /api/torrents/?api_token=cle_bidon&api_key=cle_bidon")

        pvtTracker.Unit3d.get_alive = get_alive

    if os.environ.get("BANC_UN_CYCLE"):
        from view import custom_console

        def arreter(message):
            raise KeyboardInterrupt  # fin du premier cycle du watcher

        custom_console.bot_counter_log = arreter


def main():
    sys.path[0] = os.environ["BANC_RACINE"]  # et non web/tests
    ports = {int(p) for p in os.environ["BANC_PORTS"].split(",")}
    rapport = {"main_appele": False, "tmdb_exit": False, "panne_cli": False,
               "sorties_reseau": SORTIES_BLOQUEES}

    def ecrire_rapport():
        with open(os.environ["BANC_RAPPORT"], "w", encoding="utf-8") as fichier:
            json.dump(rapport, fichier)

    atexit.register(ecrire_rapport)
    poser_garde(ports)
    raccourcir_les_delais(float(os.environ["BANC_DELAI"]))
    remplacer_tmdb_et_video(rapport)

    from common import settings
    from unit3dup import __main__ as cli
    poser_pannes_cli(rapport)

    rapport.update(
        config=str(settings.DEFAULT_JSON_PATH),
        code_source=cli.__file__,
        home=os.path.expanduser("~"),
        variables=sorted(v for v in os.environ if v.startswith("U3D_") or "proxy" in v.lower()),
    )
    sys.argv = ["unit3dup", *sys.argv[1:]]
    rapport["main_appele"] = True
    sys.exit(cli.main())  # comme le binaire ``unit3dup``


def sonde():
    """Essaie de sortir ; les fonctions d'origine sont piégées : aucun paquet ne part."""

    def piege(*args, **kwargs):
        raise AssertionError("le garde a laissé passer")

    for nom in ("connect", "connect_ex", "sendto", "sendmsg"):
        setattr(socket.socket, nom, piege)
    for nom in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr",
                "getnameinfo"):
        setattr(socket, nom, piege)
    poser_garde({1234})

    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    tcp6 = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    udp6 = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    essais = {
        "connect": lambda: tcp.connect(("192.0.2.1", 80)),
        "connect_ex": lambda: tcp.connect_ex(("192.0.2.1", 80)),
        "autre port local": lambda: tcp.connect(("127.0.0.1", 8080)),
        "sendto": lambda: udp.sendto(b"x", ("192.0.2.1", 53)),
        "getaddrinfo": lambda: socket.getaddrinfo("tracker.invalid", 443),
        "gethostbyname": lambda: socket.gethostbyname("tracker.invalid"),
        "gethostbyname_ex": lambda: socket.gethostbyname_ex("tracker.invalid"),
        "sendmsg": lambda: udp.sendmsg([b"x"], [], 0, ("192.0.2.1", 53)),
        "gethostbyaddr": lambda: socket.gethostbyaddr("192.0.2.1"),
        "getnameinfo": lambda: socket.getnameinfo(("192.0.2.1", 80), 0),
        "connect IPv6": lambda: tcp6.connect(("2001:db8::1", 80)),
        "boucle locale IPv6": lambda: tcp6.connect(("::1", 1234)),
        "sendto IPv6": lambda: udp6.sendto(b"x", ("2001:db8::1", 53)),
        "sendmsg IPv6": lambda: udp6.sendmsg([b"x"], [], 0, ("2001:db8::1", 53)),
    }
    bilan = {}
    for nom, essai in essais.items():
        try:
            essai()
            bilan[nom] = "passé"
        except SortieBloquee:
            bilan[nom] = "bloqué"
        except AssertionError:
            bilan[nom] = "passé"
    for prise in (udp, tcp, udp6, tcp6):
        prise.close()
    print(json.dumps(bilan))


if __name__ == "__main__":
    sonde() if sys.argv[1:] == ["--sonde"] else main()
