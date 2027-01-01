# -*- coding: utf-8 -*-
"""Noms à confirmer : doublage non prouvé et numérotations sans règle écrite."""
import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ICI = Path(__file__).resolve()
sys.path.insert(0, str(ICI.parent))
sys.path.insert(0, str(ICI.parents[1]))
sys.path.insert(0, str(ICI.parents[2]))

import faux_services as banc  # noqa: E402
from unit3dup import release_normalizer as rn  # noqa: E402

_Q = "1080p.WEB.H264-GRP"


def _piste(*lignes, bloc="Audio"):
    return f"{bloc}\n" + "".join(f"{ligne}\n" for ligne in lignes) + "\n"


FR, CA = _piste("Language : French (FR)"), _piste("Language : French (CA)")
SANS_REGION = _piste("Language : French")
SOUS_TITRE = _piste("Language : English") + _piste("Language : French (CA)", "Title : VFF", bloc="Text")


# ── Preuve et écriture de la variante ────────────────────────────────────────

@pytest.mark.parametrize("mi, variante", [
    (FR, "VFF"), (CA, "VFQ"), (FR + CA, "VF2"), (SANS_REGION, ""), (SOUS_TITRE, ""), ("", ""),
    (_piste("Title : TrueFrench"), "VFF"), (_piste("Title : French (France)"), "VFF"),
    (_piste("Title : VF2"), "VF2"), (_piste("Title : VFQ"), "VFQ"), (_piste("Title : VFB"), "VFB"),
])
def test_variante_prouvee_par_les_pistes_audio(mi, variante):
    assert rn._get_lang_from_mediainfo(mi) == variante


@pytest.mark.parametrize("source, attendu", [
    ("FRENCH", "VFQ"), ("TRUEFRENCH", "VFQ"), ("VF", "VFQ"), ("MULTi", "MULTi.VFQ"),
    ("MULTi.FRENCH", "MULTi.VFQ"), ("MULTi.TRUEFRENCH", "MULTi.VFQ"),
    ("VFF", "VFF"), ("MULTi.VFF", "MULTi.VFF"),     # écrit dans le nom : jamais remplacé
])
def test_la_variante_prouvee_remplace_le_vff_suppose(source, attendu):
    nom = rn.normalize_release_name(f"Film.2020.{source}.{_Q}", mediainfo_text=CA)
    assert nom == f"Film.2020.{attendu}.{_Q}"


@pytest.mark.parametrize("mi", [SANS_REGION, SOUS_TITRE, None])
def test_sans_preuve_le_vff_reste_propose(mi):
    nom = rn.normalize_release_name(f"Film.2020.FRENCH.{_Q}", mediainfo_text=mi)
    assert nom == f"Film.2020.VFF.{_Q}"


@pytest.mark.parametrize("source, parent, mi, doute", [
    ("Film.FRENCH", "medias", "", True), ("Film.TRUEFRENCH", "medias", SANS_REGION, True),
    ("Film.MULTi", "medias", SOUS_TITRE, True), ("Film", "medias", "", True),
    ("Film.FRENCH", "medias", FR, False), ("Film.FRENCH", "medias", FR + CA, False),
    ("Film.VFF", "medias", "", False), ("Film.MULTi-VFF", "medias", "", False),
    ("Film.VFI", "medias", "", False), ("Film.FRENCH", "Saga.VFF", "", False),
    ("Film.FRENCH", "Saga.VFQ", "", True),
])
def test_doute_de_doublage(tmp_path, monkeypatch, source, parent, mi, doute):
    monkeypatch.setattr(rn, "_proof_mediainfo", lambda path: mi)
    doutes = rn.release_doubts(f"Film.2020.VFF.{_Q}", str(tmp_path / parent / f"{source}.mkv"))
    assert doutes == (["doublage"] if doute else [])


@pytest.mark.parametrize("variante", ["VOF", "VFQ", "VF2", "VOSTFR"])
def test_un_nom_sans_vff_n_a_pas_de_doute(tmp_path, variante):
    assert rn.release_doubts(f"Film.2020.{variante}.{_Q}", str(tmp_path / "Film.FRENCH.mkv")) == []


def test_la_preuve_est_la_premiere_video_hors_annexes(tmp_path, monkeypatch):
    mediainfo = pytest.importorskip("common.mediainfo")
    for nom in ("Bonus/a.mkv", "b.mkv", "c.mkv"):
        (tmp_path / nom).parent.mkdir(exist_ok=True)
        (tmp_path / nom).write_bytes(b"x")
    monkeypatch.setattr(mediainfo, "MediaFile", lambda path: SimpleNamespace(info=Path(path).name))
    assert rn._proof_mediainfo(str(tmp_path)) == "b.mkv"

    def panne(path):
        raise OSError("illisible")

    monkeypatch.setattr(mediainfo, "MediaFile", panne)
    assert rn._proof_mediainfo(str(tmp_path)) == ""


