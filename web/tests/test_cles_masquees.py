"""Paramètres : une clé enregistrée ne revient jamais au navigateur, et rien ne
l'efface sans demande explicite (clés inventées)."""
import copy
import json
import threading
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")

from core import secrets_config  # noqa: E402

WEB = Path(__file__).resolve().parents[1]
FICHIER = "Unit3Dbot.json"
WEBHOOK = "https://hooks.invalid/api/CLE-webhook"


def _config() -> dict:
    """Chaque secret a une valeur inventée reconnaissable."""
    contenu = {section: dict(valeurs) for section, valeurs in secrets_config._defauts().items()}
    for section, cles in secrets_config.SECRETS.items():
        for cle in cles:
            contenu[section][cle] = f"CLE-{cle}"
    contenu["TRACKER_CONFIG"].update(Gemini_URL="https://moi:CLE-url@tracker.invalid",
                                     Gemini_USERNAME="moi", CLE_INCONNUE="CLE-inconnue")
    contenu["OPTIONS"]["PW_URL"] = "http://u:CLE-pw/bizarre@prowlarr.invalid:9696/api/v1"
    contenu["SECTION_INCONNUE"] = {"x": "CLE-section"}
    return {section.lower(): valeurs for section, valeurs in contenu.items()}


@pytest.fixture()
def banc(tmp_path, monkeypatch):
    import core.conf as conf
    import core.gemini_inventory as inventaire
    from routes.settings import bp

    invalidations = []
    fichier, web = tmp_path / FICHIER, tmp_path / "web.json"
    fichier.write_text(json.dumps(_config()), encoding="utf-8")
    web.write_text(json.dumps({"webhook_url": WEBHOOK}), encoding="utf-8")
    monkeypatch.setattr(conf, "CONFIG_ROOT", tmp_path)
    monkeypatch.setattr(conf, "UNIT3DBOT_JSON", fichier)
    monkeypatch.setattr(conf, "WEB_CONFIG_JSON", web)
    monkeypatch.setattr(inventaire, "invalidate_inventory_cache", lambda: invalidations.append(1))
    conf._invalidate_cfg_cache()
    app = flask.Flask(__name__)
    app.register_blueprint(bp)
    client = app.test_client()
    client.invalidations = invalidations
    client.lire = lambda: json.loads(fichier.read_text(encoding="utf-8"))
    client.webhook = lambda: json.loads(web.read_text(encoding="utf-8"))["webhook_url"]
    yield client
    conf._invalidate_cfg_cache()


def _post(client, corps, route="/api/settings"):
    reponse = client.post(route, json=corps)
    assert reponse.status_code == 200
    return reponse.get_json()


def test_aucune_valeur_secrete_dans_la_reponse(banc):
    reponse = banc.get("/api/settings")
    assert "CLE-" not in reponse.get_data(as_text=True)
    donnees = reponse.get_json()
    assert "webhook_url" not in donnees["web"]
    for section, cles in secrets_config.SECRETS.items():
        for cle in cles:
            assert cle not in donnees["unit3dbot"][section]
            assert donnees["secrets"][f"{section}.{cle}"] is True
    assert donnees["secrets"]["web.webhook_url"] is True
    assert donnees["unit3dbot"]["TRACKER_CONFIG"]["Gemini_URL"] == "https://tracker.invalid"
    assert donnees["unit3dbot"]["OPTIONS"]["PW_URL"] == "http://prowlarr.invalid:9696/api/v1"


@pytest.mark.parametrize("valeur", ["absent", None, "", "   "])
def test_enregistrer_la_page_ne_change_aucun_secret(banc, valeur):
    recu = banc.get("/api/settings").get_json()
    u3d, web = recu["unit3dbot"], recu["web"]
    if valeur != "absent":
        for section, cles in secrets_config.SECRETS.items():
            u3d[section].update(dict.fromkeys(cles, valeur))
        web["webhook_url"] = valeur
    reponse = _post(banc, {"web": web, "unit3dbot": u3d})
    assert reponse["refuses"] == []
    assert banc.lire() == _config()
    assert banc.webhook() == WEBHOOK
    assert not banc.invalidations


def test_page_ouverte_avant_la_mise_a_jour(banc):
    """Elle renvoie encore les valeurs par défaut des champs qu'elle croyait vides."""
    u3d = {section: {cle: valeurs[cle] for cle in secrets_config.SECRETS[section]}
           for section, valeurs in secrets_config._defauts().items() if section in secrets_config.SECRETS}
    _post(banc, {"unit3dbot": u3d})
    assert banc.lire() == _config()


def test_mot_de_passe_de_l_adresse_absent_des_liens_et_de_status(banc, monkeypatch):
    from core import automanager, checker, duplicate
    from routes import inventory_bp

    app = flask.Flask("inventaire")
    app.register_blueprint(inventory_bp.bp)
    monkeypatch.setattr(inventory_bp, "get_inventory_list", lambda: [{"tracker_id": "5", "name": "Film"}])
    reponse = app.test_client().get("/api/inventory/items").get_json()
    assert reponse["rows"][0]["tracker_url"] == "https://tracker.invalid/torrents/5"
    assert "CLE-" not in json.dumps(reponse)
    assert duplicate._adresse_gemini() == "https://tracker.invalid"
    etat = checker._check_tracker({"Gemini_URL": "https://moi:CLE-url@tracker.invalid",
                                   "Gemini_APIKEY": "CLE-api"})
    assert (etat["status"], etat["code"]) == ("warn", "injoignable") and "CLE-" not in json.dumps(etat)
    monkeypatch.setattr(automanager, "load_unit3dbot", lambda: {"TRACKER_CONFIG": {
        "Gemini_URL": "https://moi:CLE-url@tracker.invalid", "Gemini_APIKEY": "CLE-api"}})
    gestion = object.__new__(automanager.AutoManager)  # sans son fil de fond
    gestion._log, gestion._lock = [], threading.Lock()
    gestion._do_gemini_scan({}, None, "")
    assert "erreur" in json.dumps(gestion.get_log()) and "CLE-" not in json.dumps(gestion.get_log())


