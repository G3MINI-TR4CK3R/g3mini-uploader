# -*- coding: utf-8 -*-
"""« INTÉGRALE » (NFC ou NFD) doit se comporter comme « INTEGRALE ».

Les vérifications du CLI tournent dans un sous-processus : importer ``common``
crée le dossier de configuration et fige son emplacement, ce qui ne doit ni
toucher ~/Unit3Dup_config ni affecter les autres tests.
"""
import json
import os
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from core.saisons import regles

_ROOT = Path(__file__).resolve().parents[2]

_WORDS = [
    unicodedata.normalize(form, word)
    for form in ("NFC", "NFD")
    for word in ("INTÉGRALE", "intégrale", "Intégrale")
]

_CLI_SCRIPT = """
import json, sys
import common.utility
from common.utility import ManageTitles
from unit3dup.media import Media

result = {"file": common.utility.__file__, "names": {}}
for name in json.load(sys.stdin):
    media = Media("/data/" + name, "")
    result["names"][name] = {
        "is_tv_integrale": ManageTitles.is_tv_integrale(name),
        "category": media.category,
        "guess_title": media.guess_title,
    }
print("@@" + json.dumps(result))
"""


def _names(word: str) -> tuple[str, str]:
    """Deux noms de release : simple, et avec d'autres accents dans le titre."""
    form = "NFC" if unicodedata.is_normalized("NFC", word) else "NFD"
    title = unicodedata.normalize(form, "Amélie")
    return f"Show.{word}-GRP", f"{title}.{word}.FRENCH.1080p.WEB-GRP"


@pytest.fixture(scope="module")
def cli(tmp_path_factory):
    names = [n for w in _WORDS + ["INTEGRALE"] for n in _names(w)]
    env = dict(
        os.environ,
        UNIT3DUP_CONFIG_ROOT=str(tmp_path_factory.mktemp("u3d_config")),
        PYTHONPATH=str(_ROOT),
    )
    proc = subprocess.run(
        [sys.executable, "-c", _CLI_SCRIPT],
        input=json.dumps(names), capture_output=True, text=True,
        cwd=_ROOT, env=env, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout.rsplit("@@", 1)[1])
    assert Path(result["file"]).resolve().is_relative_to(_ROOT)
    return result["names"]


@pytest.mark.parametrize("word", _WORDS, ids=ascii)
def test_duplicate_release_detected(word):
    assert regles().est_integrale({"name": f"Show.{word}.FRENCH.1080p.WEB-GRP"})


@pytest.mark.parametrize("word", _WORDS, ids=ascii)
def test_is_tv_integrale(cli, word):
    for name in _names(word):
        assert cli[name]["is_tv_integrale"]


@pytest.mark.parametrize("word", _WORDS, ids=ascii)
def test_media_category(cli, word):
    for name, reference in zip(_names(word), _names("INTEGRALE")):
        assert cli[name]["category"] == cli[reference]["category"] == "tv"


@pytest.mark.parametrize("word", _WORDS, ids=ascii)
def test_guess_title(cli, word):
    simple, accented_title = _names(word)
    assert cli[simple]["guess_title"] == cli[_names("INTEGRALE")[0]]["guess_title"]
    # Les accents du reste du titre sont conservés, sous leur forme d'origine.
    assert cli[accented_title]["guess_title"] == accented_title.split(".")[0]


# ── Recherche de doublons par nom : mot-clé envoyé au tracker ─────────────────

_PLAIN = {"INTÉGRALE": "INTEGRALE", "intégrale": "integrale", "Intégrale": "Integrale"}

_SEARCH_SCRIPT = """
import argparse, json, sys
from pathlib import Path
from unittest.mock import MagicMock, patch

root, media_dir = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(root / "web"))

import requests
import core.duplicate as web_dup
from unit3dup.duplicate import Duplicate

result = {"files": [web_dup.__file__], "web": {}, "cli": {}}
result["files"].append(sys.modules["unit3dup.duplicate"].__file__)
for name in json.load(sys.stdin):
    path = media_dir / (name + ".mkv")
    path.write_bytes(b"x")

    response = MagicMock(status_code=200)
    response.json.return_value = {"data": []}
    with patch.object(requests, "get", return_value=response) as get:
        web_dup.gemini_duplicate_check(str(path), "gemini")
    result["web"][name] = get.call_args.kwargs["params"]["name"]

    cli = argparse.Namespace(notitle=None)
    dup = Duplicate(web_dup._media_for_scan_path(str(path)), "gemini", cli)
    with patch.object(dup.torrent_info, "search", return_value={"data": []}) as search:
        dup.process()
    result["cli"][name] = search.call_args.args[0]
print("@@" + json.dumps(result))
"""


def _search_name(word: str) -> str:
    form = "NFC" if unicodedata.is_normalized("NFC", word) else "NFD"
    title = unicodedata.normalize(form, "Amélie")
    return f"{title}.{word}.FRENCH.1080p.WEB.H264-GRP"


@pytest.fixture(scope="module")
def keywords(tmp_path_factory):
    names = [_search_name(w) for w in _WORDS + list(_PLAIN.values())]
    env = dict(
        os.environ,
        UNIT3DUP_CONFIG_ROOT=str(tmp_path_factory.mktemp("u3d_config_search")),
        PYTHONPATH=str(_ROOT),
    )
    proc = subprocess.run(
        [sys.executable, "-c", _SEARCH_SCRIPT, str(_ROOT), str(tmp_path_factory.mktemp("media"))],
        input=json.dumps(names), capture_output=True, text=True,
        cwd=_ROOT, env=env, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout.rsplit("@@", 1)[1])
    assert all(Path(f).resolve().is_relative_to(_ROOT) for f in result["files"])
    return result


@pytest.mark.parametrize("side", ["web", "cli"])
@pytest.mark.parametrize("word", _WORDS, ids=ascii)
def test_search_keyword(keywords, side, word):
    """Seconde recherche, sans réponse à la première : le titre tel qu'écrit, sans « INTÉGRALE »."""
    plain = _PLAIN[unicodedata.normalize("NFC", word)]
    sent = keywords[side][_search_name(word)]
    # L'accent du titre reste tel quel.
    title = _search_name(word).split(".")[0]
    assert sent == keywords[side][_search_name(plain)].replace("Amélie", title)
    assert sent == title
