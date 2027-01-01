# -*- coding: utf-8 -*-
"""Envoi automatique : rien ne part sans accord, équipe, réglages réunis et intervalle écoulé."""
import json
import subprocess
import sys
import time
import uuid
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

import pytest

ICI = Path(__file__).resolve()
sys.path.insert(0, str(ICI.parent))
sys.path.insert(0, str(ICI.parents[1]))
sys.path.insert(0, str(ICI.parents[2]))

pytest.importorskip("pydantic")
flask = pytest.importorskip("flask")

from core import conf, db, envoi  # noqa: E402

_VRAIES_EQUIPES = envoi.equipes_suivies
_VRAIE_DUE = envoi.vague_due
from test_collections_auto import Banc, _Q  # noqa: E402


@pytest.fixture()
def banc(tmp_path, monkeypatch):
    from core import job, serie
    b = Banc(tmp_path, monkeypatch)
    b.equipes = {"BONNE"}
    monkeypatch.setattr(serie, "_arret", None)
    monkeypatch.setattr(envoi, "_coupe", False, raising=False)
    # Le fil qui lance les jobs reste endormi : il viderait la file regardée ici
    monkeypatch.setattr(job, "_max_concurrent", lambda: 0)
    monkeypatch.setattr(job, "add_to_queue_state", lambda *a: None)
    monkeypatch.setattr(job, "remove_from_queue_state", lambda i: b.en_file.pop(i, None))
    for n, (titre, annee) in enumerate((("Heat", 1995), ("Ronin", 1998)), 1):
        b.tmdb.ajouter(n, titre, annee)
    ids = set(job._jobs)
    yield b
    for jid in set(job._jobs) - ids:
        del job._jobs[jid]


def video(banc, chemin: str) -> str:
    p = banc.source / chemin
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * 1024)
    return str(p)


def film(banc, nom, equipe="BONNE") -> str:
    return video(banc, f"{nom}.1080p.WEB.H264-{equipe}.mkv")


def envoyes(banc, **options) -> list:
    banc.cycle(**options)
    return [Path(j["path"]).name.split(".1080p")[0] for j in banc.jobs]


# ── Équipe : recalculée sur chaque chemin envoyé ─────────────────────────────

def test_equipe_hors_liste_jamais_envoyee(banc):
    film(banc, "Alien.1979", "AUTRE")
    film(banc, "Heat.1995")
    film(banc, "Ronin.1998", "bonne")      # la casse ne compte pas
    assert envoyes(banc) == ["Heat.1995", "Ronin.1998"]


def test_les_tags_de_filtrage_ne_decident_pas(banc, monkeypatch):
    monkeypatch.setattr(banc.autoscan, "tags_d_analyse", lambda: ["AUTRE"])
    film(banc, "Alien.1979", "AUTRE")
    film(banc, "Heat.1995")
    assert envoyes(banc) == ["Heat.1995"]


def test_liste_vide_rien_ne_part(banc):
    banc.equipes = set()
    film(banc, "Heat.1995")
    assert envoyes(banc) == []
    assert banc.autoscan.get_status()["envoi"]["raison"] == "equipes_vides"


SAISONS = {"complete_or_season": {"enabled": True, "require_valid_tag": True}}


def test_une_regle_du_scan_ne_rend_pas_l_equipe_valide(banc):
    banc.reglages["rules"] = {"complete_or_season": {"enabled": True, "require_valid_tag": False}}
    video(banc, "Lost.S02.1080p.WEB.H264-AUTRE/Lost.S02E01.1080p.WEB.H264-AUTRE.mkv")
    assert envoyes(banc) == []


def test_le_dossier_ne_donne_pas_son_equipe_au_s01e01(banc):
    banc.reglages["rules"] = SAISONS
    video(banc, "Lost.S01.1080p.WEB.H264-BONNE/Lost.S01E01.1080p.WEB.H264-AUTRE.mkv")
    assert envoyes(banc) == []