# ── Numérotations sans règle écrite ──────────────────────────────────────────

def _codes(nom, fiche_film=True, choisi=False, envoye=None):
    envoye = envoye or rn.normalize_release_name(nom)
    return [d for d in rn.release_doubts(envoye, f"/medias/{nom}.mkv", fiche_film, choisi) if d != "doublage"]


@pytest.mark.parametrize("marque", [
    "S01E01E02", "S01E01-E03", "S01E01-03", "S01E01-S01E02", "S01E01&E02", "S01E01+E02", "S01E01~E02",
    "S01E01,02", "S01E01.a.E03", "S01.E01-E03", "S01-S03", "S01.S02", "1x01-02", "E01-E03",
])
def test_plusieurs_episodes_gardes_et_jamais_calcules(marque):
    nom = f"Show.{marque}.VOSTFR.{_Q}"
    envoye = rn.normalize_release_name(nom)
    assert marque in envoye, envoye
    assert rn.normalize_release_name(nom, tmdb_title="Titre").count(marque) == 1
    assert _codes(nom) == ["plusieurs"]
    assert _codes(nom, choisi=True) == ["plusieurs"]                 # confirmer ne suffit pas
    assert _codes(nom, choisi=True, envoye=f"Show.S01E01.{_Q}") == []
    assert _codes(nom, choisi=True, envoye=f"Show.S01.{_Q}") == []


@pytest.mark.parametrize("nom", [
    "Naruto.28.VOSTFR", "Naruto.05.VOSTFR", "Naruto.028v2.VOSTFR", "Naruto.EP05.VOSTFR", "Naruto.E05.VOSTFR",
    "Naruto.Episode.05.VOSTFR", "Bleach - 028 - Le Titre.VOSTFR", "Naruto.028.Le.Titre.VOSTFR",
    "Ocean's.11.VFF", "Room.237.VFF", "Apollo.13.VFF",
])
def test_nombre_sans_saison_ni_annee(nom):
    nom = f"{nom}.{_Q}"
    assert _codes(nom) == ["film_ou_episode"]
    assert _codes(nom, fiche_film=False) == ["numero"]


@pytest.mark.parametrize("nom", ["Bleach - 028 - Le Titre.VOSTFR", "Naruto.028.Le.Titre.VOSTFR"])
def test_un_titre_d_episode_n_est_jamais_perdu(nom):
    nom = f"{nom}.{_Q}"
    assert rn.normalize_release_name(nom, tmdb_title="Titre") == nom


@pytest.mark.parametrize("nom", [
    "1917.2019.VFF", "Apollo.13.1995.VFF", "Taxi.2.VFF", "Se7en.VFF", "300.VFF", "Les.101.Dalmatiens.VFF",
    "Show.S01E01.VFF", "The.100.S01E05.VFF", "Show.S01E12.720p.VFF", "Show.S01E01-720p", "Show.S02.VFF",
    "Show.Saison.2.VFF", "Show.2024.01.15.VFF", "Film.VFF.DTS-HD.MA.5.1", "District.9.VFF",
    "Film VFF 1080p BluRay DTS 640 x264", "Show.INTEGRALE.S01-S05.VFF", "Show.S01E01-E10.INTEGRALE.VFF",
])
def test_numerotation_certaine(nom):
    assert not rn.numbering_doubt(f"{nom}.{_Q}")


def test_un_numero_a_quatre_chiffres_lu_comme_saison_reste_a_la_main():
    nom = f"One.Piece.1089.VOSTFR.{_Q}"
    assert _codes(nom) == ["numero"]
    assert "1089" in rn.normalize_release_name(nom, tmdb_title="Titre")


# ── Vraie CLI : rien ne part sans confirmation ───────────────────────────────

_SOURCE = "Delta.2020.FRENCH.1080p.WEB.H264-BANC"
_PROPOSE = "Delta.2020.VFF.1080p.WEB.H264-BANC"


def _lancer(tmp_path, source=_SOURCE, option="-u", **reglages):
    def preparer(medias, config):
        (medias / f"{source}.mkv").write_bytes(b"d" * 40000)
        (medias / f"{source}.nfo").write_text("nfo", encoding="utf-8")

    cible = f"{source}.mkv" if option == "-u" else "."
    run = banc.lancer_cli(tmp_path, (), option=option, preparer=preparer, cible=cible, depuis=".",
                          envoi_attendu=False, **reglages)
    run.archives = list((tmp_path / "config" / "archive").rglob("*.torrent"))
    return run


