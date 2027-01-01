# -*- coding: utf-8 -*-
"""Module vidéo du nouveau moteur : même lecture du disque, même nom, même formulaire et même
fiche TMDB que le moteur actuel ; puis ce qui lui est propre (demande, verrous, questions, NFO).

Le reste est comparé de bout en bout par ``test_comparer_moteurs.py``."""
import argparse
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("pydantic")

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(Path(__file__).parent), str(WEB), str(WEB.parent)]
os.environ.setdefault("UNIT3DUP_CONFIG_ROOT", tempfile.mkdtemp())

import comparer_moteurs as comparer  # noqa: E402
import test_comparer_moteurs as scenarios  # noqa: E402
from common import config_settings  # noqa: E402
from common.external_services.theMovieDB.core import api  # noqa: E402
from common.resultat import Resultat  # noqa: E402
from moteur import __main__ as moteur  # noqa: E402
from moteur.modules import video  # noqa: E402
from moteur.modules.video.doublons import Doublons  # noqa: E402
from moteur.modules.video import contenu, fiche as fiches, formulaire, nom as noms  # noqa: E402
from moteur.tronc.demande import Demande  # noqa: E402
from moteur.tronc.livraison import Arret  # noqa: E402
from moteur.tronc.verrou import Verrou  # noqa: E402
from unit3dup import duplicate, upload  # noqa: E402
from unit3dup.media_manager.ContentManager import ContentManager  # noqa: E402

Q = "1080p.WEB.H264-GRP"
VARIABLES = {"nom": "CUSTOM_RELEASE_NAME", "noms": "CUSTOM_NAME_MAP", "noms_confirmes": "NOMS_CONFIRMES",
             "tmdb_genre": "TMDB_GENRE", "tmdb_origine": "TMDB_ORIGIN", "dossiers_source": "SOURCE_FOLDERS"}

