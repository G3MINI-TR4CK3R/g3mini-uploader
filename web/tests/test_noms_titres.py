# -*- coding: utf-8 -*-
"""Noms d'upload : un mot du titre n'est ni mangé, ni déplacé, ni pris pour un tag,
et sans preuve le nom sort comme auparavant."""
import importlib.util
import re
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "release_normalizer", Path(__file__).resolve().parents[2] / "unit3dup" / "release_normalizer.py")
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
normalize = _mod.normalize_release_name

# « nom reçu => nom envoyé »
TITRES_INTACTS = """
The.IT.Crowd.S01E02.VOSTFR.720p.WEB.H264-GRP => The.IT.Crowd.S01E02.VOSTFR.720p.WEB.H264-GRP
Limited.Partners.2014.VOSTFR.1080p.WEB.H264-GRP => Limited.Partners.2014.VOSTFR.1080p.WEB.H264-GRP
Restored.Me.2016.VOSTFR.1080p.WEB.H264-GRP => Restored.Me.2016.VOSTFR.1080p.WEB.H264-GRP
Hybrid.2010.VOSTFR.1080p.BluRay.x264-GRP => Hybrid.2010.VOSTFR.1080p.BluRay.x264-GRP
X.2022.VOSTFR.1080p.WEB.H264-GRP => X.2022.VOSTFR.1080p.WEB.H264-GRP
2.0.2018.VOSTFR.1080p.WEB.H264-GRP => 2.0.2018.VOSTFR.1080p.WEB.H264-GRP
Dune.2021.REPACK.VFF.1080p.WEB.H264-GRP => Dune.2021.REPACK.VFF.1080p.WEB.H264-GRP
Dune.2021.EXTENDED.MULTi.VFF.1080p.BluRay.REMUX.AVC.DTS-HD.MA.5.1-GRP => Dune.2021.EXTENDED.MULTi.VFF.1080p.BluRay.REMUX.DTS-HD.MA.5.1.AVC-GRP
Dune.2021.MULTi.VF2.2160p.DV.HDR10+.BluRay.DDP5.1.Atmos.x265-GRP => Dune.2021.MULTi.VF2.2160p.HDR10P.DV.BluRay.DDP5.1.Atmos.x265-GRP
Dune.2021.VOSTFR.1080p.WEB.H264-GRP => Dune.2021.VOSTFR.1080p.WEB.H264-GRP
Dune.2021.SUBFRENCH.1080p.WEB.H264-GRP => Dune.2021.SUBFRENCH.1080p.WEB.H264-GRP
Dune (2021) MULTi VFF 1080p BluRay x264-GRP => Dune.2021.MULTi.VFF.1080p.BluRay.x264-GRP
Frieren.S01E28.VOSTFR.1080p.CR.WEB.H264-Tsundere-Raws => Frieren.S01E28.VOSTFR.1080p.CR.WEB.H264-Tsundere-Raws
Naruto.Shippuden.S01.VOSTFR.1080p.ADN.WEB.H264-GRP => Naruto.Shippuden.S01.COMPLETE.VOSTFR.1080p.ADN.WEB.H264-GRP
"""

