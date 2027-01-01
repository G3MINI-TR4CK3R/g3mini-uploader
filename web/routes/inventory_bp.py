"""Inventory management endpoints.

GET  /api/inventory/status         — état courant (dernier run, total, running…)
POST /api/inventory/sync           — déclenche une sync en arrière-plan
                                      body: {force: bool}  (optionnel)
GET  /api/inventory/items          — liste paginée des entrées d'inventaire
                                      query: ?page=1&limit=50&search=&seed=seeding|not_seeding
GET  /api/inventory/seeding        — état des torrents dans qBittorrent
POST /api/inventory/remettre       — remettre en seed, body: {tracker_id: int}
GET  /api/inventory/remises        — état des demandes de remise en seed et du lot
GET  /api/inventory/tout-remettre  — ce qui serait remis (aucun appel au tracker)
POST /api/inventory/tout-remettre  — lancer cet aperçu, body: {apercu: str}
DELETE /api/inventory/tout-remettre — arrêter après la release en cours
GET  /api/inventory/download/<id>  — proxy de téléchargement .torrent
"""
import logging
import math

import requests as _requests
from flask import Blueprint, Response, jsonify, request, stream_with_context

from core import remises
from core.conf import load_web_config, load_unit3dbot, masquer
from core.gemini_inventory import (
    get_inventory_status,
    get_inventory_list,
    trigger_background_inventory,
)
from core.torrent import get_qbit_gemini_etats
from core.secrets_config import sans_identifiants

bp  = Blueprint("inventory", __name__)
_log = logging.getLogger("routes.inventory")


@bp.route("/api/inventory/status")
def api_inventory_status():
    return jsonify(get_inventory_status())


@bp.route("/api/inventory/sync", methods=["POST"])
def api_inventory_sync():
    d     = request.json or {}
    force = bool(d.get("force", False))

    cfg = load_web_config()
    src = cfg.get("source_folder", "")
    if not src:
        return jsonify({"error": "source_folder non défini", "reglage": "dossier"}), 400

    started = trigger_background_inventory(src, force=force)
    return jsonify({"started": started, "already_running": not started})


@bp.route("/api/inventory/items")
def api_inventory_items():
    search = request.args.get("search", "").strip().lower()
    page   = max(1, int(request.args.get("page",  1)   or 1))
    limit  = min(200, max(10, int(request.args.get("limit", 100) or 100)))
    sort   = request.args.get("sort",  "date")   # "name" | "date"
    order  = request.args.get("order", "desc")   # "asc"  | "desc"

    seed   = request.args.get("seed",  "")       # "" | "seeding" | "not_seeding"

    all_rows = list(get_inventory_list())

    # qBittorrent n'est lu que si le filtre le demande
    client = None
    if seed in ("seeding", "not_seeding"):
        client = _etat_client()
        en_seed = set(client["ids"])
        if seed == "seeding":
            all_rows = [r for r in all_rows if str(r.get("tracker_id")) in en_seed]
        elif client["error"]:  # une absence ne prouve rien
            all_rows = []
        else:
            all_rows = [r for r in all_rows if str(r.get("tracker_id")) not in en_seed]

    # Search
    if search:
        all_rows = [r for r in all_rows if search in (r.get("name") or "").lower()]

    # Sort
    reverse = (order == "desc")
    if sort == "name":
        all_rows.sort(key=lambda r: (r.get("name") or "").lower(), reverse=reverse)
    else:  # date
        all_rows.sort(key=lambda r: r.get("processed_at") or "", reverse=reverse)

    total  = len(all_rows)
    pages  = math.ceil(total / limit) if total else 1
    page   = min(page, pages)
    offset = (page - 1) * limit
    rows   = all_rows[offset : offset + limit]

    u3d        = load_unit3dbot()
    tr_cfg     = u3d.get("TRACKER_CONFIG", {})
    gemini_url = sans_identifiants(tr_cfg.get("Gemini_URL") or "").rstrip("/")

    for row in rows:
        tid = row.get("tracker_id")
        # Tracker page: {url}/torrents/{id}
        row["tracker_url"]  = f"{gemini_url}/torrents/{tid}" if tid and gemini_url else None
        # Direct .torrent download: {url}/torrents/download/{id}  (browser session auth)
        row["download_url"] = f"{gemini_url}/torrents/download/{tid}" if tid and gemini_url else None

    return jsonify({
        "rows":  rows,
        "total": total,
        "page":  page,
        "pages": pages,
        "limit": limit,
        "client": client,
    })


