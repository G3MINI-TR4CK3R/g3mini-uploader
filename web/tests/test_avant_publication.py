# -*- coding: utf-8 -*-
"""Réglages qui ne doivent rien à une installation précise : YouTube, dossier surveillé."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from common import defauts  # noqa: E402
from common.external_services.trailers import api  # noqa: E402
from unit3dup import bot  # noqa: E402


def test_aucune_chaine_youtube_par_defaut_et_celle_enregistree_reste():
    prefs = "USER_PREFERENCES".lower()
    vide = {k.lower(): v for k, v in defauts.contenu_par_defaut().items()}
    assert vide[prefs]["YOUTUBE_FAV_CHANNEL_ID"] == ""
    contenu = defauts.contenu_par_defaut()
    section = next(k for k in contenu if k.lower() == prefs)
    contenu[section]["YOUTUBE_FAV_CHANNEL_ID"] = "UCdejaregle"
    assert defauts.completer(contenu)[section]["YOUTUBE_FAV_CHANNEL_ID"] == "UCdejaregle"


@pytest.mark.parametrize("active, chaine, demandee, averti", [
    (True, "UCdejaregle", "UCdejaregle", False),
    (True, "", "", True),
    (True, None, "", True),
    (True, "no_key", "", True),
    (False, "", "", False),
])
def test_chaine_activee_sans_id(monkeypatch, active, chaine, demandee, averti):
    monkeypatch.setattr(api, "config_settings", SimpleNamespace(
        tracker_config=SimpleNamespace(YOUTUBE_KEY="cle"),
        user_preferences=SimpleNamespace(YOUTUBE_CHANNEL_ENABLE=active, YOUTUBE_FAV_CHANNEL_ID=chaine)))
    recus, messages = [], []
    monkeypatch.setattr(api.requests, "get", lambda url, params: recus.append(dict(params)) or SimpleNamespace(
        status_code=200, json=lambda: {"items": []}))
    monkeypatch.setattr(api.custom_console, "bot_warning_log", messages.append)
    assert api.YtTrailer("Film").get_trailer_link() is None
    assert recus[0]["channelId"] == demandee
    assert ["sans ID" in m for m in messages] == [True] * averti


class Appels(list):
    vu = "/surveille/"      # dossier de la release, tel que qBittorrent le nomme


@pytest.fixture
def qbit(monkeypatch):
    appels = Appels()
    monkeypatch.setattr(bot, "config_settings", SimpleNamespace(
        torrent_client_config=SimpleNamespace(TORRENT_CLIENT="qbittorrent")))
    monkeypatch.setattr(bot, "_qbittorrent_api_client", lambda: SimpleNamespace(
        auth_log_in=lambda: None,
        torrents_info=lambda **k: [SimpleNamespace(save_path=appels.vu)],
        torrents_set_location=lambda **k: appels.append(k)))
    return appels


def _suivre(arrivee, *empreintes):
    bot.Bot._suivre_dans_qbittorrent([SimpleNamespace(info_hash=e) for e in empreintes],
                                     Path("/surveille/Film"), Path(arrivee))


def test_emplacement_donne_a_qbittorrent(qbit):
    _suivre("/fini/Film", "abc", "")
    assert qbit == [{"location": "/fini", "torrent_hashes": ["abc"]}]


def test_rien_si_renommee_ou_sans_torrent(qbit):
    _suivre("/fini/Film_1", "abc")
    _suivre("/fini/Film", "")
    assert qbit == []


def test_client_qui_voit_les_fichiers_ailleurs(qbit, monkeypatch):
    """Le chemin d'ici ne veut rien dire chez lui : rien n'est changé, et c'est dit."""
    dits = []
    monkeypatch.setattr(bot.custom_console, "bot_warning_log", dits.append)
    qbit.vu = "/downloads/surveille"
    _suivre("/fini/Film", "abc")
    assert qbit == [] and "à indiquer soi-même -> /fini/Film" in dits[0]


def test_un_client_injoignable_n_arrete_pas_le_dossier_surveille(qbit, monkeypatch):
    def panne():
        raise OSError("injoignable")
    monkeypatch.setattr(bot, "_qbittorrent_api_client", panne)
    _suivre("/fini/Film", "abc")
