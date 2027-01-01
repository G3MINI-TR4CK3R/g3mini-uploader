"""Auto-scan status route."""
from flask import Blueprint, jsonify, request

bp = Blueprint("autoscan", __name__)


@bp.route("/api/autoscan/status")
def api_autoscan_status():
    from core.autoscan import get_status
    return jsonify(get_status())


@bp.route("/api/autoscan/envoi", methods=["POST"])
def api_autoscan_envoi():
    """Body: {"actif": true, "accord": {dossier, sous_dossiers, intervalle, max}}
    ou {"actif": false}. Seule route qui active l'envoi automatique."""
    from core import envoi
    from core.autoscan import wakeup
    d = request.get_json(silent=True)
    if not isinstance(d, dict) or type(d.get("actif")) is not bool:
        return jsonify({"error": "corps_invalide"}), 400
    if not d["actif"]:
        raison = envoi.couper()
        if raison:
            return jsonify({"error": raison, "envoi": envoi.etat()}), 500
    else:
        raison = envoi.activer(d.get("accord"))
        if raison:
            return jsonify({"error": raison}), 409
        wakeup()
    return jsonify({"ok": True, "envoi": envoi.etat()})
