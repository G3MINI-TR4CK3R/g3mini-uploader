# -*- coding: utf-8 -*-
import io
import os
import time
import requests

from urllib.parse import urljoin
from view import custom_console
from common.trackers.data import entete_cle, trackers_api_data, get_credentials_for_release
from common.resultat import masquer

ENTETES = {
    "User-Agent": "Unit3D-up/0.0 (Linux 5.10.0-23-amd64)",
    "Accept": "application/json",
}
DELAI_ENVOI = (10, 130)  # connexion, réponse


class Myhttp:
    def __init__(self, tracker_name: str, pass_key='', release_name: str = ''):

        api_data = trackers_api_data[tracker_name.upper()] if tracker_name else None
        if not api_data:
            custom_console.bot_error_log(
                f"Tracker '{tracker_name}' not found. Please check your configuration or set it using the '-t' flag.")
            exit(1)

        self.base_url = api_data['url']

        self.upload_url = urljoin(self.base_url, "api/torrents/upload")
        self.filter_url = urljoin(self.base_url, "api/torrents/filter?")

        self.params = {}
        self.choisir_compte(release_name)

        self.data = {
            "name": "TEST.torrent",
            "description": "",  # mandatory
            "mediainfo": "",
            "type_id": "1",
            "resolution_id": 10,  # mandatory
            "tmdb": "",  # mandatory
            "imdb": "0",
            "tvdb": "0",  # no ancora implementato
            "mal": "0",  # no ancora implementato
            "igdb": "0",
            "anonymous": 0,
            "keywords": "",
            "personal_release": "0",
        }


    def choisir_compte(self, release_name: str) -> None:
        """Le compte de cette release ; sans nom (lectures), le principal."""
        self.pass_key, self.api_token = get_credentials_for_release(release_name)
        self.tracker_announce_url = urljoin(self.base_url, f"announce/{self.pass_key}")
        self.headers = {**ENTETES, **entete_cle(self.api_token)}

    def _post(self, files: str, data: dict, params: dict):
        pass

    def _get(self, params: str):
        pass


class Tracker(Myhttp):
    def _get(self, params: dict) -> requests:
        while True:
            try:
                response = requests.get(
                    url=self.filter_url, headers=self.headers, params=params, timeout=10
                )
                response.raise_for_status()
                return response.json()
            except requests.exceptions.HTTPError as e:
                if e.response.status_code == 429:
                    custom_console.bot_error_log(f"TRACKER HTTP Error {e.response.status_code} Rate limit (wait for 60 secs)...")
                    time.sleep(60)
                else:
                    custom_console.bot_error_log(
                        f"TRACKER HTTP Error {e.response.status_code}. Check your configuration file"
                        f" or verify if the tracker is online")
                    break

            except requests.exceptions.ConnectionError:
                custom_console.bot_error_log(
                    f"TRACKER Connection error. Please check your configuration data "
                    f"or verify if the tracker is online",
                )
                exit(1)
            except requests.exceptions.ReadTimeout as e:
                custom_console.bot_error_log(f"TRACKER HTTP Error {masquer(e)}. Tracker Offline !")
                exit(1)

    def _post(self, file: dict, data: dict, params: dict):
        # Les erreurs remontent à l'appelant : lui seul sait dire si l'envoi est parti
        return requests.post(
            url=self.upload_url,
            files=file,
            data=data,
            headers=self.headers,
            params=params,
            timeout=DELAI_ENVOI,
            allow_redirects=False,  # suivie, le POST devient un GET
        )


    def _next_page(self, url: str) -> requests:
        try:
            response = requests.get(url=url, headers=self.headers, params=self.params, timeout=10)
            response.raise_for_status()
            return response.json()
        except requests.exceptions.HTTPError as http_err:
            custom_console.bot_error_log(f"Report {masquer(http_err)}")
            exit(1)


class filterAPI(Tracker):
    def name(self, name: str, perPage: int = None) -> requests:
        self.params["name"] = name
        self.params["perPage"] = perPage
        return self._get(params=self.params)

    def uploader(self, uploader: str, perPage: int = None) -> requests:
        self.params["uploader"] = uploader
        self.params["perPage"] = perPage
        return self._get(params=self.params)

    def alive(self, alive: bool, perPage: int = None) -> requests:
        self.params["alive"] = alive
        self.params["perPage"] = perPage
        return self._get(params=self.params)

    def next(self, url: str) -> requests:
        return self._next_page(url=url)


class Uploader(Tracker):
    def upload_t(self, data: dict, torrent_archive_path: str, nfo_path=None) -> requests.Response:
        files = {}
        
        # Vérifier que le fichier torrent existe
        if not os.path.exists(torrent_archive_path):
            custom_console.bot_error_log(f"[Upload] Fichier torrent introuvable: {torrent_archive_path}")
            raise FileNotFoundError(f"Torrent file not found: {torrent_archive_path}")
        
        # Ouvrir le fichier torrent
        torrent_file = open(torrent_archive_path, 'rb')
        files['torrent'] = ('upload.torrent', torrent_file, 'application/x-bittorrent')

        # Ajouter le fichier NFO si fourni
        nfo_file = None
        if nfo_path:
            if os.path.exists(nfo_path) and os.path.isfile(nfo_path):
                try:
                    nfo_data = Uploader.encode_utf8(nfo_path)
                    files['nfo'] = ('file.nfo', nfo_data, 'text/plain; charset=cp437')
                    custom_console.bot_log(f"[Upload] Fichier NFO ajouté à l'upload: {nfo_path}")
                except Exception as e:
                    custom_console.bot_warning_log(f"[Upload] Impossible d'ouvrir le fichier NFO: {e}")
                    if nfo_file:
                        nfo_file.close()
                    nfo_file = None
            else:
                custom_console.bot_warning_log(f"[Upload] Fichier NFO introuvable: {nfo_path}")

        try:
            # Envoyer les fichiers au tracker
            response = self._post(file=files, data=data, params=self.params)
        finally:
            torrent_file.close()

        return response


    @staticmethod
    def encode_utf8(file_path: str) -> bytes | io.BytesIO:
        """
        Ensures the NFO is sent as CP437.
        Unit3D always does iconv('cp437', 'utf8') on display,
        so we must always upload CP437.
        """
        with open(file_path, 'rb') as f:
            raw_data = f.read()

        # Tester UTF-8 en premier (strict) : échoue sur du CP437 étendu
        try:
            decoded_content = raw_data.decode('utf-8')
            # C'est de l'UTF-8 → convertir en CP437 pour Unit3D
            return decoded_content.encode('cp437', errors='replace')
        except (UnicodeDecodeError, TypeError):
            pass

        # Pas de l'UTF-8 → c'est du CP437 (ou compatible), envoyer tel quel
        return raw_data

class Unit3d(filterAPI, Uploader):
    def get_name(self, name: str, perPage: int = None) -> requests:
        return self.name(name=name, perPage=perPage)

    def get_uploader(self, uploader: str, perPage: int = None) -> requests:
        return self.uploader(uploader=uploader, perPage=perPage)

    def get_alive(self, alive: bool, perPage: int = None) -> requests:
        return self.alive(alive=alive, perPage=perPage)
