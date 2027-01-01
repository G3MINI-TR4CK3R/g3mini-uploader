from flask import Blueprint, jsonify, redirect, render_template, request, session, url_for
from core.auth import (
    verify_password, hash_password,
    is_locked_out, record_failure, clear_failures, _SERVER_EPOCH,
    invalidate_auth_cache, etat_acces, session_valide, creer_mot_de_passe, MDP_MIN,
    marque, marque_actuelle, premiere_ouverture,
)
from core.conf import load_web_config, save_mot_de_passe

bp = Blueprint("auth", __name__)


def _ouvrir_session(marque_mdp: str) -> None:
    session["u3d_auth"]  = True
    session["u3d_epoch"] = _SERVER_EPOCH
    session["u3d_mdp"]   = marque_mdp


def _corps() -> dict | None:
    """Le corps JSON s'il est un objet."""
    d = request.json
    return d if isinstance(d, dict) else None


def _corps_refuse():
    return jsonify({"ok": False, "error": "invalid_request"}), 400


def _fermer_connexions_perimees() -> None:
    """Sans attendre la surveillance de ``sockets`` après un nouveau mot de passe."""
    from sockets import fermer_connexions_perimees
    fermer_connexions_perimees()


@bp.route("/login")
def login_page():
    if etat_acces() != "protege" or session_valide():
        return redirect(url_for("pages.page_jobs"))
    return render_template("login.html")


@bp.route("/api/auth/login", methods=["POST"])
def api_login():
    d = _corps()  # avant le blocage : des corps retardés passeraient tous ensemble
    if d is None:
        return _corps_refuse()
    if is_locked_out():
        return jsonify({"ok": False, "error": "too_many_attempts"}), 429
    marque_mdp = marque_actuelle()  # avant la vérification : un changement entre-temps l'annule
    if not verify_password(d.get("password", "")):
        record_failure()
        return jsonify({"ok": False, "error": "wrong_password"}), 401
    clear_failures()
    session.permanent = bool(d.get("remember"))
    _ouvrir_session(marque_mdp)
    return jsonify({"ok": True})


@bp.route("/api/auth/logout", methods=["POST"])
def api_logout():
    session.pop("u3d_auth", None)
    return jsonify({"ok": True})


@bp.route("/setup")
def setup_page():
    if etat_acces() != "a_creer":
        return redirect(url_for("pages.page_jobs"))
    return render_template("setup.html", mdp_min=MDP_MIN, premiere=premiere_ouverture())


@bp.route("/api/auth/setup", methods=["POST"])
def api_setup():
    """Création du premier mot de passe, sans session préalable."""
    d = _corps()
    if d is None:
        return _corps_refuse()
    password = d.get("password")
    if etat_acces() != "a_creer":
        return jsonify({"ok": False, "error": "already_set"}), 409
    if not isinstance(password, str) or len(password) < MDP_MIN:
        return jsonify({"ok": False, "error": "too_short"}), 400
    empreinte = creer_mot_de_passe(password)
    if not empreinte:
        return jsonify({"ok": False, "error": "already_set"}), 409
    _ouvrir_session(marque(empreinte))
    _fermer_connexions_perimees()
    return jsonify({"ok": True})


@bp.route("/api/auth/password", methods=["POST"])
def api_set_password():
    """Change the password — the current one is required."""
    if etat_acces() != "protege":
        return jsonify({"ok": False, "error": "not_protected"}), 409
    if not session_valide():
        return jsonify({"ok": False, "error": "Unauthorized"}), 401
    d = _corps()  # avant le blocage : des corps retardés passeraient tous ensemble
    if d is None:
        return _corps_refuse()
    if is_locked_out():
        return jsonify({"ok": False, "error": "too_many_attempts"}), 429
    current  = d.get("current_password", "")
    new_pwd  = d.get("new_password", "")
    if not isinstance(new_pwd, str) or len(new_pwd) < MDP_MIN:
        return jsonify({"ok": False, "error": "too_short"}), 400
    if not verify_password(current):
        record_failure()
        return jsonify({"ok": False, "error": "wrong_current"}), 401
    clear_failures()
    empreinte = hash_password(new_pwd)
    save_mot_de_passe(empreinte)
    invalidate_auth_cache()
    _ouvrir_session(marque(empreinte))  # seule cette session survit au changement
    _fermer_connexions_perimees()
    return jsonify({"ok": True})


@bp.route("/api/auth/status")
def api_auth_status():
    cfg = load_web_config()
    # This endpoint is exempt from _auth_guard, so the epoch is checked here
    # (session_valide): after a restart the old cookie is stale.
    etat = etat_acces()
    return jsonify({
        "auth_enabled":            etat == "protege",
        "auth_disabled":           etat == "libre",
        "logged_in":               session_valide(),
        "session_timeout_minutes": int(cfg.get("session_timeout_minutes") or 0),
    })
