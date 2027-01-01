"""Flux RSS : clés jamais renvoyées, adresses http(s) seulement, page échappée."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
flask = pytest.importorskip("flask")

from core import rss  # noqa: E402
from routes.rss_bp import bp  # noqa: E402

CLE = "0123456789abcdef0123456789abcdef"
FLUX = f"https://tracker.invalid/rss/3.{CLE}"
TORRENT = f"https://tracker.invalid/torrent/download/12.{CLE}"
MAGNET = "magnet:?xt=urn:btih:" + "a" * 40
JS = (Path(__file__).resolve().parents[1] / "static" / "js" / "rss.js").read_text(encoding="utf-8")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(rss, "RSS_FEEDS_JSON", tmp_path / "rss_feeds.json")
    monkeypatch.setattr(rss, "RSS_ITEMS_JSON", tmp_path / "rss_items.json")
    app = flask.Flask(__name__)
    app.register_blueprint(bp)
    return app.test_client()


def _flux(client, url=FLUX):
    return client.post("/api/rss/feeds", json={"name": "L'été", "url": url}).get_json()


def test_adresse_jamais_renvoyee(client):
    cree = _flux(client)
    modifie = client.put(f"/api/rss/feeds/{cree['id']}", json={"name": "b"}).get_json()
    liste = client.get("/api/rss/feeds").get_json()
    for feed in (cree, modifie, liste[0]):
        assert "url" not in feed
        assert feed["hote"] == "tracker.invalid" and feed["url_enregistree"] is True
    assert CLE not in json.dumps([cree, modifie, liste])


@pytest.mark.parametrize("corps", [{}, {"url": ""}, {"url": None}, {"url": "  "}])
def test_put_sans_adresse_la_garde(client, corps):
    feed = _flux(client)
    assert client.put(f"/api/rss/feeds/{feed['id']}", json=corps).status_code == 200
    assert rss.load_feeds()[0]["url"] == FLUX


@pytest.mark.parametrize("url", ["/etc/passwd", "file:///etc/passwd", "javascript:alert(1)",
                                 "ftp://t.invalid/x", "http:sans-hote"])
def test_adresse_non_web_refusee(client, url):
    assert client.post("/api/rss/feeds", json={"url": url}).status_code == 400
    feed = _flux(client)
    assert client.put(f"/api/rss/feeds/{feed['id']}", json={"url": url}).status_code == 400
    assert rss.load_feeds()[0]["url"] == FLUX


def test_adresse_masquee_refusee(client):
    r = client.post("/api/rss/feeds", json={"url": "https://t.invalid/rss/3.***"})
    assert r.status_code == 400 and r.get_json()["error"] == "url_masquee"


def test_fichier_local_deja_enregistre_jamais_ouvert(client, monkeypatch):
    feedparser = pytest.importorskip("feedparser")
    monkeypatch.setattr(feedparser, "parse", lambda *a, **k: pytest.fail("ouvert"))
    rss.save_feeds([{"id": "f", "url": "/etc/passwd"}])
    assert client.post("/api/rss/feeds/f/fetch").get_json() == {"items": 0, "error": "url_invalide"}


def test_erreur_de_lecture_masquee(client, monkeypatch):
    feedparser = pytest.importorskip("feedparser")

    class Casse:
        bozo, entries = True, []
        bozo_exception = f"echec sur {FLUX} puis https://u:motdepasse@t.invalid/?passkey={CLE}"

    monkeypatch.setattr(feedparser, "parse", lambda url: Casse())
    feed = _flux(client)
    erreur = client.post(f"/api/rss/feeds/{feed['id']}/fetch").get_json()["error"]
    enregistree = rss.load_feeds()[0]["last_error"]
    for texte in (erreur, enregistree):
        assert CLE not in texte and "motdepasse" not in texte


def _item(guid, url):
    return {"feed_id": "f", "guid": guid, "title": "Film", "torrent_url": url,
            "matched": True, "downloaded": False, "pub_date": "<img src=x>"}


def test_items_sans_cle_et_guid_opaque(client, monkeypatch):
    rss.save_feeds([{"id": "f", "url": FLUX}])
    rss.save_items([_item(TORRENT, TORRENT), _item("2", "https://t.invalid/page/2"),
                    _item("3", "javascript:alert(1)")])
    rendus = client.get("/api/rss/feeds/f/items").get_json()
    assert CLE not in json.dumps(rendus) and all("torrent_url" not in it for it in rendus)
    liens = {it["guid"]: it["lien"] for it in rendus}
    opaque = next(g for g in liens if g.startswith("sha256:"))
    assert liens == {opaque: "", "2": "https://t.invalid/page/2", "3": ""}

    # Le téléchargement retrouve l'item par son identifiant opaque, côté serveur
    recus = []
    monkeypatch.setattr(rss, "download_item", lambda item, feed, category=None: recus.append(item))
    r = client.post("/api/rss/download", json={"feed_id": "f", "guid": opaque})
    assert r.status_code == 200 and recus[0]["torrent_url"] == TORRENT
    stocke = rss.load_items("f")[0]
    assert stocke["guid"] == TORRENT and stocke["downloaded"] is True


@pytest.mark.parametrize("adresse", [
    f"https://t.invalid/api/{CLE}/12/download", f"https://t.invalid/download/12/{CLE}",
    f"https://t.invalid/rss/{CLE}", f"https://t.invalid/rss/3.{CLE}.xml",
    f"https://t.invalid/dl?hash={CLE}", f"https://t.invalid/dl?rss_key={CLE}",
    f"https://moi:{CLE}@t.invalid/1", f"magnet:?xt=urn:btih:{'a' * 40}&tr=https://t.invalid/{CLE}/announce",
    "https://t.invalid/dl/12/a1b2c3d4-e5f6-7890-abcd-" + CLE[:12],
])
def test_cle_cachee_quelle_que_soit_sa_place(client, adresse):
    secret = CLE[:12]
    rss.save_items([{**_item(adresse, adresse), "title": adresse, "download_error": f"échec {adresse}"}])
    rendus = client.get("/api/rss/feeds/f/items").get_json()
    assert len(rendus) == 1 and secret not in json.dumps(rendus)


def test_page_de_release_sans_cle_toujours_ouvrable():
    for url in ("https://t.invalid/torrents/12", "https://t.invalid/Un.Film.2020.MULTi.1080p.WEB.H264-TEAM"):
        assert rss.lien_public(url) == url
    assert rss.guid_public("12345") == "12345"


def test_enrichissement_par_identifiant_opaque(client, monkeypatch):
    rss.save_items([_item(TORRENT, TORRENT)])
    monkeypatch.setattr(rss, "_tmdb_auth", lambda: ({}, {}))
    monkeypatch.setattr(rss, "tmdb_search_rss_item",
                        lambda *a, **k: {"item_type": "movie", "genre_ids": [], "tmdb_id": 1})
    r = client.post("/api/rss/items/enrich",
                    json={"feed_id": "f", "guids": [rss.guid_public(TORRENT)]}).get_json()
    assert r["enriched"] == 1 and CLE not in json.dumps(r)


@pytest.mark.parametrize("url", ["/etc/passwd", "file:///etc/passwd", "javascript:alert(1)",
                                 "http://t.invalid/a\n/etc/passwd"])
def test_telechargement_refuse(monkeypatch, url):
    monkeypatch.setattr(rss, "load_unit3dbot", lambda: pytest.fail("client appelé"))
    assert rss.download_item({"torrent_url": url}, {}) == "adresse_refusee"


@pytest.mark.parametrize("url", [MAGNET, TORRENT, "http://t.invalid/a.torrent"])
def test_telechargement_accepte(monkeypatch, url):
    recus = []
    monkeypatch.setattr(rss, "load_unit3dbot", lambda: {})
    monkeypatch.setattr(rss, "_dl_qbit", lambda u, *a, **k: recus.append(u))
    assert rss.download_item({"torrent_url": url}, {}) is None and recus == [url]


def test_page_sans_valeur_dans_un_onclick():
    """Apostrophe dans un nom, balise dans une date : rien n'est inséré brut."""
    assert "onclick=\"rssToggleItems" not in JS and "('${" not in JS
    assert '.replace(/\'/g, "&#39;")' in JS
    assert "${_esc(dateStr)}" in JS and "${dateStr}" not in JS
    assert "torrent_url" not in JS and "f.url}" not in JS and "(f.url)" not in JS