def test_section_remplacee_par_autre_chose_ou_en_minuscules(banc):
    _post(banc, {"unit3dbot": {"TRACKER_CONFIG": "", "torrent_client_config": {"TAG": "x"}}})
    ecrit = banc.lire()
    assert ecrit["tracker_config"] == _config()["tracker_config"]
    assert ecrit["torrent_client_config"]["QBIT_PASS"] == "CLE-QBIT_PASS"


def test_remplacer(banc):
    reponse = _post(banc, {"unit3dbot": {"TRACKER_CONFIG": {"Gemini_APIKEY": "neuve"}}})
    attendu = _config()
    attendu["tracker_config"]["Gemini_APIKEY"] = "neuve"
    assert banc.lire() == attendu
    assert "neuve" not in json.dumps(reponse)
    assert banc.invalidations


def test_effacer(banc):
    reponse = _post(banc, {"effacer": [
        "TRACKER_CONFIG.TMDB_APIKEY", "TRACKER_CONFIG.TMDB_ACCESS_TOKEN",
        "TORRENT_CLIENT_CONFIG.QBIT_PASS", "UPLOADER_TAG.PID_OTHER", "web.webhook_url"]})
    attendu = _config()
    attendu["tracker_config"].update(TMDB_APIKEY="no_key", TMDB_ACCESS_TOKEN=None)
    attendu["torrent_client_config"]["QBIT_PASS"] = "no_pass"
    attendu["uploader_tag"]["PID_OTHER"] = None
    assert banc.lire() == attendu
    assert banc.webhook() == ""
    assert reponse["secrets"]["TRACKER_CONFIG.TMDB_APIKEY"] is False
    assert reponse["secrets"]["web.webhook_url"] is False


def test_effacer_un_champ_non_secret_est_ignore(banc):
    _post(banc, {"unit3dbot": {}, "effacer": [
        "TRACKER_CONFIG.Gemini_URL", "TRACKER_CONFIG.CLE_INCONNUE", "web.source_folder", 3, {}]})
    assert banc.lire() == _config()
    assert banc.webhook() == WEBHOOK


@pytest.mark.parametrize("corps", [[1], "texte", {"web": [1]}, {"unit3dbot": "x"}])
def test_corps_non_objet(banc, corps):
    assert banc.post("/api/settings", json=corps).status_code == 400
    assert banc.lire() == _config()


def test_import_d_un_modele_par_defaut(banc):
    modele = {section.lower(): valeurs for section, valeurs in secrets_config._defauts().items()}
    modele = copy.deepcopy(modele)
    modele["tracker_config"]["Gemini_APIKEY"] = "NO_KEY"
    modele["options"]["PW_API_KEY"] = ""
    _post(banc, modele, "/api/settings/import")
    ecrit = banc.lire()
    for section, cles in secrets_config.SECRETS.items():
        for cle in cles:
            assert ecrit[section.lower()][cle] == f"CLE-{cle}", cle


def test_web_import_avec_webhook_vide_et_export(banc):
    export = banc.get("/api/settings/export")
    assert "webhook_url" not in export.get_json() and "CLE-" not in export.get_data(as_text=True)
    _post(banc, {"webhook_url": ""}, "/api/settings/web-import")
    assert banc.webhook() == WEBHOOK


@pytest.mark.parametrize("adresse", ["javascript:alert(1)", "file:///etc/x", "tracker.invalid"])
def test_adresse_refusee_le_reste_enregistre(banc, adresse):
    reponse = _post(banc, {
        "web": {"webhook_url": adresse, "webhook_format": "discord"},
        "unit3dbot": {"TRACKER_CONFIG": {"Gemini_URL": adresse, "Gemini_USERNAME": "autre"},
                      "OPTIONS": {"PW_URL": adresse}}})
    assert sorted(reponse["refuses"]) == [
        "OPTIONS.PW_URL", "TRACKER_CONFIG.Gemini_URL", "web.webhook_url"]
    attendu = _config()
    attendu["tracker_config"]["Gemini_USERNAME"] = "autre"
    assert banc.lire() == attendu
    assert banc.webhook() == WEBHOOK
    assert banc.get("/api/settings").get_json()["web"]["webhook_format"] == "discord"


def test_adresse_a_remplir_jamais_refusee(banc):
    reponse = _post(banc, {"unit3dbot": {"OPTIONS": {"PW_URL": "no_url"}}})
    assert reponse["refuses"] == []


def test_la_page():
    js = (WEB / "static" / "js" / "settings.js").read_text(encoding="utf-8")
    page = (WEB / "templates" / "settings.html").read_text(encoding="utf-8")
    champs = [ligne for ligne in page.splitlines() if 'type="password"' in ligne and "data-path" in ligne]
    assert champs and all('data-secret autocomplete="new-password"' in ligne for ligne in champs)
    assert 'if (el.hasAttribute("data-secret") && !_aSaisi(el)) return;' in js
    assert "e.isTrusted && !el.disabled && document.activeElement === el" in js
    assert "return !el.disabled && !!_secrets[el.dataset.path]?.saisi" in js
    assert "valid_tags: validTags, effacer }" in js
    assert 'confirm(t("config.secret.confirm_effacer"))' in js
    assert "_appliquerSecrets(json.secrets)" in js
