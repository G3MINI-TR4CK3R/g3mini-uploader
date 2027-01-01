"""Aucune clé dans les journaux ni dans un texte rendu à la page (clés inventées)."""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from core.conf import masquer
from core.stream import ConsoleStream

WEB = Path(__file__).resolve().parents[1]
RACINE = WEB.parent
CLE = "CLEFACTICE0123456789abcdef"


@pytest.mark.parametrize("texte, attendu", [
    (f"/api/user?api_token={CLE}&a=1", "/api/user?api_token=***&a=1"),
    (f"/3/movie/1?api_key={CLE}", "/3/movie/1?api_key=***"),
    (f"/x?token={CLE}&passkey={CLE}&pid={CLE}", "/x?token=***&passkey=***&pid=***"),
    (f"https://t.invalid/announce/{CLE}", "https://t.invalid/announce/***"),
    (f"https://t.invalid/rss/3.{CLE}", "https://t.invalid/rss/3.***"),
    (f"https://t.invalid/torrent/download/3.{CLE}.", "https://t.invalid/torrent/download/3.***."),
    (f"/dl?torrent_pass={CLE}&authkey={CLE}", "/dl?torrent_pass=***&authkey=***"),
    (f"https://discord.com/api/webhooks/42/{CLE}-x", "https://discord.com/api/webhooks/***"),
    (f"url: /api/webhooks/42/{CLE} (Caused by X)", "url: /api/webhooks/*** (Caused by X)"),
    (f"Authorization: Bearer {CLE}", "Authorization: Bearer ***"),
    (f"{{'Authorization': 'Basic {CLE}='}}", "{'Authorization': 'Basic ***'}"),
    (f"http://moi:{CLE}@127.0.0.1:8080/api", "http://***@127.0.0.1:8080/api"),
    (f"{{'Gemini_APIKEY': '{CLE}', 'QBIT_PASS': \"{CLE}\"}}",
     "{'Gemini_APIKEY': '***', 'QBIT_PASS': \"***\"}"),
])
def test_masquer(texte, attendu):
    assert masquer(texte) == attendu


@pytest.mark.parametrize("texte", [
    "Inventory : 12 torrents récupérés (pid 42) — https://gemini.invalid/torrents/5312",
    "HTTP 401 Client Error: Unauthorized for url: https://gemini.invalid/api/user",
    "Bearer token refusé ; Authorization: requise ; monkey=banane ?monkey=1",
    "/data/download/1917.2019.MULTi.1080p.WEB-TAG.mkv",
    "/mnt/Download/12.Angry.Men.1957.1080p.BluRay-TAG",
    "/srv/rss/300.Lenomdunfilmtreslongsansespace.mkv",
    "Écris à moi@exemple.invalid, voir /srv/media/Film.2020-TAG",
])
def test_un_message_ordinaire_reste_intact(texte):
    assert masquer(texte) == texte


def test_erreur_de_l_inventaire_sans_cle(monkeypatch):
    import threading
    from core import gemini_inventory as inv

    def panne(*args, **kwargs):
        raise RuntimeError(f"url: /api/torrents?api_token={CLE}")

    recu, fini = {}, threading.Event()

    def emettre(nom, donnees=None):
        if nom == "inventory_done":
            recu.update(donnees)
            fini.set()

    monkeypatch.setattr(inv, "sync_gemini_inventory", panne)
    monkeypatch.setattr(inv, "_emit", emettre)
    assert inv.trigger_background_inventory("/x", force=True) and fini.wait(5)
    assert recu["error"] == inv.get_inventory_status()["error"] == "url: /api/torrents?api_token=***"


def test_consoles_envoyees_au_navigateur_sans_cle(monkeypatch):
    from core import job, watcher
    texte, envoyes = f"échec ?api_token={CLE}\n", []
    monkeypatch.setattr(job, "_emettre", lambda *a: envoyes.append(a))
    travail = job.Job({"id": "x", "name": "x", "path": "/x", "type": "file"}, "unit3dup", False)
    travail._push(texte)
    monkeypatch.setattr(watcher.socketio, "emit", lambda *a, **k: envoyes.append((a, k)))
    watcher.WatcherService()._push_console(texte)
    assert len(envoyes) >= 2 and CLE not in str(envoyes) and "api_token=***" in str(envoyes[0])


def test_masquage_introuvable_ni_panne_ni_cle(monkeypatch):
    from core import conf

    def absent(nom):
        raise AttributeError("common introuvable")

    monkeypatch.setattr(conf, "_module_cli", absent)
    assert "non affiché" in conf.masquer(f"?api_token={CLE}") and CLE not in conf.masquer(CLE)


