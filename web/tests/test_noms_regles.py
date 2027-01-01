# -*- coding: utf-8 -*-
"""Noms d'upload : écarts certains corrigés avec le nom seul, type déduit des tags."""
import argparse
import importlib.util
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_spec = importlib.util.spec_from_file_location(
    "release_normalizer", Path(__file__).resolve().parents[2] / "unit3dup" / "release_normalizer.py")
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
normalize = _mod.normalize_release_name

BONS_NOMS = """
Dune.2021.MULTi.VFF.2160p.HDR.DV.NF.WEB.DDP5.1.H265-TEAM
The.Matrix.1999.MULTi.VFF.1080p.BluRay.DDP5.1.x264-TEAM
Les.Tuche.2011.VOF.1080p.BluRay.DDP5.1.x264-TEAM
Blade.Runner.2049.2017.MULTi.VFF.1080p.BluRay.REMUX.DTS-HD.MA.5.1.AVC-TEAM
Dune.2021.DUAL.VFF.1080p.NF.WEB.DDP5.1.H264-TEAM
Dune.2021.MULTi.VF2.1080p.BluRay.DDP5.1.x264-TEAM
A.propos.de.Nice.1930.MUTE.1080p.BluRay.AAC.2.0.x264-TEAM
Free.Solo.2018.DOC.VOSTFR.1080p.DSNP.WEB.DDP5.1.H264-TEAM
Dark.2017.S02.COMPLETE.MULTi.VFF.1080p.NF.WEB.DDP5.1.H264-TEAM
Dark.2017.S00.COMPLETE.MULTi.VFF.1080p.NF.WEB.DDP5.1.H264-TEAM
The.Matrix.1999.CUSTOM.MULTi.VFF.1080p.35mm.DDP5.1.x264-TEAM
Dune.2021.VFF.1080p.TEVA.WEB.DDP5.1.H264-TEAM
The.Thing.1982.40th.Anniversary.Edition.MULTi.VFF.1080p.BluRay.DDP5.1.x264-TEAM
""".split()


@pytest.mark.parametrize("nom", BONS_NOMS)
def test_bon_nom_inchange(nom):
    assert normalize(nom, torrent_pack=".S0" in nom) == nom


def test_bon_nom_au_tiret_avec_le_titre_tmdb():
    nom = "Spider-Man.2002.MULTi.VFF.1080p.BluRay.DDP5.1.x264-TEAM"
    assert normalize(nom, tmdb_title="Spider-Man", tv_year=2002) == nom


_F = "Film.2020"
_Q = "1080p.WEB.H264-GRP"
_B = "1080p.BluRay.x264-GRP"