# Titre juste ; le doublage VFF est supposé, comme auparavant : rien ne le prouve
DOUBLAGE_SUPPOSE = """
Mad.Max.Fury.Road.2015.MULTi.1080p.BluRay.x264-GRP => Mad.Max.Fury.Road.2015.MULTi.VFF.1080p.BluRay.x264-GRP
The.Max.2023.FRENCH.1080p.WEB.H264-GRP => The.Max.2023.VFF.1080p.WEB.H264-GRP
Max.2015.FRENCH.1080p.WEB.H264-GRP => Max.2015.VFF.1080p.WEB.H264-GRP
Final.Destination.2000.MULTi.1080p.BluRay.x264-GRP => Final.Destination.2000.MULTi.VFF.1080p.BluRay.x264-GRP
The.Final.Cut.2004.FRENCH.720p.WEB.H264-GRP => The.Final.Cut.2004.VFF.720p.WEB.H264-GRP
Doc.Martin.S02E05.FRENCH.720p.HDTV.x264-GRP => Doc.Martin.S02E05.VFF.720p.HDTV.x264-GRP
Doc.Hollywood.1991.MULTi.1080p.WEB.H264-GRP => Doc.Hollywood.1991.MULTi.VFF.1080p.WEB.H264-GRP
It.2017.MULTi.1080p.BluRay.x264-GRP => It.2017.MULTi.VFF.1080p.BluRay.x264-GRP
It.Follows.2014.FRENCH.1080p.BluRay.x264-GRP => It.Follows.2014.VFF.1080p.BluRay.x264-GRP
IT.2017.FRENCH.1080p.BluRay.x264-GRP => IT.2017.VFF.1080p.BluRay.x264-GRP
A.Complete.Unknown.2024.MULTi.1080p.WEB.H264-GRP => A.Complete.Unknown.2024.MULTi.VFF.1080p.WEB.H264-GRP
Proper.Conduct.2010.FRENCH.720p.WEB.H264-GRP => Proper.Conduct.2010.VFF.720p.WEB.H264-GRP
The.Repack.2020.FRENCH.720p.WEB.H264-GRP => The.Repack.2020.VFF.720p.WEB.H264-GRP
Internal.Affairs.1990.MULTi.1080p.BluRay.x264-GRP => Internal.Affairs.1990.MULTi.VFF.1080p.BluRay.x264-GRP
Uncut.Gems.2019.MULTi.1080p.WEB.H264-GRP => Uncut.Gems.2019.MULTi.VFF.1080p.WEB.H264-GRP
The.French.Dispatch.2021.MULTi.1080p.BluRay.x264-GRP => The.French.Dispatch.2021.MULTi.VFF.1080p.BluRay.x264-GRP
The.French.Connection.1971.FRENCH.1080p.BluRay.x264-GRP => The.French.Connection.1971.VFF.1080p.BluRay.x264-GRP
French.Lover.2025.FRENCH.1080p.WEB.H264-GRP => French.Lover.2025.VFF.1080p.WEB.H264-GRP
Charlottes.Web.2006.MULTi.1080p.BluRay.x264-GRP => Charlottes.Web.2006.MULTi.VFF.1080p.BluRay.x264-GRP
Webcam.2019.FRENCH.1080p.WEB.H264-GRP => Webcam.2019.VFF.1080p.WEB.H264-GRP
Madame.Web.2024.MULTi.1080p.WEB.H264-GRP => Madame.Web.2024.MULTi.VFF.1080p.WEB.H264-GRP
Ad.Astra.2019.MULTi.1080p.BluRay.x264-GRP => Ad.Astra.2019.MULTi.VFF.1080p.BluRay.x264-GRP
AD.Astra.2019.MULTi.1080p.BluRay.x264-GRP => AD.Astra.2019.MULTi.VFF.1080p.BluRay.x264-GRP
DC.League.of.Super-Pets.2022.MULTi.1080p.WEB.H264-GRP => DC.League.of.Super.Pets.2022.MULTi.VFF.1080p.WEB.H264-GRP
Paramount.Story.2010.FRENCH.1080p.WEB.H264-GRP => Paramount.Story.2010.VFF.1080p.WEB.H264-GRP
Custom.Made.2018.FRENCH.1080p.WEB.H264-GRP => Custom.Made.2018.VFF.1080p.WEB.H264-GRP
FR.Agent.2018.FRENCH.1080p.WEB.H264-GRP => FR.Agent.2018.VFF.1080p.WEB.H264-GRP
La.Saison.2.des.Amours.2012.FRENCH.720p.WEB.H264-GRP => La.Saison.2.des.Amours.2012.VFF.720p.WEB.H264-GRP
1917.2019.MULTi.1080p.BluRay.x264-GRP => 1917.2019.MULTi.VFF.1080p.BluRay.x264-GRP
1917.MULTi.1080p.BluRay.x264-GRP => 1917.MULTi.VFF.1080p.BluRay.x264-GRP
2012.2009.MULTi.1080p.BluRay.x264-GRP => 2012.2009.MULTi.VFF.1080p.BluRay.x264-GRP
2012.MULTi.1080p.BluRay.x264-GRP => 2012.MULTi.VFF.1080p.BluRay.x264-GRP
Blade.Runner.2049.2017.MULTi.2160p.BluRay.x265-GRP => Blade.Runner.2049.2017.MULTi.VFF.2160p.BluRay.x265-GRP
Blade.Runner.2049.MULTi.2160p.BluRay.x265-GRP => Blade.Runner.2049.MULTi.VFF.2160p.BluRay.x265-GRP
Wonder.Woman.1984.2020.MULTi.1080p.WEB.H264-GRP => Wonder.Woman.1984.2020.MULTi.VFF.1080p.WEB.H264-GRP
2001.A.Space.Odyssey.1968.MULTi.1080p.BluRay.x264-GRP => 2001.A.Space.Odyssey.1968.MULTi.VFF.1080p.BluRay.x264-GRP
2001.LOdyssee.de.lEspace.(1968).MULTi.1080p.BluRay.x264-GRP => 2001.LOdyssee.de.lEspace.1968.MULTi.VFF.1080p.BluRay.x264-GRP
1923.S01E01.MULTi.1080p.WEB.H264-GRP => 1923.S01E01.MULTi.VFF.1080p.WEB.H264-GRP
1899.S01.MULTi.1080p.WEB.H264-GRP => 1899.S01.COMPLETE.MULTi.VFF.1080p.WEB.H264-GRP
11.22.63.S01E01.FRENCH.720p.WEB.H264-GRP => 11.22.63.S01E01.VFF.720p.WEB.H264-GRP
Cosmos.1999.S01.FRENCH.480p.DVDRip.x264-GRP => Cosmos.1999.S01.COMPLETE.VFF.480p.DVDRip.x264-GRP
Up.2009.MULTi.1080p.BluRay.x264-GRP => Up.2009.MULTi.VFF.1080p.BluRay.x264-GRP
Se7en.1995.MULTi.1080p.BluRay.x264-GRP => Se7en.1995.MULTi.VFF.1080p.BluRay.x264-GRP
300.2006.MULTi.1080p.BluRay.x264-GRP => 300.2006.MULTi.VFF.1080p.BluRay.x264-GRP
24.S01E01.FRENCH.720p.WEB.H264-GRP => 24.S01E01.VFF.720p.WEB.H264-GRP
Ocean.s.Eleven.2001.MULTi.1080p.BluRay.x264-GRP => Ocean.s.Eleven.2001.MULTi.VFF.1080p.BluRay.x264-GRP
Amélie.2001.FRENCH.1080p.BluRay.x264-GRP => Amelie.2001.VFF.1080p.BluRay.x264-GRP
Un.Cœur.en.Hiver.1992.FRENCH.1080p.BluRay.x264-GRP => Un.Coeur.en.Hiver.1992.VFF.1080p.BluRay.x264-GRP
L'Été.dernier.2023.FRENCH.1080p.WEB.H264-GRP => L.Ete.dernier.2023.VFF.1080p.WEB.H264-GRP
Les.Intégrales.2001.FRENCH.1080p.WEB.H264-GRP => Les.Integrales.2001.VFF.1080p.WEB.H264-GRP
Dune.2021.PROPER.MULTi.1080p.WEB.H264-GRP => Dune.2021.PROPER.MULTi.VFF.1080p.WEB.H264-GRP
Dune.2021.LIMITED.FRENCH.720p.BluRay.x264-GRP => Dune.2021.LIMITED.VFF.720p.BluRay.x264-GRP
Dune.2021.MULTi.1080p.AMZN.WEB-DL.DDP5.1.H264-GRP => Dune.2021.MULTi.VFF.1080p.AMZN.WEB.DDP5.1.H264-GRP
Dune.2021.MULTi.1080p.MAX.WEB-DL.DDP5.1.H264-GRP => Dune.2021.MULTi.VFF.1080p.MAX.WEB.DDP5.1.H264-GRP
Dune.2021.FRENCH.1080p.WEB.H264.EXTENDED => Dune.2021.EXTENDED.VFF.1080p.WEB.H264-NoTAG
Dune.2021.IMAX.MULTi.2160p.WEB.H265-GRP => Dune.2021.iMAX.MULTi.VFF.2160p.WEB.H265-GRP
Dune.IMAX.MULTi.2160p.WEB.H265-GRP => Dune.iMAX.MULTi.VFF.2160p.WEB.H265-GRP
Dune.2021.MULTi.1080p.WEB.H264 => Dune.2021.MULTi.VFF.1080p.WEB.H264-NoTAG
Mad.Max.2015.FRENCH.1080p.WEB.H264 => Mad.Max.2015.VFF.1080p.WEB.H264-NoTAG
Dune.2021.CUSTOM.MULTi.1080p.BluRay.x264-GRP => Dune.2021.CUSTOM.MULTi.VFF.1080p.BluRay.x264-GRP
Dune.2021.TRUEFRENCH.1080p.WEB.H264-GRP => Dune.2021.VFF.1080p.WEB.H264-GRP
Sagrada.Familia.2026.DOC.FRENCH.AD.1080p.WEB.x265-GRP => Sagrada.Familia.2026.DOC.VFF.AD.1080p.WEB.x265-GRP
Dune.PROPER.MULTi.1080p.WEB.H264-GRP => Dune.PROPER.MULTi.VFF.1080p.WEB.H264-GRP
Dune.MULTi.2021.1080p.WEB.H264-GRP => Dune.2021.MULTi.VFF.1080p.WEB.H264-GRP
Dune.FRENCH.2021.1080p.WEB.H264-GRP => Dune.2021.VFF.1080p.WEB.H264-GRP
Dark.S01E02.Mensonges.FRENCH.1080p.WEB.H264-GRP => Dark.S01E02.VFF.1080p.WEB.H264-GRP
Show.S01E01.The.Final.Test.MULTi.1080p.WEB.H264-GRP => Show.S01E01.MULTi.VFF.1080p.WEB.H264-GRP
Show.S01E10.FINAL.FRENCH.1080p.WEB.H264-GRP => Show.S01E10.VFF.1080p.WEB.H264-GRP
Show.2020.S02E05.FRENCH.720p.WEB.H264-GRP => Show.2020.S02E05.VFF.720p.WEB.H264-GRP
Show.S02.COMPLETE.MULTi.1080p.WEB.H264-GRP => Show.S02.COMPLETE.MULTi.VFF.1080p.WEB.H264-GRP
Show.S02.FRENCH.1080p.WEB.H264-GRP => Show.S02.COMPLETE.VFF.1080p.WEB.H264-GRP
Show.Saison.2.FRENCH.1080p.WEB.H264-GRP => Show.S02.COMPLETE.VFF.1080p.WEB.H264-GRP
Show.Season.2.FRENCH.1080p.WEB.H264-GRP => Show.S02.COMPLETE.VFF.1080p.WEB.H264-GRP
Show.Saison_02.FRENCH.1080p.WEB.H264-GRP => Show.S02.COMPLETE.VFF.1080p.WEB.H264-GRP
Show.INTEGRALE.MULTi.1080p.WEB.H264-GRP => Show.iNTEGRALE.MULTi.VFF.1080p.WEB.H264-GRP
Show.INTÉGRALE.FRENCH.720p.BluRay.x264-GRP => Show.iNTEGRALE.VFF.720p.BluRay.x264-GRP
A.Wild.Last.Boss.Appeared.S02.MULTi.1080p.WEB.H264-GRP => A.Wild.Last.Boss.Appeared.S02.COMPLETE.MULTi.VFF.1080p.WEB.H264-GRP
"""

