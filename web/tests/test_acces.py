"""Mot de passe obligatoire : la vraie application, dans une copie isolée de ``web/``.

Chaque scénario tourne dans un processus neuf (eventlet se greffe à l'import d'``app``)
avec ses propres réglages : aucun fichier réel n'est lu ni écrit.
"""
import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

pytest.importorskip("flask_socketio")

RACINE = Path(__file__).resolve().parents[2]
REGLAGES = "web_config.json"

_PROLOGUE = """
import io, json, logging, os, re, secrets, sys
from pathlib import Path
BASE = Path.cwd()
sys.path.insert(0, str(BASE / "web"))
from app import create_app
from extensions import socketio
import werkzeug.security
from werkzeug.security import generate_password_hash
import core.auth as auth
import core.conf as conf

werkzeug.security.DEFAULT_PBKDF2_ITERATIONS = 1000   # banc seulement : le vrai réglage prend 0,8 s par mot de passe
app = create_app()
FICHIER = conf.WEB_CONFIG_JSON
assert FICHIER == BASE / "web" / "web_config.json", "banc non isolé"
MDP = secrets.token_hex(8)

def disque():
    return json.loads(FICHIER.read_text(encoding="utf-8"))

def oublier_le_cache():
    conf._invalidate_cfg_cache()
    auth.invalidate_auth_cache()

def proteger(mdp=None, **autres):
    empreinte = generate_password_hash(mdp or MDP, method="pbkdf2:sha256")
    FICHIER.write_text(json.dumps({"auth_enabled": True, "auth_password_hash": empreinte, **autres}))
    oublier_le_cache()

def connecte(mdp=None):
    client = app.test_client()
    r = client.post("/api/auth/login", json={"password": mdp or MDP})
    assert r.status_code == 200, r.get_json()
    return client

def socket(client):
    return socketio.test_client(app, flask_test_client=client)

def toutes_les_routes():
    for regle in app.url_map.iter_rules():
        chemin = re.sub(r"<(?:(\\w+)(?:\\([^)]*\\))?:)?\\w+>",
                        lambda m: "1" if m.group(1) == "int" else "x", regle.rule)
        for methode in sorted(regle.methods - {"OPTIONS", "HEAD"}):
            yield methode, chemin

def public(chemin):
    return chemin == "/api/health" or chemin.startswith("/static/")
"""