@pytest.mark.parametrize("equipe, attendu", [("AUTRE", 0), ("BONNE", 2)])
def test_collection_tout_ou_rien(banc, equipe, attendu):
    video(banc, "Saga.1080p.WEB.H264-BONNE/Heat.1995.1080p.WEB.H264-BONNE.mkv")
    video(banc, f"Saga.1080p.WEB.H264-BONNE/Ronin.1998.1080p.WEB.H264-{equipe}.mkv")
    assert len(envoyes(banc)) == attendu


def integrale(banc, deuxieme="BONNE"):
    racine = "Lost.INTEGRALE.1080p.WEB.H264-BONNE"
    for saison, equipe in ((1, "BONNE"), (2, deuxieme), (3, "BONNE")):
        nom = f"Lost.S0{saison}.1080p.WEB.H264-{equipe}"
        video(banc, f"{racine}/{nom}/Lost.S0{saison}E01.1080p.WEB.H264-{equipe}.mkv")
    banc.reglages["rules"] = {"integrale": {"enabled": True, "upload_seasons": True}}


@pytest.mark.parametrize("equipe, attendu", [("AUTRE", 0), ("BONNE", 1)])
def test_integrale_tout_ou_rien(banc, equipe, attendu):
    integrale(banc, equipe)
    assert len(envoyes(banc)) == attendu


def test_le_tag_de_la_ligne_ne_compte_pas(banc):
    """Un documentaire porte « DOC » : seul le nom sur le disque décide."""
    bon, autre = film(banc, "Heat.1995"), film(banc, "Alien.1979", "AUTRE")
    item = {"id": "a", "name": "x", "type": "file", "tag_valid": True}
    assert envoi.equipes_valides({**item, "path": bon, "tag": "DOC"})
    assert not envoi.equipes_valides({**item, "path": autre, "tag": "BONNE"})


@pytest.mark.parametrize("section, attendu", [
    ({"TAGS_TEAM": ["bonne", " Autre ", ""]}, {"BONNE", "AUTRE"}),
    ({"TAGS_TEAM": []}, set()),
    ({"TAGS_TEAM": "BONNE"}, set()),
    ({}, set()),
    (None, set()),
    ("abime", set()),
])
def test_equipes_suivies_lues_dans_les_tags_d_equipe(monkeypatch, section, attendu):
    monkeypatch.setattr(conf, "load_unit3dbot", lambda: {"UPLOADER_TAG": section})
    monkeypatch.setattr(conf, "tags_d_analyse", lambda: ["FILTRAGE"])
    assert _VRAIES_EQUIPES() == attendu


# ── Accord et conditions, relus à chaque vague ───────────────────────────────

def raison(banc):
    return banc.autoscan.get_status()["envoi"]["raison"]


@pytest.mark.parametrize("changer, code", [
    (lambda r: r["auto_upload"].pop("accord"), "accord_absent"),
    (lambda r: r["auto_upload"]["accord"].update(dossier="/ailleurs"), "accord_perime"),
    (lambda r: r.update(recursive_scan=True), "accord_perime"),
    (lambda r: r.update(confirm_mode=True), "confirmation"),
    (lambda r: r["auto_upload"].update(max_per_run="5"), "max_invalide"),
])
def test_suspendu_rien_ne_part_l_analyse_continue(banc, changer, code):
    film(banc, "Heat.1995")
    changer(banc.reglages)
    assert envoyes(banc) == [] and raison(banc) == code
    assert [e for e, _ in banc.evenements if e == "auto_scan_done"]
    assert [d["raison"] for e, d in banc.evenements if e == "auto_scan_envoi"][-1] == code


def test_controle_des_doublons_coupe(banc, monkeypatch):
    film(banc, "Heat.1995")
    monkeypatch.setattr(conf, "load_unit3dbot",
                        lambda: {"USER_PREFERENCES": {"DUPLICATE_ON": "false"}})
    assert envoyes(banc) == [] and raison(banc) == "doublons_coupes"


def test_apres_une_suspension_un_intervalle_complet(banc):
    film(banc, "Heat.1995")
    banc.reglages["confirm_mode"] = True
    assert envoyes(banc) == []
    banc.reglages["confirm_mode"] = False
    assert envoyes(banc, vague=False) == []
    assert envoyes(banc) == ["Heat.1995"]


