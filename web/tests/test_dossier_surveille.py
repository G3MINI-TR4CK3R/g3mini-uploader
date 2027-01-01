"""Dossier surveillé : mêmes refus au dashboard et dans la CLI, et chemin partagé Transmission.

Rien n'est lancé pour de vrai : pas de watcher, pas de tracker, pas de client torrent.
La CLI est importée dans un Python à part, sur une configuration temporaire.
"""
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RACINE / "web"))

import core.watcher as watcher  # noqa: E402
from core.conf import _module_cli  # noqa: E402

dossiers = _module_cli("dossiers")


@pytest.fixture
def arbre(tmp_path):
    for nom in ("surveille/dedans", "fini", "source/sous", "autour/surveille"):
        (tmp_path / nom).mkdir(parents=True)
    (tmp_path / "lien").symlink_to(tmp_path / "surveille", target_is_directory=True)
    (tmp_path / "fichier").write_text("x")
    return tmp_path


# (surveillé, destination, code) ; « / » en tête : sous le dossier temporaire
CAS = [
    ("/surveille", "/fini", ""),
    ("/lien", "/fini", ""),
    ("", "/fini", "watcher_path_not_configured"),
    ("no_path", "/fini", "watcher_path_not_configured"),
    ("surveille", "/fini", "watcher_path_not_configured"),
    ("/absent", "/fini", "watcher_path_missing"),
    ("/fichier", "/fini", "watcher_path_missing"),
    ("/surveille", None, "destination_not_configured"),
    ("/surveille", "no_path", "destination_not_configured"),
    ("/surveille", "fini", "destination_not_configured"),
    ("/surveille", "/absent", "destination_missing"),
    ("/surveille", "/surveille", "destination_same"),
    ("/surveille", "/surveille/", "destination_same"),
    ("/surveille", "/lien", "destination_same"),
    ("/surveille", "/surveille/dedans", "destination_inside_watcher"),
    ("/surveille", "/lien/dedans", "destination_inside_watcher"),
    ("/autour/surveille", "/autour", "watcher_inside_destination"),
]


def _chemin(racine: Path, valeur):
    return str(racine) + valeur if valeur and valeur.startswith("/") else valeur


@pytest.mark.parametrize("surveille, destination, code", CAS)
def test_controle_des_dossiers(arbre, monkeypatch, surveille, destination, code):
    monkeypatch.chdir(arbre)    # un chemin relatif reste refusé même s'il existe
    assert dossiers.refus_watcher(_chemin(arbre, surveille), _chemin(arbre, destination)) == code


# ── Dashboard ────────────────────────────────────────────────────────────────

@pytest.fixture
def service(monkeypatch):
    """Un WatcherService dont la commande est notée au lieu d'être lancée."""
    reglages = {"prefs": {}, "web": {}, "commandes": []}
    monkeypatch.setattr(watcher, "load_unit3dbot", lambda: {"USER_PREFERENCES": reglages["prefs"]})
    monkeypatch.setattr(watcher, "load_web_config", lambda: reglages["web"], raising=False)
    monkeypatch.setattr(watcher.socketio, "emit", lambda *a, **k: None)
    s = watcher.WatcherService()
    monkeypatch.setattr(s, "_schedule_refresh", lambda: None)

    class Fil:
        def __init__(self, *, args, **_):
            self.args = args

        def start(self):
            reglages["commandes"].append(self.args[0])

    monkeypatch.setattr(watcher.threading, "Thread", Fil)
    return s, reglages


def _regler(reglages, arbre, surveille="/surveille", destination="/fini", source="", auto=False):
    reglages["prefs"] = {"WATCHER_PATH": _chemin(arbre, surveille),
                         "WATCHER_DESTINATION_PATH": _chemin(arbre, destination)}
    reglages["web"] = {"source_folder": _chemin(arbre, source), "auto_upload": {"enabled": auto}}


@pytest.mark.parametrize("surveille, destination, code", [c for c in CAS if c[2]])
def test_demarrage_refuse(arbre, monkeypatch, service, surveille, destination, code):
    monkeypatch.chdir(arbre)
    s, reglages = service
    _regler(reglages, arbre, surveille, destination)
    assert s.start() == (False, code)
    assert reglages["commandes"] == []


