"""Webhook : réglé et essayé depuis la page, sans jamais rendre l'adresse.

Aucun appel réseau réel : noms résolus par le test, serveurs sur la boucle locale.
"""
import json
import re
import shutil
import socket
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

flask = pytest.importorskip("flask")
requests = pytest.importorskip("requests")
from urllib3.util.ssl_ import create_urllib3_context  # noqa: E402

from core import conf, secrets_config, webhook  # noqa: E402
from tests.test_premier_reglage import (  # noqa: E402,F401
    _charge_de_la_page, _champs_page, _config_complete, _ecrire, _get, _lire, _post, dashboard,
)

WEB = Path(__file__).resolve().parents[1]
SECRET = "CLE-webhook"
RETIRES = [
    "TRACKER_CONFIG.FREE_IMAGE_KEY", "TRACKER_CONFIG.LENSDUMP_KEY", "TRACKER_CONFIG.PTSCREENS_KEY",
    "USER_PREFERENCES.FREE_IMAGE_PRIORITY", "USER_PREFERENCES.LENSDUMP_PRIORITY",
    "USER_PREFERENCES.PTSCREENS_PRIORITY",
    "OPTIONS.PW_API_KEY", "OPTIONS.PW_URL", "OPTIONS.PW_TORRENT_ARCHIVE_PATH", "OPTIONS.PW_DOWNLOAD_PATH",
    "OPTIONS.FTPX_IP", "OPTIONS.FTPX_PORT", "OPTIONS.FTPX_USER", "OPTIONS.FTPX_PASS",
    "OPTIONS.FTPX_LOCAL_PATH", "OPTIONS.FTPX_ROOT", "OPTIONS.FTPX_KEEP_ALIVE",
    "TORRENT_CLIENT_CONFIG.RTORR_USER", "TORRENT_CLIENT_CONFIG.RTORR_PASS",
]


@pytest.fixture(autouse=True)
def compteur_neuf():
    webhook._essais.clear()
    yield
    webhook._essais.clear()


@pytest.fixture()
def noms(monkeypatch):
    """Résout les noms inventés ; les adresses écrites en chiffres passent telles quelles."""
    table = {}
    vrai = socket.getaddrinfo

    def resoudre(hote, port, *args, **kwargs):
        if hote not in table:
            if re.fullmatch(r"[0-9.]+|[0-9a-fA-F:.]+", hote):
                return vrai(hote, port, *args, **kwargs)
            raise socket.gaierror(f"inconnu : {hote}")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in table[hote]]

    monkeypatch.setattr(socket, "getaddrinfo", resoudre)
    return table


@pytest.fixture()
def envois(monkeypatch):
    """Aucune connexion : garde les requêtes préparées et simule une panne."""
    liste = []

    def send(session, requete, **kwargs):
        liste.append((requete, kwargs))
        raise requests.exceptions.ConnectionError(f"impossible de joindre {requete.url}")

    monkeypatch.setattr(requests.Session, "send", send)
    return liste


def _serveur(code=204, entetes=(), contexte=None):
    recus = []

    class Recepteur(BaseHTTPRequestHandler):
        def do_POST(self):
            corps = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            recus.append(SimpleNamespace(chemin=self.path, entetes=dict(self.headers),
                                         corps=json.loads(corps or b"null")))
            self.send_response(code)
            for nom, valeur in entetes:
                self.send_header(nom, valeur)
            self.send_header("Content-Length", "13")
            self.end_headers()
            self.wfile.write(b"CORPS-SECRET!")

        do_GET = do_POST

        def log_message(self, *args):
            pass

    serveur = ThreadingHTTPServer(("127.0.0.1", 0), Recepteur)
    if contexte:
        serveur.socket = contexte.wrap_socket(serveur.socket, server_side=True)
        serveur.handle_error = lambda *a: None
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    serveur.recus = recus
    return serveur


@pytest.fixture()
def serveurs():
    crees = []

    def creer(*args, **kwargs):
        crees.append(_serveur(*args, **kwargs))
        return crees[-1]

    yield creer
    for serveur in crees:
        serveur.shutdown()
        serveur.server_close()