@pytest.mark.parametrize("changer", [
    lambda r: r.update(auto_upload={"enabled": False}),
    lambda r: r.update(source_folder="/ailleurs"),
], ids=["coupe", "autre_dossier"])
def test_coupe_en_pleine_vague(banc, monkeypatch, changer):
    from core import job
    for nom in ("Alien.1979", "Heat.1995", "Ronin.1998"):
        film(banc, nom)

    def ajouter(j, **_):
        banc.jobs.append(j.item)
        changer(banc.reglages)

    monkeypatch.setattr(job, "ajouter_job", ajouter)
    assert envoyes(banc) == ["Alien.1979"]


def en_pleine_vague(banc, monkeypatch, changer):
    """``changer`` s'exécute juste après le premier ajout."""
    from core import job

    def ajouter(j, **_):
        banc.jobs.append(j.item)
        if len(banc.jobs) == 1:
            changer()

    monkeypatch.setattr(job, "ajouter_job", ajouter)


def test_equipe_retiree_en_pleine_vague(banc, monkeypatch):
    banc.equipes = {"BONNE", "DEUX"}
    film(banc, "Alien.1979")
    film(banc, "Heat.1995", "DEUX")
    film(banc, "Ronin.1998")
    en_pleine_vague(banc, monkeypatch, lambda: banc.equipes.discard("DEUX"))
    assert envoyes(banc) == ["Alien.1979", "Ronin.1998"]


def couper_puis_reactiver(banc, monkeypatch, maximum):
    def ecrire(data):
        banc.reglages = conf._deep_merge(banc.reglages, data)

    monkeypatch.setattr(conf, "save_web_config", ecrire)
    cfg = envoi.reglages()
    envoi.couper()
    assert envoi.activer({"dossier": cfg["source_folder"], "sous_dossiers": False,
                          "intervalle": cfg["auto_scan"].get("interval_minutes"),
                          "max": maximum}) is None


def suspendre_puis_reprendre(banc, monkeypatch):
    banc.equipes.clear()
    envoi.verifier()
    banc.equipes.add("BONNE")
    envoi.verifier()


def baisser_le_maximum(banc, monkeypatch):
    banc.reglages["auto_upload"]["max_per_run"] = 1


@pytest.mark.parametrize("changer", [
    lambda b, m: couper_puis_reactiver(b, m, 1),
    lambda b, m: couper_puis_reactiver(b, m, 50),
    suspendre_puis_reprendre,
    baisser_le_maximum,
], ids=["reactive_a_1", "reactive_a_50", "suspendu_puis_repris", "maximum_baisse"])
def test_la_vague_entamee_ne_survit_pas_a_son_accord(banc, monkeypatch, changer):
    for nom in ("Alien.1979", "Heat.1995", "Ronin.1998"):
        film(banc, nom)
    en_pleine_vague(banc, monkeypatch, lambda: changer(banc, monkeypatch))
    assert envoyes(banc) == ["Alien.1979"]


def test_le_disque_est_lu_hors_du_verrou_et_la_liste_une_fois(banc, monkeypatch):
    from core import serie
    lus, listes, souffles = [], [], []

    def disque(fonction, *args):
        lus.append(serie.verrou._is_owned())
        return fonction(*args)

    def equipes():
        listes.append(1)
        return set(banc.equipes)

    monkeypatch.setattr(envoi, "disque", disque, raising=False)
    monkeypatch.setattr(envoi, "equipes_suivies", equipes)
    monkeypatch.setattr(banc.autoscan, "souffler", lambda: souffles.append(1), raising=False)

    def passage(*noms):
        for nom in noms:
            film(banc, nom, "AUTRE")
        lus.clear(), listes.clear(), souffles.clear()
        assert envoyes(banc) == []
        return len(lus), len(listes), len(souffles)

    un = passage("Alien.1979")
    cinq = passage("Brazil.1985", "Cube.1997", "Dune.1984", "Heat.1995")
    assert (un[0], un[2], cinq[0], cinq[2]) == (1, 1, 5, 5)
    assert un[1] == cinq[1] and not any(lus)


