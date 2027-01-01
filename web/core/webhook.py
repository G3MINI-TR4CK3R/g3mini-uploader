"""Essai du webhook : l'adresse est contrôlée avant toute connexion.

La réponse ne porte jamais l'adresse, le corps reçu ni le texte d'une exception :
``{"ok", "code"}`` ou ``{"ok": False, "error"}``.
"""
import ipaddress
import logging
import socket
import threading
import time
from urllib.parse import unquote, urlsplit, urlunsplit

import requests
from requests.adapters import HTTPAdapter

from core.nom import NOM

_log = logging.getLogger("core.webhook")

_DELAI = 5            # secondes
_MAX_PAR_MINUTE = 10  # une adresse locale en prend deux : question, puis accord
_ADRESSES_ESSAYEES = 4
_essais: list[float] = []
_verrou = threading.Lock()

_NAT64 = ipaddress.ip_network("64:ff9b::/96")
# Métadonnées des hébergeurs et lien local : jamais, même confirmé
_INTERDITES = tuple(ipaddress.ip_network(r) for r in (
    "169.254.0.0/16", "fe80::/10", "fd00:ec2::254/128", "100.100.100.200/32"))

_TEXTE = "Message d'essai du webhook : aucun envoi n'a eu lieu."


def trop_souvent() -> bool:
    maintenant = time.monotonic()
    with _verrou:
        _essais[:] = [t for t in _essais if maintenant - t < 60]
        if len(_essais) >= _MAX_PAR_MINUTE:
            return True
        _essais.append(maintenant)
    return False


def _message(format_) -> dict:
    if format_ == "discord":
        return {"embeds": [{"title": "ESSAI du webhook", "description": _TEXTE,
                            "color": 3447003, "footer": {"text": NOM}}]}
    return {"essai": True, "status": "essai", "name": "ESSAI du webhook", "detail": _TEXTE}


def _deballer(ip):
    """L'adresse IPv4 cachée dans une IPv6 (mapped, 6to4, NAT64)."""
    if ip.version == 6:
        if ip.ipv4_mapped:
            return ip.ipv4_mapped
        if ip.sixtofour:
            return ip.sixtofour
        if ip in _NAT64:
            return ipaddress.ip_address(int(ip) & 0xFFFFFFFF)
    return ip


def _refus(adresses: list, interne: bool) -> "str | None":
    """Toutes les adresses du nom comptent : une seule suffit à refuser."""
    reelles = [_deballer(ipaddress.ip_address(a)) for a in adresses]
    if any(ip in reseau for ip in reelles for reseau in _INTERDITES):
        return "interdite"
    if not interne and any(not ip.is_global or ip.is_multicast or ip.is_reserved
                           or getattr(ip, "is_site_local", False) for ip in reelles):
        return "interne"
    return None


class _NomDOrigine(HTTPAdapter):
    """Connexion à une adresse IP, certificat vérifié sur le nom demandé."""

    def __init__(self, hote):
        self._hote = hote
        super().__init__()

    def init_poolmanager(self, *args, **kwargs):
        kwargs.update(server_hostname=self._hote, assert_hostname=self._hote)
        super().init_poolmanager(*args, **kwargs)


def _echec(code: str) -> dict:
    return {"ok": False, "error": code}


def essayer(adresse: str, format_, *, interne: bool = False) -> dict:
    try:
        parties = urlsplit(adresse.strip())
        schema, hote = parties.scheme.lower(), parties.hostname
        if schema not in ("http", "https") or not hote:
            return _echec("adresse")
        port = parties.port or (443 if schema == "https" else 80)
        if ":" not in hote:
            hote = hote.encode("idna").decode("ascii")
    except ValueError:
        return _echec("adresse")
    try:
        infos = socket.getaddrinfo(hote, port, type=socket.SOCK_STREAM)
        adresses = list(dict.fromkeys(info[4][0].split("%")[0] for info in infos))
        refus = _refus(adresses, interne)
    except (OSError, ValueError):
        return _echec("introuvable")
    if refus or not adresses:
        return _echec(refus or "introuvable")

    nom = f"[{hote}]" if ":" in hote else hote
    entetes = {"Host": f"{nom}:{parties.port}" if parties.port else nom}
    # Les identifiants partent à part : dans l'adresse, ils pourraient en changer l'hôte
    auth = (unquote(parties.username), unquote(parties.password or "")) if parties.username else None
    erreur = "connexion"
    try:
        with requests.Session() as session:
            session.trust_env = False  # ni proxy ni .netrc de l'environnement
            session.mount("https://", _NomDOrigine(hote))
            for ip in adresses[:_ADRESSES_ESSAYEES]:
                netloc = f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}"
                cible = urlunsplit((schema, netloc, parties.path or "/", parties.query, ""))
                try:
                    reponse = session.post(cible, json=_message(format_), headers=entetes, auth=auth,
                                           timeout=_DELAI, allow_redirects=False, stream=True)
                except requests.exceptions.SSLError:
                    erreur = "certificat"
                except requests.exceptions.ConnectTimeout:
                    erreur = "delai"
                except requests.exceptions.Timeout:
                    return _echec("delai")  # parti : ne pas le renvoyer ailleurs
                except requests.exceptions.ConnectionError:
                    erreur = "connexion"
                else:
                    reponse.close()
                    return {"ok": 200 <= reponse.status_code < 300, "code": reponse.status_code}
    except Exception as exc:
        # L'adresse est un secret, et le texte de l'exception la contient
        _log.warning("Essai du webhook échoué : %s", type(exc).__name__)
        return _echec("autre")
    return _echec(erreur)
