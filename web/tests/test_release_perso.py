# -*- coding: utf-8 -*-
"""« Tags de Teams » : release perso cochée pour ces équipes, décochée pour les autres."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB.parent), str(WEB / "tests")]
os.environ.setdefault("UNIT3DUP_CONFIG_ROOT", __import__("tempfile").mkdtemp())

pytest.importorskip("pydantic")

import faux_services as banc  # noqa: E402
from common.trackers import data as trackers  # noqa: E402
from unit3dup import upload  # noqa: E402

NOM = "Film.2024.MULTi.VFF.1080p.WEB.H264-"


@pytest.fixture
def envoi(monkeypatch):
    """(perso, compte) pour un nom, selon la liste, l'interrupteur et l'option -personal."""
    def _envoi(nom, equipes, interrupteur=False, option=False):
        reglages = SimpleNamespace(
            uploader_tag=SimpleNamespace(TAGS_TEAM=equipes, PID_OTHER="pid_autre", APIKEY_OTHER="cle_autre"),
            user_preferences=SimpleNamespace(PERSONAL_RELEASE=interrupteur),
            tracker_config=SimpleNamespace(Gemini_PID="pid_principal", Gemini_APIKEY="cle_principale"))
        monkeypatch.setattr(trackers, "config_settings", reglages)
        monkeypatch.setattr(upload, "config_settings", reglages)
        bot = upload.UploadBot.__new__(upload.UploadBot)
        bot.cli = SimpleNamespace(personal=option)
        return bot._check_personal_release_by_tag(nom), trackers.get_credentials_for_release(nom)[0]
    return _envoi


@pytest.mark.parametrize("interrupteur", [False, True])
@pytest.mark.parametrize("option", [False, True])
@pytest.mark.parametrize("nom,attendu", [
    (NOM + "EQUIPE", (1, "pid_principal")),
    (NOM + "equipe", (1, "pid_principal")),
    (NOM + "EQUIPE.mkv", (1, "pid_principal")),
    ("Film.2024.1080p.x265-ABC", (1, "pid_principal")),
    (NOM + "AUTRE", (0, "pid_autre")),
    (NOM + "EQUIPE2", (0, "pid_autre")),
    ("Film.EQUIPE.2024", (0, "pid_autre")),
    ("EQUIPE", (0, "pid_autre")),
    (NOM, (0, "pid_autre")),
])
def test_liste_remplie_elle_seule_decide(envoi, nom, attendu, interrupteur, option):
    assert envoi(nom, ["Equipe", " abc ", ""], interrupteur, option) == attendu


@pytest.mark.parametrize("equipes", [[], [""], None])
@pytest.mark.parametrize("interrupteur,option,perso", [
    (False, False, 0), (True, False, 1), (False, True, 1),
])
def test_liste_vide_l_interrupteur_decide(envoi, equipes, interrupteur, option, perso):
    assert envoi(NOM + "EQUIPE", equipes, interrupteur, option)[0] == perso


@pytest.mark.parametrize("equipes,attendu", [(["BANC"], "1"), (["AUTRE"], "0")])
def test_champ_recu_par_le_tracker(tmp_path, equipes, attendu):
    """Vraie CLI, interrupteur éteint : c'est le formulaire envoyé qui compte."""
    nom = "Film.2001.VFF.1080p.BluRay.x264-BANC.mkv"

    def preparer(medias, config):
        medias.mkdir(parents=True, exist_ok=True)
        (medias / nom).write_bytes(b"v" * 40000)

    run = banc.lancer_cli(tmp_path, (), option="-u", preparer=preparer, cible=nom,
                          envoi_attendu=True, equipe={"TAGS_TEAM": equipes})
    (champs, _), = run.tracker.formulaires
    assert champs["personal_release"] == attendu, run.proc.stdout