def test_l_historique_n_annonce_pas_de_reprise_envoi_suspendu(banc, monkeypatch):
    from routes import history
    monkeypatch.setattr(history, "load_web_config", lambda: banc.reglages)
    ligne = {"outcome": "erreur", "motif": "limite", "reprises": 0}
    assert history._reprise(ligne) == {"n": 1, "max": 5}
    banc.equipes.clear()
    assert history._reprise(ligne) is None


# ── Une vague au plus par intervalle ─────────────────────────────────────────

def test_une_vague_par_intervalle(banc, monkeypatch):
    film(banc, "Heat.1995")
    assert envoyes(banc) == ["Heat.1995"]
    film(banc, "Ronin.1998")
    # Enregistrement, redémarrage : l'heure en base tient
    assert envoyes(banc, vague=False) == []
    assert envoyes(banc, vague=False) == []
    etat = banc.autoscan.get_status()["envoi"]
    assert etat["envoyes"] == 1 and etat["derniere"] and etat["prochaine"] > etat["derniere"]
    plus_tard = time.time() + 3601
    monkeypatch.setattr(time, "time", lambda: plus_tard)
    assert "Ronin.1998" in envoyes(banc, vague=False)


@pytest.mark.parametrize("repere", [None, 10 ** 12])
def test_heure_inconnue_ou_future_ramenee_a_maintenant(banc, repere):
    film(banc, "Heat.1995")
    banc.etats["envoi_auto"] = {"repere": repere}
    assert envoyes(banc, vague=False) == []
    assert abs(banc.etats["envoi_auto"]["repere"] - time.time()) < 5


def test_un_reveil_ne_repousse_pas_la_vague(banc):
    banc.etats["envoi_auto"] = {"repere": time.time() - 3000}
    assert 590 < banc.autoscan._attente(3600) <= 600
    banc.etats["envoi_auto"] = {"repere": time.time() - 7200}   # manquée : pas de boucle serrée
    assert banc.autoscan._attente(3600) == 3600
    banc.reglages["auto_upload"] = {"enabled": False}
    assert banc.autoscan._attente(3600) == 3600


# ── Maximum compté en commandes d'envoi ──────────────────────────────────────

def commandes(banc) -> int:
    from core.job import Job
    return sum(len(Job(j, "u", False)._commands()) for j in banc.jobs)


def saison(banc, nom):
    video(banc, f"{nom}.S01.1080p.WEB.H264-BONNE/{nom}.S01E01.1080p.WEB.H264-BONNE.mkv")


def test_maximum_compte_les_commandes(banc):
    banc.reglages["rules"] = SAISONS
    banc.reglages["auto_upload"]["max_per_run"] = 3
    film(banc, "Alien.1979")
    saison(banc, "Lost")            # -u S01E01 puis -f
    film(banc, "Ronin.1998")
    assert envoyes(banc) == ["Alien.1979", "Lost.S01"] and commandes(banc) == 3


def test_le_trop_gros_part_seul_et_entier(banc):
    integrale(banc)
    film(banc, "Ronin.1998")
    banc.reglages["auto_upload"]["max_per_run"] = 1
    assert len(envoyes(banc)) == 1 and banc.jobs[0]["type"] == "integrale" and commandes(banc) == 5
    assert banc.autoscan.get_status()["envoi"]["envoyes"] == 5


def test_le_trop_gros_attend_si_la_vague_a_commence(banc):
    integrale(banc)
    film(banc, "Alien.1979")
    film(banc, "Ronin.1998")
    banc.reglages["auto_upload"]["max_per_run"] = 2
    assert envoyes(banc) == ["Alien.1979", "Ronin.1998"]


# ── Jobs en attente, relance, file restaurée ─────────────────────────────────

def le_job(chemin, *, auto=True):
    from core import job
    return job.Job({"id": str(uuid.uuid4()), "name": Path(chemin).name, "path": chemin,
                    "type": "file", **({"auto": True} if auto else {})}, "unit3dup", True)


