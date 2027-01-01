"""« Il manque un réglage » : un lien vers le bon champ, et la carte de la page Jobs."""
import re
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")

WEB = Path(__file__).resolve().parents[1]
JS = WEB / "static" / "js"
REGLAGES_JS = (JS / "reglages.js").read_text(encoding="utf-8")
CONFIG = (WEB / "templates" / "settings.html").read_text(encoding="utf-8")


def _table(nom: str, source: str = REGLAGES_JS) -> dict:
    corps = re.search(rf"const {nom} = \{{(.*?)\}};", source, re.S).group(1)
    return {cle: a or b for cle, a, b in re.findall(r"(\w+):\s*(?:'([^']*)'|\"([^\"]*)\")", corps)}


REGLAGES = _table("REGLAGES")


# ── Ancres ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("nom", REGLAGES)
def test_chaque_ancre_existe_dans_la_page_config(nom):
    selecteur = REGLAGES[nom]
    if selecteur.startswith("#"):
        assert CONFIG.count(f'id="{selecteur[1:]}"') == 1
        return
    section, cle = re.fullmatch(r'\[data-path="(\w+)\.(\w+)"\]', selecteur).groups()
    # Écrit tel quel, ou fabriqué par une boucle du gabarit à partir du nom de la clé
    assert f'data-path="{section}.{cle}"' in CONFIG or (
        f'data-path="{section}.{{{{' in CONFIG and f'"{cle}"' in CONFIG)


@pytest.mark.parametrize("table, source", [
    ("REGLAGE_DU_MOTIF", "reglages.js"), ("REGLAGE_DU_CLIENT", "reglages.js"),
    ("REGLAGE_DU_SERVICE", "reglages.js"), ("_REGLAGES_ENVOI", "settings.js"),
])
def test_les_codes_menent_a_un_reglage_connu(table, source):
    contenu = _table(table, (JS / source).read_text(encoding="utf-8"))
    assert contenu and set(contenu.values()) <= set(REGLAGES)


def test_les_noms_ecrits_dans_les_pages_sont_connus():
    sources = [p.read_text(encoding="utf-8") for p in (*JS.glob("*.js"), *(WEB / "templates").glob("*.html"))]
    cites = {n for s in sources for n in re.findall(r"#regler-(\w+)", s)}
    cites |= {n for s in sources for n in re.findall(r'lienReglage\("(\w+)"', s)}
    cites |= {n for s in sources for n in re.findall(r'showToast\(t\([^)]*\), "\w+", "(\w+)"\)', s)}
    assert {"client", "dossier"} <= cites <= set(REGLAGES)


def test_dossier_manquant_toujours_avec_un_lien():
    for p in JS.glob("*.js"):
        for ligne in p.read_text(encoding="utf-8").splitlines():
            if 'showToast(t("jobs.toast.no_source")' in ligne:
                assert '"dossier"' in ligne, f"{p.name} : {ligne.strip()}"


def test_data_path_reserve_aux_champs():
    """Un favori marqué data-path partait comme une section de la configuration."""
    assert not re.search(r'(?<!\[)data-path="\$\{', (JS / "settings.js").read_text(encoding="utf-8"))


def test_le_serveur_dit_quel_reglage_manque():
    """Le texte brut du serveur ne doit pas arriver tel quel à l'écran, sans lien."""
    for p in (WEB / "routes").glob("*.py"):
        for ligne in p.read_text(encoding="utf-8").splitlines():
            if '"source_folder non défini"' in ligne:
                assert '"reglage": "dossier"' in ligne, f"{p.name} : {ligne.strip()}"
    assert 'd.reglage === "dossier"' in (JS / "settings.js").read_text(encoding="utf-8")


def test_dossier_disparu_mene_au_dossier_source(tmp_path, monkeypatch):
    import time
    import routes.jobs as jobs
    monkeypatch.setattr(jobs, "sync_gemini_inventory", lambda *a, **k: (0, 0, True))
    monkeypatch.setattr(jobs, "load_web_config", lambda: {"source_folder": str(tmp_path / "disparu")})
    monkeypatch.setattr(jobs.socketio, "emit", lambda *a, **k: None)
    app = flask.Flask(__name__)
    app.register_blueprint(jobs.bp)
    client = app.test_client()
    tache = client.post("/api/scan", json={}).get_json()["task_id"]
    for _ in range(200):
        etat = client.get(f"/api/scan/status/{tache}").get_json()
        if etat["status"] != "running":
            break
        time.sleep(0.02)
    assert (etat["status"], etat["reglage"]) == ("error", "dossier")


# ── Carte « Premiers réglages » ──────────────────────────────────────────────

