# -*- coding: utf-8 -*-
"""Lancer et arrêter le moteur, sous Linux et sous Windows, sans pseudo-terminal.

Le moteur a son propre groupe : l'arrêter arrête aussi ce qu'il a lancé (ffmpeg…).
Arrêt en deux temps : son entrée est fermée et il reçoit SIGTERM (Linux), puis, s'il vit
encore, il est tué avec ses enfants. Sous Windows, seule l'entrée fermée le prévient : le
moteur devra la surveiller, sinon il est tué après ``DELAI_ARRET`` ; et s'il sort de
lui-même, c'est à lui d'arrêter ce qu'il a lancé.
"""
import os
import signal
import subprocess
import threading
import time

from moteur.tronc.verrou import Verrou

WINDOWS = os.name == "nt"
DELAI_ARRET = 5.0  # secondes laissées à un arrêt propre


def _options_de_groupe() -> dict:
    if WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


def lancer(commande: list, *, env: "dict | None" = None, cwd=None) -> subprocess.Popen:
    """Le moteur, avec son entrée (réponses) et sa sortie (console, erreurs comprises) en UTF-8."""
    env = {**(os.environ if env is None else env), "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
    return subprocess.Popen(
        [str(c) for c in commande], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        env=env, cwd=cwd, **_options_de_groupe())


def _signaler(pid: int, force: bool) -> bool:
    """Faux s'il n'y a plus personne."""
    if WINDOWS:
        if force:
            try:
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                               timeout=DELAI_ARRET)
            except (OSError, subprocess.SubprocessError):
                pass  # l'appelant vérifie lui-même que le moteur est mort
        return True  # pas d'équivalent fiable de SIGTERM
    signe = signal.SIGKILL if force else signal.SIGTERM
    try:
        if os.getpgid(pid) == pid:
            os.killpg(pid, signe)
        else:
            os.kill(pid, signe)
    except ProcessLookupError:
        return False
    return True


def _enfants_vivants(pid: int) -> bool:
    """Le moteur ``pid`` est mort, mais son groupe vit encore.

    Tant que son groupe vit, le système ne redonne pas ``pid`` : s'il désigne de nouveau
    un processus, c'est un autre programme, et son groupe n'est pas le nôtre.
    """
    if WINDOWS:
        return False
    try:
        os.kill(pid, 0)
        return False
    except ProcessLookupError:
        pass
    except OSError:
        return False
    try:
        os.killpg(pid, 0)
    except OSError:
        return False
    return True


def _tuer_enfants(pid: int) -> None:
    if _enfants_vivants(pid):
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass


def _fermer_entree(proc: subprocess.Popen) -> None:
    """Dans un autre fil : fermer attend la fin d'une écriture en cours, qui peut ne jamais finir."""
    def fermer():
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass
    fil = threading.Thread(target=fermer, daemon=True)
    fil.start()
    fil.join(0.2)


def arreter(proc: subprocess.Popen, delai: float = DELAI_ARRET) -> "int | None":
    """Arrête le moteur et ses enfants ; rend son code de sortie. Attend ``delai`` au plus
    avant de tuer, puis autant après. ``None`` : il vit encore, ne rien relancer."""
    if proc.poll() is None:
        _fermer_entree(proc)
        _signaler(proc.pid, force=False)
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        if proc.poll() is not None and not _enfants_vivants(proc.pid):
            return proc.returncode
        time.sleep(0.05)
    if proc.poll() is None:
        _signaler(proc.pid, force=True)
    else:
        _tuer_enfants(proc.pid)
    try:
        return proc.wait(timeout=max(delai, 1))
    except subprocess.TimeoutExpired:
        pass
    try:
        proc.kill()  # Windows : taskkill a échoué
        return proc.wait(timeout=1)
    except (OSError, subprocess.TimeoutExpired):
        return None


def arreter_titulaire(verrou: Verrou, delai: float = DELAI_ARRET) -> bool:
    """Arrête le moteur resté d'un dashboard précédent. Vrai quand le verrou est libre ;
    faux s'il résiste : ne rien relancer.

    Le verrou pris prouve que le numéro lu est bien celui du moteur, et pas celui d'un
    autre programme qui l'aurait reçu depuis. Ce qu'il a lancé est arrêté aussi, après lui.
    """
    dernier = 0
    for force in (False, True):
        fin = time.monotonic() + delai
        prevenu = lu = 0
        while verrou.pris():
            # Lu deux fois de suite : le verrou vient peut-être d'être pris, pas encore signé
            avant, lu = lu, verrou.titulaire()
            pid = lu if lu == avant else 0
            if pid > 1 and pid != prevenu and pid != os.getpid():
                try:
                    _signaler(pid, force)
                except OSError:
                    return False
                prevenu = dernier = pid
            if time.monotonic() >= fin:
                break
            time.sleep(0.05)
        else:
            while dernier and _enfants_vivants(dernier) and time.monotonic() < fin:
                time.sleep(0.05)
            if dernier:
                _tuer_enfants(dernier)
            return True
    return not verrou.pris()
