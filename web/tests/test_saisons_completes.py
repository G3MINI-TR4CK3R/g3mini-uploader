# -*- coding: utf-8 -*-
"""Une saison incomplète selon TMDB ne part jamais toute seule. TMDB est simulé."""
import argparse
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

ICI = Path(__file__).resolve()
sys.path.insert(0, str(ICI.parent))
sys.path.insert(0, str(ICI.parents[1]))
sys.path.insert(0, str(ICI.parents[2]))

pytest.importorskip("pydantic")

from core import saisons, tmdb_search, watcher  # noqa: E402
from test_auto_envoi import SAISONS, banc, envoyes, film, video  # noqa: E402,F401
from test_collections_tmdb import _Reponse  # noqa: E402

regle = saisons.completude()
JOUR = date(2026, 12, 28)
_Q = "1080p.WEB.H264-BONNE"


class FauxTMDB:
    """``series`` : numéro -> (titre, année, {saison: épisodes}, pays)."""

    def __init__(self, series, panne=None):
        self.series, self.panne, self.appels = series, panne, []

    def __call__(self, chemin, params):
        self.appels.append(chemin)
        if self.panne:
            raise self.panne
        if chemin == "search/tv":
            return {"results": [
                {"id": n, "name": t, "original_name": t, "first_air_date": f"{a}-01-01", "origin_country": [p]}
                for n, (t, a, _, p) in self.series.items() if params["query"].lower().split()[0] in t.lower()]}
        _, numero, *reste = chemin.split("/")
        if int(numero) not in self.series:
            raise regle.Absent
        fiche = self.series[int(numero)][2]
        if not reste:
            return {"seasons": [{"season_number": s, "episode_count": len(e), "air_date": "2020-01-01"}
                                for s, e in fiche.items()]}
        if int(reste[1]) not in fiche:
            raise regle.Absent
        return {"episodes": fiche[int(reste[1])]}


def eps(nombre, dates=None, **dernier):
    liste = [{"episode_number": n, "air_date": (dates or ["2020-01-01"] * nombre)[n - 1]}
             for n in range(1, nombre + 1)]
    liste[-1].update(dernier)
    return liste


LOST = {1: ("Lost", 2004, {0: eps(2), 1: eps(8), 2: eps(6)}, "US")}


def pack(tmp_path, nom, *videos, taille=1024):
    for v in videos:
        p = tmp_path / nom / v
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * taille)
    return str(tmp_path / nom)


def e(*numeros, saison=1):
    return [f"Lost.S{saison:02}E{n:02}.{_Q}.mkv" for n in numeros]


def juger(chemin, series=LOST, **options):
    return regle.verifier(regle.lire_pack(chemin), FauxTMDB(series, **options), JOUR)


INCOMPLET = regle.INCOMPLETE
A_VERIFIER = {"raison": regle.A_VERIFIER}


def test_complete_et_incomplete(tmp_path):
    assert juger(pack(tmp_path, f"Lost.S01.{_Q}", *e(*range(1, 9)))) is None
    assert juger(pack(tmp_path, "Lost.S01.720p.WEB.H264-BONNE", *e(1, 2, 3))) == {
        "raison": INCOMPLET, "n": 3, "sur": 8}
    # Un trou au milieu
    assert juger(pack(tmp_path, f"Lost.S01.VOF.{_Q}", *e(1, 2, 3, 4, 6, 7, 8)))["n"] == 7


@pytest.mark.parametrize("videos", [
    ["Lost.S01E01E02.mkv", "Lost.S01E03-E05.mkv", "Lost.S01E06-08.mkv"],
    ["Lost.S01E01-E08.mkv"],
    [f"Lost.1x{n:02}.mkv" for n in range(1, 7)] + ["Lost.1x07-08.mkv"],
    [f"E{n:02}.mkv" for n in range(1, 9)],
    [f"Saison 1/Episode {n}.mkv" for n in range(1, 9)],
    e(*range(1, 9)) + ["Lost.S00E01.mkv", "Lost.S01E00.mkv"],               # spéciaux : à part
    e(*range(1, 9)) + ["Bonus/Interview.mkv", "sample.mkv", "Lost.Featurette.mkv"],
    e(*range(1, 9)) + ["Lost.S01E08.REPACK.mkv"],                            # en double
    [f"Lost.S01EP{n:02}.mkv" for n in range(1, 8)] + ["Lost.S01E08v2.mkv"],
    [f"Ep.{n:02}.mkv" for n in range(1, 9)],
    e(*range(1, 9)) + ["Specials/OAV.mkv"],
], ids=["doubles", "un_fichier", "croix", "E", "episode", "speciaux", "bonus", "double", "EP_v2", "Ep.", "dossier_speciaux"])
def test_ecritures_d_une_saison_complete(tmp_path, videos):
    assert juger(pack(tmp_path, f"Lost.S01.{_Q}", *videos)) is None


