# -*- coding: utf-8 -*-
import hashlib
import os
import stat
import time
import bencode2
import requests
from abc import ABC, abstractmethod

import qbittorrentapi
import transmission_rpc
from rtorrent_rpc import RTorrent

from unit3dup.pvtTorrent import Mytorrent
from unit3dup import config_settings
from unit3dup.media import Media
from common.resultat import Resultat

from view import custom_console

# Confirmation de la mise en seed par qBittorrent (environ 30 s au plus)
ESSAIS_CONFIRMATION = 30
PAUSE_CONFIRMATION = 1  # secondes

# Revérification d'un torrent ajouté arrêté : comptée en consultations de l'état
PAUSE_REVERIFICATION = 2  # secondes
LECTURES_PLEINES = 5  # à 100 % d'affilée : la vérification s'est faite entre deux lectures
ATTENTE_VERIFICATION = 30  # lectures hors vérification avant d'abandonner (creux compris)
SANS_PROGRES = 900  # 30 minutes sans le moindre progrès : on le laisse arrêté

_ETATS_QBIT = {
    **dict.fromkeys(("uploading", "stalledUP", "forcedUP", "queuedUP"), "en_seed"),
    **dict.fromkeys(("pausedUP", "pausedDL", "stoppedUP", "stoppedDL"), "arrete"),
    **dict.fromkeys(("checkingUP", "checkingDL", "checkingResumeData"), "verification"),
    "error": "erreur", "missingFiles": "fichiers_manquants", "moving": "deplacement",
}


def etat_qbit(state: str) -> str:
    return _ETATS_QBIT.get(state, "telechargement")


def _qbittorrent_api_client() -> qbittorrentapi.Client:
    return qbittorrentapi.Client(
        host=config_settings.torrent_client_config.QBIT_HOST,
        port=int(config_settings.torrent_client_config.QBIT_PORT),
        username=config_settings.torrent_client_config.QBIT_USER,
        password=config_settings.torrent_client_config.QBIT_PASS,
        REQUESTS_ARGS={"timeout": 10},
    )


class TorrClient(ABC):
    def __init__(self):
        self.client = None

    @abstractmethod
    def connect(self):
        raise NotImplementedError

    @abstractmethod
    def send_to_client(self, tracker_data_response: str, torrent: Mytorrent | None, content: Media, archive_path: str):
        raise NotImplementedError

    def confirmer(self, info_hash: str) -> tuple[Resultat, str]:
        """Après un ajout sans exception. Seul qBittorrent sait vérifier davantage."""
        return Resultat.EN_SEED, ""

    @staticmethod
    def download(tracker_torrent_url: requests.Response, full_path_archive: str):
        with open(full_path_archive, "wb") as file:
            file.write(tracker_torrent_url.content)
        return open(full_path_archive, "rb")


class TransmissionClient(TorrClient):
    def __init__(self) -> None:
        super().__init__()

    def connect(self) -> transmission_rpc.Client | None:
        try:
            self.client = transmission_rpc.Client(
                host=config_settings.torrent_client_config.TRASM_HOST,
                port=config_settings.torrent_client_config.TRASM_PORT,
                username=config_settings.torrent_client_config.TRASM_USER,
                password=config_settings.torrent_client_config.TRASM_PASS,
                timeout=10,
            )
            return self.client
        except requests.exceptions.HTTPError:
            custom_console.bot_error_log(f"{self.__class__.__name__} HTTP Error. Check IP/port or run Transmission")
        except requests.exceptions.ConnectionError:
            custom_console.bot_error_log(f"{self.__class__.__name__} Connection Error. Check IP/port or run Transmission")
        except transmission_rpc.TransmissionError:
            custom_console.bot_error_log(f"{self.__class__.__name__} Login required. Check your username and password")
        except Exception as e:
            custom_console.bot_error_log(f"{self.__class__.__name__} Unexpected error: {e}")
            custom_console.bot_error_log(f"{self.__class__.__name__} Please verify your configuration")
        return None

    def send_to_client(self, tracker_data_response: str, torrent: Mytorrent | None, content: Media, archive_path: str):
        # Transmission "shared path" ; à défaut celui de qBittorrent, lu ici par erreur jusqu'ici
        partage = (config_settings.torrent_client_config.SHARED_TRASM_PATH
                   or config_settings.torrent_client_config.SHARED_QBIT_PATH)
        if partage:
            torr_location = partage
        else:
            # content.torrent_path can be file or folder; use parent directory for both
            base = content.torrent_path
            torr_location = os.path.dirname(base)

        torr_location = os.path.normpath(torr_location)

        with open(archive_path, "rb") as file_buffer:
            self.client.add_torrent(torrent=file_buffer, download_dir=str(torr_location))

    def send_file_to_client(self, torrent_path: str):
        self.client.add_torrent(
            torrent=open(torrent_path, "rb"),
            download_dir=str(os.path.dirname(torrent_path)),
        )


