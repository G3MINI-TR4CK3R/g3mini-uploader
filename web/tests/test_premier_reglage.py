"""Premier réglage depuis le web : ce que la page enregistre doit se charger par la CLI.

La CLI est lancée dans un sous-processus avec son propre UNIT3DUP_CONFIG_ROOT : elle
lit la configuration à l'import et sort par ``exit()`` quand elle la refuse.
"""
import json
import os
import re
import subprocess
import sys
import textwrap
from html.parser import HTMLParser
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1]
RACINE = WEB.parent
sys.path.insert(0, str(WEB))

flask = pytest.importorskip("flask")
jinja2 = pytest.importorskip("jinja2")

FICHIER = "Unit3D" + "bot.json"
SECRET = "SECRET-7f3a91"


def _python(dossier: Path, code: str):
    env = {**os.environ, "UNIT3DUP_CONFIG_ROOT": str(dossier), "PYTHONPATH": f"{RACINE}{os.pathsep}{WEB}"}
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code)], cwd=RACINE, env=env,
                          capture_output=True, text=True, timeout=120)


def _charger_cli(dossier: Path):
    return _python(dossier, "import common")


def _config_complete() -> dict:
    """Un fichier d'utilisateur, écrit comme à la main : mélange de types compris."""
    return {
        "tracker_config": {
            "Gemini_URL": "https://tracker.invalid", "Gemini_APIKEY": "cle-bidon", "Gemini_PID": "pid-bidon",
            "Gemini_USERNAME": "", "MULTI_TRACKER": ["gemini"], "TMDB_APIKEY": "tmdb-bidon",
            "TMDB_ACCESS_TOKEN": None, "IMGBB_KEY": "a", "FREE_IMAGE_KEY": "b", "LENSDUMP_KEY": "c",
            "PTSCREENS_KEY": "d", "IMGFI_KEY": "no_key", "PASSIMA_KEY": "no_key", "IMARIDE_KEY": "no_key",
            "YOUTUBE_KEY": "no_key", "IGDB_CLIENT_ID": "no_key", "IGDB_ID_SECRET": "no_key",
            "CLE_INCONNUE": "gardee",
        },
        "torrent_client_config": {
            "QBIT_USER": "moi", "QBIT_PASS": "mdp-bidon", "QBIT_HOST": "10.1.2.3", "QBIT_PORT": "8080",
            "SHARED_QBIT_PATH": "", "TRASM_USER": "admin", "TRASM_PASS": "no_pass", "TRASM_HOST": "",
            "TRASM_PORT": "9091", "SHARED_TRASM_PATH": "no_path", "RTORR_USER": "admin",
            "RTORR_PASS": "no_pass", "RTORR_HOST": "127.0.0.1", "RTORR_PORT": "5000",
            "SHARED_RTORR_PATH": "/data/media", "TORRENT_CLIENT": "qbittorrent", "TAG": "ADDED TORRENTS",
        },
        "user_preferences": {
            "PTSCREENS_PRIORITY": 0, "LENSDUMP_PRIORITY": 1, "FREE_IMAGE_PRIORITY": 2,
            "IMGBB_PRIORITY": 3, "IMGFI_PRIORITY": 4, "PASSIMA_PRIORITY": 5, "IMARIDE_PRIORITY": 6,
            "NUMBER_OF_SCREENSHOTS": "6", "YOUTUBE_FAV_CHANNEL_ID": "", "YOUTUBE_CHANNEL_ENABLE": "False",
            "DUPLICATE_ON": "true", "SKIP_DUPLICATE": "false", "SKIP_TMDB": "False", "SKIP_YOUTUBE": "true",
            "SKIP_SCREENSHOTS": "false", "SIZE_TH": 10, "WATCHER_INTERVAL": 60, "WATCHER_PATH": "no_path",
            "WATCHER_DESTINATION_PATH": "", "TORRENT_ARCHIVE_PATH": "/srv/archive", "CACHE_PATH": "no_path",
            "COMPRESS_SCSHOT": 3, "RESIZE_SCSHOT": "False", "TORRENT_COMMENT": "no_comment",
            "PREFERRED_LANG": "all", "ANON": "False", "WEBP_ENABLED": "False", "CACHE_SCR": "False",
            "CACHE_DBONLINE": "False", "PERSONAL_RELEASE": "False", "FAST_LOAD": 0,
            "REGLAGE_PERSO": "",
        },
        "options": {
            "PW_API_KEY": "", "PW_URL": "http://localhost:9696/api/v1", "PW_TORRENT_ARCHIVE_PATH": ".",
            "PW_DOWNLOAD_PATH": ".", "FTPX_USER": "user", "FTPX_PASS": "pass", "FTPX_IP": "192.168.1.9",
            "FTPX_PORT": "2121", "FTPX_LOCAL_PATH": ".", "FTPX_ROOT": ".", "FTPX_KEEP_ALIVE": "False",
        },
        "console_options": {
            "NORMAL_COLOR": "blue bold", "ERROR_COLOR": "red bold", "WELCOME_MESSAGE": "Bonjour",
            "WELCOME_MESSAGE_COLOR": "blue", "WELCOME_MESSAGE_BORDER_COLOR": "yellow",
            "PANEL_MESSAGE_COLOR": "blue", "PANEL_MESSAGE_BORDER_COLOR": "yellow",
            "QUESTION_MESSAGE_COLOR": "yellow",
        },
        "uploader_tag": {"TAGS_TEAM": ["EQUIPE"], "PID_OTHER": None, "APIKEY_OTHER": ""},
        "section_inconnue": {"x": ""},
    }


