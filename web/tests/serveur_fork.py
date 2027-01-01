# -*- coding: utf-8 -*-
"""Lance les scripts des bancs sans réimporter les bibliothèques à chaque fois.

Un serveur importe les bibliothèques tierces, puis se dédouble (``fork``) par
script : comme ``python script args``, dans un processus neuf pour le code du
dépôt, qui n'est importé que par le fils. Une requête à la fois.
"""
import atexit
import json
import os
import runpy
import subprocess
import sys
import tempfile
import threading
import traceback
from pathlib import Path

_BIBLIOTHEQUES = (
    "bencode2", "diskcache", "flask", "flask_socketio", "guessit", "httpx", "imdb", "PIL.Image",
    "pydantic", "pymediainfo", "qbittorrentapi", "requests", "rich.console", "rich.table",
    "rtorrent_rpc", "thefuzz.fuzz", "torf", "tqdm", "transmission_rpc", "werkzeug.security",
)
_serveur = None


def lancer(arguments, *, env, cwd, saisie="", delai=60):
    """Comme ``subprocess.run([python, *arguments], capture_output=True, text=True)``.

    ``saisie=None`` : entrée standard vide. Au-delà de ``delai`` secondes, le
    script est tué et ``subprocess.TimeoutExpired`` est levée.
    """
    global _serveur
    if _serveur is None or _serveur.poll() is not None:
        _serveur = subprocess.Popen([sys.executable, __file__], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, text=True, env=env)
    with tempfile.TemporaryDirectory(prefix="banc-fork-") as dossier:
        entree, sortie, erreurs = (Path(dossier) / nom for nom in ("0", "1", "2"))
        entree.write_text(saisie or "", encoding="utf-8")
        _serveur.stdin.write(json.dumps({
            "arguments": [str(a) for a in arguments], "env": env, "cwd": str(cwd),
            "dossier": dossier, "delai": delai,
        }) + "\n")
        _serveur.stdin.flush()
        code = int(_serveur.stdout.readline())
        if code == -14:  # SIGALRM
            raise subprocess.TimeoutExpired(arguments, delai)
        return subprocess.CompletedProcess(
            arguments, code, sortie.read_text(errors="replace"), erreurs.read_text(errors="replace"))


def _executer(demande) -> None:
    """Dans le fils : reproduit le démarrage et la fin d'un interpréteur."""
    import signal

    code = 1
    try:
        signal.alarm(demande["delai"])
        for fd, nom in enumerate(("0", "1", "2")):
            ouvert = os.open(os.path.join(demande["dossier"], nom),
                             os.O_RDONLY if fd == 0 else os.O_WRONLY | os.O_CREAT, 0o600)
            os.dup2(ouvert, fd)
            os.close(ouvert)
        sys.stdin = open(0, closefd=False)
        sys.stdout = open(1, "w", closefd=False)
        sys.stderr = open(2, "w", errors="backslashreplace", closefd=False)
        os.environ.clear()
        os.environ.update(demande["env"])
        tempfile.tempdir = None
        os.chdir(demande["cwd"])
        script, *arguments = demande["arguments"]
        sys.argv = [script, *arguments]
        sys.path[0] = os.path.dirname(script)
        try:
            runpy.run_path(script, run_name="__main__")
            code = 0
        except SystemExit as exc:
            if exc.code is None or isinstance(exc.code, int):
                code = exc.code or 0
            else:
                print(exc.code, file=sys.stderr)
        except BaseException:
            traceback.print_exc()
        threading._shutdown()  # attend les fils non démons
        atexit._run_exitfuncs()
    finally:
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        finally:
            os._exit(code)


def _servir() -> None:
    import importlib

    for nom in _BIBLIOTHEQUES:
        try:
            importlib.import_module(nom)
        except ImportError:
            pass  # le script le signalera lui-même
    for ligne in sys.stdin:
        demande = json.loads(ligne)
        fils = os.fork()
        if not fils:
            atexit._clear()
            _executer(demande)
        print(os.waitstatus_to_exitcode(os.waitpid(fils, 0)[1]), flush=True)


if __name__ == "__main__":
    _servir()