@pytest.mark.parametrize("nom, videos", [
    ("Lost.S01.Part1", e(1, 2, 3, 4)),
    ("Lost.S01.Part1", e(*range(1, 9))),
    ("Lost.S01E01-E04", e(1, 2, 3, 4)),
    ("Lost.S01", [f"{n:02} - Titre.mkv" for n in range(1, 9)]),
    ("Lost.S01", e(*range(1, 9)) + ["Titre.sans.numero.mkv"]),
    ("Lost.S01", e(*range(1, 13))),                         # plus que TMDB : numérotés autrement
    ("Lost.S01", e(*range(1, 9)) + e(1, saison=2)),
    ("Lost.S07", e(1, 2, saison=7)),                        # saison inconnue de TMDB
    ("Inconnue.S01", ["Inconnue.S01E01.mkv", "Inconnue.S01E02.mkv"]),
    ("Lost.S01", ["Lost.S01E01-S02E03.mkv"]),
    ("Lost.S01E01-E08", ["01.mkv", "02.mkv", "03.mkv"]),
    ("Lost.S01E01-E08", e(1)),
    ("Lost.2004", ["Lost.E01.mkv", "Lost.E02.mkv"]),
    ("Lost.2004", ["Saison 1/01.mkv", "Saison 1/02.mkv"]),
    ("Lost.2004", ["01 - Pilote.mkv", "02 - Suite.mkv"]),
    ("Lost.2013.S01", e(*range(1, 9))),                     # ni l'année de la série ni de la saison
    ("Lost.Girl.S01", ["Lost.Girl.S01E01.mkv"]),            # TMDB ne connaît que « Lost »
    ("Lost.Saison.1.2004", ["Lost.mkv"]),
    ("Lost.Saisons.1.2", e(*range(1, 9))),
    ("Lost.Saison.1.et.2", e(*range(1, 9))),
    ("Lost.S01+02", e(*range(1, 9))),
    ("Lost.Saisons.1,2", e(*range(1, 9))),
    ("Lost.S01.02", e(*range(1, 9))),
    ("Lost.S01E01", ["01.mkv", "02.mkv", "03.mkv"]),
    ("Lost.S01E01", ["E01.mkv", "E02.mkv"]),
    ("Lost.2004", ["Lost.Episode.1.2004.mkv", "Lost.Episode.2.2004.mkv"]),
], ids=["partie", "partie_pleine", "plage", "sans_marque", "un_illisible", "trop", "deux_saisons",
        "saison_absente", "serie_absente", "a_cheval", "plage_sans_marque",
        "plage_un_seul", "sans_saison", "sous_dossier_01", "numeros", "annee", "autre_titre",
        "un_fichier_annee", "liste_points", "liste_et", "liste_plus", "liste_virgule", "liste_nue",
        "episode_numeros", "episode_E", "episode_annee"])
def test_ambigu_a_lancer_a_la_main(tmp_path, nom, videos):
    assert juger(pack(tmp_path, f"{nom}.{_Q}", *videos)) == A_VERIFIER


@pytest.mark.parametrize("nom, videos", [
    (f"Lost.S01E05.{_Q}", e(5)), (f"Lost.S01E05.{_Q}", e(5) + ["sample.mkv"]),
    (f"Lost.S01E01E02.{_Q}", [f"Lost.S01E01E02.{_Q}.mkv"]),
    (f"Heat.1995.{_Q}", [f"Heat.1995.{_Q}.mkv", "Making.Of.mkv"]),
    (f"Heat.1995.COMPLETE.{_Q}", [f"Heat.1995.{_Q}.mkv"]),
    (f"Open.Season.3.2010.{_Q}", [f"Open.Season.3.2010.{_Q}.mkv"]),
    ("Lost.S01E05", e(5) + ["Deleted.Scenes.mkv"]),
    ("Star.Wars.Episode.1.1999", ["Star.Wars.Episode.1.1999.mkv", "Duel.of.the.Fates.mkv"]),
    ("Star.Wars.Trilogy", [f"Star.Wars.Episode.{n}.{a}.mkv" for n, a in ((1, 1999), (2, 2002), (3, 2005))]),
])
def test_pas_un_pack(tmp_path, nom, videos):
    faux = FauxTMDB(LOST)
    assert regle.verifier(regle.lire_pack(pack(tmp_path, nom, *videos)), faux) is None
    assert faux.appels == []


