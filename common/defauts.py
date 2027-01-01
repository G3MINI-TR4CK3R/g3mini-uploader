# -*- coding: utf-8 -*-
"""
Contenu par défaut du fichier de configuration.

Aucun import du projet ici : le dashboard charge ce fichier par son chemin,
car importer ``common`` lit et valide la configuration (et peut arrêter le processus).
"""

import copy

_DEFAUTS = {
    "tracker_config": {
        "Gemini_URL": "https://gemini-tracker.org",
        "Gemini_APIKEY": "no_key",
        "Gemini_PID": "no_key",
        "Gemini_USERNAME": None,
        "MULTI_TRACKER": ["gemini"],
        "TMDB_APIKEY": "no_key",
        "TMDB_ACCESS_TOKEN": None,
        "IMGBB_KEY": "no_key",
        "FREE_IMAGE_KEY": "no_key",
        "LENSDUMP_KEY": "no_key",
        "PTSCREENS_KEY": "no_key",
        "IMGFI_KEY": "no_key",
        "PASSIMA_KEY": "no_key",
        "IMARIDE_KEY": "no_key",
        "YOUTUBE_KEY": "no_key",
        "IGDB_CLIENT_ID": "no_key",
        "IGDB_ID_SECRET": "no_key",
    },
    "torrent_client_config": {
        "QBIT_USER": "admin",
        "QBIT_PASS": "no_pass",
        "QBIT_HOST": "127.0.0.1",
        "QBIT_PORT": "8080",
        "SHARED_QBIT_PATH": "no_path",
        "TRASM_USER": "admin",
        "TRASM_PASS": "no_pass",
        "TRASM_HOST": "127.0.0.1",
        "TRASM_PORT": "9091",
        "SHARED_TRASM_PATH": "no_path",
        "RTORR_USER": "admin",
        "RTORR_PASS": "no_pass",
        "RTORR_HOST": "127.0.0.1",
        "RTORR_PORT": "9091",
        "SHARED_RTORR_PATH": "no_path",
        "TORRENT_CLIENT": "qbittorrent",
        "TAG": "ADDED TORRENTS",
    },
    "user_preferences": {
        "PTSCREENS_PRIORITY": 0,
        "LENSDUMP_PRIORITY": 1,
        "FREE_IMAGE_PRIORITY": 2,
        "IMGBB_PRIORITY": 3,
        "IMGFI_PRIORITY": 4,
        "PASSIMA_PRIORITY": 5,
        "IMARIDE_PRIORITY": 6,
        "NUMBER_OF_SCREENSHOTS": 4,
        "YOUTUBE_FAV_CHANNEL_ID": "",
        "YOUTUBE_CHANNEL_ENABLE": "False",
        "DUPLICATE_ON": "true",
        "SKIP_DUPLICATE": "false",
        "SKIP_TMDB": "false",
        "SKIP_YOUTUBE": "true",
        "SKIP_SCREENSHOTS": "false",
        "SIZE_TH": 10,
        "WATCHER_INTERVAL": 60,
        "WATCHER_PATH": "no_path",
        "WATCHER_DESTINATION_PATH": "no_path",
        "TORRENT_ARCHIVE_PATH": "no_path",
        "CACHE_PATH": "no_path",
        "COMPRESS_SCSHOT": 3,
        "RESIZE_SCSHOT": "False",
        "TORRENT_COMMENT": "no_comment",
        "PREFERRED_LANG": "all",
        "ANON": "False",
        "WEBP_ENABLED": "False",
        "CACHE_SCR": "False",
        "CACHE_DBONLINE": "False",
        "PERSONAL_RELEASE": "False",
        "FAST_LOAD": 0,
    },
    "options": {
        "PW_API_KEY": "no_key",
        "PW_URL": "http://localhost:9696/api/v1",
        "PW_TORRENT_ARCHIVE_PATH": ".",
        "PW_DOWNLOAD_PATH": ".",
        "FTPX_USER": "user",
        "FTPX_PASS": "pass",
        "FTPX_IP": "127.0.0.1",
        "FTPX_PORT": 2121,
        "FTPX_LOCAL_PATH": ".",
        "FTPX_ROOT": ".",
        "FTPX_KEEP_ALIVE": "False",
    },
    "console_options": {
        "NORMAL_COLOR": "blue bold",
        "ERROR_COLOR": "red bold",
        "WELCOME_MESSAGE": "Gemini",
        "WELCOME_MESSAGE_COLOR": "blue",
        "WELCOME_MESSAGE_BORDER_COLOR": "yellow",
        "PANEL_MESSAGE_COLOR": "blue",
        "PANEL_MESSAGE_BORDER_COLOR": "yellow",
        "QUESTION_MESSAGE_COLOR": "yellow",
    },
    "uploader_tag": {
        "TAGS_TEAM": [],
        "PID_OTHER": None,
        "APIKEY_OTHER": None,
    },
}

