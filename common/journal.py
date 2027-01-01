# -*- coding: utf-8 -*-
"""Journal des résultats : une ligne JSON par événement de chaque release.

Actif seulement si ``U3D_RESULT_FILE`` désigne un fichier (le dashboard le fait,
``web/core/resultats.py`` le relit). Étapes d'une release : « preparee »,
« envoi » (écrite avant le POST : sans elle, on n'envoie pas), « en_ligne »
(acceptée par le tracker), « fin ». « envoi » porte de quoi vérifier plus tard ;
« progres » suit une remise en seed (lecture des fichiers, vérification du client) ;
« fin » d'un incertain dit s'il faut revérifier ; celle d'une remise en seed dit si le
torrent était « deja » dans le client, ou si le tracker est en cause (« panne_tracker » :
« cle » ou « panne »). Jamais de clé ni de lien.
"""
import itertools
import json
import os
import re
from datetime import datetime

from common.resultat import Resultat, masquer

VERSION = 1

_LIENS_RE = re.compile(r"https?://[^\s'\"<>)]+")
_numeros = itertools.count(1)
_releases_suivies = False


def _fichier() -> str:
    return os.environ.get("U3D_RESULT_FILE", "")


def _entier(valeur) -> int:
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return 0


def _ecrire(evenement: dict) -> bool:
    """Ajoute une ligne et la force sur le disque. Faux si c'est impossible."""
    chemin = _fichier()
    if not chemin:
        return True
    evenement = {"version": VERSION, "date": datetime.now().astimezone().isoformat(),
                 "run": _entier(os.environ.get("U3D_RESULT_RUN")), **evenement}
    try:
        ligne = (json.dumps(evenement) + "\n").encode("ascii")
        fd = os.open(chemin, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            # Une ligne précédente tronquée ne doit pas avaler celle-ci
            taille = os.fstat(fd).st_size
            if taille and os.pread(fd, 1, taille - 1) != b"\n":
                ligne = b"\n" + ligne
            while ligne:
                ligne = ligne[os.write(fd, ligne):]
            os.fsync(fd)
        finally:
            os.close(fd)
    except (OSError, TypeError, ValueError):
        return False
    return True


def _decrire(release, etape: str) -> dict:
    content = release.content
    chemin = getattr(content, "torrent_path", None)
    return {
        "etape": etape,
        "release": release.numero,
        "nom": str(content.torrent_name or ""),
        "chemin": os.path.abspath(chemin) if chemin else "",
        "display_name": str(getattr(content, "display_name", None) or ""),
        "tmdb_id": _entier(release.tmdb_id or getattr(content, "tmdb_id", 0)),
        "tracker_id": release.tracker_id,
    }


def preparee(release) -> None:
    """Numérote la release et la note."""
    global _releases_suivies
    _releases_suivies = True
    release.numero = next(_numeros)
    if _fichier():
        _ecrire(_decrire(release, "preparee"))


def envoi(release) -> bool:
    """À appeler avant le POST. Faux : la note est impossible, ne rien envoyer."""
    if not _fichier():
        return True
    archive = getattr(release, "archive_path", "")
    return _ecrire({**_decrire(release, "envoi"),
                    "nom_envoye": getattr(release, "nom_envoye", ""),
                    "tracker": getattr(release, "tracker", ""),
                    "anonyme": bool(getattr(release, "anonyme", False)),
                    "archive": os.path.abspath(archive) if archive else ""})


def en_ligne(release) -> None:
    if _fichier():
        _ecrire({**_decrire(release, "en_ligne"), **_renseignes(release, "nom_enregistre", "corrections")})


def _renseignes(release, *champs) -> dict:
    return {c: getattr(release, c) for c in champs if getattr(release, c, None)}


def progres(release, phase: str, pourcent: int) -> None:
    if _fichier():
        _ecrire({**_decrire(release, "progres"), "phase": phase, "pourcent": pourcent})


def fin(release) -> None:
    if not _fichier() or release.resultat is None:
        return
    detail = _LIENS_RE.sub("<lien>", masquer(release.detail or ""))
    suite, attendre = {}, _entier(getattr(release, "attendre", 0))
    if release.resultat is Resultat.INCERTAIN:
        suite = {"a_reverifier": bool(getattr(release, "a_reverifier", True)),
                 "attendre": attendre}
    elif attendre:  # 429 : le dashboard ne redemande rien avant
        suite = {"attendre": attendre}
    suite.update(_renseignes(release, "deja", "panne_tracker", "motif", "existants"))
    _ecrire({**_decrire(release, "fin"), **suite,
             "resultat": release.resultat.name.lower(), "detail": detail,
             "envoi_parti": bool(release.envoi_parti)})


def echec_avant_release(code) -> None:
    """La commande a échoué avant la moindre release : rien n'a pu être envoyé."""
    if _releases_suivies or not _fichier():
        return
    _ecrire({"etape": "fin", "release": 0, "nom": "", "chemin": "", "resultat": "erreur",
             "detail": f"arrêt avant tout envoi (code {masquer(code)})"})
