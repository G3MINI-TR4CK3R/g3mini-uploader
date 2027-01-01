"""Un film déjà sur Gemini est signalé par la recherche TMDB, sans attendre celle par nom."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

pytest.importorskip("pydantic")

from core import duplicate as dup  # noqa: E402
from core.saisons import regles  # noqa: E402
from core.scanner import scan_source  # noqa: E402

GO = 1024 ** 3
BATTANTE = "Battante.2019.MULTi.VFI.1080p.BluRay.HDLight.AC3.5.1.x264-GrpHD"
SERIE = "Serie.S01E02.VFF.1080p.WEB.H264-AAA"


def _controler(monkeypatch, tmp_path, local, distant, *, go=3.15, distant_go=None, fichiers=None, **attrs):
    """Statut donné au fichier *local* quand Gemini rend *distant* pour son numéro TMDB."""
    taille = int(go * GO)
    chemin = tmp_path / f"{local}.mkv"
    with open(chemin, "wb") as f:
        f.truncate(taille)
    attributs = {"name": distant, "size": int((distant_go or go) * GO), "resolution": "1080p",
                 "type": "BDRip", "tmdb_id": 527776, **attrs}
    if fichiers is not None:
        attributs["files"] = [{"name": n, "size": taille if t is None else t} for n, t in fichiers]
    reponse = SimpleNamespace(status_code=200, headers={}, raise_for_status=lambda: None,
                              json=lambda: {"data": [{"id": "5", "attributes": attributs}]})
    monkeypatch.setattr("requests.get", lambda *a, **k: reponse)
    dup.vider_memoire()
    items, erreur, _ = scan_source(str(tmp_path), [], {}, include_history=True)
    assert erreur is None and len(items) == 1
    items[0].update(tmdb_id=527776, status="pending")
    dup._phase4_enrich_releases(items, "GEMINI", 10.0, 0.0, pending_only=False)
    json.dumps(items)       # la ligne part telle quelle vers la page
    return items[0]


@pytest.mark.parametrize("distant", [
    BATTANTE, f"{BATTANTE}.mkv", BATTANTE.replace(".", " "),
    "Battante.2019.MULTi.VFF.1080p.BluRay.AC3.5.1.x264-GrpHD",              # nom refait à l'envoi
    "Overcomer.2019.MULTi.VFF.1080p.BluRay.DD5.1.x264-GrpHD",               # le vrai cas : titre d'origine
    "Overcomer.2019.MULTi.1080p.BluRay.DD5.1.x264-GrpHD",                   # doublage non précisé
])
@pytest.mark.parametrize("sorte", ["BDRip", "WEB"])
def test_film_identique(monkeypatch, tmp_path, distant, sorte):
    item = _controler(monkeypatch, tmp_path, BATTANTE, distant, type=sorte)
    assert item["status"] == "duplicate"
    assert (item["duplicate"]["name"], item["duplicate"]["tracker_id"]) == (distant, "5")


def test_meme_fichier_sous_un_autre_nom_de_release(monkeypatch, tmp_path):
    item = _controler(monkeypatch, tmp_path, BATTANTE, "Autre.Nom.2019",
                      fichiers=[("Dossier/" + BATTANTE + ".mkv", None), ("Dossier/lisez.nfo", 10)])
    assert item["status"] == "duplicate"


def test_noms_etranges():
    for nom in ("Concert.2019.20190415.MULTi.x264-T", "2019.2019p.x264-T", "[Un] É 1982 (2007) x264 T", "", "2019"):
        regles().version(nom, "T")
        regles().version(nom, "")


def test_ecritures_d_un_meme_tag():
    for a, b in (("HDR10", "HDR"), ("HDR10+", "HDR10P"), ("WEB-DL", "WEB"), ("BDRip", "BluRay"),
                 ("FRENCH", "TRUEFRENCH"), ("DDP5.1.Atmos", "AAC2.0"), ("Dolby.Vision", "DV")):
        assert regles().version(f"Un.2019.{a}.x264-T", "T") == regles().version(f"Deux.2019.{b}.x264-T.mkv", "T"), (a, b)
    for a, b in (("HDR10+", "HDR10"), ("WEB", "WEBRip"), ("REMUX.BluRay", "BluRay"), ("Part.1", "Part.2")):
        assert regles().version(f"Un.2019.{a}.x264-T", "T") != regles().version(f"Un.2019.{b}.x264-T", "T"), (a, b)
    # La langue se compare à part
    for a, b in (("VO", "VFF"), ("MULTi.VFQ", "MULTi.VFF.VFQ"), ("MULTi.VFQ", "MULTi")):
        langues = [regles()._langue(f"Un.2019.{x}.x264-T") for x in (a, b)]
        assert regles()._comparer_langues(*langues), (a, b)


@pytest.mark.parametrize("distant, extra", [
    (BATTANTE.replace("MULTi.VFI", "VOSTFR"), {}),
    (BATTANTE.replace("MULTi.VFI", "MULTi.VFQ"), {}),
    (BATTANTE.replace("MULTi.VFI", "VFF"), {}),
    (BATTANTE.replace("1080p", "Extended.1080p"), {}),
    (BATTANTE.replace("1080p", "REPACK.1080p"), {}),
    (BATTANTE.replace("BluRay", "HDR.BluRay"), {}),
    (BATTANTE.replace("BluRay", "WEB"), {}),
    (BATTANTE.replace("BluRay", "BluRay.REMUX"), {}),
    (BATTANTE.replace("x264", "x265"), {}),
    ("Overcomer.2019.VOSTFR.1080p.BluRay.DD5.1.x264-GrpHD", {}),
    ("Overcomer.2019.VO.1080p.BluRay.DD5.1.x264-GrpHD", {}),
    ("Overcomer.2019.MULTi.VFF.1080p.HDTV.DD5.1.x264-GrpHD", {}),
    ("Overcomer.2019.MULTi.VFF.1080p.DVDRip.DD5.1.x264-GrpHD", {}),
    ("Overcomer.Extended.2019.MULTi.VFF.1080p.BluRay.DD5.1.x264-GrpHD", {}),
    ("Overcomer.Theatrical.2019.MULTi.VFF.1080p.BluRay.DD5.1.x264-GrpHD", {}),
    ("Overcomer.Black.and.White.2019.MULTi.VFF.1080p.BluRay.DD5.1.x264-GrpHD", {}),
    ("Overcomer.2019.Version.Longue.MULTi.VFF.1080p.BluRay.DD5.1.x264-GrpHD", {}),
    ("Overcomer.2019.Open.Matte.MULTi.VFF.1080p.BluRay.DD5.1.x264-GrpHD", {}),
    ("Overcomer.2019.MULTi.VFF.1080p.Dolby.Vision.BluRay.DD5.1.x264-GrpHD", {}),
    ("Overcomer.MULTi.VFF.1080p.BluRay.DD5.1.x264-GrpHD", {}),                # sans année : dans le doute
    (BATTANTE.replace("GrpHD", "AUTRE"), {}),
    (BATTANTE, {"distant_go": 3.4}),
    (BATTANTE, {"resolution": "720p"}),
    ("Autre.Serie.S01E02.MULTi.VFI.1080p.BluRay.x264-GrpHD", {}),
    ("Autre.Serie.S01.MULTi.VFI.1080p.BluRay.x264-GrpHD", {}),
    ("Autre.Nom.2019", {"fichiers": [(BATTANTE + ".mkv", 12)]}),                    # autre taille
    ("Saga.2019", {"fichiers": [(BATTANTE + ".mkv", None), ("Film.2.mkv", None)]}),  # une saga
])
def test_autre_version_jamais_un_doublon_certain(monkeypatch, tmp_path, distant, extra):
    assert _controler(monkeypatch, tmp_path, BATTANTE, distant, **extra)["status"] != "duplicate"


@pytest.mark.parametrize("distant, statut", [
    (SERIE, "duplicate"),
    (SERIE.replace("E02", "E03"), "pending"),
    (SERIE.replace("H264", "H265"), "pending"),
    (SERIE.replace("E02", ""), "skip"),          # le pack de la saison
])
def test_les_series_ne_changent_pas(monkeypatch, tmp_path, distant, statut):
    item = _controler(monkeypatch, tmp_path, SERIE, distant, type="WEB")
    assert item["status"] == statut