# Peuvent rester absents de valeur
_FACULTATIFS = {"Gemini_USERNAME", "TMDB_ACCESS_TOKEN", "PID_OTHER", "APIKEY_OTHER"}

# La validation accepte la chaîne vide : elle garde son sens
_VIDE_ACCEPTE = {
    "SHARED_QBIT_PATH", "SHARED_TRASM_PATH", "SHARED_RTORR_PATH",
    "YOUTUBE_FAV_CHANNEL_ID", "WATCHER_DESTINATION_PATH", "TORRENT_ARCHIVE_PATH", "CACHE_PATH",
    "PW_API_KEY", "PW_URL", "PW_TORRENT_ARCHIVE_PATH", "PW_DOWNLOAD_PATH",
    "FTPX_USER", "FTPX_PASS", "FTPX_IP", "FTPX_LOCAL_PATH", "FTPX_ROOT",
}
# Idem, mais une suite d'espaces reste refusée
_HOTES = {"QBIT_HOST", "TRASM_HOST"}


def contenu_par_defaut() -> dict:
    return copy.deepcopy(_DEFAUTS)


def _bloquant(cle: str, valeur) -> bool:
    if cle in _FACULTATIFS:
        return False
    if valeur is None:
        return True
    if cle == "MULTI_TRACKER" and valeur == []:
        return True
    if isinstance(valeur, str) and not valeur.strip():
        if cle in _HOTES:
            return valeur != ""
        return cle not in _VIDE_ACCEPTE
    return False


def completer(donnees: dict) -> dict:
    """Copie de ``donnees`` où seul ce qui empêche le chargement prend sa valeur par défaut.

    Les clés inconnues et les valeurs acceptées ne changent pas.
    """
    resultat = copy.deepcopy(donnees)
    for section, defauts in contenu_par_defaut().items():
        actuelle = resultat.get(section)
        if actuelle is None:
            resultat[section] = defauts
        elif isinstance(actuelle, dict):
            for cle, defaut in defauts.items():
                if cle not in actuelle or _bloquant(cle, actuelle[cle]):
                    actuelle[cle] = defaut
    return resultat


def valeurs_fournies(donnees: dict) -> dict:
    """Ce qu'un fichier importé apporte vraiment : ni ``null``, ni vide qui bloquerait."""
    connues = contenu_par_defaut()
    resultat = {}
    for section, valeurs in donnees.items():
        if valeurs is None:
            continue
        if isinstance(valeurs, dict):
            valeurs = {cle: valeur for cle, valeur in valeurs.items()
                       if valeur is not None
                       and not (cle in connues.get(section, {}) and _bloquant(cle, valeur))}
        resultat[section] = valeurs
    return resultat


def champs_completes(avant: dict, apres: dict) -> list[str]:
    """Noms ``section.clé`` que ``completer`` a remplis (jamais les valeurs)."""
    noms = []
    for section, valeurs in apres.items():
        ancienne = avant.get(section)
        if not isinstance(ancienne, dict):
            if ancienne != valeurs:
                noms.append(section)
            continue
        noms.extend(f"{section}.{cle}" for cle, valeur in valeurs.items()
                    if cle not in ancienne or ancienne[cle] != valeur)
    return noms
