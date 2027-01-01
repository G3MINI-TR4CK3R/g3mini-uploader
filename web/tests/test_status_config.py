"""Carte « Configuration » de la page Status, avec le vrai moteur dans un processus à part."""
import json
import re
import sys
from pathlib import Path

import pytest

pytest.importorskip("flask")

sys.path.insert(0, str(Path(__file__).parent))
from test_sans_redemarrage import WEB, _DEBUT, _python

_CARTE = _DEBUT + """
    import json
    from core import checker
    fichier = checker.UNIT3DBOT_JSON
    assert fichier.is_relative_to(Path.cwd())

    def carte():
        checker.oublier()
        cartes = {c["id"]: c for c in checker.get_status_checks()}
        assert len(cartes) == 6
        return cartes["config"]
"""


def _lancer(tmp_path, code):
    return _python(tmp_path, _CARTE + code, "http://127.0.0.1:9", "", "cle-secrete-bidon")


def test_rien_d_enregistre_orange_et_rien_n_est_cree(tmp_path):
    _lancer(tmp_path, """
    for _ in range(2):
        etat = carte()
        assert (etat["status"], etat["code"]) == ("warn", "pas_regle"), etat
    assert not fichier.exists()
    enregistrer(TRACKER_CONFIG={"Gemini_URL": url})
    assert carte()["status"] == "ok"
    """)


@pytest.mark.parametrize("contenu", [b'{"tracker_config": ', b"[]", b"\xff\xfe"])
def test_fichier_abime_rouge(tmp_path, contenu):
    """Lu par une page, le fichier abîmé est mis de côté : toujours rouge, jamais « pas encore réglé »."""
    _lancer(tmp_path, f"""
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_bytes({contenu!r})
    for _ in range(2):
        etat = carte()
        assert (etat["status"], etat["code"]) == ("error", "illisible"), etat
    """)


def test_fichier_impossible_a_ouvrir_rouge(tmp_path):
    _lancer(tmp_path, """
    fichier.mkdir(parents=True)
    etat = carte()
    assert (etat["status"], etat["code"]) == ("error", "illisible"), etat
    """)


def test_reglage_refuse_par_le_moteur_rouge_avec_son_nom(tmp_path):
    _lancer(tmp_path, """
    enregistrer(TRACKER_CONFIG={"Gemini_URL": url, "Gemini_APIKEY": neuve},
                CONSOLE_OPTIONS={"NORMAL_COLOR": "rose-bidon"})
    for _ in range(2):
        etat = carte()
        assert (etat["status"], etat["code"], etat["champ"]) == ("error", "invalide", "NORMAL_COLOR"), etat
        assert "rose-bidon" not in json.dumps(etat) and neuve not in json.dumps(etat)
    enregistrer(CONSOLE_OPTIONS={"NORMAL_COLOR": "blue"})
    assert carte()["status"] == "ok"
    """)


def test_fichier_change_hors_du_dashboard(tmp_path):
    """La carte juge le fichier, pas la dernière lecture gardée en mémoire : jamais de faux vert."""
    _lancer(tmp_path, """
    enregistrer(TRACKER_CONFIG={"Gemini_URL": url, "Gemini_APIKEY": neuve})
    valide = json.loads(fichier.read_text())
    def ecrire(section, cle, valeur):
        donnees = json.loads(json.dumps(valide))
        donnees[section] = {**donnees.get(section, {}), cle: valeur} if cle else valeur
        fichier.write_text(json.dumps(donnees))
    for section, cle, valeur, champ in (
            ("console_options", "NORMAL_COLOR", "rose", "NORMAL_COLOR"),
            ("tracker_config", "Gemini_URL", "pas une adresse", "GEMINI_URL"),
            ("tracker_config", "Gemini_APIKEY", 12, None), ("user_preferences", "", [], None)):
        ecrire(section, cle, valeur)
        for _ in range(4):
            etat = carte()
            assert (etat["status"], etat["code"]) == ("error", "invalide"), (cle, etat)
            assert champ is None or etat["champ"].upper() == champ, etat
        fichier.write_text(json.dumps(valide))
        assert carte()["status"] == "ok"
    """)


def test_fichier_deja_refuse_au_demarrage(tmp_path):
    _lancer(tmp_path, """
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_text(json.dumps({"console_options": {"NORMAL_COLOR": "rose"}}))
    for _ in range(4):
        etat = carte()
        assert (etat["status"], etat["champ"]) == ("error", "NORMAL_COLOR"), etat
    """)


def test_textes_et_bouton():
    source = (WEB / "core" / "checker.py").read_text(encoding="utf-8")
    source = source.split("def _check_config")[1].split("def _check_torrent")[0]
    cles = {f"status.config.{c}" for c in re.findall(r'rendre\("\w+", "(\w+)"', source)} | {"reglage.config"}
    assert len(cles) == 4
    for fichier in (WEB / "static" / "locales").glob("*.json"):
        assert cles <= set(json.loads(fichier.read_text(encoding="utf-8")))
    assert 'config: "config"' in (WEB / "static" / "js" / "reglages.js").read_text(encoding="utf-8")
