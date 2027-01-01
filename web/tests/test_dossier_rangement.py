"""Scan récursif : les dossiers de rangement sont ouverts, les releases restent entières."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import banc_envoi  # noqa: E402
from banc_dashboard import Dashboard  # noqa: E402
from core import scanner  # noqa: E402

_REL = "Film.2020.FRENCH.1080p.WEB.H264-GRP"


def _write(base: Path, *rels: str) -> None:
    for rel in rels:
        f = base / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x")


@pytest.fixture()
def hist(monkeypatch):
    chemins: set[str] = set()
    monkeypatch.setattr(scanner, "db_history_paths_set", lambda: chemins)
    return chemins


def _scan(source: Path, *, recursive=True, include_history=False, tags=(), rules=None) -> dict:
    """Items du scan : {chemin relatif: item}."""
    from core.conf import _web_defaults

    items, err, _ = scanner.scan_source(
        str(source), list(tags), rules or _web_defaults()["rules"],
        recursive=recursive, include_history=include_history,
    )
    assert err is None
    return {Path(i["path"]).relative_to(source).as_posix(): i for i in items}


def test_films_en_vrac_et_sous_dossiers(tmp_path, hist):
    _write(tmp_path, f"Films/{_REL}.mkv", "Films/Autre.2021.1080p.mkv", f"Films/{_REL}/a.mkv")
    items = _scan(tmp_path)
    assert set(items) == {f"Films/{_REL}.mkv", "Films/Autre.2021.1080p.mkv", f"Films/{_REL}"}
    assert all(i["size_gb"] is not None for i in items.values())


def test_une_seule_video(tmp_path, hist):
    _write(tmp_path, "Films/seul.mkv", f"Films/{_REL}/a.mkv")
    assert set(_scan(tmp_path)) == {"Films/seul.mkv", f"Films/{_REL}"}


def test_dossiers_imbriques(tmp_path, hist):
    _write(tmp_path, "Films/Action/un.mkv", "Films/Action/deux.mkv", "Films/Drame/SousGenre/trois.mkv")
    assert set(_scan(tmp_path)) == {
        "Films/Action/un.mkv", "Films/Action/deux.mkv", "Films/Drame/SousGenre/trois.mkv",
    }


def test_profondeur_bornee(tmp_path, hist):
    _write(tmp_path, "a/b/c/d/e/f/g.mkv")
    assert set(_scan(tmp_path)) == {"a/b/c/d/e/f"}


@pytest.mark.parametrize("name", [
    "Films", "Harry Potter", "Spider-Man", "Sci-Fi", "Films - HD", "Spider.Man",
])
def test_nom_de_rangement_ouvert(tmp_path, hist, name):
    _write(tmp_path, f"{name}/un.mkv", f"{name}/deux.mkv")
    assert set(_scan(tmp_path)) == {f"{name}/un.mkv", f"{name}/deux.mkv"}


@pytest.mark.parametrize("name", [
    "Saga 1999", "Saga.1080p", "Saga 4K", "Saga_BluRay", "Saga WEB-DL", "Saga x265",
    "Mon.Film-TEAM", "Ma Saga - TEAM", "Ma Saga-pack",
    "Show Saison 1", "Show Season 2", "Show Second Season", "Show.S01", "Show_S1",
    "Show.S01E02", "Show.E18", "Serie INTEGRALE", "Série.Intégrale",
])
def test_release_non_ouverte(tmp_path, hist, name):
    _write(tmp_path, f"{name}/un.mkv", f"{name}/deux.mkv")
    rules = {"collection": {"collection_tags": ["Pack"]}}
    items = _scan(tmp_path, tags=["team"], rules=rules)
    assert set(items) == {name}
    assert items[name]["size_gb"] is not None


def test_dossiers_annexes_jamais_ouverts(tmp_path, hist):
    _write(tmp_path, "Films/film.mkv", "Films/Bonus/making.mkv", "Films/Subs/fr.srt", "Bonus/b.mkv")
    items = _scan(tmp_path)
    assert set(items) == {"Films/film.mkv", "Films/Bonus", "Films/Subs", "Bonus"}
    assert {items[k]["status"] for k in ("Films/Bonus", "Films/Subs", "Bonus")} == {"skip"}


@pytest.mark.parametrize("include_history", [False, True])
def test_dossier_de_l_historique_non_ouvert(tmp_path, hist, include_history):
    _write(tmp_path, "Films/un.mkv", "Films/deux.mkv")
    hist.add(str(tmp_path / "Films"))
    items = _scan(tmp_path, include_history=include_history)
    assert set(items) == ({"Films"} if include_history else set())


def test_enfant_de_l_historique(tmp_path, hist):
    _write(tmp_path, "Films/un.mkv", "Films/deux.mkv")
    hist.add(str(tmp_path / "Films" / "un.mkv"))
    assert set(_scan(tmp_path)) == {"Films/deux.mkv"}
    items = _scan(tmp_path, include_history=True)
    assert items["Films/un.mkv"]["status"] == "history"
    assert items["Films/deux.mkv"]["status"] == "pending"


def test_tout_dans_l_historique(tmp_path, hist):
    """La ligne « Films » entière ne doit pas revenir une fois ses films envoyés."""
    _write(tmp_path, "Films/un.mkv", "Films/deux.mkv")
    hist.update(str(tmp_path / "Films" / n) for n in ("un.mkv", "deux.mkv"))
    assert _scan(tmp_path) == {}


def test_sous_une_release_un_seul_niveau(tmp_path, hist):
    _write(tmp_path, f"{_REL}/CD1/a.mkv")
    assert set(_scan(tmp_path)) == {f"{_REL}/CD1"}


def _taille(path: Path, octets: int) -> None:
    """Fichier creux : la taille sans occuper le disque."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        f.truncate(octets)