# « nom reçu => nom envoyé »
CORRECTIONS = f"""
Show.2017.S01E02.DUAL.VFF.{_Q} => Show.2017.S01E02.DUAL.VFF.{_Q}
{_F}.MULTi.VOF.{_Q} => {_F}.MULTi.VOF.{_Q}
{_F}.MULTi.VOQ.{_Q} => {_F}.MULTi.VOQ.{_Q}
Show.S01E02.VOSTCA.{_Q} => Show.S01E02.VOSTFR.{_Q}
{_F}.VFF.1080p.Blu-Ray.x264-GRP => {_F}.VFF.{_B}
{_F}.VFF.1080p.HDRip.x264-GRP => {_F}.VFF.{_B}
{_F}.VFF.576p.DVD.MPEG2-GRP => {_F}.VFF.576p.DVD.MPEG2-GRP
{_F}.VFF.576p.DVD9.MPEG-2-GRP => {_F}.VFF.576p.DVD9.MPEG2-GRP
{_F}.VFF.480i.DVD5.MPEG2-GRP => {_F}.VFF.480i.DVD5.MPEG2-GRP
{_F}.VFF.576p.DVD.REMUX.MPEG2-GRP => {_F}.VFF.576p.DVD.REMUX.MPEG2-GRP
{_F}.VFF.576p.DVD-Rip.x264-GRP => {_F}.VFF.576p.DVDRip.x264-GRP
{_F}.VFF.1080p.35mm.x264-GRP => {_F}.VFF.1080p.35mm.x264-GRP
{_F}.VFF.480p.VHSRip.x264-GRP => {_F}.VFF.480p.VHSRip.x264-GRP
{_F}.VFF.1080p.BluRay.BDMV.AVC-GRP => {_F}.VFF.1080p.BluRay.BDMV.AVC-GRP
{_F}.VFF.1080p.BluRay.ISO.H264-GRP => {_F}.VFF.1080p.BluRay.ISO.AVC-GRP
{_F}.VFF.1080p.WEB-DL => {_F}.VFF.1080p.WEB-NoTAG
{_F}.VFF.1080p.WEB.H264.EXTENDED => {_F}.EXTENDED.VFF.1080p.WEB.H264-NoTAG
{_F}.VFF.1080p.WEB.H264 => {_F}.VFF.1080p.WEB.H264-NoTAG
{_F}.VFF.1080p.WEB.H264-NoGRP => {_F}.VFF.1080p.WEB.H264-NoTAG
{_F}.VFF.1080p.WEB.H264-noname => {_F}.VFF.1080p.WEB.H264-NoTAG
{_F}.VFF.1080p.WEB.H264-NOTAG => {_F}.VFF.1080p.WEB.H264-NoTAG
Show.2017.S21E01.07.11.2026.VFF.{_Q} => Show.2017.S21E01.07.11.2026.VFF.{_Q}
{_F}.DOCU.VFF.{_Q} => {_F}.DOC.VFF.{_Q}
{_F}.DOCUMENTARY.VFF.{_Q} => {_F}.DOC.VFF.{_Q}
{_F}.MUTE.{_Q} => {_F}.MUTE.{_Q}
{_F}.MUET.{_Q} => {_F}.MUTE.{_Q}
{_F}.SUBFORCED.{_Q} => {_F}.SUBFORCED.{_Q}
{_F}.VO.VFF.{_Q} => {_F}.DUAL.VFF.{_Q}
{_F}.FRENCH.VFF.{_Q} => {_F}.VFF.{_Q}
{_F}.FRENCH.VFQ.{_Q} => {_F}.VFQ.{_Q}
{_F}.VOSTFR.Multi-Subs.{_Q} => {_F}.VOSTFR.{_Q}
{_F}.VOSTFR.FASTSUB.{_Q} => {_F}.VOSTFR.FASTSUB.{_Q}
{_F}.FANSUB.VOSTFR.{_Q} => {_F}.VOSTFR.FANSUB.{_Q}
{_F}.VFF.Directors.Version.{_Q} => {_F}.Directors.Version.VFF.{_Q}
Show.S01E01.VFF.40th.Anniversary.{_Q} => Show.S01E01.40th.Anniversary.VFF.{_Q}
Show.S01E01.DIRECTORS.CUT.VFF.{_Q} => Show.S01E01.DIRECTORS.CUT.VFF.{_Q}
Show.S01E01.CRITERION.VFF.{_Q} => Show.S01E01.CRiTERiON.VFF.{_Q}
Show.S01E01.COLOR.VFF.{_Q} => Show.S01E01.COLOR.VFF.{_Q}
Show.S01E01.VOSTFR.BW.{_Q} => Show.S01E01.BW.VOSTFR.{_Q}
{_F}.DIRFIX.VFF.{_Q} => {_F}.DiRFiX.VFF.{_Q}
{_F}.IMAX.VFF.{_Q} => {_F}.iMAX.VFF.{_Q}
{_F}.INTERNAL.VFF.{_Q} => {_F}.iNTERNAL.VFF.{_Q}
{_F}.EXTENDED.PROPER.VFF.{_Q} => {_F}.PROPER.EXTENDED.VFF.{_Q}
Show.2017.S01E02.DOC.VFF.{_Q} => Show.2017.S01E02.DOC.VFF.{_Q}
Show.2017.iNTEGRALE.DOC.VFF.{_Q} => Show.2017.iNTEGRALE.DOC.VFF.{_Q}
{_F}.REPACK.DOC.VFF.{_Q} => {_F}.REPACK.DOC.VFF.{_Q}
Show.2017.iNTEGRALE.REPACK.VFF.{_Q} => Show.2017.iNTEGRALE.REPACK.VFF.{_Q}
{_F}.VFF.1080p.iT.WEB.H264-GRP => {_F}.VFF.1080p.iT.WEB.H264-GRP
{_F}.VFF.1080p.HMAX.WEB.H264-GRP => {_F}.VFF.1080p.HMAX.WEB.H264-GRP
{_F}.VFF.TEVA.1080p.WEB.H264-GRP => {_F}.VFF.1080p.TEVA.WEB.H264-GRP
Show.S01E01.VFF.1080p.FTV.HDTV.H264-GRP => Show.S01E01.VFF.1080p.FTV.HDTV.H264-GRP
Show.S01E01.VFF.1080p.MUBI.WEB.H264-GRP => Show.S01E01.VFF.1080p.MUBI.WEB.H264-GRP
{_F}.VFF.1080p.AMZ.WEB.H264-GRP => {_F}.VFF.1080p.AMZN.WEB.H264-GRP
{_F}.VFF.1080p.AMAZN.WEB.H264-GRP => {_F}.VFF.1080p.AMZN.WEB.H264-GRP
{_F}.VFF.1080p.ATV.WEB.H264-GRP => {_F}.VFF.1080p.ATVP.WEB.H264-GRP
{_F}.VFF.1080p.CNPL.WEB.H264-GRP => {_F}.VFF.1080p.CNLP.WEB.H264-GRP
{_F}.VFF.1080p.FRTV.WEB.H264-GRP => {_F}.VFF.1080p.FTV.WEB.H264-GRP
{_F}.VFF.1080p.TV5P.WEB.H264-GRP => {_F}.VFF.1080p.TV5MP.WEB.H264-GRP
{_F}.VFF.1080p.Disney.WEB.H264-GRP => {_F}.VFF.1080p.DSNP.WEB.H264-GRP
{_F}.VFF.1080p.Tënk.WEB.H264-GRP => {_F}.VFF.1080p.TENK.WEB.H264-GRP
THE.HYBRID.2014.VFF.{_B} => THE.2014.VFF.1080p.Hybrid.BluRay.x264-GRP
{_F}.VFF.1080p.BluRay.DDP5.1.Atmos.TrueHD.x264-GRP => {_F}.VFF.1080p.BluRay.DDP5.1.Atmos.x264-GRP
{_F}.VFF.1080p.BluRay.DTS-HD.5.1.x264-GRP => {_F}.VFF.1080p.BluRay.DTS-HD.5.1.x264-GRP
{_F}.VFF.1080p.BluRay.bdmv.AVC-GRP => {_F}.VFF.1080p.BluRay.BDMV.AVC-GRP
{_F}.REAL.PROPER.VFF.{_Q} => {_F}.REAL.PROPER.VFF.{_Q}
{_F}.VFF.Real.PROPER.{_Q} => {_F}.REAL.PROPER.VFF.{_Q}
Show.S01E01.REAL.PROPER.VFF.{_Q} => Show.S01E01.REAL.PROPER.VFF.{_Q}
Show.S01E01.Get.Real.PROPER.VFF.{_Q} => Show.S01E01.PROPER.VFF.{_Q}
SHOW.S01E01.GET.REAL.PROPER.VFF.{_Q} => SHOW.S01E01.PROPER.VFF.{_Q}
Real.PROPER.VFF.{_Q} => Real.PROPER.VFF.{_Q}
Get.Real.REPACK.VFF.{_Q} => Get.Real.REPACK.VFF.{_Q}
Real.Proper.2020.VFF.{_Q} => Real.2020.PROPER.VFF.{_Q}
SHOW.S01E01.THE.DUAL.VFF.{_Q} => SHOW.S01E01.VFF.{_Q}
Show.S01E01.Le.DUAL.VFF.{_Q} => Show.S01E01.VFF.{_Q}
Show.S01E01.DUAL.VFF.{_Q} => Show.S01E01.DUAL.VFF.{_Q}
{_F}.BW.COLOR.VFF.{_Q} => {_F}.BW.COLOR.VFF.{_Q}
{_F}.Criterion.Edition.VFF.{_Q} => {_F}.Criterion.Edition.VFF.{_Q}
{_F}.MUTE.VFF.{_Q} => {_F}.MUTE.VFF.{_Q}
French.VFF.{_B} => French.VFF.{_B}
La.French.VFF.{_Q} => La.French.VFF.{_Q}
Cours.de.French.VFQ.{_Q} => Cours.de.French.VFQ.{_Q}
Show.S01E01.VFF.1080p.BluRay.WEB.x264-GRP => Show.S01E01.VFF.1080p.BluRay.WEB.x264-GRP
Show.S01E01.VFF.HDTV.1080p.WEB.H264-GRP => Show.S01E01.VFF.1080p.HDTV.WEB.H264-GRP
Madame.Web.2024.VFF.1080p.x264-GRP => Madame.Web.2024.VFF.1080p.x264-GRP
Madame.Web.VFF.{_B} => Madame.Web.VFF.{_B}
Show.S01E01.Web.VFF.{_B} => Show.S01E01.VFF.{_B}
Film.French.Web.2010.1080p.H264-GRP => Film.2010.VFF.{_Q}
Show.S01E05.Je.Suis.La.VFF.{_Q} => Show.S01E05.VFF.{_Q}
Show.S01E01.Plan.A.WEB.H264-GRP => Show.S01E01.WEB.H264-GRP
Show.S01E01.Le.DVD.Perdu.VFF.1080p.x264-GRP => Show.S01E01.VFF.1080p.x264-GRP
Dark.Web.S01E02.VFF.1080p.x264-GRP => Dark.Web.S01E02.VFF.1080p.x264-GRP
Dark.Web.S01E02.VFF.{_Q} => Dark.Web.S01E02.VFF.{_Q}
Show.S01E01.VFF.1080p.BluRay.NF.WEB.H264-GRP => Show.S01E01.VFF.1080p.NF.BluRay.WEB.x264-GRP
Madame.Web.2024.VFF.{_Q} => Madame.Web.2024.VFF.{_Q}
Film.WEB.2020.VFF.1080p.H264-GRP => Film.2020.VFF.{_Q}
Show.S01E01.The.Web.VFF.1080p.x264-GRP => Show.S01E01.VFF.1080p.x264-GRP
Real.Steel.2011.REAL.REPACK.VFF.{_Q} => Real.Steel.2011.REAL.REPACK.VFF.{_Q}
{_F}.VFF.1080p.WEB.Rip.x264-GRP => {_F}.VFF.1080p.WEBRip.x264-GRP
{_F}.VFF.1080p.x264-BRRip => {_F}.VFF.1080p.BDRip.x264-NoTAG
{_F}.VFF.1080p.BRRip.x264-GRP => {_F}.VFF.1080p.BDRip.x264-GRP
{_F}.VFF.1080p.BR-Rip.x264-GRP => {_F}.VFF.1080p.BDRip.x264-GRP
Show.S01E01.VFF.720p.HDTVRip.x264-GRP => Show.S01E01.VFF.720p.TVRip.x264-GRP
Show.S01E01.VFF.720p.HDTV-Rip.x264-GRP => Show.S01E01.VFF.720p.TVRip.x264-GRP
{_F}.VFF.576p.DVD.Rip.x264-GRP => {_F}.VFF.576p.DVDRip.x264-GRP
{_F}.VFF.2160p.DV.HDR.WEB.H265-GRP => {_F}.VFF.2160p.HDR.DV.WEB.H265-GRP
{_F}.VFF.2160p.DoVi.WEB.H265-GRP => {_F}.VFF.2160p.DV.WEB.H265-GRP
{_F}.VFF.2160p.4K.UHD.10bit.HYBRID.SDR.WEB.H265-GRP => {_F}.VFF.2160p.WEB.H265-GRP
{_F}.VFF.1080p.10bit.WEB.H265-GRP => {_F}.VFF.1080p.10bit.WEB.H265-GRP
{_F}.VFF.1080p.HDLight.BluRay.x264-GRP => {_F}.VFF.{_B}
{_F}.VFF.2160p.4KLight.BluRay.x265-GRP => {_F}.VFF.2160p.BluRay.x265-GRP
{_F}.VFF.1080p.mHD.BluRay.x264-GRP => {_F}.VFF.{_B}
{_F}.VFF.1080p.WEB.AAC.2.0.H264-GRP => {_F}.VFF.1080p.WEB.AAC.2.0.H264-GRP
{_F}.VFF.1080p.WEB.HE-AAC.2.0.H264-GRP => {_F}.VFF.1080p.WEB.HE-AAC.2.0.H264-GRP
{_F}.VFF.1080p.BluRay.DTS.5.1.x264-GRP => {_F}.VFF.1080p.BluRay.DTS.5.1.x264-GRP
{_F}.VFF.1080p.BluRay.TrueHD.7.1.x264-GRP => {_F}.VFF.1080p.BluRay.TrueHD.7.1.x264-GRP
{_F}.VFF.1080p.BluRay.TrueHD.7.1.Atmos.x264-GRP => {_F}.VFF.1080p.BluRay.TrueHD.7.1.Atmos.x264-GRP
{_F}.VFF.1080p.WEB.DDP.6CH.H264-GRP => {_F}.VFF.1080p.WEB.DDP5.1.H264-GRP
{_F}.VFF.1080p.WEB.AAC.2CH.H264-GRP => {_F}.VFF.1080p.WEB.AAC.2.0.H264-GRP
{_F}.VFF.1080p.BluRay.FLAC.2.0.x264-GRP => {_F}.VFF.1080p.BluRay.FLAC.2.0.x264-GRP
{_F}.VFF.1080p.BluRay.OPUS.2.0.x264-GRP => {_F}.VFF.1080p.BluRay.OPUS.2.0.x264-GRP
{_F}.VFF.1080p.BluRay.DTS-X.7.1.x264-GRP => {_F}.VFF.1080p.BluRay.DTS-X.7.1.x264-GRP
{_F}.VFF.1080p.BluRay.DTS-HD.HRA.5.1.x264-GRP => {_F}.VFF.1080p.BluRay.DTS-HD.HRA.5.1.x264-GRP
{_F}.VFF.1080p.BluRay.DTS-ES.5.1.x264-GRP => {_F}.VFF.1080p.BluRay.DTS-ES.5.1.x264-GRP
{_F}.VFF.1080p.BluRay.DDP5.1.x264-Atmos-GRP => {_F}.VFF.1080p.BluRay.DDP5.1.Atmos.x264-GRP
{_F}.VFF.1080p.BluRay.H.264-GRP => {_F}.VFF.{_B}
{_F}.VFF.1080p.BluRay.H265-GRP => {_F}.VFF.1080p.BluRay.x265-GRP
{_F}.VFF.1080p.HDTV.H.264-GRP => {_F}.VFF.1080p.HDTV.H264-GRP
{_F}.VFF.576p.DVDRip.H264-GRP => {_F}.VFF.576p.DVDRip.H264-GRP
{_F}.VFF.1080p.COMPLETE.BLURAY.H264-GRP => {_F}.VFF.1080p.BluRay.H264-GRP
{_F}.VFF.1080p.BluRay.VC-1-GRP => {_F}.VFF.1080p.BluRay.VC1-GRP
[Torrent9.site].{_F}.VFF.{_Q} => {_F}.VFF.{_Q}
{_F}.VFF.{_Q}[YTS.AM] => {_F}.VFF.{_Q}
"""