# ── Adresses ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("adresse", [
    "ftp://hook.test/x", "file:///etc/x", "hook.test/x", "http://", "http://hook.test:99999/",
    "http://a..b/",
])
def test_adresse_invalide(noms, envois, adresse):
    assert webhook.essayer(adresse, "raw") == {"ok": False, "error": "adresse"}
    assert not envois


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.9", "100.64.0.1", "0.0.0.0", "224.0.0.1",
    "::1", "::", "fc00::1", "::ffff:127.0.0.1", "::ffff:192.168.1.9", "2002:7f00:1::1",
    "64:ff9b::a00:1", "::127.0.0.1", "fec0::1",
])
def test_adresse_interne_seulement_confirmee(noms, envois, ip):
    noms["hook.test"] = [ip]
    assert webhook.essayer("http://hook.test/x", "raw") == {"ok": False, "error": "interne"}
    assert not envois
    assert webhook.essayer("http://hook.test/x", "raw", interne=True)["error"] == "connexion"
    assert envois


@pytest.mark.parametrize("ip", [
    "169.254.169.254", "169.254.0.1", "100.100.100.200", "fe80::1", "fd00:ec2::254",
    "::ffff:169.254.169.254", "2002:a9fe:a9fe::1", "64:ff9b::a9fe:a9fe",
])
def test_metadonnees_toujours_refusees(noms, envois, ip):
    noms["hook.test"] = [ip]
    for interne in (False, True):
        assert webhook.essayer("http://hook.test/x", "raw", interne=interne) == {
            "ok": False, "error": "interdite"}
    assert not envois


def test_toutes_les_adresses_du_nom_comptent(noms, envois):
    noms["hook.test"] = ["93.184.216.34", "192.168.1.9"]
    assert webhook.essayer("https://hook.test/x", "raw")["error"] == "interne"
    noms["hook.test"] = ["93.184.216.34", "169.254.169.254"]
    assert webhook.essayer("https://hook.test/x", "raw", interne=True)["error"] == "interdite"
    assert not envois


def test_connexion_a_l_adresse_controlee_sans_proxy(noms, envois, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    noms["hook.test"] = ["93.184.216.34"]
    # La barre oblique inversée ferait lire un autre hôte dans l'adresse
    resultat = webhook.essayer(f"https://moi:a%5C@hook.test/api/{SECRET}?t=1", "raw")
    requete, options = envois[0]
    assert requete.url == f"https://93.184.216.34:443/api/{SECRET}?t=1"
    assert requete.headers["Host"] == "hook.test"
    assert requete.headers["Authorization"].startswith("Basic ")
    assert not options["proxies"] and options["allow_redirects"] is False
    assert resultat == {"ok": False, "error": "connexion"}


def test_nom_introuvable(noms, envois):
    assert webhook.essayer("https://inconnu.test/x", "raw") == {"ok": False, "error": "introuvable"}


@pytest.mark.parametrize("format_", ["raw", "discord"])
def test_essai_marque_au_format_choisi(noms, serveurs, monkeypatch, format_):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    serveur = serveurs()
    noms["hook.test"] = ["127.0.0.1"]
    port = serveur.server_address[1]
    resultat = webhook.essayer(f"http://hook.test:{port}/api/{SECRET}", format_, interne=True)
    assert resultat == {"ok": True, "code": 204}
    recu, = serveur.recus
    assert recu.chemin == f"/api/{SECRET}" and recu.entetes["Host"] == f"hook.test:{port}"
    assert "ESSAI" in json.dumps(recu.corps)
    assert ("embeds" in recu.corps) is (format_ == "discord")


@pytest.mark.parametrize("code", [301, 302, 307, 308])
def test_redirection_jamais_suivie(serveurs, code):
    cible = serveurs()
    serveur = serveurs(code, [("Location", f"http://127.0.0.1:{cible.server_address[1]}/ailleurs")])
    url = f"http://127.0.0.1:{serveur.server_address[1]}/x"
    assert webhook.essayer(url, "raw", interne=True) == {"ok": False, "code": code}
    assert len(serveur.recus) == 1 and not cible.recus


def test_certificat_verifie_sur_le_nom_demande(noms, serveurs, tmp_path, monkeypatch):
    if not shutil.which("openssl"):
        pytest.skip("openssl absent")
    cert, cle = tmp_path / "cert.pem", tmp_path / "cle.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
                    "-keyout", str(cle), "-out", str(cert), "-subj", "/CN=hook.test",
                    "-addext", "subjectAltName=DNS:hook.test"], check=True, capture_output=True)
    contexte = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    contexte.load_cert_chain(cert, cle)
    serveur = serveurs(contexte=contexte)
    port = serveur.server_address[1]
    noms.update({"hook.test": ["127.0.0.1"], "autre.test": ["127.0.0.1"]})
    confiance = create_urllib3_context()  # le contexte de requests, avec ce seul certificat
    confiance.load_verify_locations(cert)
    monkeypatch.setattr(requests.adapters, "_preloaded_ssl_context", confiance)
    assert webhook.essayer(f"https://hook.test:{port}/x", "raw", interne=True) == {"ok": True, "code": 204}
    assert webhook.essayer(f"https://autre.test:{port}/x", "raw", interne=True) == {
        "ok": False, "error": "certificat"}
    assert len(serveur.recus) == 1


