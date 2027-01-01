"""Ce qui reste à remplir avant un premier envoi (carte de la page Jobs).

Une étape est « faite » quand son réglage est rempli : rien n'est essayé ici.
Aucune valeur ne sort, seulement des noms (ceux de ``REGLAGES``, reglages.js).
"""
from core import secrets_config
from core.conf import completer_unit3dbot, load_unit3dbot, load_web_config

# Même règle que validateRequiredFields() de settings.js
_CLIENTS = {
    "qbittorrent":  (("QBIT_HOST", "QBIT_PORT", "QBIT_USER"), "QBIT_PASS"),
    "transmission": (("TRASM_HOST", "TRASM_PORT", "TRASM_USER"), "TRASM_PASS"),
    "rtorrent":     (("RTORR_HOST", "RTORR_PORT"), None),
}


def _rempli(valeur) -> bool:
    return str(valeur if valeur is not None else "").strip().lower() not in ("", "no_key", "no_pass", "no_pid")


def _client_rempli(client_cfg: dict, secrets: dict) -> bool:
    nom = str(client_cfg.get("TORRENT_CLIENT") or "").lower()
    if nom not in _CLIENTS:
        return False
    champs, mot_de_passe = _CLIENTS[nom]
    return (all(_rempli(client_cfg.get(c)) for c in champs)
            and (mot_de_passe is None or secrets[f"TORRENT_CLIENT_CONFIG.{mot_de_passe}"]))


def etapes() -> list[dict]:
    web, brut = load_web_config(), load_unit3dbot()
    secrets = secrets_config.etats(brut, web)
    u3d = completer_unit3dbot(brut)
    tracker = u3d["TRACKER_CONFIG"]
    faites = {
        "dossier": _rempli(web.get("source_folder")),
        "cle":     secrets["TRACKER_CONFIG.Gemini_APIKEY"],
        "passkey": secrets["TRACKER_CONFIG.Gemini_PID"],
        "pseudo":  _rempli(tracker.get("Gemini_USERNAME")),
        "tmdb":    secrets["TRACKER_CONFIG.TMDB_APIKEY"] or secrets["TRACKER_CONFIG.TMDB_ACCESS_TOKEN"],
        "client":  _client_rempli(u3d["TORRENT_CLIENT_CONFIG"], secrets),
    }
    if not _rempli(tracker.get("Gemini_URL")):   # remplie d'avance : citée seulement si elle manque
        faites["adresse"] = False
    return [{"nom": nom, "fait": bool(fait)} for nom, fait in faites.items()]