@pytest.mark.parametrize("nom, attendu", [l.split(" => ") for l in CORRECTIONS.strip().splitlines()])
def test_correction(nom, attendu):
    assert normalize(nom, torrent_pack=bool(re.search(r"\.S\d\d\.", nom))) == attendu


# Les nouveaux tags sont aussi des mots : dans un titre, rien ne bouge
TITRES = """
The.Color.Purple.1985 It.2017 IT.2017 Full.Metal.Jacket.1987 The.Anniversary.2025 Mute.2018 MUTE.2018
The.Criterion.Collector.2019 Criterion.2019 Mubi.2020 Tenk.2019 Teva.2018 Iso.2004 Color.of.Night.1994 BW.2014
Disney.Story.2010 The.Full.Monty.1997 Vo.2019 The.Dual.2022 Dual.2022 Opus.2025 Mr.Hollands.Opus.1995
The.Documentary.2015 Docu.2016 Dovi.2018 Fansub.2012 Flac.2001 35mm.2017 The.40th.Anniversary.2005
""".split()


@pytest.mark.parametrize("titre", TITRES)
def test_mot_du_titre_intact(titre):
    nom = f"{titre}.VFF.{_Q}"
    assert normalize(nom) == nom


@pytest.mark.parametrize("nom", [
    f"Show.S01E01.The.Color.of.Money.VFF.{_Q}",
    f"Show.S01E01.Mute.Witness.VFF.{_Q}",
    f"Show.S01E01.Color.VFF.{_Q}",
])
def test_titre_d_episode_non_pris_pour_un_tag(nom):
    assert normalize(nom) == f"Show.S01E01.VFF.{_Q}"