def _gemini_url() -> str:
    return (load_unit3dbot().get("TRACKER_CONFIG", {}).get("Gemini_URL") or "").rstrip("/")


@bp.route("/api/inventory/seeding")
def api_inventory_seeding():
    """État dans qBittorrent des torrents de l'Inventaire (voir ``core.torrent``).

    ``ids`` : vraiment en seed. ``autres`` : {numéro: état} des autres présents.
    """
    return jsonify(_etat_client())


def _etat_client() -> dict:
    etats, err = get_qbit_gemini_etats(_gemini_url())
    ids = sorted(numero for numero, etat in etats.items() if etat == "en_seed")
    autres = {numero: etat for numero, etat in etats.items() if etat != "en_seed"}
    return {"ids": ids, "count": len(ids), "autres": autres, "error": err}


@bp.route("/api/inventory/remettre", methods=["POST"])
def api_inventory_remettre():
    corps = request.get_json(silent=True)
    numero = corps.get("tracker_id") if isinstance(corps, dict) else None
    if type(numero) is not int or numero <= 0:
        return jsonify({"error": "tracker_id invalide"}), 400
    if not any(str(r.get("tracker_id")) == str(numero) for r in get_inventory_list()):
        return jsonify({"error": "absent de l'inventaire"}), 404
    client = load_unit3dbot().get("TORRENT_CLIENT_CONFIG", {}).get("TORRENT_CLIENT")
    if (client or "").lower() != "qbittorrent":
        return jsonify({"refus": "client_autre"}), 409
    refus = remises.demander(numero)
    if refus:
        return jsonify({"refus": refus}), 409
    return jsonify({"ok": True}), 202


@bp.route("/api/inventory/remises")
def api_inventory_remises():
    return jsonify(remises.etats())


@bp.route("/api/inventory/tout-remettre")
def api_inventory_tout_apercu():
    bilan = remises.apercu(get_inventory_list())
    return jsonify(bilan), 409 if "refus" in bilan else 200


@bp.route("/api/inventory/tout-remettre", methods=["POST"])
def api_inventory_tout_lancer():
    corps = request.get_json(silent=True)
    refus = remises.lancer_lot(corps.get("apercu") if isinstance(corps, dict) else None)
    if refus:
        return jsonify({"refus": refus}), 409
    return jsonify({"ok": True}), 202


@bp.route("/api/inventory/tout-remettre", methods=["DELETE"])
def api_inventory_tout_arreter():
    if not remises.arreter_lot():
        return jsonify({"refus": "aucun"}), 409
    return jsonify({"ok": True}), 202


@bp.route("/api/inventory/download/<int:tracker_id>")
def api_inventory_download(tracker_id: int):
    u3d        = load_unit3dbot()
    tr_cfg     = u3d.get("TRACKER_CONFIG", {})
    gemini_url = (tr_cfg.get("Gemini_URL") or "").rstrip("/")
    api_key    = tr_cfg.get("Gemini_APIKEY") or ""
    if not gemini_url:
        return jsonify({"error": "Gemini_URL non configuré"}), 400

    url     = f"{gemini_url}/torrents/{tracker_id}/download"
    headers = {"Accept": "*/*", "User-Agent": "G3MINI-Inventory/1.0"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    try:
        upstream = _requests.get(url, headers=headers, timeout=20, stream=True)
    except (_requests.RequestException, UnicodeError) as exc:
        return jsonify({"error": masquer(exc)}), 502

    if upstream.status_code != 200:
        return jsonify({"error": f"Tracker returned {upstream.status_code}"}), upstream.status_code

    content_disposition = (
        upstream.headers.get("Content-Disposition")
        or f'attachment; filename="torrent_{tracker_id}.torrent"'
    )
    return Response(
        stream_with_context(upstream.iter_content(chunk_size=8192)),
        status=200,
        content_type="application/x-bittorrent",
        headers={"Content-Disposition": content_disposition},
    )