# Sortie figée mais fausse : tiret du titre, casse, plages de saisons, animés, VFF.VO…
A_CORRIGER = """
Spider-Man.No.Way.Home.2021.MULTi.1080p.BluRay.x264-GRP => Spider.Man.No.Way.Home.2021.MULTi.VFF.1080p.BluRay.x264-GRP
Dune.2021.FRENCH.EN.1080p.WEB.H264-GRP => Dune.2021.VFF.VO.1080p.WEB.H264-GRP
Dune.2021.VFF.IT.1080p.WEB.H264-GRP => Dune.2021.MULTi.VFF.1080p.WEB.H264-GRP
Dune => Dune-NoTAG
Le.Grand.Bleu => Le.Grand.Bleu-NoTAG
Show.S01-S05.INTEGRALE.MULTi.1080p.WEB.H264-GRP => Show.S05.S01.COMPLETE.iNTEGRALE.MULTi.VFF.1080p.WEB.H264-GRP
One Piece - 1089 VOSTFR (1080p)-GRP => One.Piece.1089.VOSTFR-GRP
[SubsPlease] Frieren - 28 (1080p) [ABCD1234] => SubsPlease.Frieren.28.ABCD1234-NoTAG
"""

# Non tranché : multi-épisodes, numérotation absolue, parenthèses
NON_TRANCHES = """
Titre.(Version.Longue).2010.FRENCH.1080p.WEB.H264-GRP => Titre.2010.VFF.1080p.WEB.H264-GRP
Show.S01E01E02.FRENCH.720p.WEB.H264-GRP => Show.S01E01E02.VFF.720p.WEB.H264-GRP
Show.S01E01-E03.FRENCH.720p.WEB.H264-GRP => Show.S01E01-E03.VFF.720p.WEB.H264-GRP
One.Piece.E1089.VOSTFR.1080p.WEB.H264-GRP => One.Piece.E1089.VOSTFR.1080p.WEB.H264-GRP
One.Piece.1089.VOSTFR.1080p.WEB.H264-GRP => One.Piece.1089.VOSTFR.1080p.WEB.H264-GRP
"""