#: Fichiers sur le disque, chemin envoyé (le premier sinon), choix du dashboard.
CAS = {
    "film": ([f"Film.2020.FRENCH.{Q}.mkv"],),
    "film_espaces": (["Mon film (2020) [VFF] 1080p WEB H264-GRP.mkv"],),
    "film_origine_fr": ([f"Film.2020.FRENCH.{Q}.mkv"], "", {"tmdb_origine": "US, fr"}),
    "film_origine_ca": ([f"Film.2020.VFQ.{Q}.mkv"], "", {"tmdb_origine": "CA"}),
    "film_et": ([f"Lui.&.Elle.2020.VFF.{Q}.mkv"], "", {"tmdb_origine": "FR"}),
    "film_numero_dans_le_nom": ([f"Film (2020) {{tmdb-123}} VFF {Q}.mkv"],),
    "film_numero_du_dossier": ([f"Film (2020) {{tmdb-77}}/Film.VFF.{Q}.mkv"],),
    "film_igdb": ([f"Film {{igdb-5}} 2020 VFF {Q}.mkv"],),
    "film_imdb_du_dossier": ([f"Film {{imdb-55}}/Film.2020.VFF.{Q}.mkv"], "Film {imdb-55}"),
    "film_en_dossier": ([f"Film.2020.VFF.{Q}/film.mkv", f"Film.2020.VFF.{Q}/film.nfo"], f"Film.2020.VFF.{Q}"),
    "film_bonus": ([f"Film.2020.VFF.{Q}/Bonus/a.mkv", f"Film.2020.VFF.{Q}/film.mkv"], f"Film.2020.VFF.{Q}"),
    "film_deux_dossiers": ([f"Films/Film 2019/Film.VFF/film.{Q}.mkv"],),
    "film_deux_supports": ([f"Film.2020.VFF.BluRay.{Q}.mkv"],),
    "film_sans_type": (["Film.2020.VFF.1080p.H264-GRP.mkv"],),
    "film_a_nombre": ([f"Room.237.VFF.{Q}.mkv"],),
    "film_a_nombre_confirme": ([f"Room.237.VFF.{Q}.mkv"], "", {"noms_confirmes": [f"Room.237.VFF.{Q}"]}),
    "film_disque": (["Film.2020.COMPLETE.BLURAY-GRP/BDMV/STREAM/1.m2ts"], "Film.2020.COMPLETE.BLURAY-GRP"),
    "episode": ([f"Serie/Saison_02/Show.S02E05.VFF.{Q}.mkv"],),
    "episode_annee": ([f"Show.2011.S02E05.MULTi.{Q}.mkv"],),
    "episode_double": ([f"Show.S02E05E06.VFF.{Q}.mkv"],),
    "episode_choisi": ([f"Show.EP05.VFF.{Q}.mkv"], "", {
        "nom": f"Show.S01E05.VFF.{Q}", "noms_confirmes": [f"Show.S01E05.VFF.{Q}"]}),
    "special": ([f"Show.S00E03.VFF.{Q}.mkv"],),
    "pack": ([f"Show.S01.VFF.{Q}/Show.S01E0{i}.mkv" for i in (1, 2)], f"Show.S01.VFF.{Q}"),
    "pack_speciaux": ([f"Show.S00.VFF.{Q}/Show.S00E01.mkv"], f"Show.S00.VFF.{Q}"),
    "pack_partiel": ([f"Show.S01E01-E05.VFF.{Q}/Show.S01E01.mkv"], f"Show.S01E01-E05.VFF.{Q}"),
    "pack_fichier": ([f"Show.S02.VFF.{Q}.mkv"],),
    "pack_sans_titre": ([f"Breaking Bad (2008)/Saison 1/Breaking.Bad.S01E01.VFF.{Q}.mkv"],
                        "Breaking Bad (2008)/Saison 1"),
    "pack_sans_titre_source": ([f"Breaking Bad/S01/Breaking.Bad.S01E01.VFF.{Q}.mkv"], "Breaking Bad/S01",
                               {"dossiers_source": ["Breaking Bad"]}),
    "integrale": ([f"Show.INTEGRALE.VFF.{Q}/S01/Show.S01E01.mkv"], f"Show.INTEGRALE.VFF.{Q}"),
    "integrale_une_saison": ([f"Show.S01.INTEGRALE.VFF.{Q}/Show.S01E01.mkv"], f"Show.S01.INTEGRALE.VFF.{Q}"),
    "choix_du_dossier": ([f"Show.S01.VFF.{Q}/Show.S01E01.mkv"], f"Show.S01.VFF.{Q}", {
        "nom": "Autre", "noms": {f"Show.S01.VFF.{Q}": f"Show.S01.COMPLETE.VFF.{Q}"}}),
    "choix_de_l_episode": ([f"Show.S01.VFF.{Q}/Show.S01E01.mkv"], f"Show.S01.VFF.{Q}", {
        "noms": {"Show.S01E01": "Pas.Celui.Ci"}}),
    "choix_du_film": ([f"Film (2020)/Film 2020 VFF {Q}.mkv"], "Film (2020)", {
        "noms": {f"Film.2020.VFF.{Q}": f"Film.2020.VFF.Choisi.{Q}"}}),
    "genre_impose": ([f"10x10.2018.VFF.{Q}.mkv"], "", {"tmdb_genre": "movie"}),
}

_VIDEO = SimpleNamespace(mediainfo="infos", description="texte", is_hd=0)
_MEDIAINFO = "Audio #1\nTitle : VFF\nLanguage : French (FR)\nAudio #2\nLanguage : English\n"


@pytest.fixture
def reglages(monkeypatch):
    """Ce que les deux moteurs lisent dans la configuration."""
    prefs = SimpleNamespace(ANON=True, PERSONAL_RELEASE=False, WATCHER_PATH="/surveille", SKIP_TMDB=False, SIZE_TH=50,
                            CACHE_DBONLINE=False, SKIP_YOUTUBE=True, PREFERRED_LANG="all")
    for lue in {id(c): c for c in (config_settings, upload.config_settings, api.config_settings)}.values():
        monkeypatch.setattr(lue, "user_preferences", prefs)
    for variable in VARIABLES.values():
        monkeypatch.delenv(f"U3D_{variable}", raising=False)
    for variable in ("U3D_TMDB_ID", "U3D_AUTO"):
        monkeypatch.delenv(variable, raising=False)
    return prefs


