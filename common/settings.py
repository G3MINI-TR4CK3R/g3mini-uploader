# -*- coding: utf-8 -*-

import ipaddress
import json
import os
import re
import shutil
import stat
import uuid

from pydantic import BaseModel, ValidationError, model_validator
from urllib.parse import urlparse
from pathlib import Path
from pathvalidate import sanitize_filepath
from common.utility import ManageTitles
from common import trackers
from common.defauts import champs_completes, completer, contenu_par_defaut

config_file = "Unit3Dbot.json"
version = "0.8.21"

def get_config_root() -> Path:
    """Allow container/runtime overrides while preserving historical defaults."""
    config_root_override = os.getenv("UNIT3DUP_CONFIG_ROOT")
    if config_root_override:
        return Path(config_root_override).expanduser()

    if os.name == "nt":
        return Path(os.getenv("LOCALAPPDATA", ".")) / "Unit3Dup_config"

    return Path.home() / "Unit3Dup_config"


CONFIG_ROOT: Path = get_config_root()
PW_TORRENT_ARCHIVE_PATH: Path = CONFIG_ROOT / "pw_torrent_archive"
PW_DOWNLOAD_PATH: Path = CONFIG_ROOT / "pw_download"
WATCHER_DESTINATION_PATH: Path = CONFIG_ROOT / "watcher_destination_path"
WATCHER_PATH: Path = CONFIG_ROOT / "watcher_path"
CACHE_PATH: Path = CONFIG_ROOT / "cache_path"
TORRENT_ARCHIVE_PATH: Path = CONFIG_ROOT / "torrent_archive_path"
DEFAULT_JSON_PATH: Path = CONFIG_ROOT / f"{config_file}"


def get_default_path(field: str)-> str:
    default_paths = {
            "TORRENT_ARCHIVE_PATH": TORRENT_ARCHIVE_PATH,
            "CACHE_PATH": CACHE_PATH,
            "WATCHER_DESTINATION_PATH": WATCHER_DESTINATION_PATH,
            "WATCHER_PATH": WATCHER_PATH,
            "PW_DOWNLOAD_PATH": PW_DOWNLOAD_PATH,
            "PW_TORRENT_ARCHIVE_PATH": PW_TORRENT_ARCHIVE_PATH
    }
    return str(default_paths[field])



def _ecrire_config(path: Path, contenu: dict, *, remplacer: bool) -> None:
    """Écriture atomique : un lecteur voit l'ancien fichier ou le nouveau, jamais un morceau.

    ``remplacer=False`` : un fichier apparu entre-temps n'est pas écrasé.
    """
    cible = path.resolve()  # un lien symbolique (volume Docker) reste un lien
    ancien = cible.stat() if remplacer else None
    temporaire = cible.with_name(f"{cible.name}.{uuid.uuid4().hex}.tmp")
    try:
        # Fermé aux autres tant que les droits de l'ancien fichier ne sont pas repris
        fd = os.open(temporaire, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if ancien else 0o666)
        with open(fd, "w", encoding="utf-8") as json_file:
            if ancien:
                if hasattr(os, "chown"):
                    try:
                        os.chown(temporaire, ancien.st_uid, ancien.st_gid)
                    except OSError:
                        pass  # seul root peut rendre un fichier à un autre compte
                os.chmod(temporaire, stat.S_IMODE(ancien.st_mode))
            # pycharm type checking issue (json_file)
            json.dump(contenu, json_file, ensure_ascii=False, indent=4)
            json_file.flush()
            os.fsync(json_file.fileno())
        if remplacer:
            os.replace(temporaire, cible)
            return
        try:
            os.link(temporaire, cible)  # échoue si la cible existe
        except FileExistsError:
            pass
        except OSError:
            # Système de fichiers sans liens : réserver le nom, puis remplacer
            try:
                open(cible, "x").close()
            except FileExistsError:
                return
            os.replace(temporaire, cible)
    finally:
        temporaire.unlink(missing_ok=True)


class Ccolors:
    OKCYAN = '\033[96m'
    OKGREEN = '\033[92m'
    WARNING = '\033[93m'
    FAIL = '\033[91m'
    ENDC = '\033[0m'

