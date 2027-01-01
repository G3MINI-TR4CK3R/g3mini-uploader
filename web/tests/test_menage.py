# -*- coding: utf-8 -*-
"""Rien de retiré n'est encore demandé : imports, dépendances, options de la ligne de commande."""
import ast
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

RACINE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RACINE))

# Nom à importer quand il diffère du nom du paquet
_IMPORTS = {"pillow": "PIL", "qbittorrent-api": "qbittorrentapi", "transmission-rpc": "transmission_rpc",
            "cinemagoer": "imdb", "rtorrent-rpc": "rtorrent_rpc"}


def _importes():
    for dossier in ("common", "moteur", "unit3dup", "view", "web/core", "web/routes"):
        for fichier in (RACINE / dossier).rglob("*.py"):
            for n in ast.walk(ast.parse(fichier.read_text("utf-8"))):
                if isinstance(n, ast.Import):
                    yield from ((fichier, a.name) for a in n.names)
                elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
                    yield fichier, n.module


def test_chaque_module_du_projet_importe_existe():
    absents = {f"{f.relative_to(RACINE)} : {m}" for f, m in _importes()
               if m.split(".")[0] in ("common", "moteur", "unit3dup", "view")
               and not (RACINE / m.replace(".", "/")).is_dir()
               and not (RACINE / (m.replace(".", "/") + ".py")).is_file()}
    assert absents == set()


def test_chaque_dependance_sert():
    paquets = re.findall(r"^([A-Za-z0-9_-]+)", (RACINE / "requirements.txt").read_text("utf-8"), re.M)
    utilises = {m.split(".")[0] for _, m in _importes()}
    assert [p for p in paquets if _IMPORTS.get(p, p) not in utilises] == []


@pytest.fixture
def lire(monkeypatch):
    from common import command

    monkeypatch.setattr(command, "Load", lambda: SimpleNamespace(load_config=lambda: SimpleNamespace(
        tracker_config=SimpleNamespace(MULTI_TRACKER=["gemini"]))))

    def _lire(*args):
        monkeypatch.setattr(sys, "argv", ["unit3dup", *args])
        return command.CommandLine().args
    return _lire


@pytest.mark.parametrize("args", [
    ["-s", "Film"], ["-dump"], ["-up", "moi"], ["-file", "x"], ["-m", "x"], ["-free", "1"],
])
def test_une_option_retiree_ne_devient_pas_un_envoi(lire, args):
    """« -s » serait devenu l'abréviation de « -scan »."""
    with pytest.raises(SystemExit) as arret:
        lire(*args)
    assert arret.value.code == 2


@pytest.mark.parametrize("args, attribut", [
    (["-u", "/x"], "upload"), (["-f", "/x"], "folder"), (["-scan", "/x"], "scan"),
    (["-verifier", "/x"], "verifier"), (["-remettre", "/x"], "remettre"),
    (["-watcher", "/x", "/y"], "watcher"), (["-u", "/x", "-confirm"], "confirm"),
])
def test_les_options_du_dashboard_restent(lire, args, attribut):
    assert getattr(lire(*args), attribut)
