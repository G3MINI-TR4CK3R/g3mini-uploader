"""Petits défauts d'interface : pastilles de l'Historique, compteurs sur tout le
résultat, filtre « En seed » de l'Inventaire, colonne qBit par numéro Gemini."""
import json
import re
from pathlib import Path

import pytest

pytest.importorskip("flask")
from flask import Flask

from core import db, torrent, verifications
from routes import history, inventory_bp

WEB = Path(__file__).resolve().parents[1]
GEMINI = "http://gemini.invalid"


def _client(bp):
    app = Flask("banc")
    app.register_blueprint(bp)
    return app.test_client()


@pytest.fixture()
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "history.db")
    monkeypatch.setattr(db, "_db_existed", True)
    db.init_db()
    monkeypatch.setattr(verifications, "etats", lambda rows: {})
    monkeypatch.setattr(history, "get_qbit_torrents", lambda: ([], None))


def _ligne(nom, status="done", outcome=None, tracker_id=None, date="2026-01-01T00:00:00"):
    db.db_record_job_history({f"/m/{nom}": {
        "name": nom, "type": "file", "tag": "EQUIPE", "processed_at": date, "status": status,
        "job_id": None, "source": None, "tracker_id": tracker_id, "outcome": outcome, "detail": ""}})


# ── Pastilles ─────────────────────────────────────────────────────────────────

def test_pastilles_lisibles_au_repos():
    page = (WEB / "templates" / "history.html").read_text(encoding="utf-8")
    css = (WEB / "static" / "css" / "style.css").read_text(encoding="utf-8")
    classes = re.findall(r'class="(btn btn-xs [^"]*)" data-chip-', page)
    assert len(classes) == 8
    assert [c for c in classes if re.search(r"\btext-", c)] == []  # !important : écrase l'état actif
    for variante in {re.search(r"btn-outline-(\w+)", c)[1] for c in classes}:
        regle = (rf"#hist-chips \.btn-outline-{variante}:not\(\.active\):not\(:hover\)"
                 rf":not\(:focus-visible\)\s*"
                 rf"\{{ color: var\(--bs-{variante}-text-emphasis\); \}}")
        assert re.search(regle, css), variante


# ── Compteurs ─────────────────────────────────────────────────────────────────

def test_compteurs_sur_tout_le_resultat_filtre(base):
    js = (WEB / "static" / "js" / "outcomes.js").read_text(encoding="utf-8")
    listes = [json.loads(re.search(rf"const {n} = (\[.*?\]);", js)[1])
              for n in ("OUTCOMES_NEUTRES", "OUTCOMES_A_VERIFIER")]
    for n in range(7):
        _ligne(f"Bon.{n}")
    for n in range(4):
        _ligne(f"Casse.{n}", "error", "erreur")
    _ligne("Casse.ancien", "error")  # sans résultat enregistré
    for outcome in listes[0] + listes[1]:
        _ligne(f"Ni.{outcome}", "error", outcome)
    web = _client(history.bp)

    def compte(requete):
        r = web.get("/api/history?" + requete).get_json()
        return r["total"], r["ok"], r["errors"]

    assert compte("limit=3") == compte("limit=3&page=4") == (12 + len(listes[0] + listes[1]), 7, 5)
    assert compte("search=casse&limit=2") == (5, 0, 5)
    assert compte("status=done") == (7, 7, 0)
    assert compte("search=rien") == (0, 0, 0)


# ── Filtre « En seed » de l'Inventaire ────────────────────────────────────────

@pytest.fixture()
def inventaire(monkeypatch):
    lignes = [{"name": f"Film.{n:03d}", "tracker_id": str(n), "processed_at": ""} for n in range(1, 251)]
    etat = {"etats": {str(n): "en_seed" for n in range(1, 251, 2)} | {"2": "arrete"},
            "erreur": None, "lectures": 0}

    def lire(url):
        etat["lectures"] += 1
        return etat["etats"], etat["erreur"]

    monkeypatch.setattr(inventory_bp, "get_inventory_list", lambda: [dict(r) for r in lignes])
    monkeypatch.setattr(inventory_bp, "get_qbit_gemini_etats", lire)
    monkeypatch.setattr(inventory_bp, "load_unit3dbot",
                        lambda: {"TRACKER_CONFIG": {"Gemini_URL": GEMINI}})
    web = _client(inventory_bp.bp)
    return etat, lambda requete: web.get("/api/inventory/items?sort=name&order=asc&" + requete).get_json()