def _ecrire(dossier: Path, config) -> Path:
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / FICHIER
    chemin.write_text(config if isinstance(config, str) else json.dumps(config, indent=4), encoding="utf-8")
    return chemin


def _lire(dossier: Path) -> dict:
    return json.loads((dossier / FICHIER).read_text(encoding="utf-8"))


# ── La page Config, rejouée à partir de son gabarit ──────────────────────────

class _Champs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.champs, self.options, self._select = {}, {}, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "data-path" in a:
            self.champs[a["data-path"]] = a.get("type") or tag
            if tag == "select":
                self._select = a["data-path"]
                self.options[self._select] = []
        elif tag == "option" and self._select:
            self.options[self._select].append(a.get("value"))

    def handle_endtag(self, tag):
        if tag == "select":
            self._select = None


def _champs_page() -> _Champs:
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(WEB / "templates"))
    page = _Champs()
    page.feed(env.get_template("settings.html").render(url_for=lambda *a, **k: ""))
    assert len(page.champs) > 60
    return page


def _charge_de_la_page(u3d: dict, vides: bool = False) -> dict:
    """``loadSettings`` puis ``saveSettings`` de settings.js. ``vides`` : page jamais remplie."""
    page, charge = _champs_page(), {}
    for chemin, genre in page.champs.items():
        section, cle = chemin.split(".", 1)
        if section == "web":  # webhook : envoyé à part, seulement s'il est saisi
            continue
        valeur = None if vides else u3d.get(section, {}).get(cle)
        bloc = charge.setdefault(section, {})
        if cle == "MULTI_TRACKER_STR":
            liste = None if vides else u3d.get(section, {}).get("MULTI_TRACKER")
            bloc["MULTI_TRACKER"] = liste or []
        elif genre == "checkbox":
            bloc[cle] = "true" if str(valeur).lower() in ("true", "1", "yes") else "false"
        elif genre == "number":
            bloc[cle] = None if valeur in (None, "") else int(valeur)
        elif genre == "select" and not vides:
            # Comme le DOM : sans option correspondante, rien n'est sélectionné ni envoyé
            trouvees = [o for o in page.options[chemin] if o.lower() == str(valeur).lower()]
            if trouvees:
                bloc[cle] = trouvees[0]
        else:
            bloc[cle] = None if valeur in (None, "") else str(valeur)
    charge.setdefault("UPLOADER_TAG", {})["TAGS_TEAM"] = [] if vides else u3d["UPLOADER_TAG"]["TAGS_TEAM"]
    return charge


@pytest.fixture()
def dashboard(tmp_path, monkeypatch):
    import core.conf as conf
    import core.gemini_inventory as inventaire
    from routes.settings import bp

    dossier = tmp_path / "config"
    invalidations = []
    monkeypatch.setattr(conf, "CONFIG_ROOT", dossier)
    monkeypatch.setattr(conf, "UNIT3DBOT_JSON", dossier / FICHIER)
    monkeypatch.setattr(inventaire, "invalidate_inventory_cache", lambda: invalidations.append(1))
    app = flask.Flask(__name__)
    app.register_blueprint(bp)
    client = app.test_client()
    client.dossier, client.invalidations = dossier, invalidations
    return client


def _get(client) -> dict:
    return client.get("/api/settings").get_json()["unit3dbot"]


