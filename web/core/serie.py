# -*- coding: utf-8 -*-
"""Arrêt de la série d'envois automatiques après un refus qui vaut pour tous.

Gardé en mémoire : un redémarrage le lève. Un refus de clé, de compte, de droits
ou d'adresse bloque jusqu'à un changement des réglages du tracker, un envoi
réussi ou un redémarrage ; les autres, jusqu'au prochain cycle (et au moins
l'attente demandée).
"""
import hashlib
import logging
import threading
import time

from core import conf, refus
from extensions import socketio

_log = logging.getLogger("core.serie")

# Tenu aussi par l'envoi automatique pendant chaque ajout : rien ne part après l'arrêt
verrou = threading.RLock()
_arret: "dict | None" = None


def _reglages() -> str:
    """Empreinte de l'adresse et de la clé du tracker."""
    try:
        tracker = conf.load_unit3dbot().get("TRACKER_CONFIG", {})
        texte = f"{tracker.get('Gemini_URL')}|{tracker.get('Gemini_APIKEY')}"
    except (ValueError, AttributeError, OSError):
        texte = ""
    return hashlib.sha256(texte.encode("utf-8", "replace")).hexdigest()


def etat() -> "dict | None":
    arret = _arret
    return arret and {c: arret[c] for c in ("motif", "apres", "bloque")}


def _changer(arret: "dict | None") -> None:
    global _arret
    _arret = arret
    try:
        socketio.emit("auto_scan_arret", etat())
    except AttributeError:
        pass    # redémarrage : Socket.IO n'est pas encore prêt


def arreter(motif: str, attendre: int = 0) -> None:
    bloque = motif in refus.BLOQUANTS
    with verrou:
        if _arret and _arret["bloque"] and not bloque:
            return
        _log.warning("Envoi automatique arrêté (%s)", motif)
        _changer({"motif": motif, "bloque": bloque, "reglages": _reglages(),
                  "apres": time.time() + attendre if attendre else None})


def reprendre() -> None:
    with verrou:
        if _arret:
            _changer(None)


def arretee() -> bool:
    """Au début d'un cycle : vrai si la série ne doit pas encore repartir."""
    with verrou:
        if not _arret:
            return False
        if _arret["bloque"]:
            if _arret["reglages"] == _reglages():
                return True
        elif (_arret["apres"] or 0) > time.time():
            return True
        reprendre()
        return False
