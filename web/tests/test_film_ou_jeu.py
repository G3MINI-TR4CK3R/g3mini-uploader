# -*- coding: utf-8 -*-
"""Une vidéo dont le nom contient un mot de jeu (« PC », « Steam », équipe « HIVE ») reste une vidéo."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(1, str(Path(__file__).resolve().parents[2]))

import faux_services as banc  # noqa: E402

FIN = "2020.VFF.1080p.WEB.H264"
MOTS = ["IOS", "LIN", "MACOS", "NINTENDO", "OCULUS", "PC", "PS4", "PS5", "PSN", "PSVR", "STEAM",
        "STEAMVR", "XBX", "XONE", "NSW"]

# nom → (fichiers d'un dossier {chemin: octets}, ou None pour un fichier, catégorie attendue)
CAS = {
    # Mot de plateforme dans un titre
    **{f"{mot.title()}.Man.{FIN}-GRP.mkv": (None, "movie") for mot in MOTS},
    **{f"{mot}.Man.S01E02.{FIN}-GRP.mkv": (None, "tv") for mot in MOTS},
    **{f"{mot}.Man.{FIN}-GRP": ({"film.mkv": 90, "film.nfo": 9, "Sample/sample.mkv": 9}, "movie") for mot in MOTS},
    # Équipe de jeux à la fin d'un dossier vidéo
    f"Film.{FIN}-HIVE": ({"film.mkv": 90}, "movie"),
    f"Serie.S01.{FIN}-TURBO": ({"e1.mkv": 90, "e2.mkv": 90, "Subs/a.srt": 9}, "tv"),
    "Film.2020.COMPLETE.BLURAY-HIVE": ({"BDMV/STREAM/1.m2ts": 90, "BDMV/index.bdmv": 9}, "movie"),
    # Un vrai jeu reste un jeu
    "Jeu.PC-CODEX": ({"setup.exe": 90}, "game"),
    "Jeu.Deluxe-RUNE": ({"rune-jeu.iso": 90, "jeu.nfo": 9}, "game"),
    "Jeu.PC-GOG": ({"setup.exe": 9, "videos/intro.mp4": 900}, "game"),   # scènes plus grosses que le reste
    "Jeu.PSN-DUPLEX": ({"PS3_GAME/USRDIR/EBOOT.BIN": 9, "PS3_GAME/USRDIR/intro.m2ts": 90}, "game"),
    "Jeu.MacOS-GRP": ({"Jeu.app/Contents/MacOS/Jeu": 9, "Jeu.app/Contents/intro.mp4": 90}, "game"),
    "Jeu.Lin-GRP": ({"start.sh": 9, "intro.webm": 90}, "game"),
    "Jeu.Lin-AUTRE": ({"jeu.x86_64": 9, "intro.webm": 90}, "game"),
    "Jeu.Steam-GRP": ({"bin/moteur.dll": 9, "intro.mp4": 90}, "game"),
    "Jeu.PS4-DUPLEX": ({"jeu.pkg": 90, "trailer.mp4": 9}, "game"),
    "Jeu.NSW-GRP": ({"jeu.data": 90, "intro.mp4": 9}, "game"),
    "Jeu.PC-RUNE": ({"rune-jeu.rar": 90, "rune-jeu.r00": 90}, "game"),
    "Jeu.PC-VIDE": ({"Redist/vide.txt": 0}, "game"),
    "Jeu.PC-CODEX.iso": (None, "game"),
    "Jeu.NSW-GRP.nsp": (None, "game"),
}
_LIRE = """
import json, sys
from unit3dup.media import Media
base, noms = json.load(sys.stdin)
print("@@" + json.dumps({n: [Media(base, n).category, Media(base + "/" + n, "").category] for n in noms}))
"""


@pytest.fixture(scope="module")
def categories(tmp_path_factory):
    """Un seul sous-processus : importer la CLI fige l'emplacement de sa configuration."""
    base = tmp_path_factory.mktemp("medias")
    for nom, (fichiers, _) in CAS.items():
        for chemin, taille in (fichiers or {"": 9}).items():
            f = base / nom / chemin if chemin else base / nom
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"x" * taille)
    racine = Path(__file__).resolve().parents[2]
    env = {**banc.environnement(tmp_path_factory.mktemp("env")), "PYTHONPATH": str(racine)}
    fini = subprocess.run([sys.executable, "-c", _LIRE], capture_output=True, text=True, env=env, cwd=racine,
                          input=json.dumps([str(base), [*CAS, "Absent.PC-CODEX"]]), timeout=60)
    assert fini.returncode == 0, fini.stderr
    return json.loads(fini.stdout.split("@@")[1])


@pytest.mark.parametrize("nom", CAS)
def test_categorie(categories, nom):
    assert set(categories[nom]) == {CAS[nom][1]}


def test_chemin_disparu_le_nom_decide(categories):
    assert set(categories["Absent.PC-CODEX"]) == {"game"}


@pytest.mark.parametrize("option", ["-u", "-watcher"])
def test_le_film_est_envoye_et_en_seed(tmp_path, option):
    run = banc.lancer_cli(tmp_path, ("PC.Man",), option=option)
    assert run.en_seed("PC.Man"), run.proc.stdout