def _post(client, u3d, route="/api/settings"):
    corps = {"unit3dbot": u3d} if route == "/api/settings" else u3d
    assert client.post(route, json=corps).status_code == 200


# ── Un utilisateur déjà réglé ne change pas ──────────────────────────────────

def test_fichier_complet_identique_octet_pour_octet_apres_la_cli(tmp_path):
    chemin = _ecrire(tmp_path, _config_complete())
    avant = chemin.read_bytes()
    resultat = _charger_cli(tmp_path)
    assert resultat.returncode == 0, resultat.stdout + resultat.stderr
    assert chemin.read_bytes() == avant
    assert not chemin.with_name(FICHIER + ".backup").exists()


def test_fichier_complet_identique_apres_get_puis_post_de_la_page(dashboard):
    _ecrire(dashboard.dossier, _config_complete())
    _post(dashboard, _charge_de_la_page(_get(dashboard)))
    assert _lire(dashboard.dossier) == _config_complete()
    assert not dashboard.invalidations


@pytest.mark.parametrize("sans", [
    ["uploader_tag"],
    ["tracker_config.Gemini_USERNAME", "tracker_config.TMDB_ACCESS_TOKEN", "user_preferences.FAST_LOAD",
     "torrent_client_config.RTORR_HOST", "options.FTPX_KEEP_ALIVE"],
])
def test_ancienne_config_garde_ses_valeurs(tmp_path, sans):
    ancienne = _config_complete()
    for nom in sans:
        section, _, cle = nom.partition(".")
        ancienne[section].pop(cle) if cle else ancienne.pop(section)
    chemin = _ecrire(tmp_path, ancienne)
    original = chemin.read_bytes()

    resultat = _charger_cli(tmp_path)

    assert resultat.returncode == 0, resultat.stdout + resultat.stderr
    nouvelle = _lire(tmp_path)
    for section, valeurs in ancienne.items():
        assert {cle: nouvelle[section][cle] for cle in valeurs} == valeurs
    assert chemin.with_name(FICHIER + ".backup").read_bytes() == original


# ── Installation vide ────────────────────────────────────────────────────────

def test_page_neuve_affiche_les_valeurs_par_defaut_sans_creer_le_fichier(dashboard):
    u3d = _get(dashboard)
    assert u3d["TRACKER_CONFIG"]["Gemini_URL"] == "https://gemini-tracker.org"
    assert u3d["CONSOLE_OPTIONS"]["NORMAL_COLOR"] == "blue bold"
    assert not (dashboard.dossier / FICHIER).exists()


@pytest.mark.parametrize("route", ["/api/settings", "/api/settings/import"])
def test_enregistrer_une_page_vide_donne_un_fichier_que_la_cli_charge(dashboard, route):
    _post(dashboard, _charge_de_la_page({}, vides=True), route)
    ecrit = (dashboard.dossier / FICHIER).read_bytes()
    resultat = _charger_cli(dashboard.dossier)
    assert resultat.returncode == 0, resultat.stdout + resultat.stderr
    assert (dashboard.dossier / FICHIER).read_bytes() == ecrit


def test_cli_d_abord_puis_enregistrement_de_la_page(dashboard):
    """L'autre ordre : la page Status a fait créer le fichier avant l'enregistrement."""
    assert _charger_cli(dashboard.dossier).returncode == 0
    defaut = _lire(dashboard.dossier)
    assert "PID_OTHER" in defaut["uploader_tag"]
    assert not (dashboard.dossier / (FICHIER + ".backup")).exists()

    _post(dashboard, _charge_de_la_page(_get(dashboard)))

    assert _lire(dashboard.dossier) == defaut
    assert _charger_cli(dashboard.dossier).returncode == 0


# ── Réparation et champs vidés ───────────────────────────────────────────────

def test_fichier_plein_de_null_est_repare(tmp_path):
    casse = {section: {cle: None for cle in valeurs} for section, valeurs in _config_complete().items()
             if section != "section_inconnue"}
    casse["tracker_config"].update(Gemini_APIKEY="cle-gardee", MULTI_TRACKER=[])
    casse["torrent_client_config"]["QBIT_HOST"] = "10.9.8.7"
    casse["console_options"] = None
    del casse["tracker_config"]["CLE_INCONNUE"], casse["user_preferences"]["REGLAGE_PERSO"]
    _ecrire(tmp_path, casse)

    resultat = _charger_cli(tmp_path)

    assert resultat.returncode == 0, resultat.stdout + resultat.stderr
    repare = _lire(tmp_path)
    assert repare["tracker_config"]["Gemini_APIKEY"] == "cle-gardee"
    assert repare["tracker_config"]["MULTI_TRACKER"] == ["gemini"]
    assert repare["tracker_config"]["Gemini_USERNAME"] is None
    assert repare["torrent_client_config"]["QBIT_HOST"] == "10.9.8.7"
    assert repare["console_options"]["ERROR_COLOR"] == "red bold"


