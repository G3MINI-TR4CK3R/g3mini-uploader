"""Fichiers à secrets : 600 à l'écriture et au démarrage."""
import os
import sqlite3
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import conf, db, droits, rss  # noqa: E402

pytestmark = pytest.mark.skipif(os.name != "posix", reason="droits POSIX")


def _mode(chemin):
    return stat.S_IMODE(os.stat(chemin).st_mode)


def _poser(chemin, mode=0o644):
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text("{}")
    chemin.chmod(mode)
    return chemin


@pytest.fixture(autouse=True)
def _umask():
    ancien = os.umask(0o022)
    yield
    os.umask(ancien)


def test_ecriture_en_600_et_lien_conserve(tmp_path):
    cible = _poser(tmp_path / "data" / "reglages.json")
    lien = tmp_path / "reglages.json"
    lien.symlink_to(cible)
    conf._atomic_write_json(lien, {"a": 1})
    assert lien.is_symlink() and _mode(cible) == 0o600
    assert list(tmp_path.rglob("*.tmp")) == []


def test_temporaire_ferme_des_l_ouverture(tmp_path, monkeypatch):
    modes = []
    vrai = Path.replace
    monkeypatch.setattr(Path, "replace", lambda s, c: (modes.append(_mode(s)), vrai(s, c))[1])
    conf._atomic_write_json(tmp_path / "x.json", {})
    assert modes == [0o600]


@pytest.mark.parametrize("existe", [True, False])
def test_ecriture_en_root_garde_le_proprietaire(tmp_path, monkeypatch, existe):
    """Remise à zéro du mot de passe lancée en root : le dashboard doit relire le fichier."""
    fichier = tmp_path / "x.json"
    if existe:
        _poser(fichier)
    appels = []
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(os, "chown", lambda c, u, g: appels.append((u, g)))
    conf._atomic_write_json(fichier, {})
    modele = os.stat(fichier if existe else tmp_path)
    assert appels == [(modele.st_uid, modele.st_gid)]


def test_json_abime_sauvegarde_en_600(tmp_path):
    fichier = tmp_path / "x.json"
    fichier.write_text("{abimé")
    fichier.chmod(0o644)
    conf._safe_read_json(fichier, dict)
    (copie,) = tmp_path.glob("x.json.corrupt.*.bak")
    assert _mode(copie) == 0o600


@pytest.fixture
def installation(tmp_path, monkeypatch):
    web, data = tmp_path / "web", tmp_path / "data"
    web.mkdir()
    data.mkdir()
    monkeypatch.setattr(conf, "WEB_DIR", web)
    monkeypatch.setattr(conf, "WEB_CONFIG_JSON", web / "reglages.json")
    monkeypatch.setattr(conf, "UNIT3DBOT_JSON", data / "tracker.json")
    monkeypatch.setattr(rss, "RSS_FEEDS_JSON", web / "flux.json")
    monkeypatch.setattr(rss, "RSS_ITEMS_JSON", web / "items.json")
    monkeypatch.setattr(db, "DB_PATH", web / "base.db")
    return web, data


def test_demarrage_corrige_les_fichiers_existants(installation):
    web, data = installation
    cible = _poser(data / "base.db", 0o664)
    (web / "base.db").symlink_to(cible)
    fichiers = [cible] + [_poser(p) for p in (
        web / "reglages.json", data / "tracker.json", web / ".secret_key",
        web / "flux.json", web / "items.json", web / ".ssl" / "key.pem",
        # annexes à côté de la cible du lien, sauvegardes, temporaires
        data / "base.db-wal", data / "base.db-shm", data / "base.db-journal",
        web / "reglages.json.corrupt.1.bak", web / "reglages.json.bak.0.8",
        web / "reglages.json.tmp", data / "tracker.json.abc.tmp",
    )]
    ferme = _poser(web / "items.json.tmp", 0o400)
    droits.corriger_droits()
    assert {str(f): _mode(f) for f in fichiers if _mode(f) != 0o600} == {}
    assert _mode(ferme) == 0o400  # aucun droit ajouté


def test_cle_tls_fournie_par_l_utilisateur_intacte(installation):
    web, data = installation
    sienne = _poser(data / "sienne.pem")
    (web / ".ssl").mkdir()
    (web / ".ssl" / "key.pem").symlink_to(sienne)
    droits.corriger_droits()
    assert _mode(sienne) == 0o644


def test_chmod_en_echec_avertit_sans_arret(installation, monkeypatch, caplog):
    web, _ = installation
    _poser(web / "reglages.json")

    def refuse(*a, **k):
        raise PermissionError("non permis")

    monkeypatch.setattr(os, "chmod", refuse)
    droits.corriger_droits()
    assert "non restreints" in caplog.text


def test_base_neuve_et_annexes_en_600(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "base.db")
    monkeypatch.setattr(db, "_migrate_json", lambda c: None)
    monkeypatch.setattr(db, "_migrate_new_json_tables", lambda c: None)
    db.init_db()
    assert _mode(tmp_path / "base.db") == 0o600
    conn = sqlite3.connect(tmp_path / "base.db")
    conn.execute("CREATE TABLE t (x)")
    conn.commit()
    assert _mode(tmp_path / "base.db-wal") == 0o600
    conn.close()


def test_cle_de_session_creee_en_600(tmp_path):
    source = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
    debut = source.index("def _load_secret_key")
    espace = {"os": os, "Path": Path, "secrets": __import__("secrets"),
              "__file__": str(tmp_path / "app.py")}
    # La fonction seule : importer ``app`` appliquerait ``eventlet.monkey_patch()`` aux tests
    exec(source[debut:source.index("def create_app")], espace)
    cle = espace["_load_secret_key"]()
    (fichier,) = tmp_path.iterdir()
    assert fichier.read_text() == cle
    assert _mode(fichier) == 0o600


def test_dossier_tls_ferme_n_empeche_pas_de_demarrer(installation, monkeypatch, caplog):
    def ferme(self):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(Path, "is_symlink", ferme)
    droits.corriger_droits()
    assert "key.pem" in caplog.text