def _disque(racine, fichiers):
    for fichier in fichiers:
        chemin = racine / fichier
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_bytes(b"x" * 1024)


def _demande(chemin, **plus):
    return Demande(**{"chemin": str(chemin), "journal": "/j.jsonl", **plus})


def _actuel(chemin, mediainfo, origine):
    """Ce que le moteur actuel lit, puis ce qu'il enverrait."""
    cli = argparse.Namespace(force=None, personal=False, scan=None)
    media, = ContentManager(path=str(chemin), mode="folder" if chemin.is_dir() else "man", cli=cli).process()
    media._media_file = mediainfo
    bot = upload.UploadBot(content=media, tracker_name="GEMINI", cli=cli)
    bot.classer()
    avant = bot._nom_prevu(), bot.raison_a_confirmer()
    lever = bot.fiche_peut_lever(avant[1])
    bot.origine = origine
    envoye = bot.data(7, 0, "mots", _VIDEO, [16], None)
    return media, avant, lever, dict(envoye.data) if envoye else None, bot.raison_a_confirmer()


def _nouveau(demande, mediainfo, origine):
    media = contenu.lire(demande.chemin)
    media._media_file = mediainfo
    nom = noms.Nom(media, demande)
    nom.classer()
    prevu = nom.calculer()
    avant = prevu, nom.doute(prevu)
    lever = nom.fiche_peut_lever(avant[1])
    nom.origine = origine
    final = nom.calculer()
    fiche = SimpleNamespace(video_id=7, imdb_id=None, keywords_list="mots")
    try:
        champs = formulaire.remplir(media, final, "GEMINI", fiche, _VIDEO, [16], None)
    except Arret:
        champs = None
    return media, avant, lever, champs, nom.doute(final)


@pytest.mark.parametrize("mediainfo, origine", [
    ("General", ""), (_MEDIAINFO, ""), ("General", "FR")], ids=["rien", "pistes", "francais"])
@pytest.mark.parametrize("cas", list(CAS))
def test_meme_lecture_meme_nom_meme_formulaire(tmp_path, monkeypatch, reglages, cas, mediainfo, origine):
    fichiers, cible, choix = (*CAS[cas], *("", {})[len(CAS[cas]) - 1:])
    _disque(tmp_path, fichiers)
    choix = {c: [str(tmp_path / d) for d in v] if c == "dossiers_source" else v for c, v in choix.items()}
    demande = _demande(tmp_path / (cible or fichiers[0]), **choix)
    for champ, valeur in choix.items():
        valeur = os.pathsep.join(valeur) if champ == "dossiers_source" else valeur
        monkeypatch.setenv(f"U3D_{VARIABLES[champ]}", valeur if isinstance(valeur, str) else json.dumps(valeur))
    monkeypatch.setattr(upload, "Unit3d", lambda **_: SimpleNamespace(data={}))

    infos = SimpleNamespace(info=mediainfo, is_silent=False, video_height=1080,
                            video_scan_type="Progressive", available_languages=[])
    media, *attendu = _actuel(Path(demande.chemin), infos, origine)
    for variable in VARIABLES.values():     # le nouveau moteur ne lit que la demande
        monkeypatch.delenv(f"U3D_{variable}", raising=False)
    lu, *obtenu = _nouveau(demande, infos, origine)
    for champ in ("category", "torrent_name", "torrent_path", "torrent_pack", "file_name", "display_name",
                  "guess_season", "guess_episode", "guess_title"):
        assert getattr(lu, champ) == getattr(media, champ), champ
    assert [int(lu.tmdb_id), int(lu.imdb_id)] == [int(media.tmdb_id), int(media.imdb_id)]
    if obtenu[2]:       # le tracker reçoit ces deux-là comme des valeurs par défaut
        obtenu[2] = {c: v for c, v in obtenu[2].items() if c not in ("tvdb", "mal", "igdb")}
    assert obtenu == attendu


def test_memes_textes_que_le_moteur_actuel():
    assert (noms.RAISONS, noms.A_LA_MAIN) == (upload._RAISONS, upload.A_LA_MAIN)
    source = (WEB / "core" / "db.py").read_text(encoding="utf-8")
    assert "numéro TMDB introuvable" in source and "numéro TMDB introuvable" in video.SANS_NUMERO