def test_champ_vide_reprend_le_defaut_et_facultatif_reste_vide(dashboard):
    config = _config_complete()
    config["tracker_config"]["Gemini_USERNAME"] = "moi"
    _ecrire(dashboard.dossier, config)
    charge = _charge_de_la_page(_get(dashboard))
    charge["TRACKER_CONFIG"].update(Gemini_APIKEY=None, Gemini_USERNAME=None)
    charge["TORRENT_CLIENT_CONFIG"]["QBIT_HOST"] = None

    _post(dashboard, charge)

    ecrit = _lire(dashboard.dossier)
    assert ecrit["tracker_config"]["Gemini_APIKEY"] == "cle-bidon"   # une clé vide reste inchangée
    assert ecrit["tracker_config"]["Gemini_USERNAME"] is None
    assert ecrit["torrent_client_config"]["QBIT_HOST"] == "127.0.0.1"
    assert dashboard.invalidations
    assert _charger_cli(dashboard.dossier).returncode == 0


@pytest.mark.parametrize("cle", ["NORMAL_COLOR", "TAG", "SIZE_TH", "PTSCREENS_PRIORITY",
                                 "FTPX_PORT", "YOUTUBE_CHANNEL_ENABLE", "RTORR_HOST"])
def test_chaine_vide_bloquante_est_completee(tmp_path, cle):
    config = _config_complete()
    section = next(nom for nom, valeurs in config.items() if cle in valeurs)
    config[section][cle] = ""
    _ecrire(tmp_path, config)
    resultat = _charger_cli(tmp_path)
    assert resultat.returncode == 0, resultat.stdout + resultat.stderr
    assert _lire(tmp_path)[section][cle] != ""


# ── Hôtes ────────────────────────────────────────────────────────────────────

_VALIDES = ["127.0.0.1", "::1", "fd00::12", "qbittorrent", "localhost", "nas.local", "mon-nas",
            "mon_projet_qbit_1", "seedbox.example.org."]
_REFUSES = [" ", "nas local", " qbittorrent", "http://qbittorrent", "qbittorrent/", "qbittorrent:8080",
            "-nas", "a..b", ".", "999.999.999.999", "10.0.0", "x" * 64]


def test_hotes(tmp_path):
    code = f"""
        import common
        from common.settings import Validate
        for hote in {_VALIDES!r}:
            assert Validate.ip(hote, "QBIT_HOST", "127.0.0.1") == hote, hote
        for hote in {_REFUSES!r}:
            try:
                Validate.ip(hote, "QBIT_HOST", "127.0.0.1")
            except SystemExit:
                continue
            raise AssertionError("accepté : " + repr(hote))
    """
    resultat = _python(tmp_path, code)
    assert resultat.returncode == 0, resultat.stdout + resultat.stderr
    assert "expected an IP address or a host name" in resultat.stdout


@pytest.mark.parametrize("hote", ["qbittorrent", "nas.local"])
def test_nom_d_hote_charge_par_la_cli(tmp_path, hote):
    config = _config_complete()
    config["torrent_client_config"].update(QBIT_HOST=hote, TRASM_HOST=hote)
    _ecrire(tmp_path, config)
    resultat = _charger_cli(tmp_path)
    assert resultat.returncode == 0, resultat.stdout + resultat.stderr


# ── Configuration refusée ────────────────────────────────────────────────────