@pytest.mark.parametrize("nom", ["sample.mkv", "Film-Sample.mkv", "film_trailer.mkv", "Teaser 2.mkv"])
def test_echantillon_d_un_dossier_ouvert_ignore(tmp_path, hist, nom):
    _write(tmp_path, "Films/film.mkv", f"Films/{nom}", f"Films/Action/{nom}")
    items = _scan(tmp_path)
    assert items["Films/film.mkv"]["status"] == "pending"
    assert items[f"Films/{nom}"]["status"] == "skip"
    assert items[f"Films/Action/{nom}"]["status"] == "skip"


def test_gros_fichier_ou_mot_voisin_toujours_propose(tmp_path, hist):
    _taille(tmp_path / "Films" / "Trailer Park Boys.mkv", 500 * 1024**2)
    _taille(tmp_path / "Films" / "Petit trailer.mkv", 500 * 1024**2 - 1)
    _taille(tmp_path / "Films" / "The Big Short.mkv", 4 * 1024**3)
    items = _scan(tmp_path)
    assert {k: i["status"] for k, i in items.items()} == {
        "Films/Trailer Park Boys.mkv": "pending",
        "Films/Petit trailer.mkv": "skip",
        "Films/The Big Short.mkv": "pending",
    }


def test_echantillon_au_premier_niveau_inchange(tmp_path, hist):
    _write(tmp_path, "sample.mkv")
    assert _scan(tmp_path)["sample.mkv"]["status"] == "pending"


def test_auto_upload_ne_prend_pas_l_echantillon(tmp_path):
    d = Dashboard(tmp_path / "d", None)
    source = d.base / "source"
    _write(source, "Films/Alpha-BANC.mkv", "Films/sample-BANC.mkv")
    banc_envoi.activer(d, source, sous_dossiers=True)
    d.plan({"releases": [{"resultat": "en_seed", "etapes": ["envoi"]}], "code": 0})
    try:
        bilan = d.executer("""
        from core import autoscan, duplicate
        duplicate.apply_duplicate_checks = lambda items: (items, False, [])  # hors sujet ici
        autoscan.envoi.vague_due = lambda secondes: True  # hors sujet ici
        autoscan._STABLE_S = autoscan._REPOS_S = 0
        autoscan._do_scan()
        finir()
        """)
    finally:
        d.nettoyer()
    assert len(bilan["lancements"]) == 1
    assert "sample" not in str(bilan["lancements"])


def test_non_recursif_inchange(tmp_path, hist):
    _write(tmp_path, "Films/un.mkv", "Films/deux.mkv", "Series/Show.S01/e.mkv")
    items = _scan(tmp_path, recursive=False)
    assert {k: i["type"] for k, i in items.items()} == {"Films": "collection", "Series": "unknown"}