CLES = {"Gemini_URL": "https://tracker.invalid", "Gemini_APIKEY": "cle-bidon", "Gemini_PID": "pid-bidon",
        "Gemini_USERNAME": "moi", "TMDB_APIKEY": "tmdb-bidon"}
QBIT = {"TORRENT_CLIENT": "qbittorrent", "QBIT_HOST": "nas", "QBIT_PORT": "8080", "QBIT_USER": "admin",
        "QBIT_PASS": "motdepasse-bidon"}


@pytest.fixture
def page(tmp_path, monkeypatch):
    from core import conf
    from routes.settings import bp
    monkeypatch.setattr(conf, "CONFIG_ROOT", tmp_path)
    monkeypatch.setattr(conf, "UNIT3DBOT_JSON", tmp_path / "config.json")
    monkeypatch.setattr(conf, "WEB_CONFIG_JSON", tmp_path / "dashboard.json")
    conf._invalidate_cfg_cache()
    app = flask.Flask(__name__)
    app.register_blueprint(bp)

    def lire(tracker=None, client=None, dossier=None) -> tuple[dict, str]:
        if dossier is not None:
            conf.save_web_config({"source_folder": dossier})
        if tracker is not None or client is not None:
            conf._atomic_write_json(conf.UNIT3DBOT_JSON, {
                "tracker_config": tracker or {}, "torrent_client_config": client or {}})
        r = app.test_client().get("/api/premiers-reglages")
        assert r.status_code == 200
        return {e["nom"]: e["fait"] for e in r.get_json()["etapes"]}, r.get_data(as_text=True)

    yield lire
    conf._invalidate_cfg_cache()


def test_installation_neuve_tout_reste_a_faire(page):
    etapes, _ = page()
    assert etapes == dict.fromkeys(["dossier", "cle", "passkey", "pseudo", "tmdb", "client"], False)
    assert set(etapes) <= set(REGLAGES)


def test_tout_rempli_la_carte_disparait_et_rien_ne_sort(page):
    etapes, texte = page(CLES, QBIT, "/medias")
    assert all(etapes.values())
    for valeur in (*CLES.values(), QBIT["QBIT_PASS"], "/medias"):
        assert f'"{valeur}"' not in texte


@pytest.mark.parametrize("tracker, client, manque", [
    ({**CLES, "Gemini_APIKEY": "no_key"}, QBIT, "cle"),
    ({**CLES, "Gemini_PID": "no_pid"}, QBIT, "passkey"),
    ({**CLES, "Gemini_USERNAME": " "}, QBIT, "pseudo"),
    ({**CLES, "TMDB_APIKEY": "no_key"}, QBIT, "tmdb"),
    (CLES, {**QBIT, "QBIT_PASS": "no_pass"}, "client"),
    (CLES, {**QBIT, "TORRENT_CLIENT": "transmission"}, "client"),
])
def test_ce_qui_manque_est_cite(page, tracker, client, manque):
    etapes, _ = page(tracker, client, "/medias")
    assert [nom for nom, fait in etapes.items() if not fait] == [manque]


def test_jeton_tmdb_ou_rtorrent_suffisent(page):
    etapes, _ = page({**CLES, "TMDB_APIKEY": "no_key", "TMDB_ACCESS_TOKEN": "jeton-bidon"},
                     {"TORRENT_CLIENT": "rtorrent", "RTORR_HOST": "nas", "RTORR_PORT": "5000"}, "/medias")
    assert all(etapes.values())


# ── Réglage refusé par la CLI ────────────────────────────────────────────────

@pytest.mark.parametrize("ligne, champ", [
    ("-> Please Fix 'QBIT_PORT' in settings.json", "QBIT_PORT"),
    ("Please fix the 'DUPLICATE_ON' value", "DUPLICATE_ON"),
    ("->  Invalid URL value for GEMINI_URL", "GEMINI_URL"),
    ("->  No PID value for GEMINI_PID", "GEMINI_PID"),
    ("tout va bien", ""),
])
def test_champ_refuse_donne_avec_le_resultat_du_job(ligne, champ, monkeypatch, tmp_path):
    import core.job as job_mod
    monkeypatch.setattr(job_mod.resultats, "lire", lambda _id: [])
    monkeypatch.setattr(job_mod, "_emettre", lambda *a, **k: None)
    job = job_mod.Job({"id": "essai-champ", "name": "Film", "path": str(tmp_path), "type": "file"}, "unit3dup", False)
    job._push(ligne + "\n")
    job._lire_resultat(False)
    assert job.outcome == "inconnu"
    assert job.to_dict(include_lines=False)["champ"] == champ
