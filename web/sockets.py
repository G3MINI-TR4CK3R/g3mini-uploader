"""Socket.IO event handlers — imported once by create_app() to register decorators."""
import logging

from flask import request as flask_request
from extensions import socketio
from shared import _jobs, _jobs_lock
from core.watcher import _watcher
from core.auth import acces_ouvert, etat_acces, marque_actuelle

# Connexions ouvertes : sid → marque du mot de passe au moment de la connexion
_connectes: dict[str, str] = {}
_SURVEILLANCE_S = 2


def fermer_connexions_perimees() -> None:
    """Coupe les connexions ouvertes avant un changement ou une remise à zéro du mot
    de passe : elles ne doivent plus recevoir les diffusions."""
    if not _connectes:
        return
    etat = etat_acces()
    if etat == "libre":
        return
    valide = marque_actuelle() if etat == "protege" else None
    for sid, marque in list(_connectes.items()):
        if marque != valide:
            try:
                socketio.server.disconnect(sid, namespace="/")
                _connectes.pop(sid, None)
            except Exception as exc:  # gardée dans la liste : nouvel essai au tour suivant
                logging.getLogger("sockets").warning("Socket not closed: %s", exc)


def _surveiller() -> None:
    # La remise à zéro vient d'un autre processus : seule une relecture la voit
    while True:
        socketio.sleep(_SURVEILLANCE_S)
        try:
            fermer_connexions_perimees()
        except Exception as exc:
            logging.getLogger("sockets").warning("Password check failed: %s", exc)


socketio.start_background_task(_surveiller)


@socketio.on("disconnect")
def on_disconnect(*_):
    _connectes.pop(flask_request.sid, None)


@socketio.on("connect")
def on_connect():
    # No password yet, unreadable settings, not logged in or stale session
    if not acces_ouvert():
        return False
    from flask import session
    sid = flask_request.sid
    _connectes[sid] = session.get("u3d_mdp", "")
    from core import envoi
    envoi.page_ouverte()

    def _sync_client():
        try:
            with _jobs_lock:
                jobs = [j.to_dict() for j in _jobs.values()]
            socketio.emit("job_list", jobs, to=sid)
            st = _watcher.get_status()
            socketio.emit("watcher_state", st, to=sid)
            if st.get("running"):
                socketio.emit(
                    "watcher_console_sync",
                    {"lines": _watcher._console.display_lines()[-300:]},
                    to=sid,
                )
        except Exception as exc:
            logging.getLogger("sockets").warning("Socket connect sync failed: %s", exc)

    socketio.start_background_task(_sync_client)

    # Déclenche une sync inventory silencieuse si le TTL est expiré
    try:
        from core.conf import load_web_config
        from core.gemini_inventory import should_refresh_inventory, trigger_background_inventory
        _src = load_web_config().get("source_folder", "")
        if _src and should_refresh_inventory(_src):
            trigger_background_inventory(_src)
    except Exception:
        pass


@socketio.on("stdin")
def on_stdin(data):
    # A socket opened before a password change or reset must not keep acting
    if not acces_ouvert():
        return
    jid = data.get("id")
    with _jobs_lock:
        job = _jobs.get(jid)
    if job:
        job.send_stdin(data.get("text", ""))


@socketio.on("watcher_stdin")
def on_watcher_stdin(data):
    if not acces_ouvert():
        return
    _watcher.send_stdin((data or {}).get("text", ""))