@pytest.mark.parametrize("nom, attendu", [
    ligne.split(" => ") for ligne in (TITRES_INTACTS + DOUBLAGE_SUPPOSE + A_CORRIGER + NON_TRANCHES).strip().splitlines() if ligne
])
def test_corpus(nom, attendu):
    pack = bool(re.search(r"\.(S\d\d\.|S01-|Saison|Season)", nom))
    assert normalize(nom, torrent_pack=pack) == attendu


_QUEUE = "VFF.1080p.WEB.H264-GRP"


@pytest.mark.parametrize("titre, attendu", [
    ("Mission: Impossible", "Mission.Impossible"),
    ("WALL·E", "WALL.E"),
    ("Re:Zero", "Re.Zero"),
    ("Cœur Smørrebrød Straße", "Coeur.Smorrebrod.Strasse"),
    ("L'Homme C’est Aujourd'hui dell'Isola", "L.Homme.C.est.Aujourd.hui.dell.Isola"),
    ("Charlie's Don't O'Brien", "Charlies.Dont.OBrien"),
    ("アキラ", "Nom.Recu"),  # rien de latin chez TMDB : le titre du nom reste
])
def test_titre_tmdb(titre, attendu):
    nom = normalize(f"Nom.Recu.2020.{_QUEUE}", tmdb_title=titre)
    assert nom == f"{attendu}.2020.{_QUEUE}"