@pytest.mark.parametrize("allume", [True, False])
def test_relance_automatique(banc, monkeypatch, allume):
    from core import job
    banc.reglages["auto_upload"]["enabled"] = allume
    monkeypatch.setattr(conf, "load_web_config", lambda: {"auto_retry_on_error": True})
    ajoutes = []
    monkeypatch.setattr(job, "ajouter_job", lambda j, **_: ajoutes.append(j.item.get("auto")) or "essai")
    chemin = film(banc, "Heat.1995")
    job._auto_retry(le_job(chemin))
    job._auto_retry(le_job(chemin, auto=False))
    assert ajoutes == ([True, None] if allume else [None])


@pytest.mark.parametrize("cas", ["allume", "coupe", "equipe"])
def test_file_restauree(banc, monkeypatch, cas):
    from core import job, resultats
    auto = le_job(film(banc, "Heat.1995", "AUTRE" if cas == "equipe" else "BONNE"))
    main = le_job(film(banc, "Ronin.1998"), auto=False)
    banc.en_file = {j.id: j.item for j in (auto, main)}
    if cas == "coupe":
        banc.reglages["auto_upload"] = {"enabled": False}
    monkeypatch.setattr(conf, "load_queue_state", lambda: dict(banc.en_file))
    monkeypatch.setattr(conf, "load_web_config", lambda: {})
    monkeypatch.setattr(resultats, "arreter_ancien", lambda _: True)
    monkeypatch.setattr(job, "_job_queue", [])
    monkeypatch.setattr(job, "_jobs", {})
    job._restore_queue()
    attendus = [auto.id, main.id] if cas == "allume" else [main.id]
    assert job._job_queue == attendus == list(job._jobs) == list(banc.en_file)


# ── Un job automatique ne pose jamais de question ────────────────────────────

@pytest.mark.parametrize("auto", [True, False])
def test_job_sans_confirm_ni_entree(banc, monkeypatch, auto):
    from core import job, resultats
    vus = []

    def popen(cmd, **options):
        vus.append((cmd, options))
        return SimpleNamespace(poll=lambda: 0, wait=lambda: 0, returncode=0, pid=0)

    monkeypatch.setattr(job.subprocess, "Popen", popen)
    monkeypatch.setattr(resultats, "noter_lancement", lambda *a: None)
    monkeypatch.setattr(resultats, "noter_processus", lambda *a: None)
    monkeypatch.setenv("U3D_AUTO", "1")     # rien ne vient du serveur lui-même
    j = le_job(film(banc, "Heat.1995"), auto=auto)
    j._run_pty(j._commands()[0])
    (cmd, options), = vus
    assert ("-confirm" in cmd) is not auto
    assert options["env"].get("U3D_AUTO") == ("1" if auto else None)
    assert (options["stdin"] == subprocess.DEVNULL) is auto


@pytest.fixture()
def cli(monkeypatch):
    conf.charger_cli()
    monkeypatch.setenv("U3D_AUTO", "1")
    lectures = []
    monkeypatch.setattr("builtins.input", lambda *a: lectures.append(1) or "c")
    return lectures


def test_aucune_question_en_automatique(cli):
    from common.external_services.igdb.client import IGDBViewer
    from common.external_services.theMovieDB.core.api import DbOnline
    from common.resultat import QuestionSansReponse
    from unit3dup.duplicate import Duplicate
    from unit3dup.media_manager.VideoManager import VideoManager
    from view import custom_console

    assert Duplicate.user_choose() is True      # doublon : rien ne part
    for question in (lambda: DbOnline.manual_search(None),
                     lambda: custom_console.user_input("TMDB"),
                     lambda: custom_console.user_input_str("YouTube"),
                     lambda: custom_console.wait_for_user_confirmation("YouTube"),
                     lambda: IGDBViewer.input_manager("IGDB"),
                     lambda: VideoManager._confirmer(None, "Nom")):
        with pytest.raises(QuestionSansReponse):
            question()
    assert cli == []


def test_a_la_main_les_questions_restent(cli, monkeypatch):
    from unit3dup.duplicate import Duplicate
    from view import custom_console
    monkeypatch.delenv("U3D_AUTO")
    assert Duplicate.user_choose() is False and cli == [1]
    monkeypatch.setattr("builtins.input", lambda *a: "12")
    assert custom_console.user_input("TMDB") == 12


