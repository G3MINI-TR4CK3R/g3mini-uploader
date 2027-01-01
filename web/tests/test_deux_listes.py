# -*- coding: utf-8 -*-
"""« Teams suivies » et « Tags de Teams » : analyse, documentaire, compte alternatif
caché, envoi automatique (équipes et clés inventées)."""
import json
import sys
from pathlib import Path

import pytest

ICI = Path(__file__).resolve()
WEB = ICI.parents[1]
sys.path.insert(0, str(ICI.parent))
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(ICI.parents[2]))

pytest.importorskip("pydantic")
pytest.importorskip("flask")

from core import conf, envoi  # noqa: E402

_VRAIES_EQUIPES = envoi.equipes_suivies

from test_auto_envoi import maison  # noqa: E402,F401  (fixture)
from test_cles_masquees import banc  # noqa: E402,F401  (fixture)


@pytest.fixture()
def listes(tmp_path, monkeypatch):
    """``listes(miennes, suivies)`` écrit les deux listes."""
    monkeypatch.setattr(conf, "UNIT3DBOT_JSON", tmp_path / "bot.json")
    monkeypatch.setattr(conf, "VALID_TAGS_JSON", tmp_path / "tags.json")

    def ecrire(miennes=(), suivies=()):
        conf.UNIT3DBOT_JSON.write_text(json.dumps({"uploader_tag": {"TAGS_TEAM": list(miennes)}}))
        conf.VALID_TAGS_JSON.write_text(json.dumps({"tags": list(suivies)}))

    return ecrire


def _coches(dossier: Path) -> dict:
    from core.scanner import scan_source
    for equipe in ("EQUIPE", "ABC", "AUTRE"):
        (dossier / f"Film.{equipe}.2020.1080p.WEB.H264-{equipe}.mkv").write_bytes(b"x")
    items, err, _ = scan_source(str(dossier), conf.tags_d_analyse(), {})
    assert not err
    return {i["tag"]: i["tag_valid"] for i in items}


# ── Analyse ──────────────────────────────────────────────────────────────────

def test_membre_classique_tout_est_coche(listes, tmp_path):
    listes(miennes=["EQUIPE"])
    (tmp_path / "s").mkdir()
    assert conf.tags_d_analyse() == []
    assert _coches(tmp_path / "s") == {"EQUIPE": True, "ABC": True, "AUTRE": True}


def test_les_deux_listes_comptent(listes, tmp_path):
    listes(miennes=["-equipe "], suivies=[" abc", "- ABC", ""])
    (tmp_path / "s").mkdir()
    assert conf.tags_d_analyse() == ["ABC", "EQUIPE"]
    assert _coches(tmp_path / "s") == {"EQUIPE": True, "ABC": True, "AUTRE": False}


def test_la_page_config_lit_les_teams_suivies_seules(banc, listes):
    listes(miennes=["EQUIPE"], suivies=["ABC"])
    assert banc.get("/api/settings").get_json()["valid_tags"] == ["ABC"]


# ── Documentaire ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("nom, avant, tags, attendu", [
    ("Doc.2020-ABC.mkv", False, ["ABC"], True),         # ligne déjà DOC : équipe relue
    ("Doc.2020-ABC", False, ["ABC"], True),
    ("Doc.2020-AUTRE.mkv", False, ["ABC", "DOC"], False),
    ("Doc.S01-AUTRE", True, ["ABC"], True),             # accepté par une règle du scan
])
def test_documentaire_juge_sur_sa_vraie_team(nom, avant, tags, attendu):
    from core.tmdb_search import apply_documentary_tag
    item = {"name": nom, "tag": "DOC" if not avant else "AUTRE", "tag_valid": avant}
    for _ in range(2):                                  # relance de TMDB
        apply_documentary_tag(item, {"genre_ids": [99]}, tags)
        assert (item["tag"], item["tag_valid"]) == ("DOC", attendu)


# ── Compte alternatif ────────────────────────────────────────────────────────

def _compte(banc, pid=None, cle=None) -> dict:
    contenu = banc.lire()
    contenu["uploader_tag"].update(PID_OTHER=pid, APIKEY_OTHER=cle)
    (conf.UNIT3DBOT_JSON).write_text(json.dumps(contenu))
    return banc.get("/api/settings").get_json()["second_compte"]


@pytest.mark.parametrize("pid, cle, reglage, attendu", [
    (None, None, None, (False, False)),
    (None, None, "false", (False, False)),
    (None, None, "true", (True, False)),
    ("CLE-pid", "CLE-api", None, (True, False)),
    ("CLE-pid", None, None, (True, True)),
    (None, "CLE-api", None, (True, True)),
])
def test_champs_visibles_et_un_seul_signale(banc, monkeypatch, pid, cle, reglage, attendu):
    monkeypatch.delenv("U3D_SECOND_COMPTE", raising=False)
    if reglage:
        monkeypatch.setenv("U3D_SECOND_COMPTE", reglage)
    etat = _compte(banc, pid, cle)
    assert (etat["visible"], etat["incomplet"]) == attendu


def test_enregistrer_un_seul_champ_est_accepte_et_signale(banc):
    _compte(banc)
    reponse = banc.post("/api/settings", json={
        "web": {"max_concurrent_jobs": 3},
        "unit3dbot": {"UPLOADER_TAG": {"PID_OTHER": "CLE-neuve"}}})
    assert reponse.status_code == 200 and "CLE-" not in reponse.get_data(as_text=True)
    assert reponse.get_json()["second_compte"]["incomplet"] is True
    assert json.loads(conf.WEB_CONFIG_JSON.read_text())["max_concurrent_jobs"] == 3