# ── Envoi réel ────────────────────────────────────────────────────────────────

def _job():
    return SimpleNamespace(id="j", item={"name": "a"}, status="done", started_at="", ended_at="",
                           outcome="en_seed", detail="", releases=[], releases_publiques=lambda: [])


@pytest.mark.parametrize("format_", ["raw", "discord"])
def test_envoi_reel_interne_garde_sans_redirection(serveurs, monkeypatch, caplog, format_):
    from core import job as jobs

    cible = serveurs()
    direct = serveurs()
    renvoie = serveurs(302, [("Location", f"http://127.0.0.1:{cible.server_address[1]}/ailleurs")])
    for serveur in (direct, renvoie):
        url = f"http://127.0.0.1:{serveur.server_address[1]}/{SECRET}"
        monkeypatch.setattr(conf, "load_web_config",
                            lambda url=url: {"webhook_url": url, "webhook_format": format_})
        jobs._fire_webhook(_job())
    assert len(direct.recus) == 1 and len(renvoie.recus) == 1 and not cible.recus
    assert "redirection non suivie" in caplog.text and SECRET not in caplog.text


# ── Route ─────────────────────────────────────────────────────────────────────

@pytest.fixture()
def banc(tmp_path, monkeypatch, noms, envois):
    from routes.settings import bp

    web = tmp_path / "web.json"
    web.write_text(json.dumps({"webhook_url": f"https://garde.test/{SECRET}",
                               "webhook_format": "discord"}), encoding="utf-8")
    monkeypatch.setattr(conf, "WEB_CONFIG_JSON", web)
    conf._invalidate_cfg_cache()
    noms.update({"garde.test": ["93.184.216.34"], "tape.test": ["93.184.216.35"]})
    app = flask.Flask(__name__)
    app.register_blueprint(bp)
    client = app.test_client()
    client.essai = lambda corps: client.post("/api/settings/webhook-test", json=corps)
    client.envois = envois
    yield client
    conf._invalidate_cfg_cache()


def test_route_adresse_enregistree_ou_tapee(banc):
    reponse = banc.essai({})
    assert reponse.get_json() == {"ok": False, "error": "connexion"}
    requete = banc.envois[-1][0]
    assert requete.headers["Host"] == "garde.test" and b"embeds" in requete.body
    reponse = banc.essai({"url": f"https://tape.test/{SECRET}", "format": "raw"})
    requete = banc.envois[-1][0]
    assert requete.headers["Host"] == "tape.test" and b"embeds" not in requete.body
    texte = reponse.get_data(as_text=True)
    assert SECRET not in texte and "test" not in texte