def _confirmes(*noms):
    return {"U3D_NOMS_CONFIRMES": json.dumps(noms)}


@pytest.mark.parametrize("variables", [None, {"U3D_CUSTOM_RELEASE_NAME": _PROPOSE}, _confirmes("Autre.Nom")])
def test_sans_confirmation_rien_ne_part(tmp_path, variables):
    run = _lancer(tmp_path, variables=variables)
    assert run.tracker.envois == [] and run.code == 4, run.proc.stdout
    if variables and "U3D_CUSTOM_RELEASE_NAME" in variables:
        assert run.archives == []   # sinon le refus attend la fiche TMDB, après le torrent
    assert "doublage non prouvé" in run.proc.stdout and "à confirmer depuis le dashboard" in run.proc.stdout


def test_avec_confirmation_un_envoi(tmp_path):
    run = _lancer(tmp_path, variables=_confirmes(_PROPOSE))
    assert len(run.tracker.envois) == 1 and run.code == 0, run.proc.stdout


@pytest.mark.parametrize("saisie, envois", [("o\n", 1), ("n\n", 0)])
def test_option_confirm(tmp_path, saisie, envois):
    run = _lancer(tmp_path, options=("-confirm",), saisie=saisie)
    assert len(run.tracker.envois) == envois, run.proc.stdout
    assert "À vérifier" in run.proc.stdout


def test_watcher_laisse_la_release_sans_archive(tmp_path):
    run = _lancer(tmp_path, option="-watcher")
    assert run.tracker.envois == [] and run.archives == []
    assert (run.medias / f"{_SOURCE}.mkv").is_file()


def _choisi(nom):
    return {"U3D_CUSTOM_RELEASE_NAME": nom, **_confirmes(nom)}


def _bout_en_bout(tmp_path, source, choisi=None, film=False, **reglages):
    queue = "1080p.WEB.H264-BANC"
    variables = _choisi(f"{choisi}.{queue}") if choisi else {}
    if film:
        variables["BANC_FILM"] = "1"
    return _lancer(tmp_path, source=f"{source}.{queue}", variables=variables, **reglages)


_CATEGORIE_FILM = "1"


def _envoi(run):
    (champs, _fichiers), = run.tracker.formulaires
    return champs


@pytest.mark.parametrize("source, film, attendu", [
    ("Naruto.28.VOSTFR", True, "film ou épisode ?"), ("Ocean's.11.VFF", True, "film ou épisode ?"),
    ("Naruto.28.VOSTFR", False, "film ou épisode ?"), ("Show.S01E01-S01E02.VFF", True, "à envoyer à la main"),
    ("Show.S01E01&E02.VFF", True, "à envoyer à la main"), ("Show.S01-S03.VFF", True, "à envoyer à la main"),
])
def test_jamais_envoye_en_silence(tmp_path, source, film, attendu):
    run = _bout_en_bout(tmp_path, source, film=film)
    assert run.tracker.envois == [] and run.archives == [] and run.code == 4, run.proc.stdout
    assert attendu in run.proc.stdout


@pytest.mark.parametrize("source", ["Naruto.28.VOSTFR", "Ocean's.11.VFF", "Room.237.VFF", "Naruto.EP05.VOSTFR"])
def test_film_confirme_part_comme_film(tmp_path, source):
    nom = rn.normalize_release_name(f"{source}.1080p.WEB.H264-BANC")
    run = _bout_en_bout(tmp_path, source, choisi=nom.replace(".1080p.WEB.H264-BANC", ""), film=True)
    champs = _envoi(run)
    assert champs["name"] == nom, run.proc.stdout
    assert champs["category_id"] == _CATEGORIE_FILM and "season_number" not in champs


def test_film_confirme_sans_fiche_ne_part_pas(tmp_path):
    run = _bout_en_bout(tmp_path, "Naruto.28.VOSTFR", choisi="Naruto.28.VOSTFR")
    assert run.tracker.envois == [], run.proc.stdout    # refus après la fiche TMDB, donc après le torrent
    assert "à envoyer à la main sur le site" in run.proc.stdout


def test_film_corrige_avec_son_annee(tmp_path):
    run = _bout_en_bout(tmp_path, "Room.237.VFF", choisi="Room.237.2012.VFF")
    assert _envoi(run)["name"].startswith("Room.237.2012.VFF"), run.proc.stdout