class TrackerConfig(BaseModel):
    Gemini_URL: str
    Gemini_APIKEY: str | None = None
    Gemini_PID: str | None = None
    Gemini_USERNAME: str | None = None
    MULTI_TRACKER: list[str] | None = None
    TMDB_APIKEY: str | None = None
    # API Read Access Token TMDB (JWT) — méthode recommandée (Authorization: Bearer).
    # Prioritaire sur TMDB_APIKEY si renseigné. Laisser à None pour utiliser l'ancienne
    # authentification par api_key (toujours supportée par TMDB mais dépréciée).
    TMDB_ACCESS_TOKEN: str | None = None
    IMGBB_KEY: str | None = None
    FREE_IMAGE_KEY: str | None = None
    LENSDUMP_KEY: str | None = None
    PTSCREENS_KEY: str | None = None
    IMGFI_KEY: str | None = None
    PASSIMA_KEY: str | None = None
    IMARIDE_KEY: str | None = None
    YOUTUBE_KEY: str | None = None
    IGDB_CLIENT_ID: str | None = None
    IGDB_ID_SECRET: str | None = None


class TorrentClientConfig(BaseModel):
    QBIT_USER: str | None = None
    QBIT_PASS: str | None = None
    QBIT_HOST: str = "http://localhost"
    QBIT_PORT: int = 8080
    SHARED_QBIT_PATH: str | None = None
    TRASM_USER: str | None = None
    TRASM_PASS: str | None = None
    TRASM_HOST: str = "http://localhost"
    TRASM_PORT: int = 9091
    SHARED_TRASM_PATH: str | None = None
    RTORR_USER: str | None = None
    RTORR_PASS: str | None = None
    RTORR_HOST: str = "scgi://localhost"
    RTORR_PORT: int = 5000
    SHARED_RTORR_PATH: str | None = None
    TORRENT_CLIENT: str | None = None
    TAG: str | None = None



class UserPreferences(BaseModel):
    PTSCREENS_PRIORITY: int = 0
    LENSDUMP_PRIORITY: int = 1
    FREE_IMAGE_PRIORITY: int = 2
    IMGBB_PRIORITY: int = 3
    IMGFI_PRIORITY: int = 4
    PASSIMA_PRIORITY: int = 5
    IMARIDE_PRIORITY: int = 6

    NUMBER_OF_SCREENSHOTS: int = 4
    YOUTUBE_FAV_CHANNEL_ID: str | None = None
    YOUTUBE_CHANNEL_ENABLE: bool = False
    DUPLICATE_ON: bool = False
    SKIP_DUPLICATE: bool = False
    SKIP_TMDB: bool = False
    SKIP_YOUTUBE: bool = False
    SKIP_SCREENSHOTS: bool = False
    SIZE_TH: int = 50
    WATCHER_INTERVAL: int = 60
    WATCHER_PATH: str | None = None
    WATCHER_DESTINATION_PATH: str | None = None
    TORRENT_ARCHIVE_PATH: str | None = None
    CACHE_PATH: str | None = None
    COMPRESS_SCSHOT: int = 4
    RESIZE_SCSHOT: bool = False
    TORRENT_COMMENT: str | None = "no_comment"
    PREFERRED_LANG: str | None = "all"
    ANON: bool = False
    WEBP_ENABLED: bool = False
    CACHE_SCR: bool = False
    CACHE_DBONLINE: bool = False
    PERSONAL_RELEASE: bool = False
    FAST_LOAD: int = 0


class Options(BaseModel):
    PW_API_KEY: str | None = None
    PW_URL: str = "http://localhost:9696/api/v1"
    PW_TORRENT_ARCHIVE_PATH: str | None = None
    PW_DOWNLOAD_PATH: str | None = None
    FTPX_USER: str = "user"
    FTPX_PASS: str = "pass"
    FTPX_IP: str = "127.0.0.1"
    FTPX_PORT: int = 2121
    FTPX_LOCAL_PATH: str | None = None
    FTPX_ROOT: str = "."
    FTPX_KEEP_ALIVE: bool = False


class ConsoleOptions(BaseModel):
    NORMAL_COLOR: str = "blue bold"
    ERROR_COLOR: str = "red bold"
    WELCOME_MESSAGE: str = "G3MINI TR4CK3R"
    WELCOME_MESSAGE_COLOR: str = "blue"
    WELCOME_MESSAGE_BORDER_COLOR: str = "yellow"
    PANEL_MESSAGE_COLOR: str = "blue"
    PANEL_MESSAGE_BORDER_COLOR: str = "yellow"
    QUESTION_MESSAGE_COLOR: str  = "yellow"