def _contenu(tmp_path):
    return SimpleNamespace(torrent_name="Heat", torrent_path=str(tmp_path), file_name="Heat.mkv",
                           tmdb_id=0, category="movie", release_year=None,
                           guess_filename=SimpleNamespace(guessit_year=1995))


def test_question_dans_le_lot_release_ignoree(cli, tmp_path):
    from common.resultat import QuestionSansReponse, Resultat
    from unit3dup.media_manager.lot import Lot

    def etape(release):
        try:
            raise QuestionSansReponse("numéro TMDB introuvable")
        except Exception:       # ne doit pas la retenir
            pytest.fail("question avalée")

    release, = Lot(Namespace(noseed=False, watcher=False)).traiter(
        [_contenu(tmp_path)], etape, "gemini", str(tmp_path))
    assert release.resultat is Resultat.IGNORE and not release.envoi_parti
    assert "rien n'est parti" in release.detail


def test_sans_numero_tmdb_rien_ne_part(cli, monkeypatch, tmp_path):
    """SKIP_TMDB ou cache : aucun numéro et aucune question."""
    from common.resultat import Resultat
    from unit3dup.media_manager import VideoManager as module

    class Envoi:
        def __init__(self, **_):
            pass

        def classer(self):
            pass

        def raison_a_confirmer(self, *_):
            return ""

    monkeypatch.setattr(module, "UploadBot", Envoi)
    monkeypatch.setattr(module.UserContent, "is_preferred_language", lambda **_: True)
    monkeypatch.setattr(module.UserContent, "torrent", lambda **_: None)
    monkeypatch.setattr(module.UserContent, "is_duplicate", lambda **_: False)
    monkeypatch.setattr(module, "DbOnline",
                        lambda **_: SimpleNamespace(media_result=SimpleNamespace(video_id=0)))
    release = SimpleNamespace(content=_contenu(tmp_path), archive_path="x", resultat=None, detail="")
    cli_args = Namespace(watcher=False, noup=False, duplicate=False, notitle=None, confirm=False)
    module.VideoManager([], cli_args)._traiter(release, "gemini", [])
    assert release.resultat is Resultat.IGNORE and "TMDB" in release.detail


# ── Routes ───────────────────────────────────────────────────────────────────

class Maison:
    """Les vraies routes et un vrai web_config.json, à part."""

    def __init__(self, tmp_path, monkeypatch):
        from core import autoscan
        from routes.autoscan_bp import bp as autoscan_bp
        from routes.settings import bp as settings_bp
        self.fichier, self.source = tmp_path / "web_config.json", tmp_path / "source"
        self.source.mkdir()
        self.equipes, self.etats, self.reveils = {"BONNE"}, {}, []
        monkeypatch.setattr(conf, "WEB_CONFIG_JSON", self.fichier)
        monkeypatch.setattr(conf, "VALID_TAGS_JSON", tmp_path / "tags.json")
        monkeypatch.setattr(conf, "UNIT3DBOT_JSON", tmp_path / "bot.json")
        monkeypatch.setattr(conf, "CONFIG_ROOT", tmp_path)
        monkeypatch.setattr(envoi, "equipes_suivies", lambda: set(self.equipes))
        monkeypatch.setattr(envoi, "_publie", None)
        monkeypatch.setattr(envoi, "_coupe", False, raising=False)
        monkeypatch.setattr(db, "db_state_get", lambda cle: dict(self.etats.get(cle, {})))
        monkeypatch.setattr(db, "db_state_set", lambda cle, etat: self.etats.update({cle: etat}))
        monkeypatch.setattr(autoscan, "wakeup", lambda: self.reveils.append(1))
        conf._invalidate_cfg_cache()
        conf.save_web_config({"source_folder": str(self.source), "auto_scan": {"enabled": True}})
        app = flask.Flask(__name__)
        app.register_blueprint(autoscan_bp)
        app.register_blueprint(settings_bp)
        self.page = app.test_client()

    def accord(self, **change) -> dict:
        return {"dossier": str(self.source), "sous_dossiers": False, "intervalle": 60, "max": 5,
                **change}

    def activer(self, accord=None):
        return self.page.post("/api/autoscan/envoi",
                              json={"actif": True, "accord": accord or self.accord()})

    def auto(self) -> dict:
        return json.loads(self.fichier.read_text("utf-8"))["auto_upload"]

    def en_attente(self):
        from core import job
        chemin = self.source / f"Heat.1995.{_Q}.mkv"
        chemin.write_bytes(b"x")
        auto, main = le_job(str(chemin)), le_job(str(chemin), auto=False)
        job._jobs.update({auto.id: auto, main.id: main})
        return auto, main