@pytest.mark.parametrize("source, choisi, saison, episode", [
    ("Naruto.EP05.VOSTFR", "Naruto.S01E05.VOSTFR", "1", "5"),
    ("Frieren - 28.VOSTFR", "Frieren.S01E28.VOSTFR", "1", "28"),
    ("Show.E1089.VOSTFR", "Show.S21E1089.VOSTFR", "21", "1089"),
    ("One.Piece.1089.VOSTFR", "One.Piece.S21E1089.VOSTFR", "21", "1089"),
    ("Show.S01E01E02.VFF", "Show.S01E01.VFF", "1", "1"),
    ("Show.S01E01-S01E02.VFF", "Show.S01E01.VFF", "1", "1"),
    ("Show.S01-S03.VFF", "Show.S01.VFF", "1", "0"),
    ("Show.S02E05.VFF", "Show.S02E05.VFF", "2", "5"),               # épisode normal
    ("Show.S02.VFF", "Show.S02.COMPLETE.VFF", "2", "0"),            # pack normal
    ("Show.S00E03.VFF", "Show.S00E03.VFF", "0", "3"),               # spécial
])
def test_le_nom_choisi_donne_la_saison_et_l_episode(tmp_path, source, choisi, saison, episode):
    run = _bout_en_bout(tmp_path, source, choisi=choisi)
    champs = _envoi(run)
    assert (champs["season_number"], champs["episode_number"]) == (saison, episode), run.proc.stdout


def test_la_categorie_suit_le_nom_saisi(tmp_path):
    serie = _envoi(_bout_en_bout(tmp_path / "a", "Naruto.EP05.VOSTFR", choisi="Naruto.S01E05.VOSTFR"))
    film = _envoi(_bout_en_bout(tmp_path / "b", "Naruto.EP05.VOSTFR", choisi="Naruto.EP05.VOSTFR", film=True))
    assert serie["category_id"] != film["category_id"]


@pytest.mark.parametrize("source", ["Show.S01E01E02.VFF", "Naruto.28.VOSTFR"])
def test_confirm_ne_valide_pas_une_numerotation_a_la_main(tmp_path, source):
    run = _bout_en_bout(tmp_path, source, options=("-confirm",), saisie="o\n")
    assert run.tracker.envois == [], run.proc.stdout


@pytest.mark.parametrize("source, film", [("Show.S01E01-S01E02.VFF", False), ("Naruto.28.VOSTFR", True)])
def test_le_watcher_refuse_sans_erreur_ni_archive(tmp_path, source, film):
    run = _bout_en_bout(tmp_path, source, film=film, option="-watcher")
    assert run.tracker.envois == [] and run.archives == [], run.proc.stdout
    assert (run.medias / f"{source}.1080p.WEB.H264-BANC.mkv").is_file()


# ── Fiche TMDB : œuvre française, film à nombre ──────────────────────────────

def _fiche(**champs):
    return SimpleNamespace(**champs)


@pytest.mark.parametrize("fiche, pays", [
    (_fiche(original_language="fr"), "FR"),
    (_fiche(original_language="fr", origin_country=["CA"]), "CA"),
    (_fiche(original_language="fr", production_countries=[{"iso_3166_1": "BE"}]), "BE"),
    (_fiche(original_language="en", origin_country=["FR"]), ""), (None, ""),
])
def test_origine_lue_sur_la_fiche(fiche, pays):
    pytest.importorskip("pydantic")
    from unit3dup.upload import origine_francaise
    assert origine_francaise(fiche) == pays