class UploaderTag(BaseModel):
    """Tags d'équipe autorisés à marquer un upload comme personal_release."""
    TAGS_TEAM: list[str] = []
    PID_OTHER: str | None = None      # Passkey alternatif pour les autres équipes
    APIKEY_OTHER: str | None = None   # Clé API alternative pour les autres équipes


# Le souligné est admis : noms de services Docker Compose
_HOST_LABEL = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?")


class Validate:

    @staticmethod
    def url(value: str, field_name: str) -> str:
        """
        Validates URL
        """
        parsed_url = urlparse(value)
        if not (parsed_url.scheme and parsed_url.netloc) or parsed_url.scheme not in ["http", "https"]:
            print(f"->  Invalid URL value for {field_name}")
            exit(1)
        return value

    @staticmethod
    def pid(value: str, field_name: str, multi_trackers: list) -> str:
        """
        Validates pid
        """
        # If pid is unset
        if 'no_pid' in value.lower():
            # Check if the tracker is requested in the multitracker_list
            if field_name[:-4].lower() in multi_trackers:
                print(f"->  No PID value for {field_name}")
                exit(1)
        return value

    @staticmethod
    def string(value: str | None, field_name: str) -> str | None:
        """
        Validates string
        """
        if isinstance(value, str) and value.strip() or 'no_key' in value.lower():
            return value
        print(f"-> Please Fix '{field_name}' in settings.json")
        exit(1)


    @staticmethod
    def dict(value: list | None, field_name: str) -> list | None:
        """
        Validates list of dicts
        """

        if isinstance(value, list):
            return value
        print(f"-> Please Fix '{field_name}' in settings.json")
        exit(1)

    @staticmethod
    def validate_path(path: str)-> str | None:
        try:
            # Remove wrong chars
            sanitized_path = sanitize_filepath(path)

            # not configured = no_path
            # '.' current path
            if 'no_path' or '.'  in sanitized_path.lower():
                return sanitized_path

            # Test for absolute path
            return sanitized_path if os.path.isabs(path) and 'no_path' not in path else None
        except ValueError:
            # not a valid path
            return None

    @staticmethod
    def validate_shared_path(path: str)-> str | None:
        try:
            if 'no_path' not in path.lower():
               return sanitize_filepath(path)
            return None
        except ValueError:
            # not a valid path
            return None

    @staticmethod
    def validate_multi_tracker(multi_tracker_list: list) -> list | None:

        if not multi_tracker_list:
            print(f"-> Invalid multi-tracker list. The list is empty !")
            exit(1)

        if len(multi_tracker_list) != len(set(multi_tracker_list)):
            print(f"-> Invalid multi-tracker list. Please remove duplicates from your list in the configuration file")
            return None

        for tracker in multi_tracker_list:
            if tracker.upper() not in trackers.tracker_list:
                print(f"-> Invalid Multi Tracker '{tracker}'. Please fix your configuration file")
                exit(1)
        return multi_tracker_list

    @staticmethod
    def unit3dup_path(path: str | None, field_name: str, default_path: str) -> str | None:
        """
        Validates path
        return: validated and verified path or None
        """
        if isinstance(path, str) and path.strip():
            if validate_path:=Validate.validate_path(path=path):
                # check if path exist
                if Path(validate_path).expanduser().is_dir():
                    return validate_path
        # otherwise return the default path
        return default_path


    @staticmethod
    def shared_path(path: str | None, field_name: str) -> str | None:
        """
        Validates string
        return: sanitized path or None
        """
        # if it's a str and not an empty string
        if isinstance(path, str) and path.strip():
            # I need to check if it's a valid path without it existing
            # Example:
            # On Linux shared folder:
            # /mnt/hgfs/test_folder
            # On Windows torrent_path:
            # c:\test_folder
            # The torrent client will point to c:\test_folder
            if validate_path:=Validate.validate_shared_path(path=path):
                return validate_path
            else:
                # // None = invalid dir
                return None
        return None


    @staticmethod
    def colors(value: str | None, field_name: str) -> str:
        """
        Validates string colors
        """
        if isinstance(value, str) and value.strip():
            if value.lower() in ["black", "red", "green" , "yellow" , "blue", "magenta", "cyan", "white",
                         "black bold", "red bold", "green bold", "yellow bold", "blue bold", "magenta bold",
                         "cyan bold", "white bold"]:
                return value
        print(f"-> Please Fix '{field_name}' in settings.json")
        exit(1)


    @staticmethod
    def iso3166(value: str | None, field_name: str) -> str | None:
        """
        Validates iso3166
        """
        if isinstance(value, str) and value.strip():
            if ManageTitles.convert_iso(value):
                return value
            if value.lower() == 'all':
                return value
        print(f"-> Please Fix '{field_name}' in settings.json")
        exit(1)

    @staticmethod
    def ip(value: str, field_name: str, default_value: str) -> str:
        """
        Validates a host: IPv4, IPv6 or host name
        """
        if not value:
            return default_value
        if isinstance(value, str) and Validate.is_host(value):
            return value
        print(f"-> Please Fix '{field_name}' in settings.json: expected an IP address or a host name "
              f"(no space, no http://, no port, no path)")
        exit(1)

    @staticmethod
    def is_host(value: str) -> bool:
        try:
            ipaddress.ip_address(value)
            return True
        except ValueError:
            pass
        name = value.removesuffix(".")
        labels = name.split(".")
        # Un dernier élément numérique est une adresse IP mal tapée
        return (len(name) <= 253 and not labels[-1].isdigit()
                and all(_HOST_LABEL.fullmatch(label) for label in labels))

    @staticmethod
    def integer(value: int | str, field_name: str) -> int:
        """
        Validates integer
        """
        try:
            return int(value)
        except (ValueError, TypeError):
            print(f"-> Please Fix '{field_name}' in settings.json")
            exit(1)

    @staticmethod
    def boolean(value: bool | str, field_name: str) -> bool:
        """
        Validates boolean
        """
        if isinstance(value, str):
            normalized_value = value.strip().lower()
            if normalized_value in {"true", "1", "yes"}:
                return True
            elif normalized_value in {"false", "0", "no"}:
                return False
        print(f"-> Please Fix '{field_name}' in settings.json")
        exit(1)