def test_demarrage_accepte_avec_les_deux_dossiers(arbre, service):
    s, reglages = service
    _regler(reglages, arbre)
    assert s.start() == (True, None)
    assert reglages["commandes"][0][1:] == ["-watcher", str(arbre / "surveille"), str(arbre / "fini")]


def test_no_path_n_est_pas_montre_comme_un_dossier(arbre, service):
    s, reglages = service
    _regler(reglages, arbre, destination="no_path")
    assert s.get_status()["config"]["destination_path"] == ""


@pytest.mark.parametrize("surveille, source", [
    ("/surveille", "/surveille"),
    ("/surveille", "/lien"),
    ("/source/sous", "/source"),
    ("/autour", "/autour/surveille"),
])
def test_recouvrement_avec_la_source(arbre, service, surveille, source):
    s, reglages = service
    _regler(reglages, arbre, surveille, source=source, auto=True)
    assert watcher.recouvrement_source() == "watcher_overlaps_source"
    assert s.start() == (False, "watcher_overlaps_source")
    assert reglages["commandes"] == []
    # Sans envoi automatique, le même réglage reste permis
    _regler(reglages, arbre, surveille, source=source, auto=False)
    assert s.start() == (True, None)


def test_source_separee_ou_non_reglee(arbre, service):
    s, reglages = service
    _regler(reglages, arbre, source="/source", auto=True)
    assert watcher.recouvrement_source() == ""
    assert watcher.recouvrement_source(str(arbre / "surveille")) == "watcher_overlaps_source"
    _regler(reglages, arbre, auto=True)
    assert watcher.recouvrement_source() == ""
    assert s.start() == (True, None)


@pytest.mark.parametrize("destination, source", [
    ("/source", "/source"),
    ("/source/sous", "/source"),
    ("/surveille", "/lien"),            # même dossier par un lien
    ("/lien/dedans", "/surveille"),
])
def test_destination_dans_la_source(arbre, service, destination, source):
    s, reglages = service
    # Le dossier surveillé, à part, ne recouvre rien
    _regler(reglages, arbre, "/autour", destination, source=source, auto=True)
    assert watcher.recouvrement_source() == "destination_inside_source"
    assert s.start() == (False, "destination_inside_source")
    assert reglages["commandes"] == []
    _regler(reglages, arbre, "/autour", destination, source=source, auto=False)
    assert s.start() == (True, None)


def test_source_dans_la_destination_permise(arbre, service):
    s, reglages = service
    _regler(reglages, arbre, destination="/source", source="/source/sous", auto=True)
    assert watcher.recouvrement_source() == ""
    assert s.start() == (True, None)


@pytest.mark.parametrize("destination", [None, "", "no_path", "fini"])
def test_recouvrement_sans_destination_reglee(arbre, service, destination):
    _, reglages = service
    _regler(reglages, arbre, destination=destination, source="/source")
    assert watcher.recouvrement_source() == ""


@pytest.mark.parametrize("sortie, erreur", [
    ("[Watcher] Refusé (watcher_path_missing) : dossier surveillé introuvable", "watcher_path_missing"),
    ("autre panne", "exit_1"),
])
def test_refus_garde_apres_la_fin_de_la_commande(service, monkeypatch, sortie, erreur):
    s, _ = service

    class Commande:     # rien n'est lancé : la sortie est écrite dans le terminal ouvert par _run
        def __init__(self, cmd, stdout, **_):
            os.write(stdout, (sortie + "\n").encode())

        def poll(self):
            return 1

        wait = poll

    monkeypatch.setattr(watcher.subprocess, "Popen", Commande)
    s._run(["unit3dup", "-watcher"])
    assert s.get_status()["error"] == erreur


def test_refus_de_la_cli_repris_par_la_page(service):
    s, _ = service
    s._push_console("[Watcher] Refusé (destination_same) : la destination est le dossier surveillé\n")
    assert s.get_status()["error"] == "destination_same"


def test_messages_dans_les_cinq_langues():
    codes = [*dossiers.REFUS, "watcher_overlaps_source", "destination_inside_source", "already_running"]
    langues = sorted((RACINE / "web" / "static" / "locales").glob("*.json"))
    assert len(langues) == 5
    for langue in langues:
        textes = json.loads(langue.read_text(encoding="utf-8"))
        assert [c for c in codes if not textes.get(f"config.watcher.error.{c}")] == [], langue.name