@pytest.fixture()
def banc(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    for nom in ("app.py", "sockets.py", "shared.py", "extensions.py"):
        shutil.copy(RACINE / "web" / nom, web / nom)
    for nom in ("core", "routes", "templates", "static"):
        shutil.copytree(RACINE / "web" / nom, web / nom, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(RACINE / "start_web.py", tmp_path / "start_web.py")
    (tmp_path / "common").mkdir()   # lu par son chemin pour compléter la page Config et les journaux
    for nom in ("defauts.py", "resultat.py"):
        shutil.copy(RACINE / "common" / nom, tmp_path / "common" / nom)
    return tmp_path


def _env(banc, **ajouts):
    env = {k: v for k, v in os.environ.items() if not k.startswith("U3D_")}
    return {**env, "UNIT3DUP_CONFIG_ROOT": str(banc / "config"), **ajouts}


def _jouer(banc, scenario, **env):
    script = banc / "scenario.py"
    script.write_text(_PROLOGUE + textwrap.dedent(scenario) + "\nprint('FINI', flush=True)\nos._exit(0)\n",
                      encoding="utf-8")
    fini = subprocess.run([sys.executable, str(script)], cwd=banc, env=_env(banc, **env),
                          capture_output=True, text=True, timeout=120)
    assert fini.returncode == 0 and "FINI" in fini.stdout, fini.stdout + fini.stderr
    return fini.stdout + fini.stderr


@pytest.mark.parametrize("reglages", [
    None,                                                       # installation neuve
    {"source_folder": "/x"},                                    # mise à jour, sans mot de passe
    {"auth_enabled": False, "auth_password_hash": "pbkdf2:x"},  # « désactivé » : pas protégé
    {"auth_enabled": True, "auth_password_hash": ""},
])
def test_sans_mot_de_passe_toutes_les_routes_sont_bloquees(banc, reglages):
    if reglages is not None:
        (banc / "web" / REGLAGES).write_text(json.dumps(reglages))
    _jouer(banc, """
    client = app.test_client()
    with client.session_transaction() as s:   # un ancien cookie n'ouvre rien
        s["u3d_auth"], s["u3d_epoch"] = True, auth._SERVER_EPOCH
    routes = list(toutes_les_routes())
    assert len(routes) > 60, len(routes)
    fuites = []
    for methode, chemin in routes + [("GET", "/inconnu"), ("GET", "/api/inconnu")]:
        if public(chemin) or chemin in ("/setup", "/api/auth/setup"):
            continue
        for entetes in ({}, {"Accept": "application/json"}):
            r = client.open(chemin, method=methode, headers=entetes)
            api = chemin.startswith("/api/") or bool(entetes)
            bloque = (r.status_code == 401 and r.get_json() == {"error": "setup_required"}) if api \\
                else (r.status_code == 302 and r.headers["Location"].endswith("/setup"))
            if not bloque:
                fuites.append((methode, chemin, r.status_code))
    assert not fuites, fuites
    assert client.get("/setup").status_code == 200
    assert client.get("/api/health").status_code == 200
    assert client.get("/static/js/i18n.js").status_code == 200
    assert not socket(client).is_connected()
    assert not socket(app.test_client()).is_connected()
    """)


def test_creation_unique_puis_connexion_et_aucune_trace_du_mot_de_passe(banc):
    sortie = _jouer(banc, """
    premier, second = app.test_client(), app.test_client()
    for mauvais in ("", "123456789", None, 1234567890123):
        r = premier.post("/api/auth/setup", json={"password": mauvais})
        assert (r.status_code, r.get_json()["error"]) == (400, "too_short"), mauvais
    assert not FICHIER.exists()
    r = premier.post("/api/auth/setup", json={"password": MDP})
    assert r.status_code == 200 and MDP not in r.get_data(as_text=True)
    assert disque()["auth_enabled"] is True
    assert premier.get("/").status_code == 200 and socket(premier).is_connected()
    empreinte = disque()["auth_password_hash"]

    r = second.post("/api/auth/setup", json={"password": "un-autre-mot-de-passe"})
    assert (r.status_code, r.get_json()["error"]) == (409, "already_set")
    assert premier.post("/api/auth/setup", json={"password": MDP}).status_code == 409
    assert disque()["auth_password_hash"] == empreinte
    assert second.get("/setup").status_code == 302
    assert second.get("/api/settings").status_code == 401
    assert not socket(second).is_connected()
    assert second.post("/api/auth/login", json={"password": "mauvais-mdp-ici"}).status_code == 401
    assert connecte().get("/api/settings").status_code == 200

    logging.shutdown()
    traces = [p for p in BASE.rglob("*") if p.is_file() and MDP.encode() in p.read_bytes()]
    assert not traces, traces
    print("SECRET=" + MDP)
    """)
    secret = sortie.split("SECRET=")[1].split()[0]
    assert sortie.count(secret) == 1  # seulement la ligne ci-dessus


def test_deux_navigateurs_en_meme_temps_un_seul_gagne(banc):
    _jouer(banc, """
    import eventlet
    lire = auth.lire_web_config_brut
    def lente():
        contenu = lire()
        eventlet.sleep(0.05)   # laisse l'autre requête arriver entre lecture et écriture
        return contenu
    auth.lire_web_config_brut = lente
    def creer(n):
        return app.test_client().post("/api/auth/setup", json={"password": f"{MDP}-{n}"}).status_code
    codes = list(eventlet.GreenPool().imap(creer, range(4)))
    assert sorted(codes) == [200, 409, 409, 409], codes
    oublier_le_cache()
    connecte(f"{MDP}-{codes.index(200)}")
    """)


@pytest.mark.parametrize("contenu", ['{"auth_enabled": tr', "", "[]", b"\xff\xfe\x00", "DOSSIER"])
@pytest.mark.parametrize("libre", ["", "true"])
def test_reglages_illisibles_rien_ne_s_ouvre(banc, contenu, libre):
    fichier = banc / "web" / REGLAGES
    if contenu == "DOSSIER":
        fichier.mkdir()
    elif isinstance(contenu, bytes):
        fichier.write_bytes(contenu)
    else:
        fichier.write_text(contenu)
    _jouer(banc, """
    client = app.test_client()
    avant = None if FICHIER.is_dir() else FICHIER.read_bytes()
    fuites = []
    for methode, chemin in toutes_les_routes():
        if public(chemin):
            continue
        r = client.open(chemin, method=methode)
        if r.status_code != 503:
            fuites.append((methode, chemin, r.status_code))
    assert not fuites, fuites
    assert "auth.broken.text" in client.get("/").get_data(as_text=True)
    assert client.get("/api/settings").get_json() == {"error": "config_unreadable"}
    r = client.post("/api/auth/setup", json={"password": MDP})
    assert r.status_code == 503
    assert not socket(client).is_connected()
    assert client.get("/api/health").status_code == 200
    # ni écrasé ni renommé : l'installation ne redevient jamais « neuve »
    assert FICHIER.exists() and (avant is None or FICHIER.read_bytes() == avant)
    assert not list(FICHIER.parent.glob("web_config*corrupt*"))
    for ecriture in (lambda: conf.save_web_config({"source_folder": "/x"}),
                     lambda: conf.save_mot_de_passe("x")):
        try:
            ecriture()
        except conf.ConfigIllisible:
            pass
        else:
            raise AssertionError("fichier abîmé écrasé")
    """, U3D_AUTH_DISABLED=libre)


def test_fichier_abime_pendant_que_le_serveur_tourne(banc):
    _jouer(banc, """
    proteger()
    client = connecte()
    FICHIER.write_text("{abîmé")
    assert client.get("/api/settings").status_code == 503
    assert app.test_client().post("/api/auth/setup", json={"password": MDP}).status_code == 503
    conf._invalidate_cfg_cache(); auth.invalidate_auth_cache()
    assert client.get("/setup").status_code == 503
    assert FICHIER.read_text() == "{abîmé"
    """)


def test_les_reglages_ne_touchent_jamais_au_mot_de_passe(banc):
    _jouer(banc, """
    proteger()
    client = connecte()
    empreinte = disque()["auth_password_hash"]
    pirate = {"auth_enabled": False, "auth_password_hash": "", "auth_autre": 1}
    for route, corps in (("/api/settings", {"web": {**pirate, "source_folder": "/a"}}),
                         ("/api/settings/web-import", {**pirate, "source_folder": "/b"}),
                         ("/api/settings/bookmarks", {"action": "add", "path": "/c"})):
        assert client.post(route, json=corps).status_code == 200, route
        ecrit = disque()
        assert (ecrit["auth_enabled"], ecrit["auth_password_hash"]) == (True, empreinte), route
        assert "auth_autre" not in ecrit
    assert disque()["source_folder"] == "/b"
    # Un cache périmé ne ramène pas l'ancien mot de passe
    conf.load_web_config()
    FICHIER.write_text(json.dumps({**disque(), "auth_password_hash": "nouvelle"}))
    conf.save_web_config(conf.load_web_config())
    assert disque()["auth_password_hash"] == "nouvelle"
    """)


def test_mot_de_passe_existant_rien_ne_change_et_changement(banc):
    _jouer(banc, """
    proteger("ancien")   # un mot de passe court créé avant reste valable
    visiteur = app.test_client()
    assert visiteur.get("/").headers["Location"].startswith("/login")
    assert visiteur.get("/api/settings").status_code == 401
    assert visiteur.get("/login").status_code == 200
    assert not socket(visiteur).is_connected()
    assert visiteur.post("/api/auth/password", json={}).status_code == 401
    assert visiteur.post("/api/auth/disable").status_code == 404
    client = connecte("ancien")
    assert socket(client).is_connected()
    assert client.get("/setup").status_code == 302
    assert client.post("/api/auth/disable").status_code == 404

    def changer(actuel, nouveau):
        r = client.post("/api/auth/password", json={"current_password": actuel, "new_password": nouveau})
        return r.status_code, r.get_json().get("error")

    assert changer("ancien", "123456789") == (400, "too_short")
    assert changer("faux", MDP) == (401, "wrong_current")
    assert changer("", MDP) == (401, "wrong_current")
    assert changer("ancien", MDP) == (200, None)
    assert client.get("/api/settings").status_code == 200   # la session courante est rouverte
    assert app.test_client().post("/api/auth/login", json={"password": "ancien"}).status_code == 401
    connecte()

    # Cookie d'avant un redémarrage
    with client.session_transaction() as s:
        s["u3d_epoch"] = "ancien-demarrage"
    assert client.get("/api/settings").status_code == 401

    # Garde anti-essais répétés
    codes = [visiteur.post("/api/auth/login", json={"password": "x"}).status_code for _ in range(6)]
    assert codes[-1] == 429, codes
    """)


def test_reglage_volontaire_sans_mot_de_passe(banc):
    _jouer(banc, """
    client = app.test_client()
    for page in ("/", "/config", "/history", "/stats", "/status", "/rss", "/inventory"):
        r = client.get(page)
        assert r.status_code == 200 and 'id="auth-disabled-banner"' in r.get_data(as_text=True), page
    assert client.get("/api/settings").status_code == 200
    assert socket(client).is_connected()
    assert client.get("/setup").status_code == 302
    assert client.get("/login").status_code == 302
    assert client.post("/api/auth/setup", json={"password": MDP}).status_code == 409
    assert client.post("/api/auth/password", json={"new_password": MDP}).status_code == 409
    assert client.get("/api/auth/status").get_json()["auth_disabled"] is True
    assert not FICHIER.exists()
    """, U3D_AUTH_DISABLED="true")


@pytest.mark.parametrize("valeur,averti", [
    ("", False), ("false", False), ("0", False), ("No", False), ("non", True), ("1", True), ("yes", True),
])
def test_reglage_eteint_le_mot_de_passe_reste_obligatoire(banc, valeur, averti):
    _jouer(banc, f"""
    assert app.test_client().get("/api/settings").status_code == 401
    proteger()
    assert 'id="auth-disabled-banner"' not in connecte().get("/").get_data(as_text=True)
    logging.shutdown()
    journal = (conf.LOGS_APP_DIR / "app.log").read_text(encoding="utf-8")
    assert ("U3D_AUTH_DISABLED" in journal and "non reconnu" in journal) is {averti}, journal
    """, U3D_AUTH_DISABLED=valeur)


def test_un_ancien_cookie_ne_redevient_jamais_valable(banc):
    _jouer(banc, """
    proteger()
    client = connecte()
    cookie = client.get_cookie("session").value
    with client.session_transaction() as s:
        assert disque()["auth_password_hash"] not in str(dict(s))   # le cookie est lisible
    conf.save_mot_de_passe("")          # remise à zéro
    oublier_le_cache()
    assert app.test_client().post("/api/auth/setup", json={"password": MDP}).status_code == 200
    voleur = app.test_client()
    voleur.set_cookie("session", cookie)
    assert voleur.get("/api/settings").status_code == 401
    assert voleur.get("/api/auth/status").get_json()["logged_in"] is False
    assert not socket(voleur).is_connected()
    """)


def test_changer_le_mot_de_passe_ferme_les_autres_sessions(banc):
    _jouer(banc, """
    proteger()
    moi, autre = connecte(), connecte()
    nouveau = MDP + "-nouveau"
    r = moi.post("/api/auth/password", json={"current_password": MDP, "new_password": nouveau})
    assert r.status_code == 200
    assert moi.get("/api/settings").status_code == 200
    assert moi.get("/api/auth/status").get_json()["logged_in"] is True
    assert autre.get("/api/settings").status_code == 401
    assert autre.get("/").headers["Location"].startswith("/login")
    assert socket(moi).is_connected() and not socket(autre).is_connected()
    """)


def test_requete_en_retard_ne_touche_pas_au_cookie(banc):
    """Un autre onglet parti avec l'ancien cookie répond après le changement."""
    _jouer(banc, """
    proteger()
    retard = app.test_client()
    r = retard.post("/api/auth/login", json={"password": MDP, "remember": True})
    assert r.status_code == 200
    assert "Set-Cookie" in retard.get("/api/jobs").headers   # session longue renouvelée
    proteger(secrets.token_hex(8))
    for route, code in (("/api/jobs", 401), ("/api/auth/status", 200), ("/login", 200),
                        ("/", 302), ("/static/js/i18n.js", 200)):
        r = retard.get(route)
        assert (r.status_code, "Set-Cookie" in r.headers) == (code, False), route
    """)


def test_coupure_en_echec_retentee(banc):
    _jouer(banc, """
    import sockets
    proteger()
    a, b = socket(connecte()), socket(connecte())
    vraie, essais = socketio.server.disconnect, []
    def echoue(sid, **k):
        essais.append(sid)
        if len(essais) == 1:
            raise OSError("non")
        vraie(sid, **k)
    socketio.server.disconnect = echoue
    proteger(secrets.token_hex(8))
    sockets.fermer_connexions_perimees()
    sockets.fermer_connexions_perimees()
    assert len(essais) == 3 and not a.is_connected() and not b.is_connected()
    """)


def test_les_anciennes_connexions_sont_coupees(banc):
    _jouer(banc, """
    import eventlet, sockets
    recus = []
    sockets._watcher.send_stdin = recus.append
    proteger()
    moi, autre = connecte(), connecte()

    # Changement : coupées aussitôt, plus aucune diffusion
    ancienne = socket(autre)
    nouveau = MDP + "-nouveau"
    moi.post("/api/auth/password", json={"current_password": MDP, "new_password": nouveau})
    assert not ancienne.is_connected()
    socketio.emit("diffusion", {})
    assert not any(m["name"] == "diffusion" for m in ancienne.queue)

    # Une commande est refusée même avant la coupure
    ancienne = socket(moi)
    conf.save_mot_de_passe(generate_password_hash(MDP, method="pbkdf2:sha256"))
    ancienne.emit("watcher_stdin", {"text": "o"})
    ancienne.emit("stdin", {"id": "x", "text": "o"})
    assert recus == []

    # Remise à zéro par un autre processus : la surveillance coupe
    ancienne = socket(connecte())
    valide = socket(connecte())
    FICHIER.write_text(json.dumps({**disque(), "auth_enabled": False, "auth_password_hash": ""}))
    oublier_le_cache()   # en vrai : au bout de quelques secondes
    eventlet.sleep(sockets._SURVEILLANCE_S + 1)
    assert not ancienne.is_connected() and not valide.is_connected()
    """)


def test_corps_json_qui_n_est_pas_un_objet(banc):
    _jouer(banc, """
    def refuse(client, route):
        for corps in ("[1]", '"x"', "5", "true", "null"):
            r = client.post(route, data=corps, content_type="application/json")
            assert r.status_code == 400, (route, corps, r.status_code)
    refuse(app.test_client(), "/api/auth/setup")
    proteger()
    refuse(app.test_client(), "/api/auth/login")
    client = connecte()
    refuse(client, "/api/auth/password")
    assert app.test_client().post("/api/auth/login", json={"password": 5}).status_code == 401
    r = client.post("/api/auth/password", json={"current_password": 5, "new_password": MDP})
    assert r.status_code == 401
    """)


def test_premiere_ouverture(banc):
    _jouer(banc, """
    page = app.test_client().get("/setup").get_data(as_text=True)
    assert 'data-i18n="auth.setup.title"' in page and 'data-i18n="auth.setup.reset_title"' not in page
    """)


def _oubli(banc):
    """La commande du serveur, sur la copie : elle rend la main sans rien lancer."""
    return subprocess.run([sys.executable, str(banc / "start_web.py"), "--reset-password"], cwd=banc,
                          env=_env(banc), capture_output=True, text=True, timeout=60)


def test_mot_de_passe_oublie(banc):
    _jouer(banc, """
    import subprocess
    proteger(source_folder="/garde")
    client = connecte()
    ancienne_socket = socket(client)
    fini = subprocess.run([sys.executable, str(BASE / "start_web.py"), "--reset-password"],
                          capture_output=True, text=True, timeout=60)
    assert fini.returncode == 0, fini.stdout + fini.stderr
    assert (disque()["auth_enabled"], disque()["auth_password_hash"]) == (False, "")
    assert disque()["source_folder"] == "/garde"
    oublier_le_cache()   # en vrai : au bout de quelques secondes
    assert client.get("/api/settings").status_code == 401
    assert client.get("/").headers["Location"].endswith("/setup")
    page = client.get("/setup").get_data(as_text=True)   # pas une première ouverture
    assert 'data-i18n="auth.setup.reset_title"' in page and 'data-i18n="auth.setup.title"' not in page
    # Une connexion ouverte avant la remise à zéro ne commande plus rien
    import sockets
    recus = []
    sockets._watcher.send_stdin = recus.append
    ancienne_socket.emit("watcher_stdin", {"text": "o"})
    assert recus == []
    assert app.test_client().post("/api/auth/setup", json={"password": MDP}).status_code == 200
    # Le nouveau mot de passe ne ranime ni l'ancien cookie ni l'ancienne connexion
    assert client.get("/api/settings").status_code == 401
    assert not ancienne_socket.is_connected()
    assert recus == []
    """)
    assert not (banc / ".venv").exists()


def test_oubli_avec_reglages_illisibles_ne_modifie_rien(banc):
    fichier = banc / "web" / REGLAGES
    fichier.write_text("{abîmé")
    fini = _oubli(banc)
    assert fini.returncode != 0 and "Rien n'a été modifié" in fini.stderr
    assert fichier.read_text() == "{abîmé"


@pytest.mark.parametrize("abime", [False, True])
def test_assistant_setup(banc, abime):
    fichier = banc / "web" / REGLAGES
    fichier.write_text("{abîmé" if abime else '{"source_folder": "/garde"}')
    _jouer(banc, f"""
    import builtins, getpass
    sys.path.insert(0, str(BASE))
    import start_web
    reponses = iter(["o", "n"])
    builtins.input = lambda *a: next(reponses)
    saisies = iter(["123456789", MDP, MDP])   # la première est trop courte
    getpass.getpass = lambda *a: next(saisies)
    try:
        start_web._setup_wizard(BASE / "web")
    except SystemExit:
        assert {abime} and FICHIER.read_text(encoding="utf-8") == "{{abîmé"
    else:
        assert not {abime}
        assert disque()["source_folder"] == "/garde"
        oublier_le_cache()
        connecte()
    """)


@pytest.mark.parametrize("proxy,transmises,bloque", [
    ("", "9.9.9.{i}", True),                 # adresse inventée par le visiteur : sans effet
    ("oui", "9.9.9.{i}", True),              # réglage mal écrit : même protection
    ("true", "9.9.9.{i}, 198.51.100.7", True),   # le proxy note toujours la même adresse
    ("true", "198.51.100.{i}", False),       # derrière un proxy, des visiteurs différents
])
def test_blocage_des_essais_de_mot_de_passe(banc, proxy, transmises, bloque):
    _jouer(banc, f"""
    proteger()
    client = app.test_client()
    codes = [client.post("/api/auth/login", json={{"password": "non"}},
                         headers={{"X-Forwarded-For": "{transmises}".format(i=i)}}).status_code
             for i in range(8)]
    assert codes == [401] * 5 + [429 if {bloque} else 401] * 3, codes
    logging.shutdown()
    journal = (conf.LOGS_APP_DIR / "app.log").read_text(encoding="utf-8")
    assert journal.count("X-Forwarded-For reçu et ignoré") == ({proxy!r} != "true")
    """, U3D_PROXY=proxy)


def test_changer_le_mot_de_passe_compte_les_erreurs(banc):
    _jouer(banc, """
    proteger()
    client = connecte()
    codes = [client.post("/api/auth/password", json={"new_password": "x" * 12, "current_password": "non"})
             .status_code for _ in range(6)]
    assert codes == [401] * 5 + [429], codes
    """)


def test_analyses_limitees_malgre_une_adresse_inventee(banc):
    _jouer(banc, """
    proteger()
    client = connecte()
    codes = [client.post("/api/scan/tmdb", json={"items": []},
                         headers={"X-Forwarded-For": f"9.9.9.{i}"}).status_code for i in range(6)]
    assert codes[-1] == 429 and 429 not in codes[:5], codes
    """)


def test_empreinte_jamais_envoyee_et_cookie_lie_au_site(banc):
    _jouer(banc, """
    proteger(source_folder="/garde")
    client = app.test_client()
    r = client.post("/api/auth/login", json={"password": MDP})
    assert "SameSite=Lax" in r.headers["Set-Cookie"] and "HttpOnly" in r.headers["Set-Cookie"]
    for adresse in ("/api/settings", "/api/settings/export"):
        texte = client.get(adresse).get_data(as_text=True)
        assert "/garde" in texte and "pbkdf2" not in texte and "auth_password_hash" not in texte
    # Réimporter l'export garde le mot de passe
    export = client.get("/api/settings/export").get_json()
    assert client.post("/api/settings/web-import", json=export).status_code == 200
    oublier_le_cache()
    connecte()
    """)


def test_page_demandee_seulement_dans_le_dashboard():
    page = (RACINE / "web" / "templates" / "login.html").read_text(encoding="utf-8")
    assert "window.location.href = _pageDemandee();" in page and page.count('get("next")') == 1
    assert "u.protocol === window.location.protocol && u.host === window.location.host" in page


def test_le_vrai_reglage_du_hachage_reste_fort():
    """Le banc allège le hachage : le programme, lui, garde celui de Werkzeug."""
    import core.auth as auth
    methode = auth.hash_password("un mot de passe").split("$")[0]
    nom, algo, tours = methode.split(":")
    assert (nom, algo) == ("pbkdf2", "sha256") and int(tours) >= 600_000


@pytest.mark.parametrize("chemin", ["/api/auth/login", "/api/auth/password"])
def test_essais_simultanes_a_corps_retarde_bloques(banc, chemin):
    """Des connexions ouvertes ensemble, corps retenu, ne passent pas toutes avant le premier échec."""
    _jouer(banc, f"""
    import eventlet
    from werkzeug.test import EnvironBuilder
    proteger()
    cookie = connecte().get_cookie("session").value if {chemin!r}.endswith("password") else ""

    class Lent(io.BytesIO):
        dormi = False
        def _attendre(self):
            if not self.dormi:
                self.dormi = True
                eventlet.sleep(0.3)
        def read(self, *a):
            self._attendre()
            return super().read(*a)
        def readinto(self, b):
            self._attendre()
            return super().readinto(b)

    def essai(i):
        mdp = MDP if i == 19 else "non%d" % i
        corps = json.dumps(dict(password=mdp, current_password=mdp, new_password="x" * 12)).encode()
        environ = EnvironBuilder(path={chemin!r}, method="POST", content_type="application/json",
                                 input_stream=Lent(corps), content_length=len(corps),
                                 headers=dict(Cookie="session=" + cookie),
                                 environ_base=dict(REMOTE_ADDR="198.51.100.9")).get_environ()
        etats = []
        b"".join(app.wsgi_app(environ, lambda s, h, x=None: etats.append(int(s[:3]))))
        return etats[0]

    codes = list(eventlet.GreenPool(50).imap(essai, range(20)))
    assert codes.count(401) == 5 and codes.count(429) == 15, codes
    """)