# Sortie corrigée à moitié : un FLAC sans canaux n'est ni une team, ni une édition
A_CORRIGER = [(f"{_F}.VFF.1080p.WEB.H264.FLAC", f"{_F}.FLAC.VFF.1080p.WEB.H264-NoTAG")]


@pytest.mark.parametrize("nom, attendu", A_CORRIGER)
def test_a_corriger(nom, attendu):
    assert normalize(nom) == attendu


# Après SxxEyy, un mot du titre d'épisode n'ajoute aucun tag
@pytest.mark.parametrize("nom, attendu", [
    (f"Show.S01E01.{titre}.VFF.{_Q}", f"Show.S01E01.VFF.{_Q}") for titre in (
        "COLOR.OF.MONEY", "Criterion.Of.Truth", "Documentary.Now", "40th.Anniversary.Party", "35mm.Dreams",
        "Teva.La.Belle", "Le.Dual", "The.Directors.Cut", "40th.Anniversary", "Criterion")
] + [
    (f"SHOW.S01E01.MUTE.WITNESS.VFF.{_Q}", f"SHOW.S01E01.VFF.{_Q}"),
    (f"Show.S01E05.VFF.Le.Docu.de.Paul.{_Q}", f"Show.S01E05.VFF.{_Q}"),
    (f"Show.S01E05.VFF.Mubi.Night.{_Q}", f"Show.S01E05.VFF.{_Q}"),
    (f"Show.S01E05.VFF.COLOR.OF.NIGHT.{_Q}", f"Show.S01E05.VFF.{_Q}"),
    (f"Show.S01E05.ISO.27.VFF.{_B}", f"Show.S01E05.VFF.{_B}"),
    (f"Show.S01E05.MUTE.VFF.{_B}", f"Show.S01E05.VFF.{_B}"),
    # tels que la CLI les reçoit, des mots du titre d'épisode déjà retirés
    (f"Show.S01E01.Dual.VFF.{_Q}", f"Show.S01E01.VFF.{_Q}"),
    (f"Show.S01E01.Directors.Cut.VFF.{_Q}", f"Show.S01E01.VFF.{_Q}"),
])
def test_titre_d_episode_sans_tag_invente(nom, attendu):
    assert normalize(nom) == attendu