@pytest.mark.parametrize("source, fiche, envoye", [
    ("Film.2020.FRENCH", _fiche(original_language="fr"), "Film.2020.VOF"),
    ("Film.2020.FRENCH", _fiche(original_language="en"), None),
    ("Film.2020.FRENCH", None, None),
    ("Ocean's.11.VFF", _fiche(original_language="en"), None),    # à confirmer : film ou épisode
])
def test_la_cli_se_sert_de_la_fiche_tmdb(tmp_path, monkeypatch, source, fiche, envoye):
    pytest.importorskip("pydantic")
    from common.resultat import Resultat
    from unit3dup import upload
    from unit3dup.media_manager import VideoManager as vm

    for var in ("U3D_CUSTOM_RELEASE_NAME", "U3D_CUSTOM_NAME_MAP", "U3D_TMDB_ORIGIN", "U3D_TMDB_ID",
                "U3D_NOMS_CONFIRMES"):
        monkeypatch.delenv(var, raising=False)
    envois = []
    fichier = tmp_path / f"{source}.1080p.WEB.H264-GRP.mkv"
    fichier.write_bytes(b"x")
    content = SimpleNamespace(
        category="movie", torrent_name=fichier.name, torrent_path=str(fichier), file_name=str(fichier),
        display_name=fichier.stem, folder=str(tmp_path), mediafile=None, torrent_pack=False, tmdb_id=0,
        screen_size="1080p", resolution="1080p", guess_season=None, guess_episode=None,
        guess_filename=SimpleNamespace(guessit_year=None))
    prefs = SimpleNamespace(DUPLICATE_ON=False, ANON=False, PERSONAL_RELEASE=False)
    monkeypatch.setattr(upload, "config_settings", SimpleNamespace(user_preferences=prefs))
    monkeypatch.setattr(vm.config_settings, "user_preferences", prefs)
    monkeypatch.setattr(upload, "Unit3d", lambda **_: SimpleNamespace(data={}))
    monkeypatch.setattr(upload.UploadBot, "_check_personal_release_by_tag", lambda *_: 0)
    monkeypatch.setattr(upload.UploadBot, "send", lambda bot, *a, **k: envois.append(bot.tracker.data["name"]))
    monkeypatch.setattr(vm.UserContent, "is_preferred_language", lambda **_: True)
    monkeypatch.setattr(vm.UserContent, "torrent", lambda **_: None)
    monkeypatch.setattr(vm.VideoManager, "_trouver_nfo", staticmethod(lambda content: (None, False)))
    monkeypatch.setattr(vm, "DbOnline", lambda **_: SimpleNamespace(
        media_result=SimpleNamespace(video_id=1, imdb_id=0, trailer_key=None, keywords_list="", year=2020,
                                     result=fiche),
        get_classification_hints=lambda db: ([], None)))
    monkeypatch.setattr(vm, "Video", lambda **_: SimpleNamespace(
        build_info=lambda: None, mediainfo="", description="", is_hd=0))

    cli = argparse.Namespace(watcher=False, duplicate=False, notitle=False, noup=False, confirm=False)
    release = SimpleNamespace(content=content, archive_path="", resultat=None, detail="")
    vm.VideoManager([content], cli, lot=object())._traiter(release, "gemini", ["GEMINI"])

    if envoye is None:
        assert not envois and release.resultat is Resultat.A_CONFIRMER
    else:
        assert len(envois) == 1, release.detail
        assert envoye == "ok" or envois[0].startswith(envoye)


@pytest.mark.parametrize("item, doutes, nom", [
    ({"tmdb_id": 161, "tmdb_origin": "US"}, ["film_ou_episode"], "Oceans.Eleven.VFF"),  # sans le « 11 » en double
    ({}, ["numero"], "Oceans.11.VFF"),
])
def test_fenetre_film_a_nombre(tmp_path, monkeypatch, item, doutes, nom):
    from core import tmdb_search
    monkeypatch.setattr(tmdb_search, "get_tmdb_english_title", lambda *a: "Ocean's Eleven")
    chemin = _video(tmp_path / f"Ocean's.11.VFF.{_Q}.mkv")
    element, = _normaliser(monkeypatch, {"id": "1", "name": Path(chemin).name, "path": chemin,
                                         "type": "file", **item})
    assert element["doutes"] == doutes
    assert element["normalized"] == f"{nom}.{_Q}"


@pytest.mark.parametrize("source, doute", [
    ("One.Piece.1089.VOSTFR", "numero"), ("Show.S01E01E02.VFF", "plusieurs"),
    ("Frieren - 28.VOSTFR", "numero"), ("Show.S01-S03.VFF", "plusieurs"),
])
def test_fenetre_numerotation(tmp_path, monkeypatch, source, doute):
    chemin = _video(tmp_path / f"{source}.{_Q}.mkv")
    element, = _normaliser(monkeypatch, {"id": "1", "name": Path(chemin).name, "path": chemin, "type": "file"})
    assert element["doutes"] == [doute]


def test_fenetre_le_dossier_d_un_episode_fait_foi(tmp_path, monkeypatch):
    dossier = tmp_path / f"Show.S01E05.VFF.{_Q}"
    _video(dossier / "grp-show.105.mkv")
    element, = _normaliser(monkeypatch, {"id": "1", "name": dossier.name, "path": str(dossier),
                                         "type": "season", "season_num": 1, "episode_num": 5})
    assert "S01E05" in element["normalized"] and element["doutes"] == []
    # La CLI, appelée sur la vidéo avec ce nom, ne trouve pas de doute non plus
    assert rn.release_doubts(element["normalized"], str(dossier / "grp-show.105.mkv")) == []