@pytest.mark.parametrize("fichiers, cible, resultat", [
    ([], "absent.mkv", Resultat.ERREUR), (["vide/lisez.txt"], "vide", None),
    (["Jeu.PC-CODEX/setup.exe"], "Jeu.PC-CODEX", Resultat.IGNORE),
])
def test_pas_une_video(tmp_path, fichiers, cible, resultat):
    _disque(tmp_path, fichiers)
    with pytest.raises(Arret) as arret:
        contenu.lire(str(tmp_path / cible))
    assert resultat in (None, arret.value.resultat)


@pytest.mark.parametrize("en_source", [False, True])
def test_doublons_meme_titre_d_un_pack_sans_titre(tmp_path, monkeypatch, reglages, en_source):
    """Un dossier source n'est jamais pris pour le titre de la série."""
    _disque(tmp_path, [f"Breaking Bad/Saison 1/Breaking.Bad.S01E01.VFF.{Q}.mkv"])
    pack = tmp_path / "Breaking Bad" / "Saison 1"
    sources = [str(pack.parent)] if en_source else []
    monkeypatch.setattr(duplicate, "Torrent", lambda **_: None)
    demande = _demande(pack, dossiers_source=sources, tmdb_id=12)
    nouveau = Doublons(contenu.lire(str(pack)), "GEMINI", demande)
    titre, dossier = nouveau.titre(), nouveau.dossier_serie
    monkeypatch.setenv("U3D_SOURCE_FOLDERS", os.pathsep.join(sources))
    actuel = duplicate.Duplicate(content=contenu.lire(str(pack)), tracker_name="GEMINI",
                                 cli=SimpleNamespace(notitle=None, scan=None))
    assert (titre, dossier) == (actuel.titre(), actuel.dossier_serie)
    assert dossier == (None if en_source else "Breaking Bad") and nouveau._numero_tmdb() == "12"


# ── Fiche TMDB ───────────────────────────────────────────────────────────────

class _Trouve:     # gardé dans la mémoire des recherches : une classe du module
    id = 42

    def __init__(self, titre):
        self.titre = titre

    def get_title(self):
        return self.titre

    get_original = get_title

    def get_date(self):
        return "2020-05-01"


@pytest.fixture
def tmdb(monkeypatch, reglages, tmp_path):
    """TMDB simulé : ``resultats`` de la recherche, ``connus`` par numéro. ``recherches`` : ce qui est demandé."""
    faux = SimpleNamespace(resultats=[], connus={}, bande_annonce="cle", recherches=[])

    def chercher(self, query, category, year=None):
        faux.recherches.append((query, category, year))
        return faux.resultats

    reglages.CACHE_DBONLINE, reglages.CACHE_PATH = True, str(tmp_path / "memoire")
    for nom, faux_appel in {
            "_search": chercher, "search_id": lambda self, video_id: faux.connus.get(video_id),
            "trailer": lambda self, numero: faux.bande_annonce, "keywords": lambda self, numero: f"mots {numero}",
            "alternative": lambda self, media_id, category: []}.items():
        monkeypatch.setattr(api.DbOnline, nom, faux_appel)
    for module in (api, fiches):
        monkeypatch.setattr(module, "IMDB", lambda: SimpleNamespace(search=lambda query: 99))
    cles = SimpleNamespace(YOUTUBE_KEY="no_key", TMDB_APIKEY="x", TMDB_ACCESS_TOKEN=None)
    for lue in (fiches.config_settings, api.config_settings):
        monkeypatch.setattr(lue, "tracker_config", cles)
    return faux


def _media(tmp_path, nom=f"Mon.Film.2020.VFF.{Q}.mkv", numero=0):
    _disque(tmp_path, [nom])
    media = contenu.lire(str(tmp_path / nom))
    media.tmdb_id = numero or media.tmdb_id
    return media


def _vu(fiche):
    return (fiche.video_id, fiche.imdb_id, fiche.trailer_key, fiche.keywords_list, fiche.year,
            bool(fiche.result)) if fiche else None