def test_fichier_seul(tmp_path):
    for nom, attendu in (("Lost.S01E05.mkv", None), ("Heat.1995.mkv", None), ("Lost.S01.mkv", A_VERIFIER),
                         ("Open.Season.3.2010.mkv", None), ("Lost.Saison.1.2004.mkv", A_VERIFIER),
                         ("Lost.INTEGRALE.mkv", A_VERIFIER)):
        (tmp_path / nom).write_bytes(b"x")
        assert juger(str(tmp_path / nom)) == attendu


def test_integrale_et_plage(tmp_path):
    s1, s2 = e(*range(1, 9)), e(*range(1, 7), saison=2)
    assert juger(pack(tmp_path, f"Lost.INTÉGRALE.{_Q}", *s1, *s2)) is None
    assert juger(pack(tmp_path, f"Lost.INTEGRALE.VOF.{_Q}", *s1)) == {"raison": INCOMPLET, "n": 8, "sur": 14}
    assert juger(pack(tmp_path, f"Lost.S01-S02.{_Q}", *s1, *s2[:-1])) == {"raison": INCOMPLET, "n": 13, "sur": 14}
    assert juger(pack(tmp_path, f"Lost.S01.INTEGRALE.{_Q}", *s1)) is None      # une seule saison


def test_integrale_autres_ecritures(tmp_path):
    s1, s2 = e(*range(1, 9)), e(*range(1, 7), saison=2)
    incomplete = {"raison": INCOMPLET, "n": 8, "sur": 14}
    for nom in ("Lost.S01S02", "Lost.COMPLETE", "Lost.S00-S02"):
        assert juger(pack(tmp_path, f"{nom}.{_Q}", *s1)) == incomplete, nom
        assert juger(pack(tmp_path, f"{nom}.{_Q}", *s2)) is None, nom
    assert juger(pack(tmp_path, f"Lost.2004.{_Q}", "Saison 1/Lost.S01E01.mkv"))["n"] == 1

    class SansDate(FauxTMDB):
        def __call__(self, chemin, params):
            r = super().__call__(chemin, params)
            for s in r.get("seasons", [])[-1:]:
                s["air_date"] = None
            return r
    chemin = pack(tmp_path, f"Lost.INTEGRALE.{_Q}", *s1)
    assert regle.verifier(regle.lire_pack(chemin), SansDate(LOST), JOUR) == A_VERIFIER


def test_complete_avec_un_seul_episode(tmp_path):
    assert juger(pack(tmp_path, "Lost.COMPLETE", *e(1))) == {"raison": INCOMPLET, "n": 1, "sur": 14}


def test_homonyme_sans_date(tmp_path):
    # Une fiche TMDB sans date ne vaut pas « même année » quand le nom n'en dit aucune
    def avec(videos, saisons_autre):
        class SansDate(FauxTMDB):
            def __call__(self, chemin, params):
                r = super().__call__(chemin, params)
                for s in r.get("results", []):
                    if s["id"] == 2:
                        s["first_air_date"] = None
                return r
        faux = SansDate({**LOST, 2: ("Lost", 2004, saisons_autre, "FR")})
        return regle.verifier(regle.lire_pack(pack(tmp_path, f"Lost.S01.{_Q}", *videos)), faux, JOUR)
    assert avec(e(1, 2, 3), {1: eps(3)}) == A_VERIFIER
    assert avec(e(*range(1, 9)), {}) is None


def test_titres_pieges(tmp_path):
    # « 8.Minutes » est le titre de l'épisode 7 : le 8 manque
    chemin = pack(tmp_path, f"Lost.S01.{_Q}", *e(*range(1, 7)), "Lost.S01E07-8.Minutes.mkv")
    assert juger(chemin) == {"raison": INCOMPLET, "n": 7, "sur": 8}
    boys = {1: ("Trailer Park Boys", 2001, {1: eps(2)}, "CA")}
    nom = "Trailer.Park.Boys.S01"
    assert juger(pack(tmp_path, nom, f"{nom}E01.mkv", f"{nom}E02.mkv", f"{nom}E02.sample.mkv"), boys) is None