def test_le_watcher_ne_reprend_pas_en_boucle(tmp_path, monkeypatch):
    pytest.importorskip("pydantic")
    from common.resultat import Resultat
    from unit3dup.bot import Bot

    dossier, passages, cycles = tmp_path / "watch", [], []
    dossier.mkdir()
    (tmp_path / "fini").mkdir()
    (dossier / "Film.mkv").write_bytes(b"x")

    def run(bot):
        passages.append(bot.path)
        bot.resultats = [SimpleNamespace(resultat=Resultat.A_CONFIRMER)]
        return False

    def fin_de_cycle(*_):
        cycles.append(1)
        if len(cycles) == 3:
            raise KeyboardInterrupt

    from common import stabilite
    monkeypatch.setattr(stabilite, "ATTENTE", 0)
    monkeypatch.setattr(Bot, "_telechargements_incomplets", staticmethod(set))
    monkeypatch.setattr(Bot, "run", run)
    monkeypatch.setattr(Bot, "_cleanup_orphaned_nfo_files", fin_de_cycle)
    Bot(path=str(dossier), cli=argparse.Namespace(), trackers_name_list=[]).watcher(
        0, str(dossier), str(tmp_path / "fini"))
    assert len(passages) == 1 and (dossier / "Film.mkv").is_file()


# ── Dashboard : issue, historique, envoi automatique ─────────────────────────

def test_issue_propre_reproposee_mais_pas_retentee(tmp_path, monkeypatch):
    from common.resultat import Resultat, code_de_sortie
    from core import db, resultats

    release = SimpleNamespace(resultat=Resultat.A_CONFIRMER, voulu=False, envoi_parti=False)
    assert code_de_sortie([release]) == 4
    assert resultats.bilan([{"outcome": "en_seed", "detail": ""},
                            {"outcome": "a_confirmer", "detail": "doute"}]) == ("en_seed", "")

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "history.db")
    db.init_db()
    db.db_record_job_history({"/medias/Film.mkv": {
        "type": "file", "tag": "", "processed_at": "2026-01-01T00:00:00", "status": "error",
        "job_id": "j", "source": "job", "tracker_id": None, "outcome": "a_confirmer", "detail": "doute"}})
    assert "/medias/Film.mkv" not in db.db_history_paths_set()        # proposée à l'analyse
    assert "/medias/Film.mkv" in db.db_history_outcome_paths()        # pas retentée toute seule


def test_la_cli_recoit_les_noms_et_l_episode_seul_garde_le_sien(tmp_path, monkeypatch):
    from core import job as jobs, resultats

    episode = tmp_path / "Show.S01E02" / "show.s01e02.mkv"
    episode.parent.mkdir()
    episode.write_bytes(b"x")
    envs = []

    def popen(cmd, env=None, **_):
        envs.append((cmd, env))
        return SimpleNamespace(poll=lambda: 0, wait=lambda: 0, returncode=0, pid=0)

    monkeypatch.setattr(jobs.subprocess, "Popen", popen)
    monkeypatch.setattr(resultats, "noter_lancement", lambda *a: None)
    monkeypatch.setattr(resultats, "noter_processus", lambda *a: None)
    item = {"id": "a" * 8, "name": episode.parent.name, "path": str(episode.parent), "type": "season",
            "season_num": 1, "episode_num": 2, "seasons": [], "custom_name": "Nom.Choisi",
            "noms_confirmes": ["Nom.Choisi"]}
    job = jobs.Job(item, "unit3dup", False)
    (commande,) = job._commands()
    job._run_pty(commande, cwd=str(episode.parent))

    cmd, env = envs[0]
    assert cmd[1] == "-u"
    assert env["U3D_CUSTOM_RELEASE_NAME"] == "Nom.Choisi"
    assert json.loads(env["U3D_NOMS_CONFIRMES"]) == ["Nom.Choisi"]


def test_relance_reessai_et_file_restauree_gardent_la_confirmation(tmp_path, monkeypatch):
    from flask import Flask
    from core import conf, job as jobs, resultats
    from routes import jobs as routes

    item = {"id": "origine1", "name": "F.mkv", "path": str(tmp_path / "F.mkv"), "type": "file",
            "noms_confirmes": ["Nom"]}
    crees = []

    def ajouter(job, **_):
        crees.append(job.item)

    ancien = jobs.Job(item, "unit3dup", False)
    ancien.status = "error"
    config = {"auto_retry_on_error": True}
    monkeypatch.setattr(conf, "load_web_config", lambda: config)
    monkeypatch.setattr(jobs, "ajouter_job", ajouter)
    for module in (jobs, routes):
        monkeypatch.setattr(module, "socketio", SimpleNamespace(emit=lambda *a: None))
    jobs._auto_retry(ancien)                                            # relance automatique

    monkeypatch.setattr(routes, "ajouter_job", ajouter)
    monkeypatch.setattr(routes, "load_web_config", lambda: config)
    monkeypatch.setitem(routes._jobs, "origine1", ancien)
    with Flask(__name__).test_request_context(method="POST", json={}):  # réessai
        routes.api_retry_job("origine1")

    monkeypatch.setattr(conf, "load_queue_state", lambda: {"restaure1": item})
    monkeypatch.setattr(resultats, "arreter_ancien", lambda _: True)
    monkeypatch.setattr(jobs, "_job_queue", [])
    monkeypatch.setattr(jobs, "_jobs", {})
    jobs._restore_queue()                                               # file restaurée
    crees.append(jobs._jobs["restaure1"].item)

    assert [i["noms_confirmes"] for i in crees] == [["Nom"]] * 3