@pytest.mark.parametrize("cas, numero, tape, attendu", [
    (dict(resultats=[_Trouve("Mon Film")]), 0, [], 42),
    (dict(resultats=[_Trouve("Autre Chose")], connus={7: _Trouve("Bon")}), 0, [5, 7], 7),
    (dict(connus={7: _Trouve("Bon")}, bande_annonce=None), 0, [7], 7),
    (dict(), 0, [0], 0), (dict(), 12, [], 12),
    (dict(resultats=None), 0, [], None),        # TMDB ne répond pas
], ids=["trouve", "autre_titre", "tape", "sans", "donne", "panne"])
def test_meme_fiche(tmp_path, monkeypatch, reglages, tmdb, cas, numero, tape, attendu):
    vars(tmdb).update(cas)

    def lire(creer):
        reglages.CACHE_PATH += "-suite"
        try:
            return _vu(creer(_media(tmp_path, numero=numero)).media_result)
        except SystemExit:
            return "arrêt"

    a_taper = iter(tape)
    monkeypatch.setattr(api.custom_console, "user_input", lambda message: next(a_taper))
    actuelle = lire(lambda media: api.DbOnline(media=media, category="movie", no_title="", year=2020))
    reponses = iter(tape)
    nouvelle = lire(lambda media: fiches.Fiche(media, 2020, lambda titre: next(reponses)))
    assert nouvelle == actuelle
    assert nouvelle == "arrêt" if attendu is None else nouvelle[0] == attendu


def test_sans_memoire_le_numero_tape_est_suivi(tmp_path, reglages, tmdb):
    reglages.CACHE_DBONLINE, tmdb.connus = False, {7: _Trouve("Bon")}
    assert fiches.Fiche(_media(tmp_path), None, lambda titre: 7).media_result.video_id == 7


def test_youtube_en_panne_ne_bloque_rien(tmp_path, monkeypatch, tmdb):
    fiches.config_settings.tracker_config.YOUTUBE_KEY = "cle"

    def casse(titre):
        raise OSError("coupé")
    monkeypatch.setattr(fiches, "YtTrailer", casse)
    assert fiches.Fiche(_media(tmp_path), None, lambda titre: 0).media_result.trailer_key is None


@pytest.mark.parametrize("auto, passer, reponses, attendu", [
    (True, False, [], Arret), (False, True, [], 0), (False, False, ["abc", "99999999", " 12 "], 12),
    (False, False, ["0"], 0),
])
def test_numero_demande_au_dashboard(tmp_path, reglages, auto, passer, reponses, attendu):
    reglages.SKIP_TMDB, a_lire, posees = passer, iter(reponses), []

    def poser(release, code, choix, **precisions):
        posees.append((code, choix, precisions))
        return next(a_lire)

    media = SimpleNamespace(category="movie")
    demander = video._demander_numero(_demande("/f.mkv", auto=auto), SimpleNamespace(poser=poser), None, media)
    if attendu is Arret:
        with pytest.raises(Arret) as arret:
            demander("Mon Film")
        assert (arret.value.resultat, arret.value.detail) == (Resultat.IGNORE, video.SANS_NUMERO)
    else:
        assert demander("Mon Film") == attendu
    assert posees == [("tmdb", [], {"titre": "Mon Film", "genre": "movie"})] * len(reponses)


# ── NFO ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("fichiers, cible, attendu", [
    (["a.mkv", "a.nfo", "b.nfo"], "a.mkv", b"a.nfo"), (["a.mkv"], "a.mkv", b"a.mkv"),
    (["Show.S02.mkv", "Show.S02.nfo"], "Show.S02.mkv", b"Show.S02.nfo"),
    (["Show.S02/Show.S02E01.mkv", "Show.S02/lisez.NFO"], "Show.S02", b"lisez.NFO"),
    (["Show.S02/Show.S02E01.mkv"], "Show.S02", b"Show.S02E01.mkv"),
    (["Show.S02/Disque 1/Show.S02E01.mkv"], "Show.S02", None),
])
def test_nfo_present_ou_genere(tmp_path, monkeypatch, fichiers, cible, attendu):
    for fichier in fichiers:
        _disque(tmp_path, [fichier])
        (tmp_path / fichier).write_bytes(Path(fichier).name.encode())
    monkeypatch.setattr(formulaire, "MediaFile", lambda chemin: Path(chemin).name)
    monkeypatch.setattr(formulaire.Video, "generate_nfo_file",
                        staticmethod(lambda infos, sortie: bool(Path(sortie).write_text(infos))))
    avant = sorted(tmp_path.rglob("*"))
    assert formulaire.nfo(contenu.lire(str(tmp_path / cible))) == attendu
    assert sorted(tmp_path.rglob("*")) == avant     # rien d'écrit à côté des fichiers


