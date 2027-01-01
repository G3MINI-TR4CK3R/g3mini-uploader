# -*- coding: utf-8 -*-
"""Filet de tests : ce que le dashboard conclut d'une exécution de la CLI.

La CLI est remplacée par ``fausse_cli.py``, qui écrit le vrai journal des
résultats : le dashboard ne conclut que de ce journal et des codes de sortie.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from banc_dashboard import Dashboard  # noqa: E402


def _release(resultat=None, *etapes):
    return {"releases": [{"resultat": resultat, "etapes": list(etapes)}]}


_EN_SEED = _release("en_seed", "envoi", "en_ligne")
_SANS_SEED = _release("pas_en_seed", "envoi", "en_ligne")
_REFUS = _release("refuse", "envoi")
_DOUBLON = _release("doublon")
_ERREUR = _release("erreur")
_INCERTAIN = _release(None, "envoi")  # tuée pendant l'envoi

# Ce que la CLI écrit dans le journal, et les codes de sortie qui vont avec
SCENARIOS = {
    "reussite": [{**_EN_SEED, "code": 0}],
    "refus": [{**_REFUS, "code": 0,
               "texte": "\n[RESPONSE]-> 'UploadBot - ['The selected type id is invalid.']\n"}],
    "echec": [{"texte": "Traceback (most recent call last):", "code": 1}],
    "annulation": [{"texte": "Hachage en cours...", "releases": [{}], "attente": 30}],
    # Codes de sortie de la CLI, avec la relance automatique active
    "code1": [{**_ERREUR, "code": 1}],
    "code3": [{**_SANS_SEED, "code": 3}],
    "code4": [{**_DOUBLON, "code": 4}],
    "signal": [{**_INCERTAIN, "code": -9}],
    "integrale_doublon": [{**_DOUBLON, "code": 4}, {**_EN_SEED, "code": 0}],
    "integrale_sans_seed": [{**_SANS_SEED, "code": 3}, {**_EN_SEED, "code": 0}],
    "integrale_echec_apres_doublon": [{**_DOUBLON, "code": 4}, {**_ERREUR, "code": 1}],
    "integrale_echec": [{**_ERREUR, "code": 1}, {**_EN_SEED, "code": 0}],
    # Le refus de la 1re commande n'arrête pas la suivante, mais le job n'est pas réussi
    "integrale_refus_puis_ok": [{**_REFUS, "code": 3}, {**_EN_SEED, "code": 0}],
}
_AVEC_RELANCE = ("annulation", "code", "signal", "integrale")

_CODE = """
job = creer(**{champs!r})
lancer(job)
pret()
if {annuler}:
    job.cancel()
finir()  # relance éventuelle comprise : le fil du job la crée avant de finir
bilan.update(statut=job.status, sortie=job.console_transcript(), nb_jobs=len(shared._jobs))
"""


def _executer(base: Path, scenario: str) -> dict:
    dashboard = Dashboard(base, {"auto_retry_on_error": scenario.startswith(_AVEC_RELANCE),
                                 "auto_retry_max": 1})
    dashboard.plan(*SCENARIOS[scenario])
    champs = {}
    if scenario.startswith("integrale"):  # deux commandes : -u S01E01 puis -f
        champs = dict(type="integrale", path=str(base / "Alpha"), seasons=[],
                      episode_upload=str(base / "Alpha" / "S01E01.mkv"))
    try:
        return dashboard.executer(_CODE.format(champs=champs, annuler=scenario == "annulation"))
    finally:
        dashboard.nettoyer()


@pytest.fixture(scope="module")
def dashboard(tmp_path_factory):
    """``dashboard(nom)`` : exécute le scénario une seule fois pour tout le module."""
    faits = {}

    def executer(nom):
        if nom not in faits:
            faits[nom] = _executer(tmp_path_factory.mktemp(nom), nom)
        return faits[nom]

    return executer


def test_cli_reussie_job_termine(dashboard):
    assert dashboard("reussite")["statut"] == "done"


def test_refus_du_tracker_avec_sortie_zero_pas_termine(dashboard):
    assert dashboard("refus")["statut"] != "done"


def test_sortie_non_nulle_job_en_erreur(dashboard):
    assert dashboard("echec")["statut"] == "error"


@pytest.mark.parametrize("confirmes, recu", [(["3", "5"], "3,5"), (None, "")])
def test_releases_confirmees_transmises_a_la_cli(tmp_path, monkeypatch, confirmes, recu):
    monkeypatch.setenv("U3D_DOUBLONS_CONFIRMES", "99")     # rien ne vient du serveur lui-même
    dashboard = Dashboard(tmp_path)
    dashboard.plan(*SCENARIOS["reussite"])
    champs = {"doublons_confirmes": confirmes} if confirmes else {}
    try:
        dashboard.executer(_CODE.format(champs=champs, annuler=False))
    finally:
        dashboard.nettoyer()
    assert (tmp_path / "confirmes-0").read_text(encoding="utf-8") == recu


def test_job_annule_reste_annule(dashboard):
    assert dashboard("annulation")["statut"] == "cancelled"


def test_job_annule_pas_relance(dashboard):
    bilan = dashboard("annulation")
    assert (len(bilan["lancements"]), bilan["nb_jobs"]) == (1, 1)


# ── Codes de sortie de la CLI ────────────────────────────────────────────────

def test_code_1_relance_automatique(dashboard):
    bilan = dashboard("code1")
    assert bilan["statut"] == "error"
    assert (len(bilan["lancements"]), bilan["nb_jobs"]) == (2, 2)


@pytest.mark.parametrize("cas", ["code3", "code4", "signal"])
def test_pas_de_relance_automatique(dashboard, cas):
    bilan = dashboard(cas)
    assert bilan["statut"] == "error"
    assert (len(bilan["lancements"]), bilan["nb_jobs"]) == (1, 1)


def test_message_selon_le_resultat(dashboard):
    assert "ne relance pas sans vérifier" in dashboard("code3")["sortie"]
    assert "Rien envoyé : doublon ou ignoré" in dashboard("code4")["sortie"]


@pytest.mark.parametrize("cas, statut", [
    ("integrale_doublon", "done"),
    ("integrale_sans_seed", "error"),
    ("integrale_refus_puis_ok", "error"),
    ("integrale_echec_apres_doublon", "error"),
])
def test_integrale_la_suite_part(dashboard, cas, statut):
    bilan = dashboard(cas)
    assert bilan["statut"] == statut
    assert [ligne.split()[0] for ligne in bilan["lancements"]] == ["-u", "-f"]
    assert bilan["nb_jobs"] == 1


def test_integrale_code_1_arret_puis_relance(dashboard):
    bilan = dashboard("integrale_echec")
    assert bilan["statut"] == "error"
    # premier job arrêté à -u ; la relance fait -u puis -f
    assert [ligne.split()[0] for ligne in bilan["lancements"]] == ["-u", "-u", "-f"]
    assert bilan["nb_jobs"] == 2