def test_le_titre_n_est_jamais_vide():
    assert normalize(f"アキラ.1988.{_QUEUE}") == f"アキラ.1988.{_QUEUE}"


def test_nombre_du_titre_confirme_par_tmdb():
    nom = normalize(f"Blade.Runner.2049.{_QUEUE}", tmdb_title="Blade Runner 2049", tv_year=2017)
    assert nom == f"Blade.Runner.2049.2017.{_QUEUE}"


@pytest.mark.parametrize("nom", [f"Dune.2021.Snyder.Cut.{_QUEUE}", f"Dune.2021.Zorglub.{_QUEUE}"])
def test_un_mot_inconnu_apres_l_annee_n_est_pas_perdu(nom):
    assert normalize(nom) == nom
    assert normalize(nom, tmdb_title="Dune") == nom


@pytest.mark.parametrize("equipe", ["Team_X", "Mon-Equipe", "a@b"])
def test_team_gardee_entiere(equipe):
    nom = f"Film.2020.VFF.1080p.WEB.H264-{equipe}"
    assert normalize(nom) == nom


@pytest.mark.parametrize("nom, attendu", [
    (f"Film.2020.{_QUEUE}.(Matrix)", f"Film.2020.{_QUEUE}"),
    ("Film-X.2020.VFF.1080p.WEB.H264-X", "Film.X.2020.VFF.1080p.WEB.H264-X"),
    (f"Show.S01E01.Extended.{_QUEUE}", f"Show.S01E01.EXTENDED.{_QUEUE}"),
])
def test_titre_et_team(nom, attendu):
    assert normalize(nom) == attendu