def test_nfo_facultatif(tmp_path, monkeypatch):
    media = _media(tmp_path)

    def casse(*_):
        raise OSError("disque")
    monkeypatch.setattr(formulaire, "MediaFile", casse)
    assert formulaire.nfo(media) is None
    os.remove(media.file_name)
    assert formulaire.nfo(media) is None


def test_langue_voulue():
    def media(*langues):
        return SimpleNamespace(audio_languages=list(langues))

    francais = contenu.ManageTitles.convert_iso("FR")
    assert contenu.langue_voulue(media(), "fr") and contenu.langue_voulue(media("xx"), "all")
    assert contenu.langue_voulue(media(*francais), "fr") and not contenu.langue_voulue(media("xx"), "fr")


# ── Point d'entrée ───────────────────────────────────────────────────────────

@pytest.fixture
def lancer(tmp_path, monkeypatch):
    """``main()`` avec un faux envoi ; rend le code, et note les releases livrées."""
    livrees = []

    class FauxLivreur:
        def __init__(self):
            self.bilans = []

        def client_joignable(self):
            return True

        def livrer(self, release, preparer):
            resultat, detail = Resultat.EN_SEED, ""
            try:
                preparer()
            except Arret as arret:
                resultat, detail = arret.resultat, arret.detail
            livrees.append((release.nom, resultat, detail))
            release.fin(resultat.name.lower(), detail)
            self.bilans.append(SimpleNamespace(resultat=resultat, envoi_parti=False, voulu=False))

    monkeypatch.setattr("moteur.tronc.livraison.Livreur", FauxLivreur)
    monkeypatch.setattr(moteur.Moteur, "accueil", lambda self: None)
    monkeypatch.setattr(video, "preparer", lambda *_: None)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    _disque(tmp_path, ["f.2020.mkv", "vide/x.txt"])
    (tmp_path / "verrous").mkdir()

    def lancer(cible="f.2020.mkv", **plus):
        demande = Demande(chemin=str(tmp_path / cible), journal=str(tmp_path / "j.jsonl"), **plus)
        demande.ecrire(tmp_path / "d.json")
        return moteur.main([str(tmp_path / "d.json"), str(tmp_path / "verrous")])

    lancer.livrees, lancer.dossier = livrees, tmp_path
    return lancer


def _journal(lancer):
    fichier = lancer.dossier / "j.jsonl"
    return [json.loads(ligne) for ligne in fichier.read_text().splitlines()] if fichier.exists() else []


def test_une_demande_une_release(lancer):
    assert lancer() == 0
    assert lancer.livrees == [("f.2020.mkv", Resultat.EN_SEED, "")]
    assert [e["etape"] for e in _journal(lancer)] == ["preparee", "fin"]
    with pytest.raises(EOFError):       # une vieille question de la CLI échoue, sans attendre
        input()
    for verrou in (lancer.dossier / "verrous").iterdir():
        assert not Verrou(verrou).pris()


@pytest.mark.parametrize("cible, plus, resultat, code", [
    ("absent.mkv", {}, Resultat.ERREUR, 1), ("vide", {}, None, None),
    ("f.2020.mkv", {"categorie": "jeu"}, Resultat.IGNORE, 4),
])
def test_release_impossible_notee(lancer, cible, plus, resultat, code):
    obtenu = lancer(cible, **plus)
    (nom, rendu, detail), = lancer.livrees
    assert nom == cible and "rien n'est parti" in detail and resultat in (None, rendu) and code in (None, obtenu)
    assert _journal(lancer)[-1]["envoi_parti"] is False