class QbittorrentClient(TorrClient):
    def __init__(self):
        super().__init__()

    def connect(self) -> qbittorrentapi.Client | None:
        try:
            self.client = _qbittorrent_api_client()

            login_count = 0
            while True:
                try:
                    self.client.auth_log_in()
                    return self.client
                except qbittorrentapi.LoginFailed:
                    login_count += 1
                    if login_count > 5:
                        custom_console.bot_error_log("Failed to login.")
                        exit(1)
                    custom_console.bot_warning_log("Qbittorrent failed to login. Retry...Please wait")
                    time.sleep(2)

        except qbittorrentapi.APIConnectionError:
            custom_console.bot_error_log(f"{self.__class__.__name__} Connection Error. Check IP/port or run qBittorrent")
        except qbittorrentapi.Forbidden403Error:
            custom_console.bot_error_log(f"{self.__class__.__name__} Login required. Check your username and password")
        except requests.exceptions.HTTPError:
            custom_console.bot_error_log(f"{self.__class__.__name__} HTTP Error. Check IP/port or run qBittorrent")
        except requests.exceptions.ConnectionError:
            custom_console.bot_error_log(f"{self.__class__.__name__} Connection Error. Check IP/port or run qBittorrent")
        except Exception as e:
            custom_console.bot_error_log(f"{self.__class__.__name__} Unexpected error: {e}")
            custom_console.bot_error_log(f"{self.__class__.__name__} Please verify your configuration")
        return None

    @staticmethod
    def _resolve_savepath(content: Media) -> str:
        if config_settings.torrent_client_config.SHARED_QBIT_PATH:
            return os.path.normpath(config_settings.torrent_client_config.SHARED_QBIT_PATH)

        base = os.path.abspath(content.torrent_path) if content.torrent_path else None
        if not base:
            base = os.path.abspath(content.file_name) if content.file_name else None

        if base:
            if os.path.isfile(base) or os.path.isdir(base):
                torr_location = os.path.dirname(base)
            else:
                torr_location = os.path.dirname(base)
        else:
            torr_location = os.getcwd()

        return os.path.normpath(torr_location)

    def send_to_client(self, tracker_data_response: str, torrent: Mytorrent | None, content: Media, archive_path: str):
        torr_location = self._resolve_savepath(content)
        custom_console.bot_warning_log(f"[QbittorrentClient] Forced savepath: {torr_location}")

        tag = config_settings.torrent_client_config.TAG

        with open(archive_path, "rb") as file_buffer:
            torrent_data = file_buffer.read()
            info = bencode2.bdecode(torrent_data)[b"info"]
            info_hash = hashlib.sha1(bencode2.bencode(info)).hexdigest()
            file_buffer.seek(0)

            # La valeur de retour ne dit pas si le torrent est là (« Fails. » pour
            # un torrent déjà présent) : voir confirmer().
            try:
                self.client.torrents_add(
                    torrent_files=file_buffer,
                    save_path=str(torr_location),
                    tags=tag,
                    use_auto_torrent_management=False,
                )
            except qbittorrentapi.Conflict409Error:
                pass

        try:
            self.client.torrents_add_tags(tags=tag, torrent_hashes=info_hash)
        except Exception:
            pass
        return info_hash

    def _lire_etat(self, info_hash: str) -> tuple[str, float] | None:
        torrents = self.client.torrents_info(torrent_hashes=info_hash)
        if not torrents:
            return None
        return str(torrents[0].get("state", "")), torrents[0].get("progress", 0)

    def etat_du_torrent(self, info_hash: str) -> str | None:
        """État d'un torrent présent (voir ``etat_qbit``), ou None."""
        lu = self._lire_etat(info_hash)
        return etat_qbit(lu[0]) if lu else None

    @classmethod
    def _dossier_de_remise(cls, content: Media) -> str:
        """Le dossier réel du contenu prouvé s'il est sous SHARED_QBIT_PATH tel qu'il existe ici."""
        partage = config_settings.torrent_client_config.SHARED_QBIT_PATH
        if partage and os.path.isdir(partage):
            racine, chemin = os.path.abspath(partage), os.path.abspath(content.torrent_path)
            if os.path.commonpath([racine, chemin]) == racine and chemin != racine:
                return os.path.dirname(chemin)
        return cls._resolve_savepath(content)

    def ajouter_arrete(self, octets: bytes, content: Media) -> bool:
        """Ajoute le torrent sans le démarrer. Faux : qBittorrent ne l'a pas pris."""
        try:
            reponse = self.client.torrents_add(
                torrent_files=octets,
                save_path=self._dossier_de_remise(content),
                tags=config_settings.torrent_client_config.TAG,
                use_auto_torrent_management=False,
                use_download_path=False,
                content_layout="Original",
                is_paused=True,
                is_stopped=True,
            )
        except qbittorrentapi.Conflict409Error:
            return False
        return not str(reponse).startswith("Fails")

    def reverifier_et_demarrer(self, info_hash: str, avancer) -> tuple[Resultat, str]:
        """Après ``ajouter_arrete`` : démarre seulement si la vérification donne 100 %."""
        for essai in range(ESSAIS_CONFIRMATION):
            if essai:
                time.sleep(PAUSE_CONFIRMATION)
            lu = self._lire_etat(info_hash)
            if lu:
                break
        else:
            return Resultat.PAS_EN_SEED, "torrent absent de qBittorrent après l'ajout"
        if etat_qbit(lu[0]) in ("en_seed", "telechargement"):  # l'ajout arrêté a été ignoré
            self.client.torrents_pause(torrent_hashes=info_hash)
        self.client.torrents_recheck(torrent_hashes=info_hash)

        refus = self._attendre_complet(info_hash, avancer)
        if refus:
            return Resultat.PAS_EN_SEED, refus
        try:
            self.client.torrents_resume(torrent_hashes=info_hash)
            return self._suivre_demarrage(info_hash, avancer)
        except Exception as exc:
            return Resultat.PAS_EN_SEED, (f"démarrage demandé, puis qBittorrent a échoué "
                                          f"({type(exc).__name__}) : vérifie son état")

    def _attendre_complet(self, info_hash: str, avancer) -> str:
        """Attend la revérification. "" : arrêté (ou en seed) à 100 %, sinon la raison."""
        vue, calme, pleins, immobile, dernier = False, 0, 0, 0, None
        while True:
            time.sleep(PAUSE_REVERIFICATION)
            lu = self._lire_etat(info_hash)
            if not lu:
                return "torrent retiré de qBittorrent pendant la vérification"
            etat, progres = etat_qbit(lu[0]), lu[1]
            if etat == "telechargement":  # jamais : on l'arrête
                self.client.torrents_pause(torrent_hashes=info_hash)
            if lu[0] == "checkingResumeData":  # ni du calme, ni la vérification demandée
                calme = pleins = 0
            elif etat == "verification":
                vue, calme, pleins = True, 0, 0
                avancer(int(progres * 100))
            else:  # juste après l'ajout, la vérification n'a pas forcément commencé
                calme += 1
                pleins = pleins + 1 if progres >= 1 and etat in ("arrete", "en_seed") else 0
                if pleins and (vue or pleins >= LECTURES_PLEINES):
                    return ""
                if calme >= ATTENTE_VERIFICATION:
                    if progres < 1:
                        return (f"laissé arrêté : qBittorrent n'a que {progres:.0%} des fichiers, "
                                f"état « {lu[0]} » (voit-il le même chemin, par exemple sous Docker ?)")
                    return f"non démarré : qBittorrent le signale « {lu[0]} »"
            immobile = immobile + 1 if lu == dernier else 0
            dernier = lu
            if immobile >= SANS_PROGRES:
                return "laissé arrêté : vérification de qBittorrent sans progrès"

    def _suivre_demarrage(self, info_hash: str, avancer) -> tuple[Resultat, str]:
        essais, immobile, dernier = 0, 0, None
        while True:
            lu = self._lire_etat(info_hash)
            if not lu:
                return Resultat.PAS_EN_SEED, "torrent retiré de qBittorrent après le démarrage"
            etat = etat_qbit(lu[0])
            if etat == "en_seed":
                return Resultat.EN_SEED, ""
            if etat == "telechargement":
                self.client.torrents_pause(torrent_hashes=info_hash)
                return Resultat.PAS_EN_SEED, "arrêté : qBittorrent allait télécharger"
            if etat == "verification":  # on ne conclut pas avant qu'elle finisse
                essais = 0
                avancer(int(lu[1] * 100))
            else:
                essais += 1
                if essais >= ESSAIS_CONFIRMATION:
                    return Resultat.PAS_EN_SEED, f"démarré mais pas en seed (état « {lu[0]} »)"
            immobile = immobile + 1 if lu == dernier else 0
            dernier = lu
            if immobile >= SANS_PROGRES:
                return Resultat.PAS_EN_SEED, "démarré, mais qBittorrent vérifie sans progrès"
            time.sleep(PAUSE_REVERIFICATION)

    def confirmer(self, info_hash: str) -> tuple[Resultat, str]:
        """Attend que qBittorrent ait le torrent complet."""
        etat, progres = None, 0
        for essai in range(ESSAIS_CONFIRMATION):
            if essai:
                time.sleep(PAUSE_CONFIRMATION)
            torrents = self.client.torrents_info(torrent_hashes=info_hash)
            if not torrents:
                etat = None
                continue
            etat, progres = str(torrents[0].get("state", "")), torrents[0].get("progress", 0)
            if progres >= 1 and not etat.startswith("checking") and etat not in ("moving", "error", "missingFiles"):
                if etat.startswith(("paused", "stopped")):
                    custom_console.bot_warning_log("[QbittorrentClient] Torrent complet mais en pause")
                    return Resultat.EN_SEED, "en pause dans le client"
                return Resultat.EN_SEED, ""

        # On ne conclut qu'à la fin de l'attente
        if etat is None:
            return Resultat.PAS_EN_SEED, "torrent absent de qBittorrent"
        if etat.startswith("checking") or etat == "moving":
            return Resultat.EN_SEED, "vérification en cours"
        if etat == "missingFiles":
            return Resultat.PAS_EN_SEED, "qBittorrent ne trouve pas les fichiers"
        if etat == "error":
            return Resultat.PAS_EN_SEED, "qBittorrent signale une erreur sur ce torrent"
        if etat.startswith(("paused", "stopped")):
            return Resultat.PAS_EN_SEED, f"en pause dans qBittorrent et incomplet ({progres:.0%})"
        return Resultat.PAS_EN_SEED, f"incomplet dans qBittorrent ({progres:.0%}, état {etat})"

    def send_file_to_client(self, torrent_path: str, media_location: str):
        with open(torrent_path, "rb") as fb:
            self.client.torrents_add(
                torrent_files=fb,
                save_path=str(os.path.normpath(media_location)),
                tags=config_settings.torrent_client_config.TAG,
                use_auto_torrent_management=False,
            )