def test_le_dossier_parent_ne_prete_pas_les_mots_de_son_titre():
    nom = normalize("Film.2020.1080p.WEB.H264-GRP", parent_names=["The.French.Dispatch.(2021)"])
    assert nom == "Film.2020.1080p.WEB.H264-GRP"
    nom = normalize("Film.2020.1080p.WEB.H264", parent_names=["Film.2020.VOSTFR-Team_X"])
    assert nom == "Film.2020.VOSTFR.1080p.WEB.H264-Team_X"


# Un mot qui peut être un tag reste un tag tant que rien ne prouve qu'il est du titre
@pytest.mark.parametrize("nom, options, attendu", [
    ('show.s01e01.french.720p.hdtv.x264-GRP', {},
     'show.S01E01.VFF.720p.HDTV.x264-GRP'),
    ('Dark.2017.S01E02.French.1080p.WEB.H264-GRP', {},
     'Dark.2017.S01E02.VFF.1080p.WEB.H264-GRP'),
    ('show.s01e01.proper.french.720p.hdtv.x264-GRP', {},
     'show.S01E01.PROPER.VFF.720p.HDTV.x264-GRP'),
    ('Show.s01e01.the.title.vf.web.720p.h264-GRP', {},
     'Show.S01E01.VFF.720p.WEB.H264-GRP'),
    ('Show.S01E01.AD.VFF.1080p.WEB.H264-GRP', {},
     'Show.S01E01.VFF.AD.1080p.WEB.H264-GRP'),
    ('Show.S01E01.SDR.VFF.1080p.WEB.H264-GRP', {},
     'Show.S01E01.VFF.1080p.WEB.H264-GRP'),
    ('Show.S01E01.HLG.VFF.1080p.WEB.H264-GRP', {},
     'Show.S01E01.VFF.1080p.HLG.WEB.H264-GRP'),
    ('Show.S01E01.Atmos.VFF.1080p.WEB.H264-GRP', {},
     'Show.S01E01.VFF.1080p.WEB.Atmos.H264-GRP'),
    ('Show.S01E01.MAX.WEB.VFF.1080p.H264-GRP', {},
     'Show.S01E01.VFF.1080p.MAX.WEB.H264-GRP'),
    ('Show.S01E01.Custom.VFF.1080p.WEB.H264-GRP', {},
     'Show.S01E01.CUSTOM.VFF.1080p.WEB.H264-GRP'),
    ('Show.S01E01.Hybrid.VFF.1080p.WEB.H264-GRP', {},
     'Show.S01E01.VFF.1080p.WEB.H264-GRP'),
    ('Show.S01E01.DC.VFF.1080p.WEB.H264-GRP', {},
     'Show.S01E01.DIRECTORS.CUT.VFF.1080p.WEB.H264-GRP'),
    ('Dark.S01E02.multi.vff.1080p.web.h264-GRP', {},
     'Dark.S01E02.MULTi.VFF.1080p.WEB.H264-GRP'),
    ('La.Maitresse.du.Lieutenant.Francais.FRENCH.1080p.BluRay.x264-GRP', {'tmdb_title': "The French Lieutenant's Woman", 'tv_year': 1981},
     'The.French.Lieutenants.Woman.1981.VFF.1080p.BluRay.x264-GRP'),
    ('La.Toile.de.Charlotte.FRENCH.WEB.1080p.H264-GRP', {'tmdb_title': "Charlotte's Web", 'tv_year': 2006},
     'Charlottes.Web.2006.VFF.1080p.WEB.H264-GRP'),
    ('Film.French.Dolby.Vision.2021.2160p.WEB.H265-GRP', {}, 'Film.2021.VFF.2160p.DV.WEB.H265-GRP'),
    ('dune.2021.multi.vff.1080p.web.h264-GRP', {'tmdb_title': 'Dune', 'tv_year': 2021},
     'Dune.2021.MULTi.VFF.1080p.WEB.H264-GRP'),
    ('CHARLOTTES.WEB.2006.FRENCH.1080p.BluRay.x264-GRP', {},
     'CHARLOTTES.WEB.2006.VFF.1080p.BluRay.x264-GRP'),
    ('THE.DUAL.2022.VOSTFR.1080p.WEB.H264-GRP', {},
     'THE.DUAL.2022.VOSTFR.1080p.WEB.H264-GRP'),
    ('Le.DVD.2015.VFF.1080p.WEB.H264-GRP', {},
     'Le.DVD.2015.VFF.1080p.WEB.H264-GRP'),
    ('THE.WEB.2020.MULTi.VFF.1080p.BluRay.x264-GRP', {'tmdb_title': 'The Web', 'tv_year': 2020},
     'The.Web.2020.MULTi.VFF.1080p.BluRay.x264-GRP'),
    ('LA.FRENCH.2014.VOF.1080p.BluRay.x264-GRP', {},
     'LA.FRENCH.2014.VOF.1080p.BluRay.x264-GRP'),
    ('titanic.french.1997.1080p.bluray.x264-GRP', {},
     'titanic.1997.VFF.1080p.BluRay.x264-GRP'),
    ('titanic.french.1080p.bluray.x264-GRP', {'tmdb_title': 'Titanic', 'tv_year': 1997},
     'Titanic.1997.VFF.1080p.BluRay.x264-GRP'),
    ('Titanic.Extended.1997.MULTi.VFF.1080p.BluRay.x264-GRP', {'tmdb_title': 'Titanic', 'tv_year': 1997},
     'Titanic.1997.EXTENDED.MULTi.VFF.1080p.BluRay.x264-GRP'),
    ('Titanic.Repack.VFF.1080p.BluRay.x264-GRP', {'tmdb_title': 'Titanic', 'tv_year': 1997},
     'Titanic.1997.REPACK.VFF.1080p.BluRay.x264-GRP'),
    ('Alien.DC.1979.MULTi.VFF.1080p.BluRay.x264-GRP', {'tmdb_title': 'Alien', 'tv_year': 1979},
     'Alien.1979.DIRECTORS.CUT.MULTi.VFF.1080p.BluRay.x264-GRP'),
    ('Titanic.MAX.WEB-DL.VFF.1080p.H264-GRP', {'tmdb_title': 'Titanic', 'tv_year': 1997},
     'Titanic.1997.VFF.1080p.MAX.WEB.H264-GRP'),
    ('Titanic.Extended.1997.MULTi.VFF.1080p.BluRay.x264-GRP', {},
     'Titanic.1997.EXTENDED.MULTi.VFF.1080p.BluRay.x264-GRP'),
    ('Alien.DC.1979.MULTi.VFF.1080p.BluRay.x264-GRP', {},
     'Alien.1979.DIRECTORS.CUT.MULTi.VFF.1080p.BluRay.x264-GRP'),
    ('Lost.S01E01', {'parent_names': ['lost.french.720p.web.h264-GRP']},
     'Lost.S01E01.VFF.720p.WEB.H264-GRP'),
    ('Titanic.FR-EN-ES.1997.1080p.BluRay.x264-GRP', {},
     'Titanic.1997.MULTi.VFF.1080p.BluRay.x264-GRP'),
    ('The.Office.(US).S01E01.VFF.1080p.WEB.H264-GRP', {},
     'The.Office.US.S01E01.VFF.1080p.WEB.H264-GRP'),
    ('House.of.Cards.(FR).S01E01.VFF.1080p.WEB.H264-GRP', {},
     'House.of.Cards.FR.S01E01.VFF.1080p.WEB.H264-GRP'),
    ('Film.2020.VFF.1080p.BluRay.x264-Extended-GRP', {},
     'Film.2020.EXTENDED.VFF.1080p.BluRay.x264-GRP'),
    ('Film.2020.VFF.1080p.BluRay.x264-10bit-GRP', {},
     'Film.2020.VFF.1080p.10bit.BluRay.x264-GRP'),
    ('Show.S01E01.2019.VFF.1080p.WEB.H264-GRP', {'tmdb_title': 'Show', 'tv_year': 2017},
     'Show.2019.S01E01.VFF.1080p.WEB.H264-GRP'),
    ('Show.S01E01.VFF.Un.Titre.1080p.WEB.H264-GRP', {},
     'Show.S01E01.VFF.1080p.WEB.H264-GRP'),
    ('Blade.Runner.1982.The.Final.Cut.MULTi.VFF.1080p.BluRay.x264-GRP', {},
     'Blade.Runner.1982.The.Final.Cut.MULTi.VFF.1080p.BluRay.x264-GRP'),
])
def test_sans_preuve_rien_ne_change(nom, options, attendu):
    assert normalize(nom, **options) == attendu