def test_dossier_sans_rien_a_sortir(tmp_path, hist):
    _write(tmp_path, "Vide/lisez-moi.txt")
    (tmp_path / "Rien").mkdir()
    items = _scan(tmp_path)
    assert set(items) == {"Vide"}
    assert items["Vide"]["status"] == "skip"


@pytest.mark.parametrize("disque", ["BDMV/STREAM/00001.m2ts", "VIDEO_TS/VTS_01_1.VOB"])
def test_structure_de_disque_non_eclatee(tmp_path, hist, disque):
    _write(tmp_path, f"Films/Mon Disque/{disque}", "Films/Mon Disque/BDMV/STREAM/00002.m2ts")
    items = _scan(tmp_path)
    assert set(items) == {"Films/Mon Disque"}
    assert items["Films/Mon Disque"]["status"] == "skip"


def _inventaire(monkeypatch, source: Path, *noms: str, recursive: bool = True) -> set:
    """Chemins relatifs que l'inventaire reconnaît pour les torrents *noms*."""
    from types import SimpleNamespace

    from core import conf, db, gemini_inventory as inv

    faux = SimpleNamespace(Unit3d=lambda **kw: None)
    monkeypatch.setitem(sys.modules, "unit3dup", SimpleNamespace(pvtTracker=faux))
    monkeypatch.setitem(sys.modules, "unit3dup.pvtTracker", faux)

    ajouts: dict = {}
    monkeypatch.setattr(inv, "load_unit3dbot", lambda: {"TRACKER_CONFIG": {"Gemini_USERNAME": "u"}})
    monkeypatch.setattr(inv, "default_tracker_name", lambda: "gemini")
    monkeypatch.setattr(inv, "charger_cli", lambda: None)
    monkeypatch.setattr(inv, "load_web_config", lambda: {**conf._web_defaults(), "recursive_scan": recursive})
    monkeypatch.setattr(inv, "tags_d_analyse", lambda: [])
    monkeypatch.setattr(inv, "_load_state", lambda: {})
    monkeypatch.setattr(inv, "_save_state", lambda state: None)
    monkeypatch.setattr(inv, "_fetch_all_user_torrents",
                        lambda *a, **k: [{"id": n, "attributes": {"name": nom}}
                                        for n, nom in enumerate(noms, 1)])
    monkeypatch.setattr(db, "db_path_in_history", lambda path: False)
    monkeypatch.setattr(db, "db_add_history_entries", ajouts.update)
    inv.sync_gemini_inventory(str(source), force=True)
    return {Path(p).relative_to(source).as_posix() for p in ajouts}


def test_inventaire_reconnait_un_film_range(tmp_path, monkeypatch):
    _write(tmp_path, f"Films/Action/{_REL}/a.mkv")
    assert _inventaire(monkeypatch, tmp_path, _REL) == {f"Films/Action/{_REL}"}


def test_inventaire_inchange_sans_recursif(tmp_path, monkeypatch):
    _write(tmp_path, f"Films/{_REL}/a.mkv")
    assert _inventaire(monkeypatch, tmp_path, _REL, recursive=False) == set()


@pytest.mark.parametrize("recursive", [False, True])
def test_inventaire_video_sans_extension(tmp_path, monkeypatch, recursive):
    _write(tmp_path, f"{_REL}.mkv", "Films/Autre.2021-GRP.mkv", "notes.txt")
    trouves = _inventaire(monkeypatch, tmp_path, _REL, "Autre.2021-GRP", "notes", recursive=recursive)
    assert trouves == {f"{_REL}.mkv"} | ({"Films/Autre.2021-GRP.mkv"} if recursive else set())


def test_inventaire_nom_exact_prioritaire(tmp_path, monkeypatch):
    _write(tmp_path, f"{_REL}/a.mkv", f"{_REL}.mkv")
    assert _inventaire(monkeypatch, tmp_path, _REL) == {_REL}


@pytest.fixture()
def lecture_seule(tmp_path):
    """Dossier r-- : listable, mais rien n'y est accessible."""
    dossier = tmp_path / "Films" / "Ferme"
    _write(dossier, "Sous/a.mkv")
    dossier.chmod(0o400)
    yield tmp_path
    dossier.chmod(0o700)


def test_inventaire_survit_a_un_dossier_non_traversable(lecture_seule, monkeypatch):
    _write(lecture_seule, f"Films/{_REL}.mkv")
    assert _inventaire(monkeypatch, lecture_seule, _REL) == {f"Films/{_REL}.mkv"}