def test_config_invalide_le_dashboard_repond_et_la_corrige(tmp_path):
    config = _config_complete()
    config["console_options"]["NORMAL_COLOR"] = "rose"
    _ecrire(tmp_path, config)
    code = """
        import sys, flask
        import core.conf as conf
        import core.gemini_inventory as inventaire
        from core.duplicate import apply_duplicate_checks
        from routes.settings import bp
        from routes.jobs import bp as jobs
        inventaire.invalidate_inventory_cache = lambda: None
        app = flask.Flask("t")
        app.register_blueprint(bp)
        app.register_blueprint(jobs)
        client = app.test_client()

        u3d = client.get("/api/settings").get_json()["unit3dbot"]
        assert u3d["CONSOLE_OPTIONS"]["NORMAL_COLOR"] == "rose"
        r = client.post("/api/settings", json={"unit3dbot": {"TRACKER_CONFIG": {"Gemini_APIKEY": "neuve"}}})
        assert r.status_code == 200
        assert conf.load_unit3dbot()["TRACKER_CONFIG"]["Gemini_APIKEY"] == "neuve"

        items = [{"id": "1", "name": "Film", "path": "/x", "status": "pending"}]
        assert apply_duplicate_checks(items)[1] is False
        r = client.post("/api/normalize", json={"items": [{"id": "1", "name": "Film", "type": "file"}]})
        assert r.status_code == 200

        r = client.post("/api/settings", json={"unit3dbot": {"CONSOLE_OPTIONS": {"NORMAL_COLOR": "blue"}}})
        assert r.status_code == 200
        conf.charger_cli()
        assert sys.modules["common.settings"].Load().config.console_options.NORMAL_COLOR == "blue"

        # La remise à zéro reste faite : la CLI relit le fichier au prochain appel
        client.post("/api/settings", json={"unit3dbot": {"USER_PREFERENCES": {"SIZE_TH": 42}}})
        assert sys.modules["common.settings"].Load().config.user_preferences.SIZE_TH == 42
    """
    resultat = _python(tmp_path, code)
    assert resultat.returncode == 0, resultat.stdout + resultat.stderr


# ── Aucune valeur secrète dans la sortie ─────────────────────────────────────

@pytest.mark.parametrize("section, cle, valeur", [
    ("tracker_config", "Gemini_URL", f"ftp://moi:{SECRET}@tracker.invalid"),
    ("tracker_config", "Gemini_PID", f"no_pid-{SECRET}"),
    ("torrent_client_config", "QBIT_HOST", f"http://moi:{SECRET}@nas"),
    ("torrent_client_config", "QBIT_PORT", SECRET),
    ("user_preferences", "ANON", SECRET),
    ("options", "FTPX_PASS", [SECRET]),
])
def test_refus_sans_afficher_la_valeur(tmp_path, section, cle, valeur):
    config = _config_complete()
    config[section][cle] = valeur
    _ecrire(tmp_path, config)
    resultat = _charger_cli(tmp_path)
    sortie = resultat.stdout + resultat.stderr
    assert resultat.returncode == 1
    assert cle.upper() in sortie.upper()
    assert SECRET not in sortie


def test_json_illisible_sans_afficher_les_lignes(tmp_path):
    _ecrire(tmp_path, f'{{\n "a": "{SECRET}",\n "b": "{SECRET}" "c"\n}}\n\n')
    resultat = _charger_cli(tmp_path)
    assert resultat.returncode == 1
    assert SECRET not in resultat.stdout + resultat.stderr


def test_reparation_n_affiche_que_des_noms(tmp_path):
    config = _config_complete()
    config["tracker_config"].update(Gemini_APIKEY=SECRET, Gemini_PID=SECRET)
    config["console_options"]["NORMAL_COLOR"] = None
    _ecrire(tmp_path, config)
    resultat = _charger_cli(tmp_path)
    sortie = resultat.stdout + resultat.stderr
    assert resultat.returncode == 0, sortie
    assert "console_options.NORMAL_COLOR" in sortie
    assert SECRET not in sortie


# ── Avertissement de la page (pas de moteur JavaScript : lecture du source) ──

def test_avertissement_des_champs_obligatoires():
    js = (WEB / "static" / "js" / "settings.js").read_text(encoding="utf-8")
    assert '["", "no_key", "no_pass", "no_pid"]' in js
    assert "if (_manque(el)) {" in js
    assert "TRACKER_CONFIG.TMDB_ACCESS_TOKEN" in js
    assert not re.search(r"\b10(\.\d+){3}", (WEB / "templates" / "settings.html").read_text(encoding="utf-8"))


# ── Liste déroulante ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("client_torrent", ["Transmission", "QBittorrent", "deluge"])
def test_client_torrent_garde_son_ecriture(dashboard, client_torrent):
    config = _config_complete()
    config["torrent_client_config"]["TORRENT_CLIENT"] = client_torrent
    _ecrire(dashboard.dossier, config)
    _post(dashboard, _charge_de_la_page(_get(dashboard)))
    assert _lire(dashboard.dossier) == config


