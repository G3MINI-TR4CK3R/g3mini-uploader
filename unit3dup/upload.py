import argparse
import json
import os
import re
import requests
from datetime import datetime
import urllib3
from rich.markup import escape

from common import journal
from common.external_services.igdb.core.models.search import Game
from common.utility import ManageTitles
from common.trackers.data import equipe_enregistree, equipes_enregistrees, refus_compte
from common.trackers.trackers import TRACKData
from common.bittorrent import BittorrentData
from common.resultat import Resultat
from common.trackers.gemini_categories import resolve_gemini_video_category

from unit3dup.pvtTracker import Unit3d
from unit3dup.pvtDocu import PdfImages
from unit3dup import config_settings, Load
from unit3dup.pvtVideo import Video
from unit3dup.media import Media
from unit3dup.reponse import lire
from unit3dup.release_normalizer import normalize_release_name as _normalize_release_name
from unit3dup.release_normalizer import series_folder_name, single_season
from unit3dup.release_normalizer import numbering_category, numbering_doubt, release_doubts, written_numbering
from unit3dup.release_normalizer import A_LA_MAIN_CODES, CONFIRMABLES

from view import custom_console

_RAISONS = {"doublage": "doublage non prouvé : VFF supposé", "film_ou_episode": "film ou épisode ?"}
A_LA_MAIN = ("numérotation sans règle : à envoyer à la main sur le site "
             "(ou corriger le nom : un seul SxxEyy ou Sxx, ou l'année d'un film)")


def origine_francaise(fiche) -> str:
    """Pays d'une œuvre en langue originale française selon sa fiche TMDB ; « » sinon.

    Une fiche de recherche de film ne donne pas le pays : « FR » est alors retenu.
    """
    if getattr(fiche, "original_language", None) != "fr":
        return ""
    pays = getattr(fiche, "origin_country", None) or [
        p.get("iso_3166_1") if isinstance(p, dict) else p.iso_3166_1
        for p in getattr(fiche, "production_countries", None) or []]
    return ",".join(filter(None, pays)) or "FR"