@pytest.fixture()
def maison(tmp_path, monkeypatch):
    from core import job
    monkeypatch.setattr(job, "remove_from_queue_state", lambda *_: None)
    monkeypatch.setattr(job, "_jobs", {})
    m = Maison(tmp_path, monkeypatch)
    yield m
    conf._invalidate_cfg_cache()


def test_activer_enregistre_l_accord_et_attend_un_intervalle(maison):
    reponse = maison.activer(maison.accord(max=12))
    assert reponse.status_code == 200
    auto = maison.auto()
    assert auto["enabled"] is True and auto["max_per_run"] == 12
    assert auto["accord"]["dossier"] == str(maison.source)
    assert auto["accord"]["sous_dossiers"] is False and auto["accord"]["le"]
    assert not _VRAIE_DUE(3600) and maison.reveils == [1]
    etat = reponse.get_json()["envoi"]
    assert set(etat) == {"actif", "raison", "dossier", "max", "derniere", "prochaine", "envoyes",
                         "manque", "prevu"}
    assert etat["actif"] and etat["raison"] is None and etat["prochaine"] and not etat["derniere"]


@pytest.mark.parametrize("change", [
    {"dossier": "/ailleurs"}, {"sous_dossiers": True}, {"sous_dossiers": 0}, {"intervalle": 30},
    {"intervalle": "60"},
])
def test_accord_different_refuse(maison, change):
    reponse = maison.activer(maison.accord(**change))
    assert (reponse.status_code, reponse.get_json()) == (409, {"error": "accord_different"})
    assert maison.auto()["enabled"] is False


@pytest.mark.parametrize("maximum", [0, 51, "5", True, None])
def test_maximum_de_1_a_50(maison, maximum):
    reponse = maison.activer(maison.accord(max=maximum))
    assert (reponse.status_code, reponse.get_json()) == (409, {"error": "max_invalide"})


@pytest.mark.parametrize("casser, code", [
    (lambda m: conf.save_web_config({"auto_scan": {"enabled": False}}), "auto_scan_eteint"),
    (lambda m: conf.save_web_config({"source_folder": ""}), "sans_dossier"),
    (lambda m: m.equipes.clear(), "equipes_vides"),
    (lambda m: conf.UNIT3DBOT_JSON.write_text(
        json.dumps({"user_preferences": {"DUPLICATE_ON": "false"}})), "doublons_coupes"),
    (lambda m: conf.save_web_config({"confirm_mode": True}), "confirmation"),
    (lambda m: m.fichier.write_text("{abime"), "reglages_illisibles"),
])
def test_activation_refusee(maison, casser, code):
    casser(maison)
    reponse = maison.activer()
    assert (reponse.status_code, reponse.get_json()) == (409, {"error": code})


@pytest.mark.parametrize("corps", [None, [], {}, {"actif": "oui"}, {"actif": 1}])
def test_corps_invalide(maison, corps):
    assert maison.page.post("/api/autoscan/envoi", json=corps).status_code == 400


def test_couper_retire_les_automatiques_seuls(maison):
    from core import job
    maison.activer()
    auto, main = maison.en_attente()
    maison.equipes.clear()      # couper marche toujours
    assert maison.page.post("/api/autoscan/envoi", json={"actif": False}).status_code == 200
    assert maison.auto()["enabled"] is False and maison.auto()["accord"] is None
    assert list(job._jobs) == [main.id] and auto.status == "cancelled"