def test_la_page_ne_remplace_pas_une_valeur_hors_liste():
    js = (WEB / "static" / "js" / "settings.js").read_text(encoding="utf-8")
    assert "o.value.toLowerCase() === s" in js
    assert 'if (el.tagName === "SELECT" && el.selectedIndex < 0) return;' in js


def test_la_page_non_chargee_n_enregistre_rien():
    js = (WEB / "static" / "js" / "settings.js").read_text(encoding="utf-8")
    enregistrer = js.split("async function saveSettings() {")[1]
    assert enregistrer.lstrip().startswith("if (!_reglagesCharges) {")
    assert "if (!r.ok) throw" in js
    assert js.index("loadRssCategories(web);") < js.index("_reglagesCharges = true;")


# ── Import ───────────────────────────────────────────────────────────────────

def test_import_a_trous_garde_les_valeurs_en_place(dashboard):
    config = _config_complete()
    config["tracker_config"]["Gemini_USERNAME"] = "moi"
    _ecrire(dashboard.dossier, config)
    _post(dashboard, {
        "tracker_config": {"Gemini_APIKEY": None, "Gemini_PID": "", "MULTI_TRACKER": [], "Gemini_USERNAME": None},
        "torrent_client_config": {"QBIT_HOST": None, "QBIT_PORT": "", "SHARED_RTORR_PATH": ""},
        "console_options": None,
    }, "/api/settings/import")

    ecrit = _lire(dashboard.dossier)
    # La chaîne vide acceptée par la CLI reste une valeur
    assert ecrit["torrent_client_config"].pop("SHARED_RTORR_PATH") == ""
    config["torrent_client_config"].pop("SHARED_RTORR_PATH")
    assert ecrit == config


# ── Module à moitié importé ──────────────────────────────────────────────────

def test_enregistrer_pendant_l_import_de_la_cli(dashboard, monkeypatch):
    monkeypatch.setitem(sys.modules, "common.settings", type(sys)("common.settings"))
    _post(dashboard, {"USER_PREFERENCES": {"SIZE_TH": 12}})
    assert _lire(dashboard.dossier)["user_preferences"]["SIZE_TH"] == 12


# ── Écriture du fichier par la CLI ───────────────────────────────────────────

def test_creation_n_ecrase_pas_un_fichier_apparu_entre_temps(tmp_path):
    code = f"""
        import os
        from pathlib import Path
        from common.settings import Load
        dossier = Path({str(tmp_path)!r})
        deja_la = dossier / "autre.json"
        deja_la.write_text("contenu d'un autre", encoding="utf-8")
        neuf = dossier / "neuf.json"

        def sans_liens(*a, **k):
            raise OSError("pas de liens")

        for lien in (os.link, sans_liens):
            os.link = lien
            Load.create_default_json_file(deja_la)
            assert deja_la.read_text(encoding="utf-8") == "contenu d'un autre"
            Load.create_default_json_file(neuf)
            assert "tracker_config" in neuf.read_text(encoding="utf-8")
            neuf.unlink()
        assert not list(dossier.glob("*.tmp"))
    """
    resultat = _python(tmp_path, code)
    assert resultat.returncode == 0, resultat.stdout + resultat.stderr


def test_lecture_pendant_l_ecriture_et_droits_gardes(tmp_path):
    code = f"""
        import json, os, stat
        from pathlib import Path
        from common.settings import JsonConfig, Load
        dossier = Path({str(tmp_path)!r})
        reel = dossier / "volume.json"
        reel.write_text("{{}}", encoding="utf-8")
        reel.chmod(0o640)
        lien = dossier / "lien.json"
        lien.symlink_to(reel)
        neuf = dossier / "neuf.json"
        vus, vrai_dump = [], json.dump

        def dump_observe(contenu, fichier, **k):
            fichier.write("{{")
            fichier.flush()
            vus.append(reel.read_text(encoding="utf-8") if not vus else neuf.exists())
            fichier.seek(0)
            vrai_dump(contenu, fichier, **k)

        json.dump = dump_observe
        JsonConfig(lien).process()
        Load.create_default_json_file(neuf)
        assert vus == ["{{}}", False], vus
        assert lien.is_symlink() and "tracker_config" in json.loads(reel.read_text(encoding="utf-8"))
        assert stat.S_IMODE(reel.stat().st_mode) == 0o640
        assert Path(str(lien) + ".backup").read_text(encoding="utf-8") == "{{}}"
        assert not list(dossier.glob("*.tmp"))
    """
    resultat = _python(tmp_path, code)
    assert resultat.returncode == 0, resultat.stdout + resultat.stderr
