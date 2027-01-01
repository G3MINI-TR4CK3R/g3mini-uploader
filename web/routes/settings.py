import json
import logging
from flask import Blueprint, Response, jsonify, request
from core.conf import (
    load_web_config, save_web_config,
    load_unit3dbot, save_unit3dbot,
    load_valid_tags, save_valid_tags,
    completer_unit3dbot, fusionner_unit3dbot, valeurs_fournies_unit3dbot,
    _JSON_TO_UPPER,
)
from core import numeros
from core import premiers_reglages
from core import secrets_config as secrets
from core import webhook

bp = Blueprint("settings", __name__)


def _sans_empreinte(cfg: dict) -> dict:
    """L'empreinte du mot de passe ne sort jamais du serveur."""
    return {k: v for k, v in cfg.items() if k != "auth_password_hash"}


def _sans_secrets(cfg: dict) -> dict:
    return {k: v for k, v in _sans_empreinte(cfg).items() if k != "webhook_url"}


@bp.route("/api/settings")
def api_get_settings():
    web     = load_web_config()
    # Sans fichier (ou avec un fichier à trous), la page montre les valeurs par défaut
    unit3d  = completer_unit3dbot(load_unit3dbot())
    etats = secrets.etats(load_unit3dbot(), web)
    return jsonify({
        "web":        _sans_secrets(web),
        "unit3dbot":  secrets.visible(unit3d),
        "secrets":    etats,
        "second_compte": secrets.second_compte(etats),
        "valid_tags": load_valid_tags(),
    })


@bp.route("/api/premiers-reglages")
def api_premiers_reglages():
    return jsonify({"etapes": premiers_reglages.etapes()})


@bp.route("/api/settings", methods=["POST"])
def api_save_settings():
    d = request.get_json(silent=True)
    if not isinstance(d, dict) or any(
            d.get(k) is not None and not isinstance(d[k], dict) for k in ("web", "unit3dbot")):
        return jsonify({"ok": False, "error": "Corps JSON invalide"}), 400
    effacer = secrets.a_effacer(d.get("effacer"))
    refusees = []
    web = d.get("web")
    if web is not None:
        web, refusees = secrets.trier_web(load_web_config(), web)
    if secrets.WEBHOOK in effacer:
        web = {**(web or {}), "webhook_url": ""}
    auto_scan = load_web_config().get("auto_scan")
    if web is not None:
        save_web_config(_sans_envoi_auto(web))
    if d.get("unit3dbot") is not None or any(nom != secrets.WEBHOOK for nom in effacer):
        refusees += _enregistrer_unit3dbot(d.get("unit3dbot") or {}, effacer)
    if "valid_tags" in d: save_valid_tags(d["valid_tags"])
    _apres_enregistrement(auto_scan)
    etats = secrets.etats(load_unit3dbot(), load_web_config())
    return jsonify({"ok": True, "refuses": refusees, "secrets": etats,
                    "second_compte": secrets.second_compte(etats)})


@bp.route("/api/settings/webhook-test", methods=["POST"])
def api_webhook_test():
    """Essai avec l'adresse tapée (``url``), sinon celle enregistrée. ``interne``
    accepte une adresse du réseau local."""
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        return jsonify({"ok": False, "error": "adresse"}), 400
    if webhook.trop_souvent():
        return jsonify({"ok": False, "error": "trop"}), 429
    cfg = load_web_config()
    adresse = d.get("url") or cfg.get("webhook_url") or ""
    if not isinstance(adresse, str):
        return jsonify({"ok": False, "error": "adresse"}), 400
    if not adresse.strip():
        return jsonify({"ok": False, "error": "aucune"})
    format_ = d.get("format") or cfg.get("webhook_format")
    return jsonify(webhook.essayer(adresse, format_, interne=d.get("interne") is True))


@bp.route("/api/settings/import", methods=["POST"])
def api_import_settings():
    """Import a Unit3Dbot.json file — merges all sections into the current config."""
    data = request.json
    if not data or not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Fichier JSON vide ou invalide"}), 400
    # Normalize section names to UPPER (load_unit3dbot returns UPPER, save expects UPPER)
    incoming = {_JSON_TO_UPPER.get(k, k): v for k, v in data.items()}
    # Un import n'efface rien : ce qu'il ne fournit pas garde la valeur en place
    refusees = _enregistrer_unit3dbot(valeurs_fournies_unit3dbot(incoming), importe=True)
    _apres_enregistrement(load_web_config().get("auto_scan"))
    return jsonify({"ok": True, "refuses": refusees})


