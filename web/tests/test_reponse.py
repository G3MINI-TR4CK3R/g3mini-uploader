# -*- coding: utf-8 -*-
"""Lecture de la réponse du tracker à un envoi : refus, doublon ou incertain."""
import json
import sys
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(1, str(Path(__file__).resolve().parents[1]))

import faux_services as banc  # noqa: E402

LIEN = "https://tracker.invalid/torrent/download/12345.CLEBIDON"
PRIS_FR = "La valeur du champ name a déjà été prise."
PRIS_EN = "The name has already been taken."
DEJA = "déjà présent sur le tracker : "
TITRE = "Le titre du nom ne correspond pas à la fiche TMDB 7 (« {} »)."


def _lire(code, corps, entetes=None):
    from unit3dup.reponse import lire

    texte = corps if isinstance(corps, str) else json.dumps(corps)
    return lire(code, entetes or {}, texte)


def _champs(**data):
    return {"success": False, "message": "Validation Error.", "data": data}


def _texte(data):
    return {"success": False, "message": "Validation Error.", "data": data}


def _cas(nom, code, corps, resultat, motif, detail):
    return pytest.param(code, corps, resultat, motif, detail, id=nom)


@pytest.mark.parametrize("code, corps, resultat, motif, detail", [
    _cas("cle", 401, {"message": "Unauthenticated."}, "REFUSE", "cle", "Unauthenticated."),
    _cas("banni", 200, {"message": "Ce compte est banni !"}, "REFUSE", "banni", "Ce compte est banni !"),
    _cas("droits", 403, {"message": "Erreur : vos droits d'upload sont désactivés"},
         "REFUSE", "droits", "Erreur : vos droits d'upload sont désactivés"),
    _cas("quota", 403, {"success": False,
                        "message": "Vous avez déjà 3 torrent(s) en attente de modération."},
         "REFUSE", "quota", "Vous avez déjà 3 torrent(s) en attente de modération."),
    _cas("ip", 403, {"message": "Your access to SITE has been restricted."},
         "REFUSE", "ip", "Your access to SITE has been restricted."),
    _cas("torrent", 404, _texte("You Must Provide A Valid Torrent File For Upload!"),
         "REFUSE", "torrent", "You Must Provide A Valid Torrent File For Upload!"),
    _cas("fichiers", 404, _texte("Invalid Filenames In Torrent Files!"),
         "REFUSE", "fichiers", "Invalid Filenames In Torrent Files!"),
    _cas("nfo", 404, _texte("You Must Provide A Valid NFO File For Upload!"),
         "REFUSE", "nfo", "You Must Provide A Valid NFO File For Upload!"),
    _cas("mediainfo_texte", 404, _texte("MediaInfo is required for this category."),
         "REFUSE", "mediainfo", "MediaInfo is required for this category."),
    _cas("categorie", 404, {"message": "No query results for model [Category] 999"},
         "REFUSE", "categorie", "No query results for model [Category] 999"),
    _cas("trop_gros", 413, {"message": "The POST data is too large."}, "REFUSE", "trop_gros",
         "envoi trop gros pour le site (HTTP 413), rien n'est parti"),
    _cas("trop_gros_html", 413, "<html>413</html>", "REFUSE", "trop_gros",
         "envoi trop gros pour le site (HTTP 413), rien n'est parti"),
    _cas("sous_titres", 404, _champs(mediainfo=["Sous-titres PGS interdits."], code="subtitles-image-only"),
         "REFUSE", "mediainfo", "Sous-titres PGS interdits."),
    _cas("plusieurs_champs", 404,
         _champs(resolution_id=["Résolution obligatoire."], name=["Deux sources.", "Deux codecs."],
                 code="field-conflict"),
         "REFUSE", "", "Résolution obligatoire.\nDeux sources.\nDeux codecs."),
    _cas("titre_taken", 404, _champs(name=[TITRE.format("Taken")], code="title-tmdb-mismatch"),
         "REFUSE", "titre_tmdb", TITRE.format("Taken")),
    _cas("titre_deja_vu", 404, _champs(name=[TITRE.format("Déjà vu")], code="title-tmdb-mismatch"),
         "REFUSE", "titre_tmdb", TITRE.format("Déjà vu")),
    _cas("titre_sans_code", 404, _champs(name=[TITRE.format("Already Taken")]),
         "REFUSE", "", TITRE.format("Already Taken")),
    _cas("pris_fr", 404, _champs(name=[PRIS_FR]), "DOUBLON", "nom_pris", DEJA + PRIS_FR),
    _cas("pris_en", 404, _champs(name=[PRIS_EN]), "DOUBLON", "nom_pris", DEJA + PRIS_EN),
    _cas("pris_422", 422, {"message": PRIS_EN, "errors": {}, "data": {"name": [PRIS_EN]}},
         "DOUBLON", "nom_pris", DEJA + PRIS_EN),
    _cas("pris_et_autre_champ", 404, _champs(name=[PRIS_FR], type_id=["Type invalide."]),
         "REFUSE", "", f"{PRIS_FR}\nType invalide."),
    _cas("pris_et_autre_message", 404, _champs(name=[PRIS_FR, "Deux sources."]),
         "REFUSE", "", f"{PRIS_FR}\nDeux sources."),
    _cas("pris_avec_code", 404, _champs(name=[PRIS_FR], code="field-conflict"), "REFUSE", "", PRIS_FR),
    _cas("tmdb_panne", 404, _champs(name=["TMDB ne répond pas."], code="tmdb-unavailable"),
         "REFUSE", "tmdb", "TMDB ne répond pas."),
    _cas("message_seul", 404, {"success": False, "message": "Refus."}, "REFUSE", "", "Refus."),
    _cas("data_liste_hors_409", 404, {"success": False, "message": "Refus.", "data": [1, 2]},
         "REFUSE", "", "Refus."),
    _cas("409_liste_vide", 409, {"success": False, "message": "Doublon.", "data": []},
         "REFUSE", "contenu", "Doublon."),
    _cas("409_mal_formee", 409,
         {"success": False, "message": "Doublon.", "data": [3, {"id": "1", "name": "A"},
                                                            {"id": True, "name": "B"}, {"id": 2}]},
         "REFUSE", "contenu", "Doublon."),
    _cas("tableau_json", 404, [1, 2], "REFUSE", "inattendu", "HTTP 404, réponse inattendue du site"),
    _cas("html_4xx", 403, "<html>Cloudflare</html>", "REFUSE", "inattendu",
         "HTTP 403, réponse inattendue du site"),
    _cas("vide_4xx", 405, "", "REFUSE", "inattendu", "HTTP 405, réponse inattendue du site"),
    _cas("json_trop_profond", 404, "[" * 100_000, "REFUSE", "inattendu",
         "HTTP 404, réponse inattendue du site"),
    _cas("limite", 429, {"message": "Too Many Attempts."}, "ERREUR", "limite",
         "Too Many Attempts. (HTTP 429), rien n'est parti"),
    _cas("limite_html", 429, "<html></html>", "ERREUR", "limite",
         "trop de requêtes (HTTP 429), rien n'est parti"),
    _cas("meme_contenu", 429,
         {"success": False, "message": "Un upload du même contenu est en cours. Réessaie."},
         "ERREUR", "en_cours", "Un upload du même contenu est en cours. Réessaie. (HTTP 429), rien n'est parti"),
    _cas("redirection", 302, "", "ERREUR", "inattendu",
         "le tracker répond par une redirection (HTTP 302), rien n'est parti : "
         "vérifie l'adresse du tracker ou la clé"),
    _cas("maintenance", 503, {"message": "Service Unavailable"}, "ERREUR", "maintenance",
         "tracker en maintenance (HTTP 503), rien n'est parti"),
])
def test_refus(code, corps, resultat, motif, detail):
    lue = _lire(code, corps)
    assert (lue.resultat.name, lue.motif, lue.detail) == (resultat, motif, detail)
    assert lue.lien == ""