class Config(BaseModel):
    tracker_config: TrackerConfig
    torrent_client_config: TorrentClientConfig
    user_preferences: UserPreferences
    options: Options
    console_options: ConsoleOptions
    uploader_tag: UploaderTag = UploaderTag()

    @model_validator(mode='before')
    def set_default_uploader_tag(cls, v):
        """Fournit uploader_tag par défaut pour les JSON qui ne l'ont pas encore."""
        if 'uploader_tag' not in v or v['uploader_tag'] is None:
            v['uploader_tag'] = {'TAGS_TEAM': []}
        return v

    @model_validator(mode='before')
    def set_default_tracker_config(cls, v):
        # Fields that are optional — None, empty string, and any value are all valid.
        _OPTIONAL = {'GEMINI_USERNAME', 'TMDB_ACCESS_TOKEN'}

        section = v['tracker_config']
        for field, value in section.items():
            if field not in TrackerConfig.__annotations__:
                continue
            field_upper = field.upper()

            if field_upper in _OPTIONAL:
                continue  # no validation for optional fields

            if value is None:
                print(f"Please fix the '{field}' value")
                exit(1)
            else:
                if field_upper in ['GEMINI_URL']:
                   section[field] = Validate.url(value=section[field], field_name=field_upper)

                if field_upper in ['GEMINI_PID']:
                   section[field] = Validate.pid(value=section[field], field_name=field_upper,
                                                 multi_trackers=section['MULTI_TRACKER'])

                elif field_upper in ['GEMINI']:
                     section[field] = Validate.dict(value=section[field], field_name=field_upper)
                elif field_upper in ['MULTI_TRACKER']:
                    section[field] = Validate.validate_multi_tracker(multi_tracker_list=section[field])
                else:
                    section[field] = Validate.string(value=section[field], field_name=field_upper)
        return v

    @model_validator(mode='before')
    def set_default_torrent_client_config(cls, v):

        section = v['torrent_client_config']
        for field,value in section.items():
            if field not in TorrentClientConfig.__annotations__:
                continue
            if value is None:
                print(f"Please fix the '{field}' value")
                exit(1)
            else:
                field = field.upper()

                if field in  ['QBIT_HOST','TRASM_HOST']:
                    section[field] = Validate.ip(value=section[field], field_name=field, default_value="127.0.0.1")

                if field in ['QBIT_PORT', 'TRASM_PORT', 'RTORR_PORT']:
                    section[field] = Validate.integer(value=section[field], field_name=field)

                if field in ['QBIT_PASS','TRASM_PASS', 'RTORR_PASS', 'QBIT_USER','TRASM_USER','RTORR_USER',
                             'TORRENT_CLIENT','TAG', 'RTORR_HOST']:
                    section[field] = Validate.string(value=section[field], field_name=field)

                if field in ['SHARED_TRASM_PATH', 'SHARED_QBIT_PATH', 'SHARED_RTORR_PATH']:
                    section[field] = Validate.shared_path(path=section[field], field_name=field)

        return v


    @model_validator(mode='before')
    def set_default_user_preferences(cls, v):
        section = v['user_preferences']

        for field,value in section.items():
            if field not in UserPreferences.__annotations__:
                continue
            if value is None:
                print(f"Please fix the '{field}' value")
                exit(1)
            else:
                field = field.upper()

                if field in ['DUPLICATE_ON','SKIP_DUPLICATE','SKIP_TMDB','SKIP_YOUTUBE','SKIP_SCREENSHOTS',
                             'RESIZE_SCSHOT','ANON', 'WEBP_ENABLED', 'CACHE_SCR','CACHE_DBONLINE', 'PERSONAL_RELEASE']:
                    section[field] = Validate.boolean(value=section[field], field_name=field)

                if field in ['TORRENT_COMMENT','WATCHER_PATH']:
                    section[field] = Validate.string(value=section[field], field_name=field)

                if field in ['NUMBER_OF_SCREENSHOTS','COMPRESS_SCSHOT','IMGBB_PRIORITY','FREE_IMAGE_PRIORITY',
                             'LENSDUMP_PRIORITY','PASSIMA_PRIORITY','IMARIDE_PRIORITY', 'WATCHER_INTERVAL','SIZE_TH',
                             'FAST_LOAD']:
                    section[field] = Validate.integer(value=section[field], field_name=field)

                if field == 'PREFERRED_LANG':
                    section[field] =Validate.iso3166(value=section[field], field_name=field)

                if field == 'CACHE_PATH':
                    section[field] =Validate.unit3dup_path(path=section[field], field_name=field,
                                                           default_path=get_default_path(field=field))

                if field == 'WATCHER_DESTINATION_PATH':
                    section[field] =Validate.unit3dup_path(path=section[field], field_name=field,
                                                           default_path=get_default_path(field=field))

                if field == 'WATCHER_PATH':
                    section[field] =Validate.unit3dup_path(path=section[field], field_name=field,
                                                           default_path=get_default_path(field=field))

                if field == 'TORRENT_ARCHIVE_PATH':
                    section[field] =Validate.unit3dup_path(path=section[field],field_name=field,
                                                           default_path=get_default_path(field=field))


        return v

    @model_validator(mode='before')
    def set_default_options(cls, v):
        section = v['options']

        for field, value in section.items():
            if field not in Options.__annotations__:
                continue
            if value is None:
                print(f"Please fix the '{field}' value")
                exit(1)
            else:
                field = field.upper()

                if field == 'PW_TORRENT_ARCHIVE_PATH':
                    section[field] = Validate.unit3dup_path(path=section[field], field_name=field,
                                                    default_path=get_default_path(field=field))

                if field == 'PW_DOWNLOAD_PATH':
                    section[field] = Validate.unit3dup_path(path=section[field], field_name=field,
                                                    default_path=get_default_path(field=field))

        return v

    @model_validator(mode='before')
    def set_default_console_options(cls, v):
        section = v['console_options']

        for field,value in section.items():
            if field not in ConsoleOptions.__annotations__:
                continue
            if value is None:
                print(f"Please fix the '{field}' value")
                exit(1)
            else:
                field = field.upper()
                if field=='WELCOME_MESSAGE':
                    section[field] = Validate.string(value=section[field], field_name=field)
                else:
                    section[field] = Validate.colors(value=section[field], field_name=field)
        return v



