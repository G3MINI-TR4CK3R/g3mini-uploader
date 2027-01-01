# -*- coding: utf-8 -*-
"""Requêtes d'un autre site : refusées ; tous les accès normaux marchent."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_acces import _jouer, banc  # noqa: E402, F401

from core import origine  # noqa: E402


@pytest.fixture(autouse=True)
def sans_reglage(monkeypatch):
    monkeypatch.delenv("U3D_CORS_ORIGINS", raising=False)
    monkeypatch.delenv("U3D_PROXY", raising=False)


def _env(origin=None, hote="192.0.2.5:8443", site=None, **autres):
    e = {"HTTP_HOST": hote, **autres}
    if origin is not None:
        e["HTTP_ORIGIN"] = origin
    if site:
        e["HTTP_SEC_FETCH_SITE"] = site
    return e


@pytest.mark.parametrize("environ, attendu", [
    # Accès direct, en https (navigateur récent) puis en http sur un réseau local
    (_env("https://192.0.2.5:8443", site="same-origin"), True),
    (_env("http://192.0.2.5:5000", "192.0.2.5:5000"), True),
    (_env("http://NAS.local:5000", "nas.LOCAL:5000"), True),
    (_env("http://[2001:db8::1]:5000", "[2001:db8::1]:5000"), True),
    # Ports par défaut, écrits ou non
    (_env("https://u.exemple.invalid", "u.exemple.invalid"), True),
    (_env("https://u.exemple.invalid", "u.exemple.invalid:443"), True),
    (_env("https://u.exemple.invalid:443", "u.exemple.invalid"), True),
    # Proxy en https qui ne transmet pas Host : le navigateur dit lui-même « même site »
    (_env("https://u.exemple.invalid", "127.0.0.1:5000", "same-origin"), True),
    # Script, sans navigateur
    (_env(), True),
    # Autre site, sous toutes ses formes
    (_env("https://mechant.invalid", site="cross-site"), False),
    (_env("https://mechant.invalid"), False),
    (_env("null"), False),
    (_env("null", site="cross-site"), False),
    (_env(site="cross-site"), False),
    (_env("https://192.0.2.5:9000", site="same-site"), False),   # autre service de la machine
    (_env("http://192.0.2.5:9000"), False),
    (_env("http://192.0.2.5", "192.0.2.5:5000"), False),
    (_env("https://192.0.2.5:8443.mechant.invalid"), False),
    (_env("https://192.0.2.5:abc"), False),
    (_env("file://"), False),
    (_env("https://mechant.invalid", ""), False),
])
def test_regle(environ, attendu):
    assert origine.autorisee(environ) is attendu


def test_proxy_en_http(monkeypatch):
    """Sans https, pas de Sec-Fetch-Site : l'hôte transmis, ou l'adresse réglée."""
    sans_host = _env("http://u.exemple.invalid", "127.0.0.1:5000",
                     HTTP_X_FORWARDED_HOST="mechant.invalid, u.exemple.invalid")
    port_perdu = _env("http://u.exemple.invalid:8080", "u.exemple.invalid")
    assert not origine.autorisee(sans_host) and not origine.autorisee(port_perdu)
    monkeypatch.setenv("U3D_PROXY", "true")
    assert origine.autorisee(sans_host) and not origine.autorisee(port_perdu)
    monkeypatch.setenv("U3D_CORS_ORIGINS", "https://autre.invalid, http://U.exemple.invalid:8080/")
    assert origine.autorisee(port_perdu)
    assert not origine.autorisee(_env("https://mechant.invalid", site="cross-site"))


def test_hote_transmis_ignore_sans_reglage():
    assert not origine.autorisee(_env("http://mechant.invalid", HTTP_X_FORWARDED_HOST="mechant.invalid"))


def test_origine_reglee_avant_l_avis_du_navigateur(monkeypatch):
    autre = _env("https://portail.invalid", site="cross-site")
    monkeypatch.setenv("U3D_CORS_ORIGINS", "https://portail.invalid")
    assert origine.autorisee(autre)
    monkeypatch.setenv("U3D_CORS_ORIGINS", "*")
    assert origine.autorisee(_env("https://mechant.invalid", site="cross-site"))


def test_sans_environnement_refuse_sans_erreur():
    assert origine.socket_autorise(None) is False


@pytest.mark.parametrize("libre", ["", "true"])
def test_toutes_les_routes_et_socket_io(banc, libre):  # noqa: F811
    _jouer(banc, """
    if not os.environ.get("U3D_AUTH_DISABLED"):
        r = app.test_client().post("/api/auth/setup", json={"password": MDP}, headers={"Origin": "https://mechant.invalid"})
        assert r.status_code == 403 and not auth.auth_enabled()
        proteger()
        client = connecte()
    else:
        client = app.test_client()
    modifs = [(m, c) for m, c in toutes_les_routes() if m not in ("GET",)]
    assert len(modifs) > 35, len(modifs)
    for methode, chemin in modifs:
        for entetes in ({"Origin": "https://mechant.invalid"}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"}):
            r = client.open(chemin, method=methode, headers=entetes, data="{}", content_type="text/plain")
            assert (r.status_code, r.get_json()) == (403, {"ok": False, "error": "other_site"}), (methode, chemin)
    logging.shutdown()
    journal = (conf.LOGS_APP_DIR / "app.log").read_text(encoding="utf-8")
    assert journal.count("mechant.invalid") == 1 and "U3D_CORS_ORIGINS" in journal

    # Le vrai point d'entrée de Socket.IO, avant Flask
    adresse = "/socket.io/?EIO=4&transport=polling"
    def ouvrir(**e):
        return client.get(adresse, headers=e).status_code
    assert ouvrir(Origin="https://mechant.invalid") == 400
    assert ouvrir(Origin="null") == 400
    assert ouvrir() == 200 and ouvrir(Origin="http://localhost") == 200

    # La page elle-même marche
    r = client.post("/api/settings", json={"web": {"source_folder": "/x"}}, headers={"Origin": "http://localhost"})
    assert r.status_code == 200
    """, U3D_AUTH_DISABLED=libre, U3D_WEB_HOST="0.0.0.0")