# ── Fenêtre de vérification ──────────────────────────────────────────────────

def _normaliser(monkeypatch, *items):
    pytest.importorskip("pydantic")
    from flask import Flask
    from routes import jobs
    monkeypatch.setattr(jobs, "charger_cli", lambda: None)
    monkeypatch.setattr(jobs, "_get_mediainfo", lambda item: (None, False))
    monkeypatch.setattr(jobs, "load_web_config", lambda: {})
    with Flask(__name__).test_request_context(json={"items": list(items)}):
        return jobs.api_normalize_names().get_json()["items"]


def _video(chemin: Path) -> str:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(b"x" * 1024)
    return str(chemin)


def test_fenetre_doutes_et_oeuvre_francaise(tmp_path, monkeypatch):
    chemin = _video(tmp_path / f"Film.2020.FRENCH.{_Q}.mkv")
    item = {"id": "1", "name": Path(chemin).name, "path": chemin, "type": "file"}
    douteux, = _normaliser(monkeypatch, item)
    assert douteux["doutes"] == ["doublage"]
    francais, = _normaliser(monkeypatch, {**item, "tmdb_origin": "FR"})
    assert ".VOF." in francais["normalized"] and francais["doutes"] == []


@pytest.mark.parametrize("nom, doute", [
    ("Film.2020.VFF.1080p.BluRay.WEB.x264-GRP", "supports"), ("Film.2020.VFF.1080p.x264-GRP", "source"),
])
def test_fenetre_nom_a_corriger(tmp_path, monkeypatch, nom, doute):
    element, = _normaliser(monkeypatch, {"id": "1", "name": f"{nom}.mkv",
                                         "path": _video(tmp_path / f"{nom}.mkv"), "type": "file"})
    assert element["doutes"] == [doute]


def test_collection_un_nom_et_un_doute_par_film(tmp_path, monkeypatch):
    films = [_video(tmp_path / "Saga" / f"Saga.{n}.{_Q}.mkv") for n in ("1.2001.FRENCH", "2.2002.VFF")]
    item = {"id": "1", "name": "Saga", "path": str(tmp_path / "Saga"), "type": "collection", "files": films}
    element, = _normaliser(monkeypatch, item)
    assert element["doutes"] == []
    assert [(s["path"], s["doutes"]) for s in element["sub_items"]] == [(films[0], ["doublage"]), (films[1], [])]


def test_pack_une_ligne_pour_chaque_envoi_du_job(tmp_path, monkeypatch):
    pack = tmp_path / f"Show.S01.FRENCH.{_Q}"
    _video(pack / "disque" / f"Show.S01E01.FRENCH.{_Q}.mkv")          # épisode rangé plus bas
    element, = _normaliser(monkeypatch, {"id": "1", "name": pack.name, "path": str(pack),
                                         "type": "season", "season_num": 1})
    assert element["doutes"] == ["doublage"]
    assert [(s["type"], s["doutes"]) for s in element["sub_items"]] == [("episode", ["doublage"])]


def test_collection_chaque_film_part_avec_son_nom(tmp_path, monkeypatch):
    from flask import Flask
    from routes import jobs
    films = [str(tmp_path / f"{n}.mkv") for n in "ab"]
    crees = []
    monkeypatch.setattr(jobs, "ajouter_job", lambda job, **_: crees.append(job.item))
    monkeypatch.setattr(jobs, "load_web_config", lambda: {})
    monkeypatch.setattr(jobs, "socketio", SimpleNamespace(emit=lambda *a: None))
    item = {"id": "1", "name": "Saga", "path": str(tmp_path), "type": "collection", "status": "pending",
            "files": films, "film_names": {films[0]: "Nom.A", films[1]: "Nom.B"},
            "noms_confirmes": ["Nom.A"], "tmdb_id": 555, "tmdb_origin": "ja",
            "film_tmdb": {films[0]: {"id": 1, "genre": "movie", "origine": "US"},
                          films[1]: {"id": 2, "genre": "movie", "origine": "FR"}}}
    with Flask(__name__).test_request_context(method="POST", json={"items": [item]}):
        jobs.api_create_jobs()
    assert [i["custom_name"] for i in crees] == ["Nom.A", "Nom.B"]
    # Chaque film a son numéro : jamais celui du dossier
    assert [(i["tmdb_id"], i["tmdb_origin"]) for i in crees] == [(1, "US"), (2, "FR")]
    # Un film corrigé en épisode : le numéro trouvé pour un film ne part pas
    crees.clear()
    item["film_names"][films[1]] = "Nom.S01E02.VFF.1080p.WEB.H264-AAA"
    with Flask(__name__).test_request_context(method="POST", json={"items": [item]}):
        jobs.api_create_jobs()
    assert [i["tmdb_id"] for i in crees] == [1]