@pytest.mark.parametrize("code, corps", [
    (500, {"message": "Server Error"}),
    (500, {"message": "SQLSTATE[HY000] trace", "trace": ["/var/www/secret.php"]}),
    (502, "<html>Bad gateway</html>"),
    (503, "<html>Maintenance</html>"),
    (503, {"message": "Service Unavailable", "autre": 1}),
    (503, {"success": False, "message": "Indisponible"}),
    (504, ""),
    (524, "<html></html>"),
    (200, "<html>Connexion</html>"),
    (200, ""),
    (200, [1]),
    (200, {"success": False, "message": "Refus."}),
    (200, {"success": True, "data": ""}),
    (200, {"success": True}),
    (200, {"data": LIEN}),
    (200, {"data": LIEN, "message": "ok"}),
    (200, {"success": "true", "data": LIEN}),
    (200, {"message": "x", "autre": 1}),
    (201, {"success": True, "data": LIEN}),
    (404, {"success": True, "data": LIEN}),
    (204, ""),
])
def test_incertain(code, corps):
    lue = _lire(code, corps)
    assert lue.resultat.name == "INCERTAIN" and lue.motif == ""
    # Le corps n'est jamais repris
    assert lue.detail == f"envoi incertain, réponse HTTP {code} du tracker"


def test_succes():
    lue = _lire(200, {"success": True, "data": LIEN, "message": "Torrent uploaded successfully.",
                      "original_name": "Un Film", "name": "Un.Film", "name_corrections": ["points", 3]})
    assert (lue.resultat, lue.lien, lue.message) == (None, LIEN, "Torrent uploaded successfully.")
    assert (lue.nom, lue.corrections) == ("Un.Film", ("points",))


def test_409_releases_existantes():
    data = [{"id": 12, "name": "Film.2020-AAA", "url": "http://x.invalid/12"},
            {"id": 13, "name": "Film.2020-BBB [b]x[/b]\x1b http://evil.invalid/?a=1"},
            {"id": -1, "name": "Non"}, "non"]
    lue = _lire(409, {"success": False, "message": "Doublon : déjà présent.", "data": data})
    assert (lue.resultat.name, lue.motif) == ("DOUBLON", "contenu")
    assert lue.existants == ({"id": 12, "name": "Film.2020-AAA"},
                             {"id": 13, "name": "Film.2020-BBB [b]x[/b] <lien>"})
    assert lue.detail.startswith("Doublon : déjà présent.\nFilm.2020-AAA (n° 12)\n")