def test_sous_dossier_refuse_dans_skipped(lecture_seule, hist):
    _, _, skipped = scanner.scan_source(str(lecture_seule), [], {}, recursive=True)
    assert str(lecture_seule / "Films" / "Ferme" / "Sous") in skipped


@pytest.mark.parametrize("saison", ["Saison 1", "S01", "Season 2", "Second Season",
                                    "Saison.1.FRENCH.1080p", "S01E02"])
def test_saison_sans_titre_non_envoyable(tmp_path, hist, saison):
    _write(tmp_path, f"Series/Show A/{saison}/e.mkv", f"{saison}/e.mkv",
           "Series/Show A/Show.A.S01/e.mkv")
    items = _scan(tmp_path)
    assert items[f"Series/Show A/{saison}"]["status"] == "skip"
    assert items[saison]["status"] == "skip"
    assert items["Series/Show A/Show.A.S01"]["status"] == "pending"


@pytest.mark.parametrize("nom", [
    "X HDRip", "X BDRemux", "X BRRemux", "X DVD5", "X DVD9", "X BD25", "X BD50", "X BDMV",
    "X FHD", "X QHD", "X 1440p", "X HDCAM", "X VC-1", "X MPEG2", "X MPEG-2", "X VP9",
    "X WEB-Rip", "Show 1x01", "Show Saisons 1 à 3",
])
def test_autres_marques_de_release(nom):
    assert not scanner._is_rangement(nom, [], {})


@pytest.mark.parametrize("nom", ["Cam", "TS", "4x4", "Ocean's 11"])
def test_mots_de_titre(nom):
    assert scanner._is_rangement(nom, [], {})


def test_style_release_sans_valid_tags():
    assert not scanner._is_rangement("Mon.Film-TEAM", [], {})


@pytest.mark.parametrize("nom", ["bonus.mkv", "Film-featurette.mkv", "Interview.mkv"])
def test_petit_extra_ignore(tmp_path, hist, nom):
    _write(tmp_path, "Films/film.mkv", f"Films/{nom}")
    assert _scan(tmp_path)[f"Films/{nom}"]["status"] == "skip"


@pytest.mark.parametrize("lien", ["Anciens", "Nouveautes", "Films/boucle"])
def test_lien_interne_ne_double_rien(tmp_path, hist, lien):
    _write(tmp_path, "Films/un.mkv", "Films/deux.mkv")
    (tmp_path / lien).symlink_to(tmp_path / "Films")
    (tmp_path / "copie.mkv").symlink_to(tmp_path / "Films" / "un.mkv")
    assert set(_scan(tmp_path)) == {"Films/un.mkv", "Films/deux.mkv"}
    entrees = scanner.rangement_entries(tmp_path, [], {})
    assert sorted(p.relative_to(tmp_path).as_posix() for p in entrees) == [
        "Films", "Films/deux.mkv", "Films/un.mkv"]


def test_liens_hors_source_ouverts_une_fois(tmp_path, hist):
    source, dehors = tmp_path / "source", tmp_path / "dehors"
    _write(dehors, "un.mkv")
    source.mkdir()
    (dehors / "boucle").symlink_to(dehors)
    for nom in ("Films", "Series"):
        (source / nom).symlink_to(dehors)
    assert set(_scan(source)) == {"Films/un.mkv"}
    noms = [p.name for p in scanner.rangement_entries(source, [], {})]
    assert noms.count("un.mkv") == 1


def test_disque_non_indexe(tmp_path):
    _write(tmp_path, "Films/Mon Disque/BDMV/STREAM/00001.m2ts")
    noms = {p.name for p in scanner.rangement_entries(tmp_path, [], {})}
    assert noms == {"Films", "Mon Disque"}


def test_dossier_ouvert_ni_mesure_ni_analyse(tmp_path, hist, monkeypatch):
    _write(tmp_path, f"Films/{_REL}/a.mkv")
    mesures, analyses = [], []
    taille, infos = scanner._item_size_gb, scanner._parse_media_info
    monkeypatch.setattr(scanner, "_item_size_gb",
                        lambda p, f: (mesures.append(p.name), taille(p, f))[1])
    monkeypatch.setattr(scanner, "_parse_media_info",
                        lambda n: (analyses.append(n), infos(n))[1])
    items = _scan(tmp_path)
    assert mesures == [_REL] and analyses == [_REL]
    assert items[f"Films/{_REL}"]["resolution"] == "1080p"