def test_fenetre_bloque_tant_qu_un_doute_reste():
    statique = ICI.parents[1] / "static" / "js" / "dashboard-jobs.js"
    js = statique.read_text(encoding="utf-8")
    page = (ICI.parents[1] / "templates" / "index.html").read_text(encoding="utf-8")
    assert 'getElementById("btn-verify-confirm").disabled = pending.length > 0' in js
    assert "if (_doubtInputs().length) return;" in js
    assert "if (changed) delete input.dataset.confirme;" in js      # annuler remet le doute
    assert 'doubtsMap[it.id] = it.type === "collection" ? [] : ["echec"]' in js
    assert "noms_confirmes" in js and "film_names" in js
    assert "const aLancer = _verifyItems.filter(i => !ecartes.has(i.id));" in js
    assert "await _doStartJobs(aLancer);" in js
    assert "btn-verify-confirm-all" in page and "verify-failed" in page
    # La fenêtre et la CLI lisent « plusieurs épisodes » de la même façon
    assert f"const _SEVERAL_RE = /{rn._MULTI_RE.pattern}/i;" in js


def test_chaque_doute_a_une_issue():
    """Un bouton, une correction, ou une ligne qui ne part pas sans bloquer les autres."""
    js = (ICI.parents[1] / "static" / "js" / "dashboard-jobs.js").read_text(encoding="utf-8")
    a_corriger = ("supports", "source")             # _toFix : la modification lève le doute
    a_la_main = rn.A_LA_MAIN_CODES                  # ne bloquent pas, aucun job
    boutons = (*rn.CONFIRMABLES, "echec")
    assert 'return doutes.includes("supports") || doutes.includes("source");' in js
    assert '(doutes.includes("plusieurs") || doutes.includes("numero")) && !_numberingFix(input)' in js
    assert 'const aLaMain = doutes.includes("plusieurs") || doutes.includes("numero");' in js
    assert "const bouton = _toFix(doutes) || aLaMain ?" in js
    assert "return !_byHand(input) && !modified && !input.dataset.confirme;" in js
    codes = (*boutons, *a_corriger, *a_la_main)
    assert len(set(codes)) == len(codes)
    for langue in ("fr", "en", "es", "it", "de"):
        textes = json.loads((ICI.parents[1] / "static" / "locales" / f"{langue}.json").read_text(encoding="utf-8"))
        for cle in (*codes, "manuel", "confirm", "confirmed", "confirm_all", "failed"):
            assert textes[f"verify.doubt.{cle}"]
        assert textes["outcome.a_confirmer"]


# ── « À confirmer » : un résultat neutre ─────────────────────────────────────

def test_a_confirmer_est_neutre(tmp_path, monkeypatch):
    from core import db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "history.db")
    db.init_db()
    db.db_record_job_history({"/medias/Film.mkv": {
        "type": "file", "tag": "", "processed_at": "2026-01-01T00:00:00", "status": "error",
        "job_id": "j", "source": "job", "tracker_id": None, "outcome": "a_confirmer", "detail": "doute"}})
    assert db.db_history_compteurs()["errors"] == 0
    static = ICI.parents[1] / "static" / "js"
    assert '["doublon", "ignore", "a_confirmer"]' in (static / "outcomes.js").read_text(encoding="utf-8")
    assert 'outcome === "a_confirmer"' in (static / "dashboard-jobs.js").read_text(encoding="utf-8")


def test_le_pack_en_ligne_reste_dit_en_ligne():
    from core import job as jobs, resultats

    releases = [{"outcome": "a_confirmer", "detail": "numérotation sans règle : à envoyer à la main"},
                {"outcome": "en_seed", "detail": ""}]
    assert resultats.bilan(releases)[0] == "en_seed"
    sorties = []
    for outcome, partie in (("en_seed", releases), ("a_confirmer", releases[:1])):
        job = SimpleNamespace(outcome=outcome, releases=partie, _codes=[0, 4], _push=sorties.append)
        jobs.Job._annoncer(job)
    assert "En ligne, sauf une release à envoyer à la main" in sorties[0]
    assert "Rien envoyé, à envoyer à la main" in sorties[1]
