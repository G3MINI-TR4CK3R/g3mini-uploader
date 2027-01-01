"""Réglages pris en compte dès l'enregistrement, et clé API vérifiée par la page Status."""
import json
import os
import subprocess
import sys
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("flask")

WEB = Path(__file__).resolve().parents[1]
RACINE = WEB.parent
ANCIENNE, NEUVE = "cle-ancienne-bidon", "cle-neuve-bidon"


@pytest.fixture
def tracker():
    """Faux tracker : ``reponse`` = (code, en-têtes, corps) ; ``recus`` = (chemin, clé reçue)."""
    class H(BaseHTTPRequestHandler):
        reponse = (200, {}, b'{"data": [], "meta": {"total": 7}}')
        recus = []

        def do_GET(self):
            code, entetes, corps = H.reponse
            H.recus.append((self.path, self.headers.get("Authorization")))
            self.send_response(code)
            for nom, valeur in {**entetes, "Content-Length": str(len(corps))}.items():
                self.send_header(nom, valeur)
            self.end_headers()
            self.wfile.write(corps)

        def log_message(self, *a): pass
    serveur = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    H.url = f"http://127.0.0.1:{serveur.server_port}"
    yield H
    serveur.shutdown()
    serveur.server_close()


# ── Sans redémarrer ──────────────────────────────────────────────────────────

def _python(dossier: Path, code: str, *args):
    env = {**os.environ, "UNIT3DUP_CONFIG_ROOT": str(dossier), "PYTHONPATH": f"{RACINE}{os.pathsep}{WEB}"}
    r = subprocess.run([sys.executable, "-c", textwrap.dedent(code), *args], cwd=dossier, env=env,
                       capture_output=True, text=True, timeout=100)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


_DEBUT = """
    import sys, flask
    from pathlib import Path
    import core.conf as conf, core.db as db
    conf.WEB_CONFIG_JSON = Path("dashboard.json").resolve()
    db.DB_PATH = Path("historique.db").resolve()
    db.init_db()
    from routes.settings import bp
    app = flask.Flask("t")
    app.register_blueprint(bp)
    client = app.test_client()
    url, ancienne, neuve = sys.argv[1:]

    def enregistrer(**sections):
        assert client.post("/api/settings", json={"unit3dbot": sections}).status_code == 200
"""


def test_cle_changee_puis_doublons_inventaire_et_envoi(tmp_path, tracker):
    """Le moteur est chargé avec l'ancienne clé ; rien n'est redémarré."""
    _python(tmp_path, _DEBUT + """
    enregistrer(TRACKER_CONFIG={"Gemini_URL": "http://127.0.0.1:9", "Gemini_APIKEY": ancienne, "Gemini_PID": "pid-a"})
    conf.charger_cli()
    import unit3dup, common, unit3dup.duplicate
    import common.external_services.theMovieDB as tmdb
    from common.trackers.data import trackers_api_data
    from unit3dup.pvtTracker import Unit3d
    from core import checker, gemini_inventory
    from core.duplicate import gemini_releases_for_tmdb_id, gemini_duplicate_check
    assert Unit3d("gemini").headers["Authorization"] == f"Bearer {ancienne}"
    avant = Unit3d("gemini")          # un envoi ou une analyse déjà partis
    assert checker.get_status_checks()

    enregistrer(TRACKER_CONFIG={"Gemini_URL": url, "Gemini_APIKEY": neuve, "Gemini_PID": "pid-b",
                                "Gemini_USERNAME": "moi", "TMDB_APIKEY": "tmdb-b"},
                TORRENT_CLIENT_CONFIG={"QBIT_HOST": "nas.invalid"},
                USER_PREFERENCES={"SIZE_TH": 42, "DUPLICATE_ON": "true"})

    Path("Film.2020.1080p.WEB.H264-EQUIPE.mkv").write_bytes(b"0" * 100)
    gemini_releases_for_tmdb_id(5, "gemini")
    gemini_duplicate_check(str(Path("Film.2020.1080p.WEB.H264-EQUIPE.mkv").resolve()), "gemini")
    nouveau = Unit3d("gemini")
    assert gemini_inventory._get_remote_total(nouveau, "moi") == 7

    assert trackers_api_data["GEMINI"]["pass_key"] == "pid-b"
    assert trackers_api_data["GEMINI"]["announce"] == f"{url}/announce/pid-b"
    assert avant.headers["Authorization"] == f"Bearer {ancienne}"   # ce qui est parti ne change pas
    assert nouveau.headers["Authorization"] == f"Bearer {neuve}"
    for config in (common.config_settings, unit3dup.config_settings):
        assert config.user_preferences.SIZE_TH == 42
        assert config.torrent_client_config.QBIT_HOST == "nas.invalid"
    assert tmdb.config.TMDB_APIKEY == "tmdb-b"

    etats = {c["id"]: c for c in checker.get_status_checks()}   # l'état d'avant ne ressort pas
    assert etats["tracker"]["status"] == "ok", etats["tracker"]
    """, tracker.url, ANCIENNE, NEUVE)
    assert len(tracker.recus) >= 4
    assert {cle for _, cle in tracker.recus} == {f"Bearer {NEUVE}"}


