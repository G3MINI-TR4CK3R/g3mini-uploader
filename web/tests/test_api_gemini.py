# -*- coding: utf-8 -*-
"""Clé API dans l'en-tête, champs envoyés, et captures gardées sans bande-annonce."""
import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

RACINE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RACINE / "web"))
sys.path.insert(0, str(RACINE))

from common.trackers import data as trackers  # noqa: E402
from core import automanager, checker, gemini_inventory  # noqa: E402
from unit3dup import pvtTracker, pvtVideo  # noqa: E402


# ── Clé API ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("cle, attendu", [
    ("abc", {"Authorization": "Bearer abc"}),
    (" abc\n", {"Authorization": "Bearer abc"}),    # une fin de ligne ferait échouer l'envoi
    ("aé\u200bc", {"Authorization": "Bearer ac"}),
    ("", {}), (None, {}), ("  ", {}),
])
def test_entete_de_la_cle(cle, attendu):
    assert trackers.entete_cle(cle) == attendu


def test_aucune_adresse_du_tracker_ne_porte_la_cle():
    """Seuls les textes masqués et le flux RSS (adresse saisie par l'utilisateur) la citent."""
    trouves = [f"{f.relative_to(RACINE)}:{n}" for d in ("common", "unit3dup", "web/core", "web/routes")
               for f in (RACINE / d).rglob("*.py")
               for n, ligne in enumerate(f.read_text("utf-8").splitlines(), 1)
               if re.search(r"""[?&"']api_token(=|["']\s*[]:])""", ligne)]
    assert trouves == []


def test_le_compte_principal_ne_quitte_pas_l_entete(monkeypatch):
    monkeypatch.setattr(pvtTracker, "get_credentials_for_release",
                        lambda nom: ("pid", "second" if nom else "premier"))
    t = pvtTracker.Unit3d.__new__(pvtTracker.Unit3d)
    t.base_url, t.params = "https://tracker.invalid/", {}
    for nom, cle in (("", "premier"), ("Film-ABC", "second"), ("", "premier")):
        t.choisir_compte(nom)
        assert t.headers["Authorization"] == f"Bearer {cle}" and t.params == {}
    assert "Authorization" not in pvtTracker.ENTETES


def test_inventaire_et_automanager(monkeypatch):
    vus = []
    tracker = SimpleNamespace(base_url="https://tracker.invalid/", headers={"Authorization": "Bearer abc"})
    reponse = SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                              json=lambda: {"meta": {"total": 3}, "username": "moi"})
    monkeypatch.setattr("requests.get", lambda url, **k: vus.append((url, k)) or reponse)
    assert gemini_inventory._get_remote_total(tracker, "moi") == 3
    assert gemini_inventory._get_username_from_api(tracker) == "moi"
    for _, k in vus:
        assert k["headers"]["Authorization"] == "Bearer abc" and "api_token" not in str(k.get("params"))

    demandes = []

    class Corps:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self): return json.dumps({"data": []}).encode()
    monkeypatch.setattr(automanager, "load_unit3dbot", lambda: {"TRACKER_CONFIG": {
        "Gemini_URL": "https://tracker.invalid", "Gemini_APIKEY": "abc"}})
    monkeypatch.setattr(automanager.urllib.request, "urlopen",
                        lambda req, timeout: demandes.append(req) or Corps())
    gestion = automanager.AutoManager.__new__(automanager.AutoManager)
    gestion._log_add = lambda *a: None
    gestion._do_gemini_scan({}, None, "")
    assert demandes[0].full_url == "https://tracker.invalid/api/torrents?dead=1"
    assert demandes[0].get_header("Authorization") == "Bearer abc"


@pytest.fixture
def renvoi():
    """Tracker qui renvoie ailleurs : (adresse, en-têtes reçus par lui, en-têtes reçus ailleurs)."""
    recus, serveurs = ([], []), []

    def servir(rang, vers=None):
        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                recus[rang].append(self.headers.get("Authorization"))
                self.send_response(302 if vers else 200)
                if vers:
                    self.send_header("Location", vers)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *a): pass
        s = ThreadingHTTPServer(("127.0.0.1", 0), H)
        serveurs.append(s)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        return s.server_port
    ailleurs = servir(1)
    yield f"http://127.0.0.1:{servir(0, f'http://localhost:{ailleurs}/x')}", *recus
    for s in serveurs:
        s.shutdown()
        s.server_close()


def test_la_cle_ne_suit_pas_une_redirection(renvoi, monkeypatch):
    adresse, ici, ailleurs = renvoi
    reglages = {"Gemini_URL": adresse, "Gemini_APIKEY": "abc"}
    monkeypatch.setattr(automanager, "load_unit3dbot", lambda: {"TRACKER_CONFIG": reglages})
    gestion = automanager.AutoManager.__new__(automanager.AutoManager)
    gestion._log_add = lambda *a: None
    gestion._do_gemini_scan({}, None, "")
    checker._check_tracker(reglages)
    assert ici == ["Bearer abc"] * 2 and ailleurs == [None]   # la page Status ne suit pas du tout


# ── Description ──────────────────────────────────────────────────────────────

IMAGES = "[center]\n[url=u][img=650]u[/img][/url]\n[/center]"
VIDE = "[center]\n\n[/center]"
BANDE = "dQw4w9WgXcQ"


@pytest.fixture
def video(monkeypatch):
    def faire(cle, images=IMAGES, captures=True, cache=None):
        monkeypatch.setattr(pvtVideo, "config_settings", SimpleNamespace(user_preferences=SimpleNamespace(
            SKIP_SCREENSHOTS=not captures, CACHE_SCR=cache is not None, WEBP_ENABLED=False)))
        monkeypatch.setattr(pvtVideo, "MediaFile", lambda f: SimpleNamespace(info="mediainfo"))
        monkeypatch.setattr(pvtVideo, "Build", lambda **k: SimpleNamespace(description=lambda: images))
        v = pvtVideo.Video.__new__(pvtVideo.Video)
        v.file_name = v.display_name = v.key = v.cache_key = "Film"
        v.tmdb_id, v.trailer_key, v.is_hd, v.description = 1, cle, 0, ""
        v.cache = {} if cache is None else cache
        v.video_frames = SimpleNamespace(create=lambda: ([b"x"], 0))
        v.build_info()
        return v.description
    return faire


@pytest.mark.parametrize("cle", [None, "", "not available"])
def test_captures_gardees_sans_bande_annonce(video, cle):
    assert video(cle) == IMAGES
    assert video(cle, images=VIDE) == "."          # aucun hébergeur n'a pris les images
    assert video(cle, captures=False) == "."


def test_captures_et_bande_annonce(video):
    assert video(BANDE).startswith(IMAGES) and BANDE in video(BANDE)
    assert BANDE in video(BANDE, captures=False)


def test_captures_en_cache(video):
    cache = {}
    assert video(None, cache=cache) == IMAGES
    assert video(None, images="refaites [img]", cache=cache) == IMAGES       # reprises
    ancien = {"Film": {"description": ".", "is_hd": 0}}                     # perdues par l'ancienne version
    assert video(None, cache=ancien) == IMAGES