class Load:

    _instance = None
    version = version

    def __new__(cls, *args, **kwargs):
        # return the same instance..
        if not cls._instance:
            cls._instance = super(Load, cls).__new__(cls, *args, **kwargs)
            cls._instance._load_config()
        return cls._instance

    def _load_config(self):
        self.config = self.load_config()


    @staticmethod
    def create_default_json_file(path: Path):
        """
        Creates a default configuration file if it doesn't already exist
        """

        path.parent.mkdir(parents=True, exist_ok=True)
        _ecrire_config(path, contenu_par_defaut(), remplacer=False)


    @staticmethod
    def load_config():

        if not WATCHER_DESTINATION_PATH.exists():
            print(f"Create default destination watcher path: {WATCHER_DESTINATION_PATH}")
            os.makedirs(WATCHER_DESTINATION_PATH)

        if not WATCHER_PATH.exists():
            print(f"Create default watcher path: {WATCHER_PATH}")
            os.makedirs(WATCHER_PATH)

        if not TORRENT_ARCHIVE_PATH.exists():
            print(f"Create default torrent archive path: {TORRENT_ARCHIVE_PATH}")
            os.makedirs(TORRENT_ARCHIVE_PATH)

        if not CACHE_PATH.exists():
            print(f"Create default cache path: {CACHE_PATH}")
            os.makedirs(CACHE_PATH)

        if not DEFAULT_JSON_PATH.exists():
            print(f"Create default configuration file: {DEFAULT_JSON_PATH}")
            Load.create_default_json_file(DEFAULT_JSON_PATH)

        if not PW_TORRENT_ARCHIVE_PATH.exists():
            print(f"Create default pw torrent archive path: {PW_TORRENT_ARCHIVE_PATH}")
            os.makedirs(PW_TORRENT_ARCHIVE_PATH)

        if not PW_DOWNLOAD_PATH.exists():
            print(f"Create default pw download path: {PW_DOWNLOAD_PATH}")
            os.makedirs(PW_DOWNLOAD_PATH)

        # Load the json file and fill whatever would prevent loading (new attributes, empty values)
        update_config = JsonConfig(default_json_path=DEFAULT_JSON_PATH)
        json_data = update_config.process()

        if not json_data:
            print("Failed to Load default configuration file")
            exit(1)

        try:
            return Config(**json_data)
        except ValidationError as e:
            # L'erreur pydantic reprend les valeurs : seuls les noms sortent
            noms = ", ".join(".".join(str(part) for part in err["loc"]) for err in e.errors())
            print(f"-> Please Fix these fields in settings.json: {noms}")
            exit(1)