def test_dts_hd_complete_par_mediainfo():
    mi = "Audio\nFormat : DTS\nCommercial name : DTS-HD High Resolution Audio\nChannel(s) : 8 channels\nLanguage : French\n"
    assert ".DTS-HD.7.1." in normalize(f"{_F}.VFF.1080p.BluRay.DTS-HD.x264-GRP", mediainfo_text=mi)


def test_hdlight_du_dossier_parent_retire():
    nom = normalize("Film.2020.VFF", parent_names=["Film.2020.1080p.HDLight.BluRay.x264-GRP"])
    assert nom == f"Film.2020.VFF.{_B.removesuffix('-GRP')}-GRP"


@pytest.mark.parametrize("nom", [f"Dual.VFF.{_Q}", f"Vo.VFF.{_Q}", f"Show.S01E01.VFF.The.Dual.{_Q}"])
def test_dual_et_vo_mots_du_titre(nom):
    assert "DUAL" not in normalize(nom)
    assert not normalize(nom).startswith(".")


# ── Type : lu sur les tags, jamais sur le titre ───────────────────────────────

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common.trackers.trackers import TRACKData  # noqa: E402

_TYPES = TRACKData.load_from_module("gemini")


@pytest.mark.parametrize("nom, attendu", [
    ("Madame.Web.2024.VFF.1080p.BluRay.x264-GRP", 3),
    ("Mac.et.Moi.1988.VFF.1080p.BluRay.x264-GRP", 3),
    ("Linux.2001.VOSTFR.1080p.WEB.H264-GRP", 4),
    ("Dvd.Remux.Web.2001.VOSTFR.1080p.WEB.H264-GRP", 4),
    ("Full.Metal.Jacket.1987.VFF.1080p.BluRay.x264-GRP", 3),
    ("Show.2017.S21E01.07.11.2026.VFF.1080p.HDTV.H264-GRP", 6),
    ("Film.2020.VFF.1080p.BluRay.BDMV.AVC-GRP", 1),
    ("Film.2020.VFF.1080p.BluRay.ISO.AVC-GRP", 1),
    ("Film.2020.VFF.1080p.BluRay.ISO.x264-GRP", 1),
    ("Film.2020.VFF.1080p.BluRay.FULL.AVC-GRP", 1),
    ("Film.2020.VFF.576p.DVD.MPEG2-GRP", 11),
    ("Film.2020.VFF.576p.DVD9.MPEG2-GRP", 11),
    ("Film.2020.VFF.576p.DVD.REMUX.MPEG2-GRP", 2),
    ("Film.2020.VFF.1080p.BluRay.REMUX.AVC-GRP", 2),
    ("Film.2020.VFF.576p.DVDRip.x264-GRP", 13),
    ("Film.2020.VFF.576p.TVRip.x264-GRP", 12),
    ("Film.2020.VFF.480p.VHSRip.x264-GRP", 38),
    ("Film.2020.VFF.1080p.WEBRip.x264-GRP", 5),
    ("Film.2020.VFF.1080p.35mm.x264-GRP", 3),
    ("Film.2020.VFF.1080p.HDLight.x264-GRP", 3),
    ("Film.2020.VFF.1080p.WEB.H264-DVD", 4),
    ("Film.VFF.1080p.WEB-DL.x264-GRP", 4),
    ("Film.1080p.WEB.2020", 4),
    ("Film.2020.VFF.1080p.FULL.HD.BluRay.x264-GRP", 3),
    ("Film.2020.VFF.FULL.SCREEN.1080p.BluRay.x264-GRP", 3),
    ("Film.2020.Full.Version.VFF.1080p.BluRay.x264-GRP", 3),
    ("Film.2020.FULL.UNCUT.VFF.1080p.BluRay.x264-GRP", 3),
    ("Film.2020.VFF.FULL.BluRay.REMUX.1080p.AVC-GRP", 2),
    ("Film.2020.VFF.1080p.BluRay.FULL.DISC.AVC-GRP", 1),
    ("Madame.Web.VFF.BluRay.x264-GRP", 3),
    ("Au.Vu.de.Tous.VFF.BluRay.x264-GRP", 3),
    ("Au.Vu.de.Tous.VFF.WEB.H264-GRP", 4),
    ("Un.Untouched.VFF.WEB.H264-GRP", 4),
    ("Show.S01E01.The.Web.VFF.1080p.BluRay.x264-GRP", 3),
    ("Show.S01E01.WEB.H264-GRP", 4),
    ("Film.2020.VFF.1080p.BRRip.x264-GRP", 3),
    ("Show.S01E01.VFF.720p.HDTVRip.x264-GRP", 12),
    ("Show.S01.WEB.H264-GRP", 4),
    ("Show.2017.S01E01.WEB.H264-GRP", 4),
    ("Show.S01E01.REPACK.WEB.H264-GRP", 4),
    ("Show.S01E01.NF.WEB.DDP5.1.H264-GRP", 4),
    ("Show.iNTEGRALE.WEB.H264-GRP", 4),
    ("Film.WEB.H264-GRP", 4),
    ("Show.S01E01.MUTE.WEB.H.264-GRP", 4),
    ("Show.S01E01.DVD.MPEG2-GRP", 11),
])
def test_type_lu_sur_les_tags(nom, attendu):
    assert _TYPES.video_type(nom) == attendu