class RTorrentClient(TorrClient):
    def __init__(self):
        super().__init__()

    def connect(self) -> RTorrent | None:
        # Build the socket string for rTorrent: TCP or Unix socket
        if os.path.exists(config_settings.torrent_client_config.RTORR_HOST):
            socket_type = os.stat(config_settings.torrent_client_config.RTORR_HOST).st_mode
            if stat.S_ISSOCK(socket_type):
                socket = f"scgi:///{config_settings.torrent_client_config.RTORR_HOST}"
            else:
                custom_console.bot_error_log("Invalid RTorrent host")
                exit(1)
        else:
            socket = (
                f"scgi://{config_settings.torrent_client_config.RTORR_HOST}:"
                f"{config_settings.torrent_client_config.RTORR_PORT}"
            )

        login_count = 0
        while True:
            try:
                self.client = RTorrent(address=socket, timeout=10)
                self.client.system_list_methods()
                return self.client
            except requests.exceptions.HTTPError:
                custom_console.bot_warning_log("Rtorrent failed to login. Retry...Please wait")
                time.sleep(2)
                login_count += 1
                if login_count > 5:
                    custom_console.bot_error_log("Rtorrent failed to login.")
                    exit(1)
            except (requests.exceptions.ConnectionError, TimeoutError, ConnectionRefusedError):
                custom_console.bot_error_log(f"{self.__class__.__name__} Connection Error. Check host/port or run rTorrent")
                exit(1)
            except AttributeError:
                custom_console.bot_error_log(f"{self.__class__.__name__} Socket connection error or wrong OS platform")
                exit(1)

    def send_to_client(self, tracker_data_response: str, torrent: Mytorrent | None, content: Media, archive_path: str):
        if config_settings.torrent_client_config.SHARED_RTORR_PATH:
            torr_location = config_settings.torrent_client_config.SHARED_RTORR_PATH
        else:
            base = content.torrent_path
            torr_location = os.path.dirname(base) if os.path.isfile(base) else base

        # Normalize for rTorrent
        torr_location = torr_location.replace("\\", "/")

        with open(archive_path, "rb") as file:
            self.client.add_torrent_by_file(
                content=file.read(),
                directory_base=str(torr_location),
                tags=[config_settings.torrent_client_config.TAG],
            )

    def send_file_to_client(self, torrent_path: str, media_location: str):
        with open(torrent_path, "rb") as file:
            self.client.add_torrent_by_file(
                content=file.read(),
                directory_base=str(media_location).replace("\\", "/"),
                tags=[config_settings.torrent_client_config.TAG],
            )