def test_diffusion_en_cours(tmp_path):
    chemin = pack(tmp_path, f"Lost.S01.{_Q}", *e(1, 2, 3))

    def avec(episodes):
        return juger(chemin, {1: ("Lost", 2004, {1: episodes}, "US")})

    semaines = ["2026-12-10", "2026-12-17", "2026-12-24"]
    assert avec(eps(3, semaines)) == {"raison": regle.EN_COURS}
    assert avec(eps(3, semaines, episode_type="finale")) is None
    # Même sortie d'un coup : TMDB peut n'annoncer encore que les premiers épisodes
    assert avec(eps(3, ["2026-12-24"] * 3)) == {"raison": regle.EN_COURS}
    assert avec(eps(3, ["2026-12-01"] * 3)) is None
    assert avec(eps(3, [None] * 3)) == A_VERIFIER
    assert avec(eps(3, ["2026-12-01", "2026-12-02", None])) == {"raison": regle.EN_COURS}
    assert avec(eps(3, ["2026-11-01", "2026-11-08", "2026-11-15"])) is None


def test_homonymes(tmp_path):
    chemin = pack(tmp_path, f"Lost.S01.{_Q}", *e(*range(1, 9)))
    autre = {2: ("Lost", 2015, {1: eps(5)}, "FR")}
    assert juger(chemin, {**LOST, **autre}) == A_VERIFIER
    assert juger(chemin, {**LOST, 2: ("Lost", 2015, {1: eps(8)}, "FR")}) is None
    assert juger(chemin, {**LOST, 2: ("Lost Girl", 2010, {1: eps(5)}, "CA")}) is None
    date_ = pack(tmp_path, f"Lost.2004.S01.{_Q}", *e(*range(1, 9)))
    assert juger(date_, {**LOST, **autre}) is None
    ecrit = pack(tmp_path, f"Lost.S01.{_Q}-B {{tmdb-2}}", *e(1, 2, 3))
    assert juger(ecrit, {**LOST, **autre}) == {"raison": INCOMPLET, "n": 3, "sur": 5}


def test_panne(tmp_path):
    chemin = pack(tmp_path, f"Lost.S01.{_Q}", *e(*range(1, 9)))
    assert juger(chemin, panne=regle.Panne()) == {"raison": regle.PANNE, "panne": True}


# ── Envoi automatique ────────────────────────────────────────────────────────

_VRAIE_REGLE = tmdb_search.saison_retenue


@pytest.fixture
def auto(banc, monkeypatch):  # noqa: F811
    """La règle branchée sur un faux TMDB HTTP ; ``auto.tmdb`` : ses appels."""
    banc.reglages["rules"] = {**SAISONS, "integrale": {"enabled": True, "upload_seasons": True}}
    faux = FauxTMDB(LOST)
    faux.code = None
    vrai = tmdb_search.requests.get

    def get(url, params=None, **k):
        chemin = url.split("/3/", 1)[1]
        if not chemin.startswith(("search/tv", "tv/")):
            return vrai(url, params=params, **k)
        if faux.code:
            faux.appels.append(chemin)
            return _Reponse(faux.code, {})
        try:
            return _Reponse(200, faux(chemin, params))
        except regle.Absent:
            return _Reponse(404, {})

    monkeypatch.setattr(tmdb_search.requests, "get", get)
    # La recherche du numéro pour les doublons n'est pas le sujet
    monkeypatch.setattr(tmdb_search, "enrich_items_with_tmdb", lambda items, **k: items)
    monkeypatch.setattr(tmdb_search, "saison_retenue", _VRAIE_REGLE)
    banc.series = faux
    return banc


def attente(auto):
    return {Path(c).name.split(".1080p")[0]: a for c, a in auto.autoscan.get_status()["collections"].items()}


def test_saison_incomplete_retenue_puis_completee(auto):
    dossier = f"Lost.S01.{_Q}"
    for v in e(1, 2, 3):
        video(auto, f"{dossier}/{v}")
    film(auto, "Heat.1995")
    assert envoyes(auto) == ["Heat.1995"]
    assert attente(auto) == {"Lost.S01": {"raison": INCOMPLET, "n": 3, "sur": 8}}
    page = [i for ev, d in auto.evenements if ev == "auto_scan_done" for i in d["items"]]
    assert {i["status"] for i in page} == {"pending"}           # proposée à la main
    auto.historique.add(str(auto.source / f"Heat.1995.{_Q}.mkv"))
    auto.series.appels.clear()
    assert envoyes(auto) == [] and auto.series.appels == []     # rien de nouveau : rien demandé
    assert attente(auto)["Lost.S01"]["n"] == 3
    for v in e(*range(4, 9)):
        video(auto, f"{dossier}/{v}")
    assert envoyes(auto) == ["Lost.S01"] and attente(auto) == {}