@pytest.mark.parametrize("nom", [
    "Film.2020.VFF.1080p.H264-GRP",
    "Madame.Web.2024.VFF.1080p.x264-GRP",
    "Linux.2001.VFF.1080p-GRP",
    "Show.S01E01.The.Web.VFF.1080p.x264-GRP",
    "Show.S01E01.Au.Vu.de.Tous.VFF.1080p.x264-GRP",
    "Show.S01E01.Au.Vu.de.Tous.VFF.1080p.H264-GRP",
    "Show.S01E01.Untouched.VFF.1080p.H264-GRP",
    "Show.S01E01.The.Web.Site.H264-GRP",
    "Web.H264-GRP",
])
def test_type_introuvable(nom):
    assert _TYPES.video_type(nom) is None


@pytest.mark.parametrize("nom, attendu", [
    ("Film.2020.VFF.1080p.BluRay.WEB.H264-GRP", ["BluRay", "WEB"]),
    ("Show.S01E01.VFF.1080p.HDTV.WEB.H264-GRP", ["WEB", "TV"]),
    ("Film.VFF.576p.DVDRip.WEBRip.x264-GRP", ["WEB", "DVD"]),
    ("Film.2020.VFF.1080p.HDLight.WEB.x264-GRP", ["WEB"]),
    ("Film.2020.VFF.1080p.BluRay.BDRip.x264-GRP", ["BluRay"]),
    ("Film.2020.VFF.1080p.HDTV.TVRip.x264-GRP", ["TV"]),
    ("Film.2020.VFF.576p.DVD.REMUX.MPEG2-GRP", ["DVD"]),
    ("Madame.Web.2024.VFF.1080p.BluRay.x264-GRP", ["BluRay"]),
    ("Show.S01E01.The.Web.VFF.1080p.BluRay.x264-GRP", ["BluRay"]),
    ("Film.2020.VFF.1080p.x264-GRP", []),
])
def test_supports_du_nom(nom, attendu):
    assert _TYPES.video_supports(nom) == attendu


