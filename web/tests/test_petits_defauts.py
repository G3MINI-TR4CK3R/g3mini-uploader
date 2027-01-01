"""Petits défauts du dashboard : Dry-run sans effet, badge de connexion, page Status,
« Revérifier sur le tracker »."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1]
RACINE = WEB.parent
JS = WEB / "static" / "js"
LANGUES = sorted((WEB / "static" / "locales").glob("*.json"))
CLE = "CLE-SECRETE-5d1e"
TAILLE = 3 * 1024 ** 2  # sous 5 Ko, la taille arrondie vaut 0

pytest.importorskip("flask")

# Vraie route, vraie recherche de doublons ; seul requests.get est remplacé
_SCRIPT = """
import json, logging, sys
from unittest.mock import MagicMock, patch
racine, chemin, cas = sys.argv[1:4]
sys.path[:0] = [racine, racine + "/web"]
import flask, requests
from routes.history import bp
logging.basicConfig(level=logging.DEBUG, stream=sys.stderr)
app = flask.Flask("t"); app.register_blueprint(bp)

def reponse(url, params=None, headers=None, **k):
    cle = headers["Authorization"].removeprefix("Bearer ")
    assert "api_token" not in params
    if cas == "panne":
        raise requests.ConnectionError(url + "?api_token=" + cle)
    r = MagicMock(status_code={"limite": 429, "http500": 500, "cle401": 401, "cle403": 403}.get(cas, 200))
    if cas == "connexion":  # requests a suivi le renvoi : page HTML en 200
        r.url = "https://tracker.invalid/login"
        r.json.side_effect = ValueError("pas du JSON")
    if cas == "http500":
        r.raise_for_status.side_effect = requests.HTTPError("500 for url " + url + "?api_token=" + cle)
    nom = "Sintel 2010 1080p WEB H264-DEMO"
    r.json.return_value = ("panne" if cas == "illisible" else {"data": [] if cas == "rien" else [
        {"id": "7", "attributes": {"name": nom, "size": 3 * 1024 ** 2, "resolution": "1080p", "type": "WEB-DL"}}]})
    return r

with patch.object(requests, "get", side_effect=reponse) as get:
    r = app.test_client().post("/api/history/recheck", json={"paths": [chemin]})
print("REPONSE" + json.dumps({"code": r.status_code, "appels": get.call_count, "r": r.get_json()["results"]}))
"""


def _reverifier(tmp_path, cas, doublons="true", existe=True):
    sys.path.insert(0, str(RACINE / "common"))
    try:
        from defauts import contenu_par_defaut
    finally:
        sys.path.pop(0)
    config = contenu_par_defaut()
    config["tracker_config"].update(Gemini_URL="https://tracker.invalid", Gemini_APIKEY=CLE)
    config["user_preferences"]["DUPLICATE_ON"] = doublons
    racine_config = tmp_path / "config"
    racine_config.mkdir()
    (racine_config / ("Unit3D" + "bot.json")).write_text(json.dumps(config), encoding="utf-8")
    media = tmp_path / "Sintel.2010.1080p.WEB.H264-DEMO.mkv"
    if existe:
        media.write_bytes(b"x" * TAILLE)
    fini = subprocess.run([sys.executable, "-c", _SCRIPT, str(RACINE), str(media), cas],
                          capture_output=True, text=True, timeout=120, cwd=tmp_path,
                          env={**os.environ, "UNIT3DUP_CONFIG_ROOT": str(racine_config)})
    ligne = [x for x in fini.stdout.splitlines() if x.startswith("REPONSE")]
    assert ligne, fini.stderr[-2000:]
    assert CLE not in fini.stdout + fini.stderr
    retour = json.loads(ligne[0][len("REPONSE"):])
    assert retour["code"] == 200
    return retour["r"][0], retour["appels"]


@pytest.mark.parametrize("cas,statut", [("trouve", "duplicate"), ("rien", "ok")])
def test_reverifier_repond(tmp_path, cas, statut):
    resultat, appels = _reverifier(tmp_path, cas)
    assert (resultat["status"], appels) == (statut, 1)


def test_reverifier_meme_si_la_verification_automatique_est_coupee(tmp_path):
    resultat, appels = _reverifier(tmp_path, "trouve", doublons="false")
    assert (resultat["status"], appels) == ("duplicate", 1)


@pytest.mark.parametrize("cas,detail", [("panne", "injoignable"), ("http500", "injoignable"),
                                        ("illisible", "injoignable"), ("limite", "limite")])
def test_une_panne_n_est_pas_une_absence_de_doublon(tmp_path, cas, detail):
    resultat, _ = _reverifier(tmp_path, cas)
    assert (resultat["status"], resultat["detail"]) == ("error", detail)


@pytest.mark.parametrize("cas", ["cle401", "cle403", "connexion"])
def test_cle_refusee_n_est_pas_un_tracker_muet(tmp_path, cas):
    resultat, _ = _reverifier(tmp_path, cas)
    assert (resultat["status"], resultat["detail"]) == ("error", "cle")


def test_reverifier_fichier_disparu(tmp_path):
    resultat, appels = _reverifier(tmp_path, "trouve", existe=False)
    assert (resultat["status"], resultat["detail"], appels) == ("error", "absent", 0)


@pytest.mark.parametrize("langue", LANGUES, ids=lambda f: f.stem)
def test_textes_de_reverification(langue):
    textes = json.loads(langue.read_text(encoding="utf-8"))
    for cause in ("absent", "autre", "cle", "injoignable", "limite"):
        assert textes.get(f"history.recheck.{cause}")


def test_option_dry_run_retiree():
    """Elle ne simulait rien : l'envoi était réel."""
    fichiers = [WEB / "templates" / "settings.html", JS / "settings.js", WEB / "core" / "conf.py", *LANGUES]
    assert [f.name for f in fichiers if re.search("dry.?run", f.read_text(encoding="utf-8"), re.I)] == []


def test_badge_de_connexion_suit_la_traduction():
    """Sans data-i18n à jour, la traduction remettait « Déconnecté » sur le badge vert."""
    source = (JS / "dashboard.js").read_text(encoding="utf-8")
    assert "dot.dataset.i18n = key" in source
    assert '_setConnDot("bg-success", "nav.connected")' in source
    assert '_setConnDot("bg-danger", "nav.disconnected")' in source


def test_page_status_ne_boucle_pas():
    """applyLocale() émet locale-changed : l'appeler depuis cet événement tourne sans fin."""
    code = re.sub(r"//.*", "", (JS / "status.js").read_text(encoding="utf-8"))
    assert "applyLocale" not in code
    assert not re.search(r'"locale-changed",\s*refresh', code)


@pytest.mark.parametrize("langue", LANGUES, ids=lambda f: f.stem)
def test_cartes_de_status_traduites(langue):
    """Ces clés sont composées dans le JS : test_i18n ne les voit pas."""
    source = (JS / "status.js").read_text(encoding="utf-8")
    services = re.findall(r"^  (\w+):", re.search(r"_SVC_ICON = \{(.*?)\};", source, re.S)[1], re.M)
    assert len(services) == 6
    textes = json.loads(langue.read_text(encoding="utf-8"))
    cles = [f"status.service.{s}" for s in services] + ["status.ok", "status.warn", "status.error"]
    assert [c for c in cles if not textes.get(c)] == []