def test_filtre_seed_sur_tout_l_inventaire(inventaire):
    etat, items = inventaire
    r = items("seed=seeding&limit=100&page=2")
    assert (r["total"], r["pages"], len(r["rows"])) == (125, 2, 25)
    assert r["rows"][0]["tracker_id"] == "201" and r["client"]["error"] is None
    r = items("seed=not_seeding&limit=100")
    assert (r["total"], r["pages"], r["rows"][0]["tracker_id"]) == (125, 2, "2")
    # Plus assez de résultats pour la page demandée : la dernière, pas une page vide
    assert (items("seed=seeding&limit=100&page=9")["page"]) == 2
    assert items("seed=seeding&search=film.00")["total"] == 5


def test_sans_filtre_qbittorrent_n_est_pas_lu(inventaire):
    etat, items = inventaire
    r = items("limit=50")
    assert (r["total"], r["client"], etat["lectures"]) == (250, None, 0)


@pytest.mark.parametrize("erreur", ["injoignable", "client_autre", "url"])
def test_etat_inconnu_rien_n_est_dit_pas_en_seed(inventaire, erreur):
    etat, items = inventaire
    etat["erreur"] = erreur
    r = items("seed=not_seeding")
    assert (r["rows"], r["total"], r["client"]["error"]) == ([], 0, erreur)
    # Ce qui a été vu en seed reste vrai
    assert items("seed=seeding")["total"] == 125


def test_la_page_demande_le_filtre_au_serveur():
    page = (WEB / "templates" / "inventory.html").read_text(encoding="utf-8")
    assert "seed:   _seedFilter" in page and "_applyQbitFilter" not in page
    for cle in ("inventory.filter_partial", "inventory.filter_unknown"):
        assert f't("{cle}")' in page
        for langue in (WEB / "static" / "locales").glob("*.json"):
            assert json.loads(langue.read_text(encoding="utf-8")).get(cle), (cle, langue.name)


# ── Colonne qBit de l'Historique ──────────────────────────────────────────────

class _Qbit:
    """qbittorrentapi.Client réduit à ce que lit la recherche par numéro."""

    def __init__(self, torrents):
        self.torrents = torrents

    def __call__(self, **kwargs):
        return self

    def auth_log_in(self):
        pass

    auth_log_out = auth_log_in

    def torrents_info(self):
        class T(dict):
            __getattr__ = dict.__getitem__
        return [T(hash=h, state=s, comment=c, tracker=c.split("/torrents")[0])
                for h, (_, s, c) in self.torrents.items()]

    def torrents_trackers(self, torrent_hash):
        return []


def test_colonne_qbit_par_numero_puis_par_nom(base, monkeypatch):
    import qbittorrentapi

    torrents = {
        "a": ("renommé autrement.mkv", "stalledUP", f"{GEMINI}/torrents/10"),
        "b": ("copie arrêtée", "pausedUP", f"{GEMINI}/torrents/10"),
        "c": ("Meme.Nom", "error", ""),
        "d": ("ailleurs", "stalledUP", "https://autre.example/torrents/30"),
    }
    reglages = {"TORRENT_CLIENT_CONFIG": {"TORRENT_CLIENT": "qbittorrent"},
                "TRACKER_CONFIG": {"Gemini_URL": GEMINI + "/"}}
    monkeypatch.setattr(qbittorrentapi, "Client", _Qbit(torrents))
    monkeypatch.setattr(torrent, "load_unit3dbot", lambda: reglages)
    monkeypatch.setattr(history, "load_unit3dbot", lambda: reglages, raising=False)
    monkeypatch.setattr(history, "get_qbit_torrents", lambda: (
        [{"hash": h, "name": n, "state": s} for h, (n, s, _) in torrents.items()], None))
    torrent._ID_PAR_HASH.clear()
    torrent.invalider_etats_gemini()
    _ligne("Film.Dix", tracker_id="10", date="2026-01-04T00:00:00")
    _ligne("Meme.Nom", tracker_id="20", date="2026-01-03T00:00:00")  # numéro absent : par le nom
    _ligne("Film.Trente", tracker_id="30", date="2026-01-02T00:00:00")
    _ligne("Sans.Numero", date="2026-01-01T00:00:00")
    try:
        rows = _client(history.bp).get("/api/history").get_json()["rows"]
        assert [r["torrent"] and r["torrent"]["hash"] for r in rows] == ["a", "c", None, None]
    finally:
        torrent._ID_PAR_HASH.clear()
        torrent.invalider_etats_gemini()