@pytest.mark.parametrize("source, choisi, part", [
    ("Show.S01E01.VFF.1080p.BluRay.WEB.x264-GRP", "", False),
    ("Show.S01E01.VFF.1080p.BluRay.WEB.x264-GRP", "Show.S01E01.VFF.1080p.BluRay.WEB.x264-GRP", False),
    ("Film.2020.VFF.1080p.BluRay.x264-GRP", "Film.2020.VFF.1080p.x264-GRP", False),     # source effacée
    ("Film.2020.VFF.1080p.BluRay.WEB.x264-GRP", "", False),
    ("Film.2020.VFF.1080p.BluRay.WEB.x264-GRP", "Film.2020.VFF.1080p.BluRay.x264-GRP", True),
    ("Film.2020.VFF.1080p.BluRay.x264-GRP", "Film.2020.VFF.1080p.BluRay.WEB.x264-GRP", False),
    ("Film.2020.VFF.1080p.BluRay.x264-GRP", "", True),
])
def test_deux_supports_refuses(monkeypatch, source, choisi, part):
    pytest.importorskip("pydantic")
    from unit3dup import upload

    monkeypatch.delenv("U3D_CUSTOM_NAME_MAP", raising=False)
    monkeypatch.setenv("U3D_CUSTOM_RELEASE_NAME", choisi)
    prefs = SimpleNamespace(ANON=False, TAGS_TEAM=[], PERSONAL_RELEASE=False)
    monkeypatch.setattr(upload, "config_settings", SimpleNamespace(user_preferences=prefs))
    monkeypatch.setattr(upload, "Unit3d", lambda **_: SimpleNamespace(data={}))
    monkeypatch.setattr(upload.TRACKData, "load_from_module", classmethod(lambda cls, tracker_name: _TYPES))
    content = SimpleNamespace(torrent_name=source, display_name=source, file_name=f"/x/{source}.mkv",
                              category="movie", screen_size="1080p", resolution="1080p", mediafile=None,
                              torrent_pack=False, guess_season=0, guess_episode=0, folder="/x", subfolder=source,
                              torrent_path=f"/x/{source}.mkv", audio_languages=[])
    bot = upload.UploadBot(content=content, tracker_name="GEMINI", cli=argparse.Namespace())
    monkeypatch.setattr(bot, "_check_personal_release_by_tag", lambda _: 0)
    video = SimpleNamespace(mediainfo="", description="", is_hd=0)
    donnees = bot.data(show_id=1, imdb_id=0, show_keywords_list="", video_info=video)
    assert (donnees is not None) is part
    assert (len(bot.supports) > 1) is (not part and "WEB" in (choisi or source))


