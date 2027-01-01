# -*- coding: utf-8 -*-
"""Une release part seule quand elle est entière : envoi automatique et dossier surveillé."""
import argparse
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ICI = Path(__file__).resolve()
sys.path.insert(0, str(ICI.parent))
sys.path.insert(0, str(ICI.parents[1]))
sys.path.insert(0, str(ICI.parents[2]))

pytest.importorskip("pydantic")

from core import envoi, torrent, watcher  # noqa: E402
from core.conf import _module_cli  # noqa: E402
from test_auto_envoi import banc, envoyes, film, video  # noqa: E402,F401

stabilite = _module_cli("stabilite")


# ── La règle ─────────────────────────────────────────────────────────────────

class Horloge:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def suivi():
    horloge = Horloge()
    s = stabilite.Suivi(60, horloge)

    def voir(chemin, apres=0):
        horloge.t += apres
        return s.observer(str(chemin), stabilite.lire(str(chemin)))
    return voir


def test_de_vieilles_dates_ne_suffisent_pas(tmp_path, suivi):
    """Une copie peut garder les dates : la première observation compte."""
    f = tmp_path / "Film.mkv"
    f.write_bytes(b"x")
    os.utime(f, (1, 1))
    assert suivi(f) == "copie"
    assert suivi(f, 59) == "copie"
    assert suivi(f, 1) is None


@pytest.mark.parametrize("changer", [
    lambda d: (d / "e1.mkv").write_bytes(b"xx"),
    lambda d: (d / "e2.mkv").write_bytes(b"x"),
    lambda d: os.utime(d / "e1.mkv", (5, 5)),
    lambda d: (d / "e1.mkv").rename(d / "e9.mkv"),
], ids=["grossit", "nouveau", "date", "renomme"])
def test_tout_changement_relance_l_attente(tmp_path, suivi, changer):
    (tmp_path / "e1.mkv").write_bytes(b"x")
    suivi(tmp_path)
    changer(tmp_path)
    assert suivi(tmp_path, 60) == "copie"
    assert suivi(tmp_path, 60) is None


@pytest.mark.parametrize("nom", ["a.mkv.part", "a.mkv.!qB", "a.mkv.crdownload", "a.TMP"])
def test_fichier_partiel(tmp_path, suivi, nom):
    (tmp_path / "Pack/sous").mkdir(parents=True)
    (tmp_path / "Pack/a.mkv").write_bytes(b"x")
    partiel = tmp_path / "Pack/sous" / nom
    partiel.write_bytes(b"x")
    suivi(tmp_path / "Pack")
    assert suivi(tmp_path / "Pack", 600) == "telechargement"
    partiel.unlink()
    assert suivi(tmp_path / "Pack") == "copie"
    assert suivi(tmp_path / "Pack", 60) is None


def test_partiel_a_cote_du_film(tmp_path, suivi):
    (tmp_path / "Film.mkv").write_bytes(b"x")
    (tmp_path / "Film.mkv.part").write_bytes(b"x")
    (tmp_path / "Autre.mkv").write_bytes(b"x")
    suivi(tmp_path / "Film.mkv"), suivi(tmp_path / "Autre.mkv")
    assert suivi(tmp_path / "Film.mkv", 60) == "telechargement"
    assert suivi(tmp_path / "Autre.mkv") is None


def test_vide_absent_et_lien_casse(tmp_path, suivi):
    (tmp_path / "vide").mkdir()
    assert suivi(tmp_path / "vide", 600) == suivi(tmp_path / "absent", 600) == "copie"
    (tmp_path / "Pack").mkdir()
    (tmp_path / "Pack/lien").symlink_to(tmp_path / "nulle-part")
    suivi(tmp_path / "Pack")
    assert suivi(tmp_path / "Pack", 60) is None


