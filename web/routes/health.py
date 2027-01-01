"""Health-check endpoint."""
import time
from flask import Blueprint, jsonify

from core.nom import VERSION

_start_time = time.time()

bp = Blueprint("health", __name__)


@bp.route("/api/health")
def api_health():
    return jsonify({
        "status":  "ok",
        "version": VERSION,
        "uptime":  int(time.time() - _start_time),
    })
