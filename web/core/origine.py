# -*- coding: utf-8 -*-
"""Refuser ce qu'un autre site envoie au dashboard avec le navigateur de l'utilisateur.

Un script (curl…) n'envoie ni ``Origin`` ni ``Sec-Fetch-Site`` : il passe, la connexion
par mot de passe suffit. Limite : sans mot de passe (``U3D_AUTH_DISABLED``), un nom de
domaine hostile qui pointe vers le dashboard (DNS rebinding) reste possible.
"""
import logging
import os
from urllib.parse import urlsplit

from core.auth import derriere_proxy

_log = logging.getLogger("core.origine")

ENV_ORIGINES = "U3D_CORS_ORIGINS"
METHODES_SANS_EFFET = frozenset({"GET", "HEAD", "OPTIONS"})
_PORTS = {"http": 80, "https": 443}
_signalees: set = set()


def _reglees() -> set:
    texte = os.environ.get(ENV_ORIGINES, "")
    return {o.strip().rstrip("/").lower() for o in texte.split(",") if o.strip()}


def _hote_port(adresse: str) -> "tuple[str, int | None]":
    morceaux = urlsplit("//" + adresse.strip())
    return (morceaux.hostname or "").lower(), morceaux.port


def _meme_hote(origine: str, hote: str) -> bool:
    """Même nom et même port ; le schéma peut changer, un proxy finit souvent le https."""
    try:
        o = urlsplit(origine)
        nom, port = _hote_port(hote)
        port_origine = o.port or _PORTS[o.scheme]
    except (KeyError, ValueError):
        return False
    if not nom or (o.hostname or "").lower() != nom:
        return False
    return port_origine == port if port else port_origine in _PORTS.values()


def autorisee(environ: dict) -> bool:
    origine = environ.get("HTTP_ORIGIN", "")
    reglees = _reglees()
    if "*" in reglees or (origine and origine.rstrip("/").lower() in reglees):
        return True
    # Écrit par le navigateur, jamais par la page : juste même quand un proxy change Host
    site = environ.get("HTTP_SEC_FETCH_SITE", "").lower()
    if site:
        return site in ("same-origin", "none")
    if not origine:
        return True
    hotes = [environ.get("HTTP_HOST", "")]
    if derriere_proxy():
        hotes.append(environ.get("HTTP_X_FORWARDED_HOST", "").split(",")[-1])
    return any(_meme_hote(origine, h) for h in hotes)


def refuser(environ: dict) -> bool:
    """``not autorisee()``, dit une fois par origine dans le journal."""
    if autorisee(environ):
        return False
    origine = environ.get("HTTP_ORIGIN", "") or "inconnue"
    if origine not in _signalees and len(_signalees) < 50:
        _signalees.add(origine)
        _log.warning("Requête d'un autre site refusée (origine %.200r, hôte %.200r). Si c'est l'adresse "
                     "du dashboard derrière un reverse proxy, l'ajouter à %s.",
                     origine, environ.get("HTTP_HOST", ""), ENV_ORIGINES)
    return True


def socket_autorise(origine=None, environ=None) -> bool:
    """Pour ``cors_allowed_origins`` : la connexion Socket.IO ne passe pas par Flask."""
    return environ is not None and not refuser(environ)


def avertir_ouverture() -> None:
    if "*" in _reglees():
        _log.warning("%s=* : n'importe quel site peut agir sur le dashboard.", ENV_ORIGINES)