def test_dossier_en_lien_suivi_sans_boucle(tmp_path, suivi):
    (tmp_path / "ailleurs").mkdir(), (tmp_path / "Pack").mkdir()
    (tmp_path / "ailleurs/e1.mkv").write_bytes(b"x")
    (tmp_path / "Pack/S01").symlink_to(tmp_path / "ailleurs")
    (tmp_path / "ailleurs/retour").symlink_to(tmp_path / "Pack")
    suivi(tmp_path / "Pack")
    assert suivi(tmp_path / "Pack", 60) is None
    (tmp_path / "ailleurs/e1.mkv").write_bytes(b"xx")
    assert suivi(tmp_path / "Pack") == "copie"


def test_noms_incomplets_de_qbittorrent():
    noms = stabilite.noms_incomplets([
        {"name": "Fini", "progress": 1, "content_path": "/d/Fini"},
        {"name": "Affiché", "progress": 0.4, "content_path": "/d/Serie.S01-GRP/"},
        {"name": "Perdu", "progress": 0, "state": "missingFiles"},
        {"name": "Film-GRP", "progress": 0, "content_path": ""}])
    assert noms == {"affiché", "serie.s01-grp", "film-grp"}
    dedans = stabilite.en_telechargement
    assert dedans("/ici/Serie.S01-GRP", (("a.mkv", 1, 1),), noms)
    assert dedans("/ici/Film-GRP.mkv", (("Film-GRP.mkv", 1, 1),), noms)
    assert dedans("/ici/Pack", (("sous/Film-GRP.mkv", 1, 1),), noms)
    assert not dedans("/ici/Fini", (("a.mkv", 1, 1),), noms)


def test_qbittorrent_injoignable_ne_bloque_pas(monkeypatch):
    monkeypatch.setattr(torrent, "load_unit3dbot", lambda: {"TORRENT_CLIENT_CONFIG": {
        "TORRENT_CLIENT": "qbittorrent", "QBIT_HOST": "http://127.0.0.1", "QBIT_PORT": 9}})
    assert torrent.noms_incomplets() == set()


# ── Envoi automatique ────────────────────────────────────────────────────────

@pytest.fixture
def attente(banc, monkeypatch):  # noqa: F811
    """Attente d'une minute en temps simulé ; ``pendant`` s'exécute au premier sommeil."""
    temps = SimpleNamespace(t=1000.0, pendant=[], dormi=0.0)

    def dormir(secondes):
        if not secondes:
            return
        temps.t += secondes
        temps.dormi += secondes
        while temps.pendant:
            temps.pendant.pop()()

    monkeypatch.setattr(banc.autoscan, "time",
                        SimpleNamespace(monotonic=lambda: temps.t, sleep=dormir))
    module = _module_cli("stabilite")
    module.Suivi.__init__.__defaults__ = (60, lambda: temps.t)
    monkeypatch.setattr(banc.autoscan, "_module_cli", lambda nom: module)
    monkeypatch.setattr(banc.autoscan, "_STABLE_S", 60)
    monkeypatch.setattr(torrent, "noms_incomplets", set)
    return temps


def raisons(banc):  # noqa: F811
    return {Path(c).name.split(".1080p")[0]: a["raison"]
            for c, a in banc.autoscan.get_status()["collections"].items() if "raison" in a}


def test_deplacee_puis_envoyee_une_minute_apres(banc, attente):  # noqa: F811
    film(banc, "Heat.1995")
    assert envoyes(banc) == ["Heat.1995"]
    assert 60 <= attente.dormi < 61 and raisons(banc) == {}


def test_copie_en_cours_retenue_sans_echec_puis_envoyee(banc, attente):  # noqa: F811
    chemin = Path(film(banc, "Heat.1995"))
    film(banc, "Ronin.1998")
    attente.pendant.append(lambda: chemin.write_bytes(b"x" * 4096))
    assert envoyes(banc) == ["Ronin.1998"]
    assert raisons(banc) == {"Heat.1995": "copie"} and len(banc.controles) == 1
    banc.historique.add(str(banc.source / "Ronin.1998.1080p.WEB.H264-BONNE.mkv"))
    assert envoyes(banc) == ["Heat.1995"]
    assert raisons(banc) == {}