# ── CLI (Python à part, configuration temporaire) ────────────────────────────

def _python(tmp_path: Path, code: str, *args):
    env = {**os.environ, "UNIT3DUP_CONFIG_ROOT": str(tmp_path / "config"), "PYTHONPATH": str(RACINE)}
    fait = subprocess.run([sys.executable, "-c", textwrap.dedent(code), *args], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert fait.returncode == 0, fait.stdout + fait.stderr
    return json.loads(fait.stdout.strip().splitlines()[-1])


# Faux envoi, faux tracker, faux client ; la boucle s'arrête à la fin du premier cycle
_FAUSSE_CLI = """
    import json, sys
    from unit3dup import bot, pvtTracker
    import unit3dup.__main__ as principal
    bot.stabilite.ATTENTE = 0       # voir test_fichiers_stables

    envois, cycles, dossiers = [], [], []
    refus = bot.refus_watcher
    bot.refus_watcher = lambda surveille, fini: dossiers.append(str(surveille)) or refus(surveille, fini)
    bot.Bot.run = lambda self: envois.append(self.path) or False
    def fin(self, jusqu_a):
        cycles.append(dossiers[-1])
        raise KeyboardInterrupt
    bot.Bot._attendre = fin

    class Faux:
        def __init__(self, *a, **k): pass
        def get_alive(self, **k): return True
        def connect(self): return True
    pvtTracker.Unit3d = Faux
    principal.QbittorrentClient = Faux

    sys.argv = ["unit3dup", "-watcher", *sys.argv[1:]]
    code = principal.main()
    print()
    print(json.dumps({"code": code or 0, "envois": envois, "cycles": cycles}))
"""


@pytest.mark.parametrize("destination", ["/surveille", "/surveille/dedans", "/lien", "no_path", "/absent"])
def test_cli_refuse_avant_tout_envoi(arbre, destination):
    (arbre / "surveille" / "Film.2020.mkv").write_text("x")
    r = _python(arbre, _FAUSSE_CLI, str(arbre / "surveille"), _chemin(arbre, destination))
    assert r == {"code": 1, "envois": [], "cycles": []}
    assert sorted(p.name for p in (arbre / "surveille").iterdir()) == ["Film.2020.mkv", "dedans"]
    assert not (arbre / "no_path").exists() and not (arbre / "absent").exists()


def test_cli_accepte_deux_dossiers_separes(arbre):
    (arbre / "surveille" / "Film.2020.mkv").write_text("x")
    r = _python(arbre, _FAUSSE_CLI, str(arbre / "surveille"), str(arbre / "fini"))
    assert r["code"] == 0 and r["cycles"] == [str(arbre / "surveille")]
    assert str(arbre / "surveille" / "Film.2020.mkv") in r["envois"]


def test_service_docker_sans_argument_ni_reglage(tmp_path):
    """``unit3dup -watcher`` seul : les deux dossiers par défaut de la configuration."""
    r = _python(tmp_path, _FAUSSE_CLI)
    assert r == {"code": 0, "envois": [], "cycles": [str(tmp_path / "config" / "watcher_path")]}


# ── Fichiers seuls à la racine ───────────────────────────────────────────────

# Trois passages ; « REFUSEE » n'est pas mise en ligne, « COPIE » grossit sans arrêt
_PASSAGES = """
    import argparse, json, sys
    from pathlib import Path
    from types import SimpleNamespace
    from common.resultat import Resultat
    from unit3dup import bot

    bot.stabilite.ATTENTE = 0
    racine, fini = map(Path, sys.argv[1:])
    envois, tours = [], []

    def run(self):
        nom = Path(self.path).name
        envois.append(nom)
        if "REFUSEE" in nom:
            return False
        self.resultats = [SimpleNamespace(resultat=Resultat.EN_SEED, voulu=False, info_hash="")]
        return True

    lire = bot.stabilite.lire
    bot.stabilite.lire = lambda c: (None, bot.stabilite.COPIE) if "COPIE" in c else lire(c)

    def fin(jusqu_a):
        tours.append(1)
        if len(tours) == 3:
            raise KeyboardInterrupt

    bot.Bot.run, bot.Bot._attendre = run, staticmethod(fin)
    bot.Bot._telechargements_incomplets = staticmethod(set)
    bot.Bot._saison_retenue = staticmethod(lambda chemin: None)
    dit = []
    bot.custom_console.print = lambda texte, **k: dit.append(str(texte))
    bot.Bot(path=str(racine), cli=argparse.Namespace(), trackers_name_list=[]).watcher(0, str(racine), str(fini))
    print()
    print(json.dumps({"envois": envois, "laisses": [l for l in dit if "Laissé sur place" in l]}))
"""


@pytest.mark.parametrize("noms, envois", [
    (["Film.2020.mkv", "Film.2020.nfo"], ["Film.2020.mkv"]),
    (["Film.2020.nfo"], []),
    (["Film.2020.jpg"], []),
    (["Film.2020.COPIE.mkv", "Film.2020.COPIE.nfo"], []),
    (["Film.2020.REFUSEE.mkv", "Film.2020.REFUSEE.nfo"], ["Film.2020.REFUSEE.mkv"] * 3),
    (["Film.2020/Film.2020.mkv", "Film.2020/Film.2020.nfo"], ["Film.2020"]),
    (["Film.2020.fr.srt", "liste.txt", "affiche.PNG", "Film.2020.sfv", "sans_extension", "Sous-titres.zip"], []),
    (["Livre.pdf", "Roman.EPUB", "Jeu.2020.PC-CODEX.rar", "Jeu.LIN-GOG.sh", "Mon.Jeu.PS5.zip"],
     ["Jeu.2020.PC-CODEX.rar", "Jeu.LIN-GOG.sh", "Livre.pdf", "Mon.Jeu.PS5.zip", "Roman.EPUB"]),
    (["Jeu.2020-CODEX.iso"], []),       # sans plateforme, il serait envoyé comme un film
])
def test_rien_de_ce_qui_accompagne_une_release_ne_part_seul(tmp_path, noms, envois):
    racine, fini = tmp_path / "surveille", tmp_path / "fini"
    fini.mkdir()
    for nom in noms:
        (racine / nom).parent.mkdir(parents=True, exist_ok=True)
        (racine / nom).write_text(nom)
    r = _python(tmp_path, _PASSAGES, str(racine), str(fini))
    assert r["envois"] == envois

    partis = {e for e in envois if "REFUSEE" not in e}
    restent = {n for n in noms if n.split("/")[0] not in partis}
    assert {p.relative_to(racine).as_posix() for p in racine.rglob("*") if p.is_file()} == restent
    assert all((racine / n).read_text() == n for n in restent)
    # Une ligne par fichier en trois passages, rien pour une vidéo
    assert sorted(l.split("-> ")[1] for l in r["laisses"]) == sorted(
        str(racine / n) for n in restent if not n.endswith(".mkv"))


# ── Transmission ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("transmission, qbit, attendu", [
    ("/partage/transmission", "/partage/qbit", "/partage/transmission"),
    ("/partage/transmission", None, "/partage/transmission"),
    (None, "/partage/qbit", "/partage/qbit"),     # contournement des utilisateurs
    (None, None, "/medias"),
])
def test_chemin_partage_transmission(tmp_path, transmission, qbit, attendu):
    (tmp_path / "a.torrent").write_bytes(b"x")
    r = _python(tmp_path, """
        import json, sys, types
        from common import torrent_clients as tc

        transmission, qbit = json.loads(sys.argv[1])
        tc.config_settings.torrent_client_config.SHARED_TRASM_PATH = transmission
        tc.config_settings.torrent_client_config.SHARED_QBIT_PATH = qbit
        recu = []
        client = tc.TransmissionClient()
        client.client = types.SimpleNamespace(add_torrent=lambda **k: recu.append(k["download_dir"]))
        client.send_to_client("", None, types.SimpleNamespace(torrent_path="/medias/Film.mkv"), "a.torrent")
        print()
        print(json.dumps(recu))
    """, json.dumps([transmission, qbit]))
    assert r == [attendu]