def test_type_introuvable_rien_n_est_envoye(monkeypatch):
    pytest.importorskip("pydantic")
    from common.resultat import Resultat
    from unit3dup.media_manager import VideoManager as vm

    envois = []

    class Bot:
        def __init__(self, **_):
            self.tracker = SimpleNamespace(data={"name": "Film.2020.VFF.1080p.H264-GRP"})
            self.supports = []

        def classer(self):
            pass

        def raison_a_confirmer(self, release_name=None):
            return ""

        def data(self, **_):
            return None

        def send(self, *a, **k):
            envois.append(a)

    monkeypatch.setattr(vm, "UploadBot", Bot)
    monkeypatch.setattr(vm.UserContent, "is_preferred_language", lambda **_: True)
    monkeypatch.setattr(vm.UserContent, "torrent", lambda **_: None)
    monkeypatch.setattr(vm, "DbOnline", lambda **_: SimpleNamespace(
        media_result=SimpleNamespace(video_id=1, imdb_id=0, trailer_key=None, keywords_list="", year=2020),
        get_classification_hints=lambda db: ([], None)))
    monkeypatch.setattr(vm, "Video", lambda **_: SimpleNamespace(build_info=lambda: None))
    monkeypatch.setattr(vm.config_settings, "user_preferences", SimpleNamespace(DUPLICATE_ON=False))
    monkeypatch.delenv("U3D_TMDB_ID", raising=False)

    cli = argparse.Namespace(watcher=False, duplicate=False, notitle=False, noup=False, confirm=False)
    content = SimpleNamespace(category="movie", file_name="/x/Film.mkv", display_name="Film",
                              guess_filename=SimpleNamespace(guessit_year=2020), tmdb_id=0)
    release = SimpleNamespace(content=content, archive_path="", resultat=None, detail="")
    vm.VideoManager([content], cli, lot=object())._traiter(release, "gemini", ["GEMINI"])

    assert release.resultat is Resultat.ERREUR
    assert "type introuvable" in release.detail and "rien n'est parti" in release.detail
    assert not envois
