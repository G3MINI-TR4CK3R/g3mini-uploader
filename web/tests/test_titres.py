"""Titres des doublons (``unit3dup/titres.py``) : même œuvre, doute ou autre œuvre."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from core.saisons import _charger

titres = _charger("titres")
MEME, DOUTE, AUTRE = titres.MEME, titres.DOUTE, titres.AUTRE
_FIN = ".1080p.WEB.H264-AAA"


def _comparer(a, b, genre, fin=_FIN):
    ici, la = titres.lire(a + fin, genre), titres.lire(b + fin, genre)
    verdict = titres.comparer_titres(ici, la)
    assert titres.comparer_titres(la, ici) == verdict, "l'ordre des deux noms change le verdict"
    return verdict


# Le titre seul, passé en film (« .2020 ») et en série (« .S01 »)
PARTOUT = [
    ("Long.Night.Part.1", "Long.Night.Part.2", AUTRE),
    ("Long.Night.Part.One", "Long.Night.Part.1", MEME),
    ("Long.Night.Partie.1", "Long.Night.Pt.I", MEME),
    ("Long.Night.Part1", "Long.Night.Part.1", MEME),
    ("Long.Night.Deuxième.Partie", "Long.Night.Part.Two", MEME),
    ("Long.Night.Part.1", "Long.Night", DOUTE),
    ("Kill.Bill.Vol.1", "Kill.Bill.Vol.2", AUTRE),
    ("Kill.Bill.Volume.1", "Kill.Bill.Vol.1", MEME),
    ("Rocky.II", "Rocky.2", MEME),
    ("Rocky.II", "Rocky.III", AUTRE),
    ("Rocky.V", "Rocky.5", MEME),
    ("Rocky.V", "Rocky.IV", AUTRE),
    ("Saw.X", "Saw.10", MEME),
    ("Malcolm.X", "Malcolm.X", MEME),
    ("Malcolm.X", "Malcolm", AUTRE),
    ("Batman.v.Superman", "Batman.vs.Superman", DOUTE),
    ("The.Chronicles.of.Northern.Valley.II", "The.Chronicles.of.Northern.Valley.III", AUTRE),
    ("The.Chronicles.of.Northern.Valley", "The.Chronicles.of.Northern.Valleys", DOUTE),
    ("Harbor.Office.US", "Harbor.Office.UK", AUTRE),
    ("Harbor.Office.(US)", "Harbor.Office.US", MEME),
    ("Harbor.Office.USA", "Harbor.Office.US", MEME),
    ("Harbor.Office.US", "Harbor.Office", DOUTE),
    ("THE.LAST.OF.US", "The.Last.of.Us", MEME),
    ("THE.LAST.OF.US", "Last.of.Us", "article"),
    ("Us", "US", MEME),
    ("Fast.&.Furious", "Fast.and.Furious", MEME),
    ("Fast.&.Furious", "Fast.Furious", MEME),
    ("Le.Bon.et.la.Brute", "Le.Bon.&.la.Brute", MEME),
    ("E.T", "ET", MEME),
    ("The.Matrix", "Matrix", "article"),
    ("Le.Kid", "The.Kid", DOUTE),
    ("L.Ete.Indien", "L'Été.Indien", MEME),
    ("Cœur", "Coeur", MEME),
    ("Alien³", "Alien.3", MEME),
    ("Spiderman", "Spider-Man", MEME),
    ("Mission.Impossible.Fallout", "Mission-Impossible.-.Fallout", MEME),
    ("Ocean's.Eleven", "Oceans.Eleven", MEME),
    ("Aliens", "Alien", AUTRE),
    ("Dragon.Ball.Z", "Dragon.Ball", AUTRE),
    ("鬼滅の刃", "呪術廻戦", AUTRE),
    ("Stargate.SG-1", "Stargate.SG1", MEME),
    ("9-1-1", "911", MEME),
    ("9-1-1.Lone.Star", "9-1-1", AUTRE),
    ("[REC]", "REC", MEME),
    ("[REC].2", "[REC].3", AUTRE),
    ("[REC].3.Genesis", "REC.3.Genesis", MEME),
    ("[TMDB-123] Long.Night", "Long.Night", MEME),
    # Langues, éditions : hors du titre, sauf si elles sont tout le titre
    ("Long.Night.VF.et.VOSTFR", "Long.Night", MEME),
    ("Long.Night.MULTi", "Long.Night.FRENCH", MEME),
    ("Long.Night.Extended", "Long.Night", MEME),
    ("Long.Night.Version.Longue.REPACK", "Long.Night", MEME),
    ("Long.Night.HYBRID", "Long.Night", MEME),
    ("Lupin.FR", "Lupin", MEME),
    ("Lupin.(FR)", "Lupin", DOUTE),
    ("Final.Cut", "Final.Cut", MEME),
    ("Final.Cut", "The.Final.Cut", "article"),
    ("Final.Cut", "Autre.Film", AUTRE),
    *((f"Long.Night.{tag}", "Long.Night", MEME) for tag in (
        "4K.Remastered", "Special.Edition", "Collector's.Edition", "Ultimate.Edition", "Open.Matte", "Alternative.Cut",
        "The.Final.Cut", "SDR", "HDR10", "DV", "UHD", "10bit", "DUBBED", "SUBBED", "VOST", "VOF", "VFB", "FASTSUB",
        "Fansub", "MULTI.SUBS", "READNFO", "DDP5.1", "AMZN")),
    # Un tag, ou un mot du titre : à l'utilisateur de voir
    *((f"Long.Night.{tag}", "Long.Night", DOUTE) for tag in (
        "LiMiTED", "Limited", "Redux", "DUAL", "GERMAN", "ENGLISH", "iTALiAN", "SPANiSH", "JAPANESE", "KOREAN",
        "EXTENDED.GERMAN", "GERMAN.DUBBED")),
    ("Johnny.English", "Johnny.English.Reborn", AUTRE),
    ("The.Good.German", "The.Good.Doctor", AUTRE),
    ("Special.Edition", "Special.Edition", MEME),
    ("Limited", "Autre", AUTRE),
    # Pays
    ("MasterChef.Australia", "MasterChef.AU", MEME),
    ("Big.Brother.Canada", "Big.Brother.(CA)", MEME),
    ("The.Bridge.SE", "The.Bridge", DOUTE),
    ("Gran.Hermano.ES", "Gran.Hermano", DOUTE),
    ("Drag.Race.France", "Drag.Race.FR", DOUTE),
    ("MasterChef.Australia", "MasterChef.US", AUTRE),
    ("Made.in.France", "MADE.IN.FRANCE", MEME),
    ("GET.IT", "Get.It", MEME),
    ("Australia", "Australia", MEME),
    # Numéros à des places différentes, ou suivis d'autres mots
    ("Mission.Impossible.7.Dead.Reckoning", "Mission.Impossible.Dead.Reckoning.Part.One", DOUTE),
    ("Twilight.4.Breaking.Dawn", "Twilight.Breaking.Dawn.Part.1", DOUTE),
    ("Twilight.5.Breaking.Dawn", "Twilight.Breaking.Dawn.Part.2", DOUTE),
    ("Harry.Potter.7.et.les.Reliques.de.la.Mort", "Harry.Potter.et.les.Reliques.de.la.Mort.Partie.1", DOUTE),
    ("Harry.Potter.7.Partie.1", "Harry.Potter.7.Partie.2", AUTRE),
    ("Avengers.3.Infinity.War", "Avengers.Infinity.War", DOUTE),
    ("Avengers.3.Infinity.War", "Avengers.4.Infinity.War", AUTRE),
    ("Evangelion.1.0.You.Are.Not.Alone", "Evangelion.1.11.You.Are.Not.Alone", DOUTE),
    ("Evangelion.2.0", "Evangelion.2.22", DOUTE),
    ("Evangelion.2.0", "Evangelion.3.0", AUTRE),
    # Mots de titre qui ressemblent à des tags
    ("Charlotte's.Web", "Charlottes.Web", MEME),
    ("Charlotte's.Web", "Charlotte", AUTRE),
    ("Johnny.English", "JOHNNY.ENGLISH", MEME),
    ("Uncut.Gems", "Gems", AUTRE),
    ("Premier.Contact", "Contact", AUTRE),
    ("My.Pal.Gus", "My", AUTRE),
]


@pytest.mark.parametrize("a, b, attendu", PARTOUT)
@pytest.mark.parametrize("genre, suite", [("film", ".2020"), ("serie", ".S01"), ("serie", ".2020.S01E02")])
def test_film_et_serie(a, b, attendu, genre, suite):
    if attendu == "article":        # d'un seul côté : il faut la même année
        attendu = MEME if "2020" in suite else DOUTE
    assert _comparer(a + suite, b + suite, genre) == attendu


@pytest.mark.parametrize("genre, a, b, attendu", [
    # Années
    ("film", "Film.2019", "Film.2020", AUTRE),
    ("film", "Film", "Film.2020", MEME),
    ("serie", "Serie.2005.S01", "Serie.2023.S01", AUTRE),
    ("serie", "Serie.2005.S01", "Serie.S01", MEME),
    ("film", "Blade.Runner.2049", "Blade.Runner.2049.2017", DOUTE),
    ("film", "Blade.Runner.2049.2017", "Blade.Runner.2017", DOUTE),
    ("film", "1917", "1917.2019", MEME),
    ("serie", "1923.S01", "1883.S01", AUTRE),
    ("serie", "24.S01", "24.S01", MEME),
    ("film", "Death.Race.2000.1975", "Death.Race.1975", DOUTE),
    ("film", "Film.MULTi.2020", "Film.2020.MULTi", MEME),
    ("film", "Le.Film.Multi.AAC.VOSTFR.2020", "Le.Film.2020.MULTi", MEME),
    # Un numéro d'un seul côté : l'année tranche
    ("film", "Long.Night.2", "Long.Night", AUTRE),
    ("film", "Long.Night.2.2020", "Long.Night.2020", DOUTE),
    ("film", "Long.Night.2.2020", "Long.Night", AUTRE),
    ("serie", "Long.Night.2.S01", "Long.Night.S01", AUTRE),
    ("film", "Harry.Potter.7.Partie.1.2010", "Harry.Potter.7.2010", DOUTE),
    ("film", "Harry.Potter.7.Partie.2.2011", "Harry.Potter.8.2011", DOUTE),
    # Le premier mot n'est pas un numéro
    ("film", "300.2006", "300.2006", MEME),
    ("serie", "The.100.S01", "The.100.S01", MEME),
    ("serie", "The.4400.S01", "4400.S01", DOUTE),
    # Pays après l'année
    ("serie", "The.Office.2005.US.S01", "The.Office.US.2005.S01", MEME),
    ("serie", "The.Office.2005.US.S01", "The.Office.2005.UK.S01", AUTRE),
    ("serie", "The.Office.2005.US.S01", "The.Office.S01", DOUTE),
    # Le numéro de la saison répété dans le titre
    ("serie", "Long.Night.4.S04", "Long.Night.S04", DOUTE),
    ("serie", "Long.Night.4.Saison.4", "Long.Night.S04E01", DOUTE),
    # Marques de série
    ("serie", "Serie.Saison.1", "Serie.S01", MEME),
    ("serie", "Serie.1x02", "Serie.S01E02", MEME),
    ("serie", "Serie.L.INTÉGRALE", "Serie.INTEGRALE", MEME),
    ("serie", "Saison.1", "Serie.S01", DOUTE),
    ("film", "Open.Season.3.2010", "Open.Season.2.2010", AUTRE),
    ("serie", "Serie.2024.01.15", "Serie.2017.S01E01", MEME),       # une date d'épisode n'est pas l'année
    ("serie", "Saga.Episode.4", "Saga.S01E04", MEME),
    ("film", "", "Film.2020", DOUTE),
    ("film", "Film.2020", "Film.S03E02", MEME),     # film ou série : jugé par comparaison.py
    # Anime : le numéro d'épisode n'est pas dans le titre
    ("serie", "[Team] Frieren - 05 VOSTFR", "Frieren.S01E05.VOSTFR", MEME),
    ("serie", "One.Piece.1085.VOSTFR", "One.Piece.1086.VOSTFR", MEME),
    ("serie", "Naruto - 028 - Le Titre VOSTFR", "Naruto.S01E28", MEME),
])
def test_cas_particuliers(genre, a, b, attendu):
    assert _comparer(a, b, genre) == attendu


# Paires de la relecture. « * » : reconnues avant ce module, elles doivent le rester
REVUE = """
John.Wick.Chapter.4.2023|John.Wick.4.2023|meme
John.Wick.Chapter.4.2023|John.Wick.4|meme
The.Godfather.Part.II.1974|The.Godfather.II.1974|meme
Guardians.of.the.Galaxy.Vol.3.2023|Guardians.of.the.Galaxy.3|meme
John.Wick.Chapter.3.Parabellum.2019|John.Wick.3.Parabellum.2019|meme
Mission.Impossible.5.Rogue.Nation.2015|Mission.Impossible.Rogue.Nation.2015|doute|*
Star.Wars.Episode.IV.Un.Nouvel.Espoir.1977|Star.Wars.Episode.4.Un.Nouvel.Espoir.1977|meme
Rambo.II.La.Mission.1985|Rambo.2.La.Mission.1985|meme
Harry.Potter.7.Partie.1.2010|Harry.Potter.7.Partie.2.2010|autre
THE.LAST.OF.US.S01|The.Last.of.Us.S01|meme|*
Lupin.FR.S01|Lupin.S01|meme|*
The.Missing.S01|Missing.S01|doute
The.Missing.2014.S01|Missing.2012.S01|autre
[REC].2007|REC.2007|meme
[REC].3.2012|[REC].3.Genesis.2012|autre
[REC].2.2009|[REC].2.2009|meme|*
Akira.1988.Remastered.2019|Akira.1988|meme
Film.Extended.2020|Film.2020.Extended|meme|*
Film.Version.Longue.2020|Film.2020|meme
Film.VFF.2020|Film.2020|meme|*
Blade.Runner.2049|Blade.Runner.2049.2017|doute
Wonder.Woman.1984|Wonder.Woman.1984.2020|doute
1917|1917.2019|meme
2001.L.Odyssee.de.l.Espace|2001.L.Odyssee.de.l.Espace.1968|meme
Stargate.SG-1.S01|Stargate.SG1.S01|meme|*
9-1-1.S01|911.S01|meme
L.A.Confidential.1997|LA.Confidential.1997|meme|*
Serie.S02.2021|Serie.2019.S02|meme|*
Serie.2019.S02.2021|Serie.2019.S02|meme
One.Piece.1085.VOSTFR|One.Piece.E1085.VOSTFR|meme|*
One.Piece.1085.VOSTFR|One.Piece.1086.VOSTFR|meme|*
[Team] Frieren - 05 VOSTFR|Frieren.S01E05.VOSTFR|meme|*
Dragon.Ball.Z.S01|Dragon.Ball.S01|autre
鬼滅の刃.2020|呪術廻戦.2020|autre
Saw.X.2023|Saw.10.2023|meme
Fast.X.2023|Fast.and.Furious.10.2023|autre
Kaamelott.Premier.Volet.2021|Kaamelott.2021|doute
Dune.Premiere.Partie.2021|Dune.2021|doute
Dune.Part.Two.2024|Dune.2.2024|meme
Avatar.2.La.Voie.de.l.Eau.2022|Avatar.La.Voie.de.l.Eau.2022|doute|*
Ocean.s.Eleven.2001|Oceans.Eleven.2001|meme|*
Seven.Sisters.2017|What.Happened.to.Monday.2017|autre
Film.1080p.x|Film.2020|meme
Kill.Bill.Vol.1.2003|Kill.Bill.Vol.2.2004|autre
Le.Film.2020|Film.2020|meme
""".strip().splitlines()


@pytest.mark.parametrize("ligne", REVUE)
def test_paires_de_la_relecture(ligne):
    a, b, attendu, *reconnue = ligne.split("|")
    serie = any(m in ligne for m in (".S0", "One.Piece", "Frieren"))
    assert not (reconnue and attendu == AUTRE)
    assert _comparer(a, b, "serie" if serie else "film") == attendu


@pytest.mark.parametrize("genre, a, b, attendu", [
    ("film", "Kill.Bill.Vol.1.2003", "Kill.Bill.Vol.2.2003", True),
    ("film", "Harry.Potter.7.Partie.1", "Harry.Potter.7.Partie.2", True),
    ("serie", "Serie.Part.1.S01", "Serie.Part.2.S01", True),
    ("film", "Rocky.II", "Rocky.2", False),
    ("film", "Battante", "Overcomer", False),               # traduction : mots non comparés
    ("film", "Long.Night.2", "Long.Night", False),          # écrit d'un seul côté
    ("film", "Harry.Potter.7.Partie.2", "Harry.Potter.8", False),
    ("film", "Blade.Runner.2049.2017", "Blade.Runner.2.2017", False),
    ("serie", "9-1-1.S01", "911.S01", False),
    ("film", "Mission.Impossible.7.Dead.Reckoning.2023", "Mission.Impossible.Dead.Reckoning.Part.One.2023", False),
    ("film", "Twilight.4.Breaking.Dawn.2011", "Twilight.Breaking.Dawn.Part.1.2011", False),
    ("film", "Harry.Potter.7.et.les.Reliques.de.la.Mort", "Harry.Potter.et.les.Reliques.de.la.Mort.Partie.1", False),
    ("film", "Evangelion.1.0.2007", "Evangelion.1.11.2007", False),
    ("film", "Evangelion.1.0", "Evangelion.2.0", True),
])
def test_meme_numero_tmdb(genre, a, b, attendu):
    ici, la = titres.lire(a + _FIN, genre), titres.lire(b + _FIN, genre)
    assert titres.numeros_opposes(ici, la) is titres.numeros_opposes(la, ici) is attendu


@pytest.mark.parametrize("genre, nom, attendu", [
    ("film", "The.Matrix.1999", ("matrix", "the matrix")),
    ("film", "Fast.&.Furious.2009", ("fast furious", "fast & furious")),
    ("film", "L'Été.Indien.2020", ("ete indien", "l été indien")),
    ("film", "Cœur.2020", ("coeur", "cœur")),
    ("film", "Rambo.II.La.Mission.1985", ("rambo la mission", "rambo ii la mission")),
    ("film", "Kill.Bill.Vol.1.2003", ("kill bill", "kill bill vol 1")),
    ("film", "Saw.II.2005", ("saw ii",)),                   # trop court sans son numéro
    ("film", "Film", ("film",)),                            # plus jamais « film p »
    ("film", "Us.2019", ("us",)),
    ("film", "Amélie.2001", ("amelie", "amélie")),
    ("film", "[Team] Ame\u0301lie.2001", ("amelie", "ame\u0301lie")),
    ("film", "1917.2019", ("1917",)),
    ("serie", "Harbor.Office.US.S01", ("harbor office",)),
    ("serie", "The.100.S01", ("100", "the 100")),
    ("serie", "9-1-1.S01", ("9 1 1",)),
    ("serie", "Serie.VF.et.VOSTFR.S01", ("serie",)),
    ("serie", "Saison.1", ()),
    ("film", "Long.Night.GERMAN.2020", ("long night", "long night german")),
])
def test_mots_cherches(genre, nom, attendu):
    trouves = titres.mots_cherches(titres.lire(nom + _FIN, genre))
    assert tuple(mots.lower() for mots in trouves) == attendu


def test_nom_sur_le_disque_complete_le_nom_d_envoi():
    def lire(nom):
        return titres.lire(nom + _FIN, "film")

    complet = titres.completer(lire("Long.Night.2021"), lire("Long.Night.Part1.2021"))
    assert titres.comparer_titres(complet, lire("Long.Night.Part.2.2021")) == AUTRE
    assert titres.comparer_titres(complet, lire("Long.Night.Part.1.2021")) == MEME
    pays = titres.completer(lire("Harbor.Office.2.2021"), lire("Harbor.Office.US.2021"))
    assert (pays.pays, pays.nombres) == ("US", (2,))
    pays = titres.completer(lire("Harbor.Office.2021"), lire("Harbor.Office.US.2021"))
    assert titres.comparer_titres(pays, lire("Harbor.Office.UK.2021")) == AUTRE
    assert titres.comparer_titres(pays, lire("Harbor.Office.(US).2021")) == MEME
    # Le nom d'envoi l'emporte ; un autre titre sur le disque ne change rien
    choisi = lire("Long.Night.Part.2.2021")
    assert titres.completer(choisi, lire("Long.Night.Part.1.2021")) == choisi
    assert titres.completer(choisi, lire("Nuit.Longue.Part.1.2021")) == choisi


def test_panne_de_guessit():
    def panne(_nom):
        raise ValueError

    assert titres.lire("One.Piece.1085.VOSTFR", "serie", panne).nombres == (1085,)


def test_nom_tres_long():
    assert titres.lire("Long.Night." + "-" * 100_000 + "a", "film").mots == "long night"