def test_demande_refusee(lancer, tmp_path):
    (tmp_path / "d.json").write_text("{}")
    assert moteur.main([str(tmp_path / "d.json"), str(tmp_path / "verrous")]) == 1
    assert moteur.main([]) == 1
    assert lancer.livrees == [] and _journal(lancer) == []


def test_release_deja_prise_par_un_autre_moteur(lancer, tmp_path):
    autre = Verrou.de_release(tmp_path / "verrous", str(tmp_path / "f.2020.mkv"))
    assert autre.prendre()
    try:
        assert lancer() == 1
    finally:
        autre.rendre()
    (_, resultat, detail), = lancer.livrees
    assert resultat is Resultat.ERREUR and "autre job" in detail


def test_job_deja_en_cours_son_journal_intact(lancer, tmp_path):
    autre = Verrou.de_job(tmp_path / "verrous", str(tmp_path / "j.jsonl"))
    assert autre.prendre()
    try:
        assert lancer() == 1
    finally:
        autre.rendre()
    assert lancer.livrees == [] and _journal(lancer) == []


@pytest.mark.parametrize("arret, code, fin", [
    (SystemExit(1), 1, True), (RuntimeError("api_token=cle_secrete"), 1, True), (KeyboardInterrupt(), None, False)])
def test_arret_a_l_accueil(lancer, monkeypatch, capsys, arret, code, fin):
    def accueil(self):
        raise arret
    monkeypatch.setattr(moteur.Moteur, "accueil", accueil)
    obtenu = lancer()
    assert obtenu != 0 and code in (None, obtenu) and lancer.livrees == []
    assert [e["resultat"] for e in _journal(lancer)] == ["erreur"] * fin
    assert "cle_secrete" not in capsys.readouterr().out


def test_console_perdue_apres_un_envoi_parti(lancer, monkeypatch):
    """Dashboard arrêté : « 1 » voudrait dire que rien n'est parti."""
    from moteur.tronc.livraison import Livreur
    livrer = Livreur.livrer

    def coupe(self, release, preparer):
        livrer(self, release, preparer)
        self.bilans[-1].envoi_parti = True
        raise BrokenPipeError
    monkeypatch.setattr(Livreur, "livrer", coupe)

    def ecrire(*_, **__):
        raise BrokenPipeError
    monkeypatch.setattr(moteur, "print", ecrire, raising=False)
    assert lancer() == 3


def test_ffmpeg_ne_lit_pas_les_reponses(tmp_path, monkeypatch):
    from common import frames
    entrees = []

    def run(commande, stdin=None, **_):
        entrees.append(stdin)
        raise FileNotFoundError
    monkeypatch.setattr(frames.subprocess, "run", run)
    images = frames.VideoFrame("f.mkv", 1)
    for appel in (images._get_video_duration, lambda: images._extract_frame(1),
                  lambda: images.create_webp_from_video("f.mkv", 0, 1, str(tmp_path / "f.webp"))):
        with pytest.raises(SystemExit):
            appel()
    assert entrees == [frames.subprocess.DEVNULL] * 3


# ── Vu par le dashboard : avancement et questions ────────────────────────────

def _lancer_scenario(tmp_path, nom):
    run = comparer.lancer(tmp_path / nom, scenarios.NOUVEAU_MOTEUR, **scenarios.SCENARIOS[nom])
    return comparer.relever(run)["journal"]["evenements"]


def test_avancement_et_question_dans_le_journal(tmp_path):
    evenements = _lancer_scenario(tmp_path, "doublon_continuer")
    question, = [e for e in evenements if e["etape"] == "question"]
    assert (question["code"], question["choix"]) == ("doublon", ["continuer", "ignorer"])
    double, = question["doublons"]
    assert str(double["numero"]) == "1" and double["nom"] and double["niveau"] == "certain" and double["raison"]
    phases = list(dict.fromkeys(e["phase"] for e in evenements if e["etape"] == "progres"))
    assert phases == ["torrent", "doublons", "tmdb", "captures"]


def test_question_avant_l_envoi(tmp_path):
    question, = [e for e in _lancer_scenario(tmp_path, "nom_confirmer_oui") if e["etape"] == "question"]
    assert question["code"] == "envoi" and question["nom"].startswith("Delta.2020.VFF")
    assert question["doute"] == noms.RAISONS["doublage"]
