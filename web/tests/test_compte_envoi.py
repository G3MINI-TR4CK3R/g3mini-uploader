# -*- coding: utf-8 -*-
"""Le compte et « release perso » suivent l'équipe du nom réellement envoyé."""
import json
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
from unit3dup.media_manager import remise, verification  # noqa: E402
from unit3dup.pvtTracker import Unit3d  # noqa: E402

DEBUT = "Film.2001.VFF.1080p.BluRay.x264-"
PRINCIPAL = ("pid_bidon", banc.CLE_API)
SECOND = ("pid_autre", "cle_autre")
UN_COMPTE = {"TAGS_TEAM": ["EQUIPE"]}
DEUX_COMPTES = {**UN_COMPTE, "PID_OTHER": SECOND[0], "APIKEY_OTHER": SECOND[1]}
PID_SEUL = {**UN_COMPTE, "PID_OTHER": SECOND[0], "APIKEY_OTHER": "  "}
CLE_SEULE = {**UN_COMPTE, "APIKEY_OTHER": SECOND[1]}
SANS_CLE = "PID alternatif enregistré sans sa clé API"
SANS_PID = "clé API alternative enregistrée sans son PID"


class DeuxComptes(banc.FauxTracker):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.comptes = {banc.CLE_API: "principal", SECOND[1]: "second"}
        self.cles_envoi = []

    def post(self, req):
        self.cles_envoi.append(self._cle(req))
        super().post(req)


@pytest.fixture
def lancer(monkeypatch, tmp_path):
    """Vraie CLI sur un fichier de ``fichier`` ; ``envoye`` : nom corrigé dans la fenêtre."""
    monkeypatch.setattr(banc, "FauxTracker", DeuxComptes)

    def _lancer(equipe, fichier, envoye=None, attendu=True, pannes=None):
        nom = DEBUT + fichier + ".mkv"

        def preparer(medias, config):
            medias.mkdir(parents=True, exist_ok=True)
            (medias / nom).write_bytes(b"v" * 40000)

        variables = {}
        if envoye:
            variables = {"U3D_CUSTOM_RELEASE_NAME": DEBUT + envoye,
                         "U3D_NOMS_CONFIRMES": json.dumps([DEBUT + envoye])}
        journal = tmp_path / "journal.jsonl"
        run = banc.lancer_cli(tmp_path, (), option="-u", preparer=preparer, cible=nom,
                              equipe=equipe, envoi_attendu=attendu, pannes=pannes,
                              variables={**variables, "U3D_RESULT_FILE": str(journal)})
        run.fin = json.loads(journal.read_text(encoding="utf-8").splitlines()[-1])
        run.archive = tmp_path / "config" / "archive" / "GEMINI" / f"{nom}.torrent"
        return run

    return _lancer


def _verifier_compte(run, compte, perso):
    """Envoi, .torrent et annonce mise en seed : tout avec le même compte."""
    pid, cle = compte
    sortie = run.proc.stdout + run.proc.stderr
    assert run.fin["resultat"] == "en_seed", sortie
    assert run.tracker.cles_envoi == [cle]
    (champs, _), = run.tracker.formulaires
    assert champs["personal_release"] == perso
    assert {c for genre, c in run.tracker.acces if genre == "torrent"} == {cle}
    torrent = banc.bencode2.bdecode(run.archive.read_bytes())
    assert torrent[b"announce"] == f"{run.tracker.url}/announce/{pid}".encode()


@pytest.mark.parametrize("equipe,fichier,envoye,compte,perso", [
    (UN_COMPTE, "EQUIPE", None, PRINCIPAL, "1"),
    (UN_COMPTE, "AMIE", None, PRINCIPAL, "0"),
    (DEUX_COMPTES, "EQUIPE", None, PRINCIPAL, "1"),
    (DEUX_COMPTES, "AMIE", None, SECOND, "0"),
    (DEUX_COMPTES, "EQUIPE", "AMIE", SECOND, "0"),
    (DEUX_COMPTES, "AMIE", "EQUIPE", PRINCIPAL, "1"),
    (PID_SEUL, "EQUIPE", None, PRINCIPAL, "1"),
    (CLE_SEULE, "EQUIPE", None, PRINCIPAL, "1"),
    (PID_SEUL, "AMIE", "EQUIPE", PRINCIPAL, "1"),
], ids=["membre_sa_team", "membre_autre_team", "deux_sa_team", "deux_autre_team",
        "nom_corrige_vers_autre", "nom_corrige_vers_sienne", "pid_seul_sa_team",
        "cle_seule_sa_team", "pid_seul_corrige_vers_sienne"])