def test_la_page_cache_le_bloc_et_avertit_avant_d_effacer():
    html = (WEB / "templates/settings.html").read_text("utf-8")
    js = (WEB / "static/js/settings.js").read_text("utf-8")
    bloc = html[html.index('<div id="second-compte" class="d-none">'):html.index("<!-- ── Console")]
    assert "PID_OTHER" in bloc and "APIKEY_OTHER" in bloc and "config.team.hint_compte" in bloc
    assert 'classList.remove("d-none")' in js and "config.team.confirm_effacer" in js


# ── Envoi automatique ────────────────────────────────────────────────────────

@pytest.fixture()
def envoi_reel(maison, monkeypatch):
    """La maison d'``auto_envoi`` avec la vraie liste des équipes envoyées."""
    monkeypatch.setattr(envoi, "equipes_suivies", _VRAIES_EQUIPES)

    def listes(miennes=("EQUIPE",), suivies=("ABC",), **compte):
        conf.UNIT3DBOT_JSON.write_text(json.dumps(
            {"uploader_tag": {"TAGS_TEAM": list(miennes), **compte}}))
        conf.VALID_TAGS_JSON.write_text(json.dumps({"tags": list(suivies)}))

    maison.listes = listes
    listes()
    return maison


def _cocher(maison, oui=True):
    assert maison.page.post("/api/settings",
                            json={"web": {"envoi_teams_suivies": oui}}).status_code == 200


def _raison():
    return envoi.blocage(envoi.reglages())


def test_case_eteinte_teams_personnelles_seules(envoi_reel):
    assert envoi.equipes_suivies() == {"EQUIPE"}
    assert envoi_reel.activer().status_code == 200
    assert envoi_reel.auto()["accord"]["suivies"] is False
    envoi_reel.listes(miennes=())
    assert envoi.equipes_suivies() == set()


def test_case_allumee_la_fenetre_montre_les_equipes_ajoutees(envoi_reel):
    _cocher(envoi_reel)
    prevu = envoi.etat()["prevu"]
    assert (prevu["suivies"], prevu["equipes"], prevu["ajoutees"]) == (True, ["ABC", "EQUIPE"], ["ABC"])
    # La fenêtre qui ne les montrait pas ne vaut pas accord
    assert envoi_reel.activer().get_json() == {"error": "accord_different"}
    assert envoi_reel.activer(envoi_reel.accord(suivies=True)).status_code == 200
    assert _raison() is None


def test_ancien_accord_vaut_eteint_et_cocher_suspend(envoi_reel):
    envoi_reel.activer()
    conf.save_web_config({"auto_upload": {"accord": {"suivies": None}}})
    assert _raison() is None
    auto, main = envoi_reel.en_attente()
    _cocher(envoi_reel)
    assert _raison() == "accord_suivies" and not envoi.permis()
    assert auto.status == "cancelled" and main.status == "pending"


def test_decocher_restreint_tout_de_suite_et_recocher_redemande(envoi_reel):
    _cocher(envoi_reel)
    envoi_reel.activer(envoi_reel.accord(suivies=True))
    _cocher(envoi_reel, False)
    assert _raison() is None and envoi.equipes_suivies() == {"EQUIPE"}
    _cocher(envoi_reel)
    assert _raison() == "accord_suivies"


def test_teams_suivies_vides_case_allumee_rien_de_plus(envoi_reel):
    envoi_reel.listes(suivies=())
    _cocher(envoi_reel)
    assert envoi.equipes_suivies() == {"EQUIPE"}


@pytest.mark.parametrize("suivies", [(), ("ABC",)])
def test_tags_de_teams_vides_rien_ne_part_meme_case_allumee(envoi_reel, suivies):
    # Sans « Tags de Teams », la CLI enverrait les Teams suivies en « Release perso »
    envoi_reel.listes(miennes=(), suivies=suivies)
    _cocher(envoi_reel)
    assert envoi.equipes_suivies() == set() and envoi.etat()["manque"] == "equipes_vides"
    assert envoi_reel.activer(envoi_reel.accord(suivies=True)).status_code == 409


def test_teams_suivies_illisibles_n_ajoutent_rien(envoi_reel):
    _cocher(envoi_reel)
    conf.VALID_TAGS_JSON.write_bytes(b'{"tags": ["\xff"]}')
    assert envoi.equipes_suivies() == {"EQUIPE"} and envoi.etat()["prevu"]["ajoutees"] == []


@pytest.mark.parametrize("compte", [{"PID_OTHER": "CLE-pid"}, {"APIKEY_OTHER": "CLE-api"}])
def test_un_seul_champ_du_compte_suspend_si_la_case_est_allumee(envoi_reel, compte):
    envoi_reel.listes(**compte)
    assert envoi_reel.activer().status_code == 200      # case éteinte : sans effet
    _cocher(envoi_reel)
    assert _raison() == "second_compte_incomplet"
    assert envoi_reel.activer(envoi_reel.accord(suivies=True)).get_json() == {
        "error": "second_compte_incomplet"}
    envoi_reel.listes(PID_OTHER="CLE-pid", APIKEY_OTHER="CLE-api")
    assert envoi_reel.activer(envoi_reel.accord(suivies=True)).status_code == 200
    assert _raison() is None


def test_docker_ne_parle_pas_du_second_compte():
    """Les deux clés enregistrées suffisent à montrer le bloc : voir plus haut."""
    racine = ICI.parents[2]
    for nom in ("docker-compose.yml", ".env.example"):
        texte = (racine / nom).read_text("utf-8").lower()
        assert "second_compte" not in texte and "alternatif" not in texte