def test_route_interne_confirmee(banc, noms):
    noms["tape.test"] = ["192.168.1.9"]
    corps = {"url": "http://tape.test/x"}
    assert banc.essai(corps).get_json()["error"] == "interne"
    assert banc.essai({**corps, "interne": "oui"}).get_json()["error"] == "interne"
    assert not banc.envois
    assert banc.essai({**corps, "interne": True}).get_json()["error"] == "connexion"


def test_route_limite_par_minute(banc):
    for _ in range(webhook._MAX_PAR_MINUTE):
        assert banc.essai({}).status_code == 200
    reponse = banc.essai({})
    assert (reponse.status_code, reponse.get_json()["error"]) == (429, "trop")
    assert len(banc.envois) == webhook._MAX_PAR_MINUTE


def test_route_sans_adresse_ou_corps_invalide(banc):
    conf.WEB_CONFIG_JSON.write_text("{}", encoding="utf-8")
    conf._invalidate_cfg_cache()
    assert banc.essai({}).get_json() == {"ok": False, "error": "aucune"}
    assert banc.essai({"url": 3}).get_json()["error"] == "adresse"
    assert banc.essai([1]).status_code == 400
    assert not banc.envois


# ── La page ───────────────────────────────────────────────────────────────────

def test_champ_secret_et_reglages_sans_effet_absents():
    champs = _champs_page().champs
    assert champs["web.webhook_url"] == "password"
    assert not set(RETIRES) & set(champs)
    assert "TORRENT_CLIENT_CONFIG.SHARED_TRASM_PATH" in champs
    js = (WEB / "static" / "js" / "settings.js").read_text(encoding="utf-8")
    assert "if (_aSaisi(el)) web[keys.join(\".\")] = el.value.trim();" in js
    obligatoires = js.split("function validateRequiredFields()")[1].split("Import Unit3Dbot")[0]
    assert "RTORR_USER" not in obligatoires and "RTORR_PASS" not in obligatoires


def test_anciennes_cles_effacables():
    js = (WEB / "static" / "js" / "settings.js").read_text(encoding="utf-8")
    bloc = js.split("const _ANCIENNES = {")[1].split("};")[0]
    anciennes = set(re.findall(r'"([A-Z_]+\.[A-Z_0-9]+)"', bloc))
    secrets_retires = {c for c in RETIRES
                       if c.split(".")[1] in secrets_config.SECRETS.get(c.split(".")[0], ())}
    assert anciennes == secrets_retires
    assert secrets_config.a_effacer(list(anciennes)) == list(anciennes)


def test_enregistrer_garde_les_valeurs_des_reglages_retires(dashboard):
    config = _config_complete()
    config["options"].update(PW_API_KEY="cle-pw", FTPX_PASS="cle-ftp")
    config["torrent_client_config"].update(RTORR_USER="moi", RTORR_PASS="cle-rt")
    _ecrire(dashboard.dossier, config)
    _post(dashboard, _charge_de_la_page(_get(dashboard)))
    assert _lire(dashboard.dossier) == config


def test_gestionnaires_de_mots_de_passe_ecartes():
    page = (WEB / "templates" / "settings.html").read_text(encoding="utf-8")
    js = (WEB / "static" / "js" / "settings.js").read_text(encoding="utf-8")
    balises = re.findall(r"<(?:input|textarea)\b[^<>]*>", page + js)
    # Aucune balise n'échappe à la lecture ci-dessus
    assert len(balises) == len(re.findall(r"<(?:input|textarea)\b", page + js)) > 50
    dashboard_mdp = [b for b in balises if re.search(r'id="sec-(current|new|confirm)-pwd"', b)]
    assert len(dashboard_mdp) == 3
    assert not [b for b in dashboard_mdp if "ignore" in b]
    for balise in set(balises) - set(dashboard_mdp):
        for attribut in ('data-bwignore="true"', "data-1p-ignore", 'data-lpignore="true"'):
            assert attribut in balise, balise
        attendu = "new-password" if "data-secret" in balise else "off"
        assert f'autocomplete="{attendu}"' in balise, balise