def test_configuration_refusee_puis_corrigee(tmp_path):
    """Une valeur refusée ne casse pas le moteur chargé ; la correction est prise sans redémarrer."""
    _python(tmp_path, _DEBUT + """
    enregistrer(TRACKER_CONFIG={"Gemini_APIKEY": ancienne})
    conf.charger_cli()
    import unit3dup
    enregistrer(TRACKER_CONFIG={"Gemini_APIKEY": neuve}, CONSOLE_OPTIONS={"NORMAL_COLOR": "rose"})
    for _ in range(2):
        try:
            conf.charger_cli()
        except RuntimeError:
            pass
        else:
            raise AssertionError("la valeur refusée est passée")
    enregistrer(CONSOLE_OPTIONS={"NORMAL_COLOR": "blue"})
    conf.charger_cli()
    assert unit3dup.config_settings.tracker_config.Gemini_APIKEY == neuve
    """, "http://127.0.0.1:9", ANCIENNE, NEUVE)


def test_enregistrer_sans_moteur_charge_ne_le_charge_pas(tmp_path):
    _python(tmp_path, _DEBUT + """
    enregistrer(TRACKER_CONFIG={"Gemini_APIKEY": neuve})
    assert "unit3dup" not in sys.modules
    """, "http://127.0.0.1:9", ANCIENNE, NEUVE)


# ── Status : la clé est-elle acceptée ? ──────────────────────────────────────

@pytest.mark.parametrize("reponse, status, code, reglage", [
    ((200, {}, b' {"data": []}'), "ok", "", ""),
    ((401, {}, b'{"message": "Unauthenticated."}'), "error", "cle_refusee", "cle_refusee"),
    ((302, {"Location": "https://tracker.invalid/login"}, b""), "error", "cle_refusee", "cle_refusee"),
    # Rien de tout cela ne dit que la clé est mauvaise
    ((301, {"Location": "https://tracker.invalid/api/torrents/filter"}, b""), "warn", "inattendu", "adresse"),
    ((403, {}, b"blocage"), "warn", "inattendu", "adresse"),
    ((404, {}, b""), "warn", "inattendu", "adresse"),
    ((200, {}, b"<html>maintenance</html>"), "warn", "inattendu", "adresse"),
    ((429, {"Retry-After": "60"}, b""), "warn", "limite", ""),
    ((503, {}, b""), "warn", "panne", ""),
])
def test_cle_verifiee_en_une_requete(tracker, reponse, status, code, reglage):
    from core.checker import _check_tracker
    tracker.reponse = reponse
    etat = _check_tracker({"Gemini_URL": tracker.url + "/", "Gemini_APIKEY": NEUVE})
    assert (etat["status"], etat["code"], etat["reglage"]) == (status, code, reglage)
    assert tracker.recus == [("/api/torrents/filter?perPage=1", f"Bearer {NEUVE}")]
    assert NEUVE not in json.dumps(etat)


def test_tracker_injoignable_orange_sans_la_cle(caplog):
    from core.checker import _check_tracker
    etat = _check_tracker({"Gemini_URL": "http://127.0.0.1:9", "Gemini_APIKEY": NEUVE})
    assert (etat["status"], etat["code"]) == ("warn", "injoignable")
    assert NEUVE not in json.dumps(etat) + caplog.text


@pytest.mark.parametrize("cle", ["", "no_key", None])
def test_cle_absente_rien_n_est_demande(tracker, cle):
    from core.checker import _check_tracker
    etat = _check_tracker({"Gemini_URL": tracker.url, "Gemini_APIKEY": cle})
    assert (etat["status"], etat["code"], etat["reglage"]) == ("warn", "cle_absente", "cle")
    assert not tracker.recus