@bp.route("/api/settings/bookmarks", methods=["POST"])
def api_bookmarks():
    """Add or remove a source-folder bookmark.
    Body: {"action": "add"|"remove", "path": "/mnt/folder"}
    """
    d      = request.json or {}
    action = d.get("action")
    path   = (d.get("path") or "").strip()
    if not path or action not in ("add", "remove"):
        return jsonify({"ok": False, "error": "action et path requis"}), 400

    cfg       = load_web_config()
    bookmarks = cfg.get("source_folder_bookmarks") or []
    if action == "add":
        if path not in bookmarks:
            bookmarks = [path] + bookmarks          # plus récent en premier
    else:
        bookmarks = [b for b in bookmarks if b != path]
    cfg["source_folder_bookmarks"] = bookmarks[:20]  # limite à 20 entrées
    # Les favoris seuls : réécrire le reste pourrait rallumer un envoi coupé entre-temps
    save_web_config({"source_folder_bookmarks": cfg["source_folder_bookmarks"]})
    return jsonify({"ok": True, "bookmarks": cfg["source_folder_bookmarks"]})


@bp.route("/api/settings/export")
def api_export_web_config():
    """Download the current web_config.json as a file."""
    # L'adresse du webhook est un secret : elle se ressaisit dans la page
    cfg  = _sans_secrets(load_web_config())
    data = json.dumps(cfg, indent=2, ensure_ascii=False)
    return Response(
        data,
        mimetype="application/json",
        headers={"Content-Disposition": 'attachment; filename="web_config.json"'},
    )


@bp.route("/api/settings/web-import", methods=["POST"])
def api_import_web_config():
    """Import a previously exported web_config.json — deep-merges into current config."""
    data = request.json
    if not data or not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Fichier JSON vide ou invalide"}), 400
    # save_web_config ignore les champs auth_* : un import ne touche pas au mot de passe
    auto_scan = load_web_config().get("auto_scan")
    data, refusees = secrets.trier_web(load_web_config(), data)
    save_web_config(_sans_envoi_auto(data))
    _apres_enregistrement(auto_scan)
    return jsonify({"ok": True, "refuses": refusees})


def _sans_envoi_auto(web: dict) -> dict:
    """L'envoi automatique ne se règle que par ``/api/autoscan/envoi``."""
    return {k: v for k, v in web.items() if k != "auto_upload"}


def _apres_enregistrement(ancien_auto_scan) -> None:
    """Une condition de l'envoi automatique a pu tomber ; la boucle n'est réveillée
    que si l'auto-scan a vraiment changé."""
    try:
        from core import envoi
        envoi.reglages_enregistres()
        envoi.verifier()
        if load_web_config().get("auto_scan") != ancien_auto_scan:
            from core.autoscan import wakeup
            wakeup()
    except Exception:
        logging.getLogger("routes.settings").exception("Envoi automatique non revérifié")


def _enregistrer_unit3dbot(incoming: dict, effacer: list = (), *, importe: bool = False) -> list:
    """Rend les adresses refusées."""
    # Merge into existing config so sections the UI doesn't manage (e.g.
    # console_options) are preserved rather than overwritten with null/missing.
    existing = load_unit3dbot()
    incoming, refusees = secrets.trier_unit3dbot(existing, incoming, importe=importe)
    merged = secrets.effacer(fusionner_unit3dbot(existing, incoming), effacer)
    _invalidate_if_tracker_changed(existing, merged)
    save_unit3dbot(merged)
    _oublier_les_anciens_reglages()
    return refusees


def _oublier_les_anciens_reglages() -> None:
    """Ce qui a été lu avec les anciennes clés ne doit plus s'afficher."""
    from core import checker, duplicate, tmdb_search, torrent
    checker.oublier()
    duplicate.vider_memoire()
    torrent.oublier()
    tmdb_search.oublier()


def _invalidate_if_tracker_changed(old_unit3dbot: dict, new_unit3dbot: dict) -> None:
    """Invalidate inventory cache if tracker credentials or username changed."""
    old = completer_unit3dbot(old_unit3dbot)["TRACKER_CONFIG"]
    new = completer_unit3dbot(new_unit3dbot)["TRACKER_CONFIG"]
    watched = ("Gemini_URL", "Gemini_APIKEY", "Gemini_USERNAME")
    if any(old.get(k) != new.get(k) for k in watched):
        from core.gemini_inventory import invalidate_inventory_cache
        invalidate_inventory_cache()


@bp.route("/api/tmdb/numeros")
def api_numeros_tmdb():
    """Les numéros TMDB retenus par titre."""
    return jsonify({"numeros": numeros.liste()})


@bp.route("/api/tmdb/numeros", methods=["DELETE"])
def api_oublier_numero_tmdb():
    d = request.get_json(silent=True)
    cle = d.get("cle") if isinstance(d, dict) else None
    if not isinstance(cle, str) or not numeros.oublier(cle):
        return jsonify({"ok": False}), 404
    return jsonify({"ok": True})