def test_release_deja_vue_stable_qui_rebouge(banc, attente):  # noqa: F811
    """Prête au premier regard, modifiée pendant l'attente d'une autre."""
    chemin = Path(film(banc, "Heat.1995"))
    banc.reglages["auto_upload"]["max_per_run"] = 1
    film(banc, "Alien.1979")
    assert envoyes(banc) == ["Alien.1979"]
    film(banc, "Alien.1979"), film(banc, "Brazil.1985")
    banc.historique.add(str(banc.source / "Alien.1979.1080p.WEB.H264-BONNE.mkv"))
    attente.pendant.append(lambda: chemin.write_bytes(b"x" * 4096))
    assert envoyes(banc) == ["Brazil.1985"]
    assert raisons(banc) == {"Heat.1995": "copie"}


def test_telechargement_dit_par_le_client(banc, attente, monkeypatch):  # noqa: F811
    film(banc, "Heat.1995")
    monkeypatch.setattr(torrent, "noms_incomplets", lambda: {"heat.1995.1080p.web.h264-bonne"})
    assert envoyes(banc) == [] and raisons(banc) == {"Heat.1995": "telechargement"}
    assert banc.controles == []
    monkeypatch.setattr(torrent, "noms_incomplets", set)
    assert envoyes(banc) == ["Heat.1995"]


def test_envoi_coupe_pendant_l_attente(banc, attente):  # noqa: F811
    film(banc, "Heat.1995")
    attente.pendant.append(lambda: banc.reglages["auto_upload"].update(enabled=False))
    assert envoyes(banc) == [] and attente.dormi == 5 and banc.controles == []


def test_deroule_reel_preparee_deplacee_envoyee_laissee_sur_place(banc, attente, monkeypatch, tmp_path):  # noqa: F811
    from core import job
    monkeypatch.setattr(job, "ajouter_job", lambda j, **_: (
        banc.jobs.append(j.item), banc.historique.add(j.item["path"]))[0])
    preparation = tmp_path / "A_Upload"
    preparation.mkdir()
    pret = preparation / "Heat.1995.1080p.WEB.H264-BONNE.mkv"
    pret.write_bytes(b"x" * 1024)
    assert envoyes(banc) == []
    pret.rename(banc.source / pret.name)
    assert envoyes(banc) == ["Heat.1995"]
    for _ in range(5):
        assert envoyes(banc) == []
    assert (banc.source / pret.name).is_file() and len(banc.controles) == 1


# ── Toutes les minutes ───────────────────────────────────────────────────────

@pytest.fixture
def minute(banc, attente):  # noqa: F811
    banc.reglages["auto_scan"]["interval_minutes"] = 1
    return attente


def test_rien_de_nouveau_aucun_appel(banc, minute, monkeypatch, caplog):  # noqa: F811
    """Doublon, collection pas sûre : jugés une fois, plus rien n'est demandé."""
    from core import gemini_inventory, tmdb_search
    import requests
    appels = []
    monkeypatch.setattr(banc.autoscan, "_REPOS_S", 300)
    monkeypatch.setattr(gemini_inventory, "sync_gemini_inventory", lambda *a, **k: appels.append("inv"))
    vrai = tmdb_search.enrich_items_with_tmdb
    monkeypatch.setattr(tmdb_search, "enrich_items_with_tmdb",
                        lambda items, **k: appels.append("tmdb") or vrai(items, **k))
    film(banc, "Heat.1995")
    banc.doublons = {"Heat.1995.1080p.WEB.H264-BONNE.mkv"}
    video(banc, "Saga.1080p.WEB.H264-BONNE/Ronin.1998.1080p.WEB.H264-BONNE.mkv")
    video(banc, "Saga.1080p.WEB.H264-BONNE/Inconnu.2003.1080p.WEB.H264-BONNE.mkv")
    assert envoyes(banc) == [] and banc.controles and banc.tmdb.appels and "tmdb" in appels
    monkeypatch.setattr(requests, "get", lambda *a, **k: appels.append("get"))
    monkeypatch.setattr(requests.Session, "request", lambda *a, **k: appels.append("session"))
    banc.controles.clear(), banc.tmdb.appels.clear(), appels.clear()
    banc.evenements.clear(), caplog.clear()
    with caplog.at_level("INFO"):
        for _ in range(30):
            minute.t += 60
            assert envoyes(banc) == []
    assert banc.controles == [] and banc.tmdb.appels == [] and appels == []
    assert [r.getMessage() for r in caplog.records] == []
    assert not {"auto_scan_done", "scan_progress"} & {e for e, _ in banc.evenements}
    # Un nouveau venu passe, seul contrôlé
    film(banc, "Alien.1979")
    assert envoyes(banc) == ["Alien.1979"] and [len(c) for c in banc.controles] == [1]