@pytest.mark.parametrize("valeur, attendu", [
    ("10", 10), ("0", 0), ("-5", 0), ("bientot", 0), ("", 0), (None, 0),
    ("999999999", 24 * 3600), ("9" * 5000, 0),
    (timedelta(seconds=300), 300), (timedelta(seconds=-300), 0),
])
def test_429_retry_after(valeur, attendu):
    if isinstance(valeur, timedelta):   # une date
        valeur = format_datetime(datetime.now(timezone.utc) + valeur, usegmt=True)
    lue = _lire(429, {"message": "Too Many Attempts."}, {} if valeur is None else {"Retry-After": valeur})
    assert abs(lue.attendre - attendu) <= 5


def test_texte_recu_nettoye():
    recu = ("Refus\x1b[31m\r\n\x00 voir https://tracker.invalid/a?api_token=SECRET123 "
            "api_token=\u200bSECRET456\u200b " + "x" * 5000)
    lue = _lire(404, _texte(recu))
    assert len(lue.detail) == 2000
    assert "SECRET" not in lue.detail and "http" not in lue.detail
    assert all(c.isprintable() for c in lue.detail)
    beaucoup = _lire(404, _champs(name=["y" * 900] * 9))
    assert len(beaucoup.detail) <= 2000


# ═══ Envoi complet : journal, lecture par le dashboard, faux tracker ═════════

A = "Alpha"


@pytest.fixture()
def journal_tmp(tmp_path, monkeypatch):
    from core import conf, resultats

    dossier = tmp_path / "resultats"
    dossier.mkdir()
    monkeypatch.setattr(conf, "RESULTATS_DIR", dossier)
    return resultats


def _cli(tmp_path, journal_tmp, mode, repere=A, variables=None):
    fichier = journal_tmp.chemin("j")
    run = banc.lancer_cli(tmp_path / "cli", [repere], option="-u", pannes={repere: mode} if mode else {},
                          variables={"U3D_RESULT_FILE": str(fichier), **(variables or {})})
    releases = journal_tmp.lire("j")
    assert len(releases) == 1 and len(run.tracker.envois) == 1
    return run, releases[0]


@pytest.mark.parametrize("mode, outcome, code, motif", [
    ("banni", "refuse", 1, "banni"),
    ("contenu", "doublon", 4, "contenu"),
    ("redirection", "erreur", 1, "inattendu"),
    ("maintenance", "erreur", 1, "maintenance"),
    ("maintenance_html", "incertain", 3, None),
])
def test_faux_tracker(tmp_path, journal_tmp, mode, outcome, code, motif):
    # La recherche qui suit un incertain ne doit rien retrouver : rien n'a été enregistré
    run, release = _cli(tmp_path, journal_tmp, mode)
    assert (run.code, release["outcome"], release.get("motif")) == (code, outcome, motif)
    assert release["envoi"] is (outcome == "incertain")
    assert run.qbit.ajouts == [] and run.tracker.posts == ["/api/torrents/upload"]
    assert release["tracker_id"] == ""
    if mode == "contenu":
        assert release["existants"] == [{"id": 77, "name": "Film.Deja.La-AAA"}]


def test_nom_enregistre_et_corrections(tmp_path, journal_tmp):
    run, release = _cli(tmp_path, journal_tmp, "corrige")
    assert release["outcome"] == "en_seed"
    assert release["nom_enregistre"] == run.tracker.releases[0]["nom"] + ".Corrige"
    assert release["corrections"] == ["ajout de Corrige"]


def test_ancienne_ligne_de_journal(journal_tmp):
    journal_tmp.chemin("j").write_text(
        '{"etape":"envoi","release":1,"run":0}\n'
        '{"etape":"en_ligne","release":1,"run":0,"tracker_id":"7"}\n'
        '{"etape":"fin","release":1,"run":0,"resultat":"en_seed","detail":""}\n', encoding="utf-8")
    release = journal_tmp.lire("j")[0]
    assert release["outcome"] == "en_seed"
    assert not {"motif", "existants", "nom_enregistre", "corrections"} & set(release)


def test_film_integrale_sans_saison(tmp_path, journal_tmp):
    # Film d'une collection : le dashboard impose le genre, le nom dit « INTEGRALE »
    run, _ = _cli(tmp_path, journal_tmp, None, repere="Alpha.INTEGRALE",
                  variables={"U3D_TMDB_GENRE": "movie"})
    champs = run.tracker.formulaires[0][0]
    assert "season_number" not in champs and "episode_number" not in champs


def test_delai_de_reponse():
    source = (banc.RACINE / "unit3dup" / "pvtTracker.py").read_text(encoding="utf-8")
    assert "DELAI_ENVOI = (10, 130)" in source and "allow_redirects=False" in source