@pytest.mark.parametrize("nom", ["Intégrale", "Integrale S01-S03", "L'Intégrale",
                                 "INTEGRALE.FRENCH.1080p.WEB.H264-GRP"])
def test_integrale_sans_titre_non_envoyable(tmp_path, hist, nom):
    _write(tmp_path, f"Show A/{nom}/S01/e.mkv", "Show A/Show.A.INTEGRALE/S01/e.mkv")
    items = _scan(tmp_path)
    assert items[f"Show A/{nom}"]["status"] == "skip"
    assert items["Show A/Show.A.INTEGRALE"]["status"] == "pending"


@pytest.mark.parametrize("nom", [
    "Saison 1 - Lost", "S01 Lost", "Saison.1.Lost.FRENCH.1080p-GRP", "Ad.Vitam.S01",
    "Intégrale Kaamelott",
])
def test_titre_avant_ou_apres_la_marque(tmp_path, hist, nom):
    _write(tmp_path, f"Series/{nom}/e.mkv")
    assert _scan(tmp_path)[f"Series/{nom}"]["status"] == "pending"


@pytest.mark.parametrize("nom", [
    "Saison 1 VOSTFR", "Saison.1.FRENCH.1080p.WEB.DDP5.1.H264-GRP", "Saison 1 - TEAM",
])
def test_mots_techniques_et_tag_ne_font_pas_un_titre(tmp_path, hist, nom):
    _write(tmp_path, f"Series/{nom}/e.mkv")
    assert _scan(tmp_path, tags=["TEAM"])[f"Series/{nom}"]["status"] == "skip"


@pytest.mark.parametrize("cible", ["Films.2020/Sous/Bas/a.mkv", "Films/Bonus/a.mkv"])
def test_lien_garde_si_la_cible_n_est_pas_envoyable(tmp_path, hist, cible):
    """Cible trop profonde ou dans un dossier ignoré : le lien reste sa seule ligne envoyable."""
    _write(tmp_path, cible)
    (tmp_path / "film.mkv").symlink_to(tmp_path / cible)
    assert _scan(tmp_path)["film.mkv"]["status"] == "pending"


def test_lien_vers_une_saison_sans_titre(tmp_path, hist):
    _write(tmp_path, "Lost/Saison 1/e.mkv")
    (tmp_path / "Lost.S01").symlink_to(tmp_path / "Lost" / "Saison 1")
    items = _scan(tmp_path)
    assert {k: i["status"] for k, i in items.items()} == {"Lost.S01": "pending"}


def test_lien_vers_l_historique_retire(tmp_path, hist):
    _write(tmp_path, "Films/un.mkv", "Films/deux.mkv")
    hist.add(str(tmp_path / "Films" / "un.mkv"))
    (tmp_path / "copie.mkv").symlink_to(tmp_path / "Films" / "un.mkv")
    assert set(_scan(tmp_path)) == {"Films/deux.mkv"}


def test_lien_dans_un_dossier_ouvert(tmp_path, hist):
    _write(tmp_path, "Films/un.mkv")
    (tmp_path / "Films" / "a-lien.mkv").symlink_to(tmp_path / "Films" / "un.mkv")
    assert set(_scan(tmp_path)) == {"Films/un.mkv"}


def test_deux_liens_vers_le_meme_fichier_hors_source(tmp_path, hist):
    source = tmp_path / "source"
    _write(tmp_path, "dehors/a.mkv")
    source.mkdir()
    for nom in ("un.mkv", "deux.mkv"):
        (source / nom).symlink_to(tmp_path / "dehors" / "a.mkv")
    assert len(_scan(source)) == 1


@pytest.mark.parametrize("nom, statut", [
    ("Show.S01E02.The.Interview", "pending"), ("Show.S01E03.Short.Clip", "pending"),
    ("Show.S01E02.sample", "skip"), ("Show.S01E02.Trailer", "skip"),
])
def test_petit_episode(tmp_path, hist, nom, statut):
    _write(tmp_path, f"Series/{nom}.mkv")
    assert _scan(tmp_path)[f"Series/{nom}.mkv"]["status"] == statut