def test_un_reglage_change_fait_rejuger(banc, minute, monkeypatch):  # noqa: F811
    film(banc, "Heat.1995")
    banc.doublons = {"Heat.1995.1080p.WEB.H264-BONNE.mkv"}
    assert envoyes(banc) == []
    banc.doublons = set()
    assert envoyes(banc) == []
    from routes import settings
    monkeypatch.setattr(settings, "load_web_config", lambda: banc.reglages)
    settings._apres_enregistrement(banc.reglages["auto_scan"])      # rien changé à l'auto-scan
    assert envoyes(banc) == ["Heat.1995"]


def test_reglage_enregistre_pendant_le_controle(banc, minute, monkeypatch):  # noqa: F811
    from core import duplicate
    film(banc, "Heat.1995")
    banc.doublons = {"Heat.1995.1080p.WEB.H264-BONNE.mkv"}
    monkeypatch.setattr(duplicate, "apply_duplicate_checks", lambda items: (
        envoi.reglages_enregistres(), banc.controler(items))[1])
    assert envoyes(banc) == []
    banc.doublons = set()
    assert envoyes(banc) == ["Heat.1995"]


def test_page_ouverte_plus_tard_l_analyse_lui_est_montree(banc, minute):  # noqa: F811
    video(banc, "Heat.1995.1080p.WEB.H264-BONNE/Heat.1995.mkv.part")
    video(banc, "Heat.1995.1080p.WEB.H264-BONNE/Heat.1995.mkv")
    envoyes(banc), banc.evenements.clear(), envoyes(banc)
    assert "auto_scan_done" not in {e for e, _ in banc.evenements}
    envoi.page_ouverte()
    envoyes(banc)
    assert [len(d["items"]) for e, d in banc.evenements if e == "auto_scan_done"] == [1]


def test_second_film_arrive_juste_apres_l_analyse(banc, minute, monkeypatch):  # noqa: F811
    """Décrit comme un film seul, le dossier ne part pas avec les deux."""
    dossier = "Saga.1080p.WEB.H264-BONNE"
    video(banc, f"{dossier}/Heat.1995.1080p.WEB.H264-BONNE.mkv")
    vrai, fait = banc.autoscan._jamais_tentes, []

    def arrive(items):
        if not fait:
            fait.append(video(banc, f"{dossier}/Ronin.1998.1080p.WEB.H264-BONNE.mkv"))
        return vrai(items)

    monkeypatch.setattr(banc.autoscan, "_jamais_tentes", arrive)
    assert envoyes(banc) == [] and raisons(banc) == {"Saga": "copie"}
    assert envoyes(banc) == ["Heat.1995", "Ronin.1998"]


def test_429_repos_puis_reprise(banc, minute, monkeypatch):  # noqa: F811
    monkeypatch.setattr(banc.autoscan, "_REPOS_S", 300)
    film(banc, "Heat.1995")
    banc.limite = True
    assert envoyes(banc) == [] and len(banc.controles) == 1
    banc.limite = False
    assert envoyes(banc) == [] and len(banc.controles) == 1
    minute.t += 300
    assert envoyes(banc) == ["Heat.1995"]