@pytest.mark.parametrize("route, envoyer", [
    ("/api/settings", lambda auto: {"web": {"auto_upload": auto}}),
    ("/api/settings/web-import", lambda auto: {"auto_upload": auto}),
])
def test_les_reglages_n_ecrivent_jamais_l_envoi(maison, route, envoyer):
    avant = maison.auto()
    auto = {"enabled": True, "max_per_run": 50, "accord": maison.accord()}
    assert maison.page.post(route, json=envoyer(auto)).status_code == 200
    assert maison.auto() == avant
    maison.activer()
    avant = maison.auto()
    maison.page.post(route, json=envoyer({"enabled": False, "max_per_run": 1, "accord": None}))
    assert maison.auto() == avant


def test_reveil_seulement_si_l_auto_scan_change(maison):
    maison.page.post("/api/settings", json={"web": {"auto_scan": {"enabled": True}}})
    maison.page.post("/api/settings", json={"web": {"auto_upload": {"enabled": True}}})
    assert maison.reveils == []
    maison.page.post("/api/settings", json={"web": {"auto_scan": {"interval_minutes": 30}}})
    assert maison.reveils == [1]


def test_changer_de_dossier_suspend_tout_de_suite(maison):
    from core import job
    maison.activer()
    _, main = maison.en_attente()
    maison.page.post("/api/settings", json={"web": {"source_folder": "/autre"}})
    assert list(job._jobs) == [main.id]
    assert envoi.etat()["raison"] == "accord_perime" and envoi.etat()["prochaine"] is None


def test_un_favori_ne_rallume_pas_l_envoi(maison, monkeypatch):
    from routes import settings
    maison.activer()
    ancien = conf.load_web_config()
    maison.page.post("/api/autoscan/envoi", json={"actif": False})
    monkeypatch.setattr(settings, "load_web_config", lambda: dict(ancien))   # lu avant la coupure
    maison.page.post("/api/settings/bookmarks", json={"action": "add", "path": "/films"})
    assert maison.auto()["enabled"] is False


def test_equipe_retiree_les_jobs_en_attente_sont_retires(maison):
    from core import job
    maison.equipes = {"BONNE", "DEUX"}
    maison.activer()
    jobs = []
    for nom, auto in (("Heat.1995.1080p-BONNE", True), ("Ronin.1998.1080p-DEUX", True),
                      ("Alien.1979.1080p-DEUX", False)):
        chemin = maison.source / f"{nom}.mkv"
        chemin.write_bytes(b"x")
        jobs.append(le_job(str(chemin), auto=auto))
    job._jobs.update({j.id: j for j in jobs})
    maison.equipes.discard("DEUX")
    maison.page.post("/api/settings", json={"web": {}})
    assert envoi.etat()["raison"] is None
    assert list(job._jobs) == [jobs[0].id, jobs[2].id] and jobs[1].status == "cancelled"


def test_coupure_non_ecrite_rien_ne_part_ensuite(maison, monkeypatch):
    from core import job
    maison.activer()
    auto, main = maison.en_attente()
    ecrire = conf.save_web_config

    def refuser(data):
        raise OSError("disque plein")

    monkeypatch.setattr(conf, "save_web_config", refuser)
    reponse = maison.page.post("/api/autoscan/envoi", json={"actif": False})
    assert reponse.status_code == 500
    assert reponse.get_json()["error"] == "ecriture_impossible"
    assert list(job._jobs) == [main.id] and auto.status == "cancelled"
    assert maison.auto()["enabled"] is True     # le fichier dit encore « activé »

    def bloque():
        assert not envoi.permis() and not envoi.job_permis(auto.item)
        assert envoi.verifier()[1] == "coupure_non_enregistree"

    bloque()
    monkeypatch.setattr(envoi, "_coupe", False)     # redémarrage : la base s'en souvient
    bloque()
    # Une activation écrite relève la coupure
    monkeypatch.setattr(conf, "save_web_config", ecrire)
    assert maison.activer().status_code == 200
    assert envoi.permis()