def test_console_web_et_transcript_masques():
    flux = ConsoleStream()
    evenements = flux.feed(f"\x1b[31mHTTPError ?api_token={CLE}\x1b[0m\n")
    assert CLE not in flux.transcript() + str(evenements)
    assert "HTTPError ?api_token=***" in flux.transcript()


def _lancer(tmp_path, code):
    env = {**os.environ, "UNIT3DUP_CONFIG_ROOT": str(tmp_path / "config"), "CLE": CLE,
           "PYTHONPATH": f"{WEB}{os.pathsep}{RACINE}"}
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env=env, cwd=tmp_path, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout


# Vrai journal du dashboard (écrit dans un dossier temporaire), vraies erreurs ``requests``
_JOURNAL = """
import logging, os, urllib.error, urllib.request
from pathlib import Path
import requests
from core import conf
conf.LOGS_APP_DIR = Path.cwd()
import app
app._configure_file_logging()
cle = os.environ["CLE"]
log = logging.getLogger("core.essai")

reponse = requests.Response()
reponse.status_code, reponse.reason = 401, "Unauthorized"
reponse.url = "https://gemini.invalid/api/user?api_token=" + cle
try:
    reponse.raise_for_status()
except requests.HTTPError as exc:
    log.warning("échec : %s", exc)
    log.exception("trace complète")

from core import gemini_inventory
tracker = type("T", (), {"base_url": "http://127.0.0.1:9", "api_token": cle, "headers": {}})()
assert gemini_inventory._get_remote_total(tracker, "moi") is None
assert gemini_inventory._get_username_from_api(tracker) is None

class SansNom:
    def raise_for_status(self): pass
    def json(self): return {"passkey": cle, "rsskey": cle}
requests.get = lambda *a, **k: SansNom()
assert gemini_inventory._get_username_from_api(tracker) is None

def panne(req, **k):
    raise urllib.error.URLError("refusé : " + req.full_url + "?api_key=" + cle)
urllib.request.urlopen = panne
urllib.request.OpenerDirector.open = lambda self, req, *a, **k: panne(req)
from core import checker
from core.automanager import AutoManager
etats = [checker._check_tracker({"Gemini_URL": "https://gemini.invalid", "Gemini_APIKEY": cle}),
         checker._check_tmdb({"TMDB_APIKEY": cle})]
gestion = AutoManager()
gestion._log_add("Gemini scan erreur: ?api_token=" + cle)
print("PAGE", etats, gestion.get_log())
"""


# ``import app`` branche eventlet sur tout le processus : jamais dans celui des tests
_MASQUAGE_EN_PANNE = """
import logging, os
from pathlib import Path
from core import conf
conf.LOGS_APP_DIR = Path.cwd()
import app

def panne(texte):
    raise RuntimeError("masquage en panne")
conf.masquer = panne
app._configure_file_logging()
logging.getLogger("core.essai").warning("échec ?api_token=%s", os.environ["CLE"])
"""


def test_journal_quand_le_masquage_echoue(tmp_path):
    pytest.importorskip("flask")
    _lancer(tmp_path, _MASQUAGE_EN_PANNE)
    journal = (tmp_path / "app.log").read_text(encoding="utf-8")
    assert "core.essai" in journal and "non affiché" in journal and CLE not in journal


def test_journal_statut_et_inventaire_sans_cle(tmp_path):
    pytest.importorskip("flask")
    page = _lancer(tmp_path, _JOURNAL)
    journal = (tmp_path / "app.log").read_text(encoding="utf-8")
    assert CLE not in journal, journal
    assert CLE not in page, page
    # Ce qui sert au diagnostic reste lisible
    assert "401 Client Error: Unauthorized for url: https://gemini.invalid/api/user?api_token=***" in journal
    assert "Traceback (most recent call last)" in journal and "HTTPError" in journal
    assert "127.0.0.1" in journal and "/api/torrents/filter" in journal
    assert "Champs reçus : ['passkey', 'rsskey']" in journal


def test_console_de_la_cli_sans_cle(tmp_path):
    sortie = _lancer(tmp_path, """
import os
from view import custom_console
for ecrire in (custom_console.bot_log, custom_console.bot_warning_log,
               custom_console.bot_error_log, custom_console.bot_question_log):
    ecrire(ConnectionError("échec /api?api_token=" + os.environ["CLE"]))
""")
    assert CLE not in sortie, sortie
    assert sortie.count("api_token=***") == 4, sortie