def _ancien_qbit(monkeypatch, combien, lire):
    """qBittorrent sans commentaire dans la liste : chacun est demandé à part."""
    import qbittorrentapi

    class Ancien(_Qbit):
        def torrents_info(self):
            liste = super().torrents_info()
            for t in liste:
                del t["comment"]
            return liste

        def torrents_properties(self, torrent_hash):
            return {"comment": lire(torrent_hash)}

    client = Ancien({f"h{i}": (f"T{i}", "stalledUP", f"{GEMINI}/torrents/{i}") for i in range(combien)})
    monkeypatch.setattr(qbittorrentapi, "Client", client)
    monkeypatch.setattr(torrent, "load_unit3dbot", lambda: {
        "TORRENT_CLIENT_CONFIG": {"TORRENT_CLIENT": "qbittorrent"}})
    torrent._ID_PAR_HASH.clear()
    torrent.invalider_etats_gemini()
    return [{"hash": f"h{i}", "name": f"T{i}", "state": "stalledUP"} for i in range(combien)]


def test_historique_n_attend_pas_une_lecture_lente(monkeypatch):
    import threading
    import time
    libre = threading.Event()

    def lire(h):
        libre.wait(10)
        return f"{GEMINI}/torrents/{h[1:]}"

    liste = _ancien_qbit(monkeypatch, 3, lire)
    monkeypatch.setattr(torrent, "_ATTENTE_MAX", 0.1)
    try:
        debut = time.monotonic()
        for _ in range(3):
            assert torrent.torrents_par_numero_gemini(liste, GEMINI) == {}
        assert time.monotonic() - debut < 2
        assert sum(f.name == "NumerosGemini" for f in threading.enumerate()) == 1
        libre.set()
        assert torrent._lecture.wait(5)
        assert set(torrent.torrents_par_numero_gemini(liste, GEMINI)) == {"0", "1", "2"}
    finally:
        libre.set()
        torrent._ID_PAR_HASH.clear()
        torrent.invalider_etats_gemini()


def test_lecture_en_echec_ne_les_essaie_pas_tous(monkeypatch):
    essais = []

    def lire(h):
        essais.append(h)
        raise ConnectionError("non")

    _ancien_qbit(monkeypatch, 50, lire)
    try:
        assert torrent.get_qbit_gemini_etats(GEMINI) == ({}, "injoignable")
        assert len(essais) == torrent._ECHECS_MAX
    finally:
        torrent._ID_PAR_HASH.clear()
        torrent.invalider_etats_gemini()


def test_lecture_lente_sous_eventlet():
    """Le dashboard tourne avec eventlet : la fin de l'attente ne doit rien lever."""
    import subprocess
    import sys
    from pathlib import Path
    pytest.importorskip("eventlet")
    code = """
import eventlet
eventlet.monkey_patch()
import time
from core import torrent
torrent._ATTENTE_MAX = 0.1
torrent.get_qbit_gemini_etats = lambda url: time.sleep(0.5)
for _ in range(2):
    assert torrent.torrents_par_numero_gemini([], "https://gemini.invalid") == {}
assert not torrent._lecture.is_set()
assert torrent._lecture.wait(5)
print("fini")
"""
    r = subprocess.run([sys.executable, "-c", code], cwd=Path(torrent.__file__).parents[1],
                       capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "fini", r.stderr
