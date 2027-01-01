# -*- coding: utf-8 -*-
"""Numéros TMDB retenus par titre : donnés à la main, puis acceptés par le tracker.

Jamais un numéro deviné. Il ne ressert que pour le même titre, le même genre et la même
année ; au moindre doute, la recherche habituelle décide. Le tracker dit que le titre ne va
pas avec la fiche : le numéro est suspendu jusqu'à ce que l'utilisateur en redonne un.
"""
import logging
import re
import threading
from datetime import datetime

from core import db, saisons

_log = logging.getLogger("core.numeros")
_CLE_ETAT = "numeros_tmdb"
_verrou = threading.Lock()
_ECRIT_RE = re.compile(r"\{tmdb-(\d+)\}", re.I)
_ACCEPTES = ("en_seed", "pas_en_seed")
generation = 0          # change avec les numéros : l'envoi automatique rejuge ce qu'il a écarté
REFUS_TITRE = "titre_tmdb"      # motif du refus « le titre ne va pas avec la fiche »


def tous() -> dict:
    """{clé: {id, genre, colle, titre, annee, le, suspendu}} ; vide si la base est illisible."""
    try:
        return db.db_state_get(_CLE_ETAT)
    except Exception as exc:
        _log.warning("Numéros TMDB retenus illisibles : %s", type(exc).__name__)
        return {}


def _lire(item: dict) -> "tuple[str, object] | None":
    """(genre, titre lu) d'une release ; ``None`` sans titre utilisable."""
    from core.tmdb_search import _TV_TYPES, _item_search_type

    if item.get("type") not in ("file", "season", "integrale"):
        return None
    genre = item.get("tmdb_genre") or ("tv" if _item_search_type(item) in _TV_TYPES else "movie")
    titre = saisons.titres().lire(str(item.get("name") or ""), "film" if genre == "movie" else "")
    # Un film sans année écrite : « Titre » et « Titre 3D » s'y confondent
    if genre == "movie" and not titre.annee:
        return None
    # « Episode 05 » : rien qui dise de quelle œuvre il s'agit
    return (genre, titre) if titre.entiers and titre.mots else None


def _numero(valeur) -> int:
    return valeur if type(valeur) is int and valeur > 0 else 0


def pour(item: dict, connus: "dict | None" = None) -> "dict | None":
    """Le numéro retenu pour cette release, seulement s'il n'y a aucun doute."""
    connus = tous() if connus is None else connus
    lu = _lire(item) if connus else None
    if lu is None:
        return None
    genre, titre = lu
    memes = [e for e in connus.values() if e["genre"] == genre and e["colle"] in titre.entiers]
    exact = next((e for e in memes if e["annee"] == titre.annee), None)
    if exact is None or exact.get("suspendu"):
        return None
    # Sans année écrite, une autre œuvre du même titre suffit à faire douter
    if not titre.annee and any(e["id"] != exact["id"] for e in memes):
        return None
    ecrit = _ECRIT_RE.search(str(item.get("name") or ""))
    return None if ecrit and int(ecrit[1]) != exact["id"] else exact


def suivre(item: dict, releases: list) -> None:
    """Après un envoi : retient le numéro saisi et accepté, suspend celui que le tracker refuse."""
    global generation
    saisi = _numero(item.get("tmdb_saisi"))
    refuses = {r.get("tmdb_id") for r in releases
               if r.get("outcome") == "refuse" and r.get("motif") == REFUS_TITRE}
    # Le numéro vraiment parti (journal de la CLI) doit être celui qui a été saisi
    accepte = saisi and saisi not in refuses and any(
        r.get("outcome") in _ACCEPTES and r.get("tmdb_id") == saisi for r in releases)
    if not (accepte or refuses):
        return
    lu = _lire(item)
    if lu is None:
        return
    genre, titre = lu
    nom = item.get("custom_name")
    if nom and not item.get("tmdb_genre"):
        from core.tmdb_search import genre_du_nom
        if genre == "movie" and genre_du_nom(nom) == "tv":
            return      # envoyé comme épisode : le nom sur le disque ne le dit pas

    with _verrou:
        connus = db.db_state_get(_CLE_ETAT)
        colle = min(titre.entiers, key=len)
        cle = "|".join((genre, colle, titre.annee))
        ancien = connus.get(cle)
        if accepte:
            if ancien and ancien["id"] == saisi and not ancien.get("suspendu"):
                return
            connus[cle] = {"id": saisi, "genre": genre, "colle": colle, "titre": titre.ecrit,
                           "annee": titre.annee, "le": datetime.now().isoformat(), "suspendu": False}
            _log.info("Numéro TMDB %d retenu pour %r", saisi, titre.ecrit)
        elif ancien and ancien["id"] in refuses and not ancien.get("suspendu"):
            ancien["suspendu"] = True
            _log.warning("Numéro TMDB %d de %r suspendu : refusé par le tracker",
                         ancien["id"], titre.ecrit)
        else:
            return
        db.db_state_set(_CLE_ETAT, connus)
    generation += 1


def liste() -> list:
    """Pour la page Config, par titre."""
    return sorted(({"cle": cle, **{c: e.get(c) for c in ("id", "genre", "titre", "annee", "le", "suspendu")}}
                   for cle, e in tous().items()), key=lambda e: (e["titre"].lower(), e["annee"]))


def oublier(cle: str) -> bool:
    global generation
    with _verrou:
        connus = db.db_state_get(_CLE_ETAT)
        if connus.pop(cle, None) is None:
            return False
        db.db_state_set(_CLE_ETAT, connus)
    generation += 1
    return True