def test_integrale_incomplete(auto):
    for v in e(1, 2):
        video(auto, f"Lost.INTEGRALE.{_Q}/Lost.S01.{_Q}/{v}")
    assert envoyes(auto) == []
    assert attente(auto) == {"Lost.INTEGRALE": {"raison": INCOMPLET, "n": 2, "sur": 14}}


@pytest.mark.parametrize("code", [429, 500])
def test_tmdb_en_panne_rien_ne_part_puis_reprise(auto, code):
    for v in e(*range(1, 9)):
        video(auto, f"Lost.S01.{_Q}/{v}")
    auto.series.code = code
    assert envoyes(auto) == [] and attente(auto)["Lost.S01"]["raison"] == regle.PANNE
    auto.series.code = None
    assert envoyes(auto) == ["Lost.S01"]


def test_complete_mais_pas_partie_n_est_pas_redemandee(auto):
    for v in e(*range(1, 9)):
        video(auto, f"Lost.S01.{_Q}/{v}")
    auto.limite = True
    assert envoyes(auto) == [] and auto.series.appels
    auto.limite = False
    auto.series.appels.clear()
    assert envoyes(auto) == ["Lost.S01"] and auto.series.appels == []


def test_episode_seul_part_sans_question(auto):
    video(auto, f"Lost.S01E05.{_Q}.mkv")
    video(auto, f"Lost.S01E06.{_Q}/Lost.S01E06.{_Q}.mkv")
    assert len(envoyes(auto)) == 2 and auto.series.appels == []


# ── Dossier surveillé ────────────────────────────────────────────────────────

@pytest.mark.parametrize("echec", [False, True])
def test_dossier_surveille(tmp_path, monkeypatch, capsys, echec):
    from common import stabilite
    from common.resultat import Resultat
    from unit3dup import bot as module
    from unit3dup.bot import Bot

    dossier, passages, cycles, faux = tmp_path / "watch", [], [], FauxTMDB(LOST)
    pack(dossier, f"Lost.S01.{_Q}", *e(1, 2, 3))
    pack(dossier, f"Lost.S02.{_Q}", *e(*range(1, 7), saison=2))
    (dossier / f"Lost.S01E05.{_Q}.mkv").write_bytes(b"x")
    (tmp_path / "fini").mkdir()

    def get(url, params=None, **_):
        assert "api.themoviedb.org/3/" in url
        try:
            reponse = _Reponse(200, faux(url.split("/3/", 1)[1], params))
        except module.completude.Absent:
            reponse = _Reponse(404, {})
        return reponse

    def run(bot):
        passages.append(Path(bot.path).name.split(".1080p")[0])
        if echec:
            return False
        bot.resultats = [SimpleNamespace(resultat=Resultat.EN_SEED, voulu=False, info_hash="")]
        return True

    def fin(*_):
        cycles.append(len(faux.appels))
        if len(cycles) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(stabilite, "ATTENTE", 0)
    monkeypatch.setattr(module.requests, "get", get)
    monkeypatch.setattr(Bot, "_telechargements_incomplets", staticmethod(set))
    monkeypatch.setattr(Bot, "run", run)
    monkeypatch.setattr(Bot, "_cleanup_orphaned_nfo_files", fin)
    Bot(path=str(dossier), cli=argparse.Namespace(), trackers_name_list=[]).watcher(
        0, str(dossier), str(tmp_path / "fini"))
    assert passages == ["Lost.S01E05", "Lost.S02"] * (3 if echec else 1)
    assert (dossier / f"Lost.S01.{_Q}").is_dir() and cycles[0] == cycles[2]     # demandé une fois
    assert "(saison_incomplete 3/8)" in capsys.readouterr().out.replace("\n", "")


def test_la_page_du_dossier_surveille_dit_combien(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher.socketio, "emit", lambda *a, **k: None)
    monkeypatch.setattr(watcher, "load_unit3dbot", lambda: {"USER_PREFERENCES": {"WATCHER_PATH": str(tmp_path)}})
    s = watcher.WatcherService()
    chemin = pack(tmp_path, "Lost.S01", "a.mkv")
    s._parse_line("[Watcher] Pas encore prête (saison_incomplete 3/8) : "
                  f"saison incomplète : 3 épisodes sur 8 -> {chemin}")
    assert s.get_status()["attentes"] == [{"name": "Lost.S01", "raison": INCOMPLET, "n": 3, "sur": 8}]