def test_le_compte_suit_le_nom_envoye(lancer, equipe, fichier, envoye, compte, perso):
    _verifier_compte(lancer(equipe, fichier, envoye), compte, perso)


@pytest.mark.parametrize("equipe,motif", [(PID_SEUL, SANS_CLE), (CLE_SEULE, SANS_PID)])
@pytest.mark.parametrize("fichier,envoye", [("AMIE", None), ("EQUIPE", "AMIE")])
def test_second_compte_incomplet_rien_ne_part(lancer, equipe, motif, fichier, envoye):
    run = lancer(equipe, fichier, envoye, attendu=False)
    assert run.tracker.envois == [] and not run.qbit.ajouts
    assert not run.archive.exists()  # refusé avant le torrent
    assert (run.fin["resultat"], run.fin["envoi_parti"], run.code) == ("erreur", False, 1)
    assert motif in run.fin["detail"] and "rien n'est parti" in run.fin["detail"]


@pytest.mark.parametrize("fichier,envoye,compte", [
    ("EQUIPE", "AMIE", SECOND), ("AMIE", "EQUIPE", PRINCIPAL),
])
def test_envoi_incertain_verifie_avec_le_compte_du_nom(lancer, fichier, envoye, compte):
    run = lancer(DEUX_COMPTES, fichier, envoye, pannes={"Film": "500"})
    _verifier_compte(run, compte, "1" if compte == PRINCIPAL else "0")
    assert {cle for genre, cle in run.tracker.acces if genre != "recherche"} == {compte[1]}
    assert run.tracker.acces[-1] == ("torrent", compte[1])


# ── Sans lancer la CLI ────────────────────────────────────────────────────────

@pytest.fixture
def reglages(monkeypatch):
    def poser(equipe):
        tags = SimpleNamespace(**{"TAGS_TEAM": [], "PID_OTHER": None, "APIKEY_OTHER": None, **equipe})
        monkeypatch.setattr(trackers, "config_settings", SimpleNamespace(
            uploader_tag=tags,
            tracker_config=SimpleNamespace(Gemini_PID=PRINCIPAL[0], Gemini_APIKEY=PRINCIPAL[1])))
    return poser


@pytest.mark.parametrize("equipe", [DEUX_COMPTES, PID_SEUL, CLE_SEULE])
def test_les_lectures_prennent_le_compte_principal(reglages, equipe):
    reglages(equipe)
    tracker = Unit3d(tracker_name="GEMINI")
    assert (tracker.pass_key, tracker.api_token) == PRINCIPAL
    assert tracker.headers["Authorization"] == f"Bearer {PRINCIPAL[1]}" and "api_token" not in tracker.params


def test_liste_vide_le_second_compte_prend_tout(reglages):
    reglages({**DEUX_COMPTES, "TAGS_TEAM": []})
    assert trackers.get_credentials_for_release(DEBUT + "EQUIPE") == SECOND


def test_verification_compte_incomplet_reste_a_revoir(reglages, monkeypatch):
    reglages(PID_SEUL)
    monkeypatch.setattr(verification, "trackers_api_data", {"GEMINI": {"url": "http://t.invalid"}})
    monkeypatch.setattr(verification, "_lire", lambda *_: pytest.fail("tracker interrogé"))
    release = SimpleNamespace(tracker="GEMINI", nom_envoye=DEBUT + "AMIE")
    with pytest.raises(verification._Incertain, match=SANS_CLE) as echec:
        verification._chercher(release, 1)
    assert echec.value.revoir


@pytest.mark.parametrize("equipe,fichier,cle,relue", [
    (DEUX_COMPTES, "AMIE", SECOND[1], True),
    (DEUX_COMPTES, "EQUIPE", PRINCIPAL[1], False),
    (UN_COMPTE, "AMIE", PRINCIPAL[1], False),
])
def test_remise_le_lien_est_celui_du_compte_du_nom(reglages, monkeypatch, equipe, fichier, cle, relue):
    reglages(equipe)
    monkeypatch.setattr(remise, "_attributs", lambda url, c, numero: {"download_link": f"lien/{c}"})
    lien, choisie = remise._compte_du_nom("u", 1, DEBUT + fichier, PRINCIPAL[1],
                                          {"download_link": "lien/lu"})
    assert (lien, choisie) == (f"lien/{cle}" if relue else "lien/lu", cle)


def test_remise_compte_incomplet_refusee(reglages):
    reglages(CLE_SEULE)
    with pytest.raises(remise._Echec, match=SANS_PID):
        remise._compte_du_nom("u", 1, DEBUT + "AMIE", PRINCIPAL[1], {"download_link": "lien"})