def test_un_tour_long_ne_tourne_pas_sans_arret(banc, monkeypatch):  # noqa: F811
    banc.reglages["auto_upload"]["enabled"] = False
    assert banc.autoscan._attente(60) == 60
    assert banc.autoscan._attente(60, 20) == 40
    assert banc.autoscan._attente(60, 600) == 15


@pytest.mark.parametrize("regle, minutes", [(1, 1), (0, 1), (5, 5), (60, 60), ("x", 60)])
def test_intervalle_minimum(regle, minutes):
    assert envoi.intervalle({"auto_scan": {"interval_minutes": regle}}) == minutes * 60


# ── Dossier surveillé ────────────────────────────────────────────────────────

def test_le_dossier_surveille_attend_puis_envoie(tmp_path, monkeypatch, capsys):
    from common import stabilite as regle
    from common.resultat import Resultat
    from unit3dup.bot import Bot

    dossier, passages = tmp_path / "watch", []
    dossier.mkdir()
    (tmp_path / "fini").mkdir()
    (dossier / "Film.mkv").write_bytes(b"x")
    (dossier / "Autre.mkv.part").write_bytes(b"x")
    grossit = dossier / "Gros.mkv"
    grossit.write_bytes(b"x")
    debut = time.monotonic()

    def run(bot):
        passages.append((Path(bot.path).name, time.monotonic() - debut))
        bot.resultats = [SimpleNamespace(resultat=Resultat.EN_SEED, voulu=False, info_hash="")]
        return True

    def attendre(*_):
        if time.monotonic() - debut < 0.5:
            grossit.write_bytes(b"x" * (len(grossit.read_bytes()) + 1))
        if time.monotonic() - debut > 3 or len(passages) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(regle, "ATTENTE", 0.3)
    monkeypatch.setattr(Bot, "_telechargements_incomplets", staticmethod(set))
    monkeypatch.setattr(Bot, "run", run)
    monkeypatch.setattr("unit3dup.bot.custom_console.bot_counter_log", attendre)
    # Intervalle d'une heure : une release qui arrive n'attend pas tout ce temps
    Bot(path=str(dossier), cli=argparse.Namespace(), trackers_name_list=[]).watcher(
        3600, str(dossier), str(tmp_path / "fini"))
    assert [n for n, _ in passages] == ["Film.mkv", "Gros.mkv"]
    assert passages[0][1] >= 0.3 and passages[1][1] >= 0.8
    assert (dossier / "Autre.mkv.part").is_file()
    # Sur une seule ligne, même longue : le dashboard la lit telle quelle
    lignes = [li for li in capsys.readouterr().out.splitlines() if "(telechargement)" in li]
    monkeypatch.setattr(watcher.socketio, "emit", lambda *a, **k: None)
    s = watcher.WatcherService()
    s._parse_line(lignes[0])
    assert s._attentes == {"Autre.mkv.part": {"raison": "telechargement"}} and len(lignes[0]) > 100


def test_la_page_dit_pourquoi_le_dossier_surveille_attend(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher.socketio, "emit", lambda *a, **k: None)
    s = watcher.WatcherService()
    film_ = tmp_path / "Film.mkv"
    film_.write_bytes(b"x")
    monkeypatch.setattr(watcher, "load_unit3dbot", lambda: {"USER_PREFERENCES": {
        "WATCHER_PATH": str(tmp_path)}})
    s._parse_line(f"[Watcher] Pas encore prête (copie) : en cours de copie -> {film_}")
    assert s.get_status()["attentes"] == [{"name": "Film.mkv", "raison": "copie"}]
    s._parse_line(f"[Watcher] Processing -> {film_}")
    assert s.get_status()["attentes"] == []