@pytest.mark.parametrize("cle", ["clé-bidon", "cle bidon", "cle\nSECRET123", "cle…"])
def test_cle_mal_copiee_jamais_citee(tracker, cle):
    from core.checker import _check_tracker
    etat = _check_tracker({"Gemini_URL": tracker.url, "Gemini_APIKEY": cle})
    assert (etat["status"], etat["code"], etat["reglage"]) == ("error", "cle_mal_copiee", "cle_refusee")
    assert etat["detail"] == "" and not tracker.recus


def test_cle_tmdb_corrigee_les_echecs_sont_oublies(monkeypatch):
    from core import tmdb_search
    from routes.settings import _oublier_les_anciens_reglages
    bonne = []

    class Reponse:
        def __init__(self):
            self.ok, self.status_code = bool(bonne), 200 if bonne else 401

        def raise_for_status(self):
            if not self.ok:
                raise OSError("401")

        def json(self):
            return {"title": "Titre", "seasons": [{"season_number": 1, "episode_count": 10}]}
    monkeypatch.setattr(tmdb_search, "_tmdb_auth", lambda: ({}, {"api_key": "bidon"}))
    monkeypatch.setattr(tmdb_search.requests, "get", lambda *a, **k: Reponse())
    _oublier_les_anciens_reglages()
    assert tmdb_search.get_tmdb_english_title(5, "file") is None
    assert tmdb_search._find_season_for_abs_ep(5, 3, {}, {}) == (None, None)
    bonne.append(1)
    _oublier_les_anciens_reglages()
    assert tmdb_search.get_tmdb_english_title(5, "file") == "Titre"
    assert tmdb_search._find_season_for_abs_ep(5, 3, {}, {}) == (1, 3)
    _oublier_les_anciens_reglages()


def test_lecture_du_client_partie_avant_l_enregistrement(monkeypatch):
    from core import torrent
    lectures = []

    def lire():
        lectures.append(1)
        if len(lectures) == 1:
            torrent.oublier()
        return [{"name": str(len(lectures))}], None
    monkeypatch.setattr(torrent, "_QBIT_CACHE", {"ts": 0.0, "data": None, "err": None, "tour": 0})
    monkeypatch.setattr(torrent, "_fetch_qbit_torrents", lire)
    for attendu in (1, 2, 2):
        torrent.get_qbit_torrents()
        assert len(lectures) == attendu


def test_doublons_coupes_en_pleine_analyse_rien_n_est_retenu(tmp_path):
    _python(tmp_path, _DEBUT + """
    from core.duplicate import RechercheSuspendue, gemini_duplicate_check
    enregistrer(USER_PREFERENCES={"DUPLICATE_ON": False})
    assert gemini_duplicate_check("x.mkv", "gemini") == (False, None)
    try:
        gemini_duplicate_check("x.mkv", "gemini", passer=lambda: True)
    except RechercheSuspendue:
        pass
    else:
        raise AssertionError("compté comme contrôlé")
    """, "", "", "")


def test_installation_neuve_c_est_la_cle_qui_manque(tmp_path):
    _python(tmp_path, _DEBUT + """
    from core import checker
    tracker = next(c for c in checker.get_status_checks() if c["id"] == "tracker")
    assert tracker["code"] == "cle_absente", tracker
    """, "", "", "")


def test_chaque_code_a_son_texte():
    import re
    source = (WEB / "core" / "checker.py").read_text(encoding="utf-8").split("def _check_tracker")[1]
    codes = set(re.findall(r'rendre\("\w+", "(\w+)"', source))
    assert len(codes) == 8
    for fichier in (WEB / "static" / "locales").glob("*.json"):
        assert {f"status.tracker.{c}" for c in codes} <= set(json.loads(fichier.read_text(encoding="utf-8")))


def test_enregistrer_pendant_un_controle_le_perime(monkeypatch):
    from core import checker
    tours = []
    monkeypatch.setattr(checker, "_STATUS_CACHE", {"ts": 0.0, "result": None, "tour": 0})
    for nom in ("_check_source", "_check_torrent", "_check_tmdb"):
        monkeypatch.setattr(checker, nom, lambda *_: {"id": "tmdb"})
    for nom in ("_check_binary", "_check_config"):
        monkeypatch.setattr(checker, nom, lambda: {"id": "config"})

    def controle(_):
        tours.append(1)
        if len(tours) == 1:
            checker.oublier()   # « Sauvegarder tout » pendant la requête
        return {"id": "tracker"}
    monkeypatch.setattr(checker, "_check_tracker", controle)
    for attendu in (1, 2, 2):
        checker.get_status_checks()
        assert len(tours) == attendu