class JsonConfig:
    """
    Complete the config json: missing attributes and values that prevent loading

    """

    def __init__(self, default_json_path: Path):

        # json file path
        self.default_json_path = default_json_path

        # Load the file json
        self.file_config_data = self.validate_json()

    def validate_json(self) -> dict:
        try:
            with open(self.default_json_path, 'r') as file:
                json_data = file.read()
                return json.loads(json_data)

        except json.JSONDecodeError as e:
            print(f"* Please fix the error{Ccolors.WARNING} near Line {e.lineno}{Ccolors.ENDC}"
                  f" and {Ccolors.WARNING}Column {e.colno}{Ccolors.ENDC} in the config file: *\n")
            # Les lignes du fichier ne sont pas affichées : elles portent les clés
            print(f"{e.msg}\n")
            exit(1)
        except FileNotFoundError:
            print(f"Configuration '{self.default_json_path}' not found")
            exit(1)

    def process(self)-> dict:

        # Json validated and completed data
        json_updated = completer(self.file_config_data)

        if json_updated == self.file_config_data:
            return self.file_config_data

        # Advise the user (names only)
        print("-- ** Configuration completed with default values ** --")
        print(", ".join(champs_completes(self.file_config_data, json_updated)))

        # Write the content to another file with *.backup extension
        shutil.copy2(self.default_json_path,f"{self.default_json_path}.backup")
        print(f"-> Backup the current json file..{self.default_json_path}.backup")

        # Update the current json file
        _ecrire_config(Path(self.default_json_path), json_updated, remplacer=True)

        # Validate the file
        print(f"-> Json file updated and validated {self.default_json_path}")
        return self.validate_json()