class UploadBot:
    def __init__(self, content: Media, tracker_name: str, cli: argparse):
        self.cli = cli
        self.content = content
        self.tracker_name = tracker_name
        self.supports: list[str] = []
        self.raison = ""       # pourquoi data() refuse, hors type et supports
        # Fiche film supposée avant TMDB, vérifiée ensuite par VideoManager
        self.film = getattr(content, "category", None) == "movie"
        self.origine = ""      # pays d'origine lu sur la fiche TMDB
        self.tracker_data = TRACKData.load_from_module(tracker_name=tracker_name)
        self.tracker = Unit3d(tracker_name=tracker_name)

    @staticmethod
    def _confirmes() -> list:
        """Noms saisis ou validés dans la fenêtre du dashboard (U3D_NOMS_CONFIRMES)."""
        try:
            confirmes = json.loads(os.environ.get("U3D_NOMS_CONFIRMES") or "[]")
        except ValueError:
            return []
        return confirmes if isinstance(confirmes, list) else []

    def _nom_prevu(self) -> str:
        return self.normalize_release_name(self.content.display_name.replace(" ", "."))

    def classer(self) -> None:
        """Film ou série selon la numérotation, avant la recherche TMDB (« Room.237 », SxxEyy saisi)."""
        # Film d'une collection : la fiche confirmée dans le dashboard dit film ou série
        genre = os.environ.get("U3D_TMDB_GENRE", "")
        if genre in ("movie", "tv"):
            self.content.category = genre
        else:
            nom = self._nom_prevu()
            categorie = numbering_category(nom, self.content.torrent_path or "", nom in self._confirmes())
            if categorie == "tv" or (categorie == "movie" and self.content.category == "tv"):
                self.content.category = categorie
        self.film = self.content.category == "movie"

    def fiche_peut_lever(self, raison: str) -> bool:
        """Vrai si la fiche TMDB, lue plus tard, peut encore lever ce doute (VFF → VOF)."""
        return raison == _RAISONS["doublage"] and not any(map(os.environ.get, (
            "U3D_CUSTOM_RELEASE_NAME", "U3D_CUSTOM_NAME_MAP", "U3D_TMDB_ORIGIN")))

    def raison_a_confirmer(self, release_name: str | None = None) -> str:
        """Pourquoi ce nom ne peut pas partir ; « » s'il le peut. A_LA_MAIN ne se confirme pas."""
        if release_name is None:
            release_name = self._nom_prevu()
        confirme = release_name in self._confirmes()
        doutes = release_doubts(release_name, self.content.torrent_path or "", self.film, confirme)
        if any(d in A_LA_MAIN_CODES for d in doutes):
            return A_LA_MAIN
        return " ; ".join(_RAISONS[d] for d in doutes if not (confirme and d in CONFIRMABLES))

    def normalize_release_name(self, release_name: str) -> str:
        # Sub-upload name map (season packs / S01E01 within integrale).
        # Key = source_name (folder/file stem with spaces→dots) set by the dashboard.
        name_map_raw = os.environ.get("U3D_CUSTOM_NAME_MAP", "").strip()
        if name_map_raw:
            try:
                name_map = json.loads(name_map_raw)
                if release_name in name_map:
                    return name_map[release_name]
                # La clé du dashboard est le nom du dossier ou du fichier, sans extension
                source = self.content.torrent_name or ""
                if not os.path.isdir(self.content.torrent_path or ""):
                    source = os.path.splitext(source)[0]
                if source.replace(" ", ".") in name_map:
                    return name_map[source.replace(" ", ".")]
                # Fallback: raw file stem (dashboard key) may differ from display_name
                # (e.g. CLI strips "CUSTOM" from display_name → key mismatch).
                # Skip for torrent packs: content.file_name is only a sampled video
                # (e.g. S01E01) used for MediaInfo, not the pack's own identity —
                # matching on it would steal that episode's confirmed name (#bug
                # duplicate "name" rejected by the tracker for integrale/season packs).
                if self.content.file_name and not self.content.torrent_pack:
                    raw_stem = os.path.splitext(os.path.basename(self.content.file_name))[0].replace(" ", ".")
                    if raw_stem != release_name and raw_stem in name_map:
                        return name_map[raw_stem]
            except Exception:
                pass

        # Dashboard verify-modal override: use the name the user confirmed.
        override = os.environ.get("U3D_CUSTOM_RELEASE_NAME", "").strip()
        if override:
            return override

        mediainfo_text: str | None = None
        is_silent: bool = False

        if self.content.mediafile and hasattr(self.content.mediafile, 'info'):
            mediainfo_text = self.content.mediafile.info or None

        if self.content.mediafile and hasattr(self.content.mediafile, 'is_silent'):
            is_silent = self.content.mediafile.is_silent

        # Fallback : si le contenu est un dossier (pack/integrale) sans mediafile,
        # cherche le premier fichier vidéo pour récupérer codec audio + canaux.
        if not mediainfo_text:
            _VID_EXTS = {'.mkv', '.avi', '.mp4', '.mov', '.ts', '.m2ts'}
            folder = None
            if self.content.folder:
                folder = self.content.folder
            elif self.content.file_name and os.path.isdir(self.content.file_name):
                folder = self.content.file_name
            if folder and os.path.isdir(folder):
                try:
                    import glob as _glob
                    candidates = [
                        p for ext in _VID_EXTS
                        for p in _glob.glob(os.path.join(folder, '**', f'*{ext}'), recursive=True)
                        if os.path.isfile(p)
                    ]
                    if candidates:
                        best = max(candidates, key=os.path.getsize)
                        from common.mediainfo import MediaFile as _MF
                        _mf = _MF(best)
                        mediainfo_text = _mf.info or None
                        if not is_silent and hasattr(_mf, 'is_silent'):
                            is_silent = _mf.is_silent
                except Exception:
                    pass

        tv_year = None
        torrent_pack = False
        if self.content.category == "tv":
            tv_year = self.content.release_year
            torrent_pack = bool(self.content.torrent_pack)

        # Remonte les dossiers parents pour fournir des infos manquantes (ex: année) ;
        # avec un dossier de série (plus bas), le normaliseur n'y prend ni année ni tags
        parent_names: list[str] = []
        base_path = None
        if self.content.file_name:
            base_path = os.path.dirname(os.path.abspath(self.content.file_name))
        elif self.content.folder:
            base_path = os.path.abspath(self.content.folder)
        if base_path:
            for _ in range(2):
                parent = os.path.dirname(base_path)
                if parent == base_path:
                    break
                parent_names.append(os.path.basename(parent))
                base_path = parent

        # Pour les intégrales/packs saison, complète les infos manquantes depuis
        # les sous-dossiers (résolution, codec, langue, tag…).
        if not parent_names:
            folder = None
            if self.content.folder:
                folder = os.path.abspath(self.content.folder)
            elif self.content.file_name:
                folder = os.path.dirname(os.path.abspath(self.content.file_name))
            if folder and os.path.isdir(folder):
                _S_RE = re.compile(r'(?<![A-Za-z])S(\d{1,2})(?![0-9E])', re.IGNORECASE)
                _VID  = {'.mkv', '.avi', '.mp4', '.mov', '.ts', '.m2ts'}
                try:
                    # Cherche le premier sous-dossier contenant un numéro de saison
                    for entry in sorted(os.scandir(folder), key=lambda e: e.name):
                        if entry.is_dir() and _S_RE.search(entry.name):
                            parent_names = [entry.name]
                            break
                    # Sinon, premier fichier vidéo du dossier courant
                    if not parent_names:
                        for entry in sorted(os.scandir(folder), key=lambda e: e.name):
                            if entry.is_file() and os.path.splitext(entry.name)[1].lower() in _VID:
                                parent_names = [os.path.splitext(entry.name)[0]]
                                break
                except (PermissionError, OSError):
                    pass

        # « Saison 1 » sans titre : le dossier parent, si c'est bien celui de la série
        series_folder = None
        if torrent_pack and os.path.isdir(self.content.torrent_path or ""):
            prefs = config_settings.user_preferences
            series_folder = series_folder_name(self.content.torrent_path, [
                getattr(prefs, "WATCHER_PATH", None),
                getattr(prefs, "DESTINATION_PATH", None),
                getattr(self.cli, "scan", None),
                *os.environ.get("U3D_SOURCE_FOLDERS", "").split(os.pathsep),
            ])

        # Pays d'origine : injecté par le dashboard, sinon lu sur la fiche TMDB
        tmdb_origin = os.environ.get("U3D_TMDB_ORIGIN", "").strip() or getattr(self, "origine", "")
        origins = {o.strip().upper() for o in tmdb_origin.split(",")}

        normalized = _normalize_release_name(
            release_name,
            mediainfo_text,
            is_silent,
            tv_year=tv_year,
            torrent_pack=torrent_pack,
            parent_names=parent_names or None,
            series_folder=series_folder,
            francais="FR" in origins,
        )

        # Correction langue selon le pays d'origine
        if "FR" in origins:
            normalized = re.sub(r'(?<![A-Za-z])VFF(?![A-Za-z])', 'VOF', normalized)
        if "CA" in origins:
            normalized = re.sub(r'(?<![A-Za-z])VFQ(?![A-Za-z])', 'VOQ', normalized)

        return normalized

    def _check_personal_release_by_tag(self, release_name: str) -> int:
        """Valeur de personal_release : 1 pour une équipe des « Tags de Teams », 0 pour les autres.

        Liste vide : la préférence PERSONAL_RELEASE ou l'option -personal décide.
        """
        if equipes_enregistrees():
            return int(equipe_enregistree(release_name))
        return int(config_settings.user_preferences.PERSONAL_RELEASE) or int(self.cli.personal)

    @staticmethod
    def _is_integrale_pack(content: Media) -> bool:
        """Release intégrale (tag INTEGRALE) : season/episode doivent être 0 sur le tracker."""
        for name in (content.torrent_name, content.display_name):
            if name and ManageTitles.is_tv_integrale(name):
                return True
        return False

    def data(
        self,
        show_id: int,
        imdb_id: int,
        show_keywords_list: str,
        video_info: Video,
        genre_ids: list[int] | None = None,
        tv_show_type: str | None = None,
    ) -> Unit3d | None:

        release_name = self.content.display_name.replace(" ", ".")
        release_name = self.normalize_release_name(release_name)
        self.tracker.data["name"] = release_name
        custom_console.bot_log(f"'RELEASE NAME'..{{{release_name}}}\n")
        self.tracker.data["tmdb"] = show_id
        self.tracker.data["imdb"] = imdb_id if imdb_id else 0
        self.tracker.data["keywords"] = show_keywords_list
        tracker_cat = resolve_gemini_video_category(
            self.content.category,
            genre_ids,
            tv_show_type,
        )
        category_id = self.tracker_data.category.get(tracker_cat)
        if category_id is None:
            category_id = self.tracker_data.category.get(self.content.category)
        self.tracker.data["category_id"] = category_id
        if tracker_cat != self.content.category:
            custom_console.bot_log(
                f"'TRACKER CATEGORY'.. {tracker_cat} (category_id={category_id}) "
                f"[base={self.content.category}]"
            )
        self.tracker.data["anonymous"] = int(config_settings.user_preferences.ANON)
        self.tracker.data["resolution_id"] = self.tracker_data.resolution[self.content.screen_size]\
            if self.content.screen_size else self.tracker_data.resolution[self.content.resolution]
        self.tracker.data["mediainfo"] = video_info.mediainfo
        self.tracker.data["description"] = video_info.description
        # Le nom envoyé fait foi : le type doit s'y lire, et un seul support y figurer
        self.supports = self.tracker_data.video_supports(release_name)
        _type_id = self.tracker_data.video_type(release_name)
        if _type_id is None or len(self.supports) > 1:
            return None     # rien ne part : voir VideoManager
        self.tracker.data["type_id"] = _type_id
        # Saison et épisode : le tracker les interdit hors série
        if self.content.category == "tv":
            integrale = self._is_integrale_pack(self.content)
            # « S01.INTEGRALE » : une seule saison écrite, c'est le pack de cette saison
            one_season = single_season(self.content.torrent_name or "") if integrale else None
            if integrale and one_season is None:
                self.tracker.data["season_number"] = 0
                self.tracker.data["episode_number"] = 0
            else:
                season = self.content.guess_season if one_season is None else one_season
                # Pack des spéciaux : épisode 1, car s0 e0 désigne une intégrale
                pack_episode = 1 if season == 0 else 0
                self.tracker.data["season_number"] = season
                self.tracker.data["episode_number"] = (
                    self.content.guess_episode if not self.content.torrent_pack else pack_episode
                )
            if numbering_doubt(self.content.torrent_name or ""):
                # Seul le nom envoyé donne les numéros : rien n'est calculé
                ecrit = written_numbering(release_name)
                if not ecrit:
                    self.raison = A_LA_MAIN
                    return None
                season, episode = ecrit
                self.tracker.data["season_number"] = season
                self.tracker.data["episode_number"] = episode if episode is not None else int(season == 0)
            numbers = [self.tracker.data["season_number"], self.tracker.data["episode_number"]]
            if any(isinstance(n, list) for n in numbers):
                self.raison = A_LA_MAIN
                return None
        self.tracker.data["personal_release"] = self._check_personal_release_by_tag(release_name)
        return self.tracker

    def data_game(self,igdb: Game) -> Unit3d | None:

        igdb_platform = self.content.platform_list[0].lower() if self.content.platform_list else ''
        release_name = self.content.display_name.replace(" ", ".")
        release_name = self.normalize_release_name(release_name)
        self.tracker.data["name"] = release_name
        custom_console.bot_log(f"'RELEASE NAME'..{{{release_name}}}\n")
        self.tracker.data["tmdb"] = 0
        self.tracker.data["category_id"] = self.tracker_data.category.get(self.content.category)
        self.tracker.data["anonymous"] = int(config_settings.user_preferences.ANON)
        self.tracker.data["description"] = igdb.description if igdb else "Sorry, there is no valid IGDB"
        self.tracker.data["type_id"] = self.tracker_data.type_id.get(igdb_platform) if igdb_platform else 1
        self.tracker.data["igdb"] = igdb.id if igdb else 1,  # need zero not one ( fix tracker)
        self.tracker.data["personal_release"] = self._check_personal_release_by_tag(release_name)
        return self.tracker

    def data_docu(self, document_info: PdfImages) -> Unit3d | None:

        release_name = self.content.display_name.replace(" ", ".")
        release_name = self.normalize_release_name(release_name)
        self.tracker.data["name"] = release_name
        custom_console.bot_log(f"'RELEASE NAME'..{{{release_name}}}\n")
        self.tracker.data["tmdb"] = 0
        self.tracker.data["category_id"] = self.tracker_data.category.get(self.content.category)
        self.tracker.data["anonymous"] = int(config_settings.user_preferences.ANON)
        self.tracker.data["description"] = document_info.description
        _altro_id = self.tracker_data.type_id.get("altro", -1)
        _type_id = self.tracker_data.filter_type(release_name)
        if _type_id == _altro_id:
            _type_id = self.tracker_data.filter_type(self.content.file_name)
        if _type_id == -1:
            return None
        self.tracker.data["type_id"] = _type_id
        self.tracker.data["resolution_id"] = ""
        self.tracker.data["personal_release"] = self._check_personal_release_by_tag(release_name)
        return self.tracker

    def send(self, release: BittorrentData, nfo_path=None) -> None:
        """Envoie une fois, jamais deux, et note dans ``release`` ce qui s'est passé."""
        if not os.path.isfile(release.archive_path):
            raise FileNotFoundError(f"Torrent file not found: {release.archive_path}")
        release.nom_envoye = str(self.tracker.data.get("name") or "")
        release.tracker = self.tracker_name
        release.envoye_le = datetime.now().astimezone().isoformat()
        release.anonyme = bool(int(self.tracker.data.get("anonymous") or 0))
        # Le compte suit le nom envoyé, pas celui du fichier
        refus = refus_compte(release.nom_envoye)
        if refus:
            self._echec(release, Resultat.ERREUR, f"{refus}, rien n'est parti")
            return
        self.tracker.choisir_compte(release.nom_envoye)
        if not journal.envoi(release):
            self._echec(release, Resultat.ERREUR, "journal des résultats impossible à écrire, rien n'est parti")
            return
        release.envoi_parti = True
        try:
            response = self.tracker.upload_t(data=self.tracker.data, torrent_archive_path=release.archive_path,
                                             nfo_path=nfo_path)
        except requests.RequestException as exc:
            # Le texte de l'exception contient l'URL et la clé API : type seulement
            if self._jamais_connecte(exc):
                release.envoi_parti = False
                self._echec(release, Resultat.ERREUR,
                            f"connexion au tracker impossible, rien n'est parti ({type(exc).__name__})")
            else:
                self._echec(release, Resultat.INCERTAIN,
                            f"envoi incertain, pas de réponse du tracker ({type(exc).__name__})")
            return
        self.message(response, release)

    @staticmethod
    def _jamais_connecte(exc: requests.RequestException) -> bool:
        if isinstance(exc, requests.ConnectTimeout):
            return True
        if not isinstance(exc, requests.ConnectionError) or not exc.args:
            return False
        # NewConnectionError couvre aussi l'échec de résolution du nom
        return isinstance(getattr(exc.args[0], "reason", None), urllib3.exceptions.NewConnectionError)

    def message(self, tracker_response: requests.Response, release: BittorrentData) -> None:
        lue = lire(tracker_response.status_code, tracker_response.headers, tracker_response.text)
        if lue.resultat is None:
            custom_console.bot_log(
                f"\n[RESPONSE]-> '{self.tracker_name}'.....{escape(lue.message.upper())}\n\n"
            )
            custom_console.rule()
            release.tracker_response = lue.lien
            numero = re.search(r"/download/(\d+)", lue.lien)
            release.tracker_id = numero.group(1) if numero else ""
            if lue.nom != release.nom_envoye or lue.corrections:
                release.nom_enregistre, release.corrections = lue.nom, list(lue.corrections)
            journal.en_ligne(release)
            return

        release.motif, release.attendre = lue.motif, lue.attendre
        # Les numéros des releases existantes ne vont jamais dans tracker_id : elles ne sont pas à nous
        release.existants = list(lue.existants)
        if lue.resultat is not Resultat.INCERTAIN:
            release.envoi_parti = False
        if lue.resultat is Resultat.DOUBLON:
            release.resultat, release.detail = lue.resultat, lue.detail
            custom_console.bot_warning_log(
                f"\n[RESPONSE]-> '{self.tracker_name}' — Release déjà présente sur le tracker, upload ignoré\n"
                f"{escape(lue.detail)}\n\n"
            )
            custom_console.rule()
            return
        self._echec(release, lue.resultat, lue.detail, lue.detail.split("\n"))

    def _echec(self, release: BittorrentData, resultat: Resultat, detail: str, messages: list | None = None) -> None:
        release.resultat, release.detail = resultat, detail
        release.tracker_message = messages or [detail]
        error_message = f"{self.__class__.__name__} - {release.tracker_message}"
        custom_console.bot_error_log(f"\n[RESPONSE]-> '{escape(error_message)}\n\n")
        custom_console.rule()
