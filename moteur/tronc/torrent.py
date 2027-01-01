# -*- coding: utf-8 -*-
"""Le .torrent : calculé, repris de l'archive, puis remplacé par celui du tracker.

L'archive garde d'abord le .torrent envoyé, puis celui que le tracker en a fait : le seul
qui va en seed. Une archive remplacée reste à côté (``….torrent.<heure>``), car un envoi
incertain ne se vérifie qu'avec le .torrent qui est parti.
"""
import os
import shutil
import tempfile
import time
from datetime import datetime

import bencode2
import torf

from common.trackers.data import download_torrent_from_url

ESSAIS = 3
PAUSE = 2  # secondes, multipliées par le numéro de l'essai
FILS = 4  # pour le calcul
PAS_LE_MEME = "le .torrent du tracker ne correspond pas à celui envoyé"


class TorrentImpossible(Exception):
    """Aucun .torrent ne peut être fait ; le message dit pourquoi."""


# ── Lecture ──────────────────────────────────────────────────────────────────

def lire_info(fichier: str) -> "dict | None":
    """Dictionnaire ``info`` d'un .torrent, ou ``None`` s'il est illisible."""
    try:
        with open(fichier, "rb") as f:
            info = bencode2.bdecode(f.read())[b"info"]
        return info if b"name" in info and b"pieces" in info else None
    except Exception:
        return None


def taille(info: dict) -> int:
    return sum(f[b"length"] for f in info.get(b"files", [info]))


def _contenu(info: dict) -> tuple:
    """Ce que le tracker garde du .torrent envoyé (il ajoute ``entropy``)."""
    fichiers = info.get(b"files")
    if fichiers is not None:
        fichiers = [(f[b"path"], f[b"length"]) for f in fichiers]
    return info.get(b"name"), info.get(b"piece length"), info.get(b"pieces"), info.get(b"length"), fichiers


def _listes(info: dict, chemin: str) -> dict:
    """{fichier sur le disque: taille annoncée}."""
    racine = os.fsencode(chemin)
    if info.get(b"files") is None:
        return {racine: info.get(b"length")}
    return {os.path.join(racine, *f[b"path"]): f[b"length"] for f in info[b"files"]}


def correspond_au_disque(fichier: str, chemin: str, nom: str) -> bool:
    """Lisible, et CHAQUE fichier listé est là, à la même taille.

    Le dossier peut en contenir d'autres, mais le .torrent ne doit lister aucun .torrent :
    il pourrait porter une clé.
    """
    info = lire_info(fichier)
    if not info or not chemin or info[b"name"] != os.fsencode(nom):
        return False
    try:
        listes = _listes(info, chemin)
    except (KeyError, TypeError, IndexError):
        return False
    if os.path.isdir(chemin) and any(f.lower().endswith(b".torrent") for f in listes):
        return False
    return bool(listes) and all(os.path.isfile(f) and os.path.getsize(f) == t for f, t in listes.items())


def perime(fichier: str, chemin: str) -> bool:
    """Contenu modifié depuis ce .torrent : fichier ajouté, ou réécrit à la même taille.

    Un NFO en plus ne compte pas : l'outil a pu l'écrire. Dans le doute, périmé : cela ne
    coûte qu'un nouveau calcul.
    """
    try:
        fait_le = os.stat(fichier).st_mtime_ns
        listes = set(_listes(lire_info(fichier), chemin))
        # ctime : fichier remplacé par un autre plus ancien
        if any(max(e.st_mtime_ns, e.st_ctime_ns) > fait_le for e in map(os.stat, listes)):
            return True
        if not os.path.isdir(chemin):
            return False
        presents = torf.Torrent(path=chemin, exclude_globs=["*.torrent", "*.nfo"]).filepaths
        return any(os.path.normpath(os.fsencode(str(f))) not in listes for f in presents)
    except (OSError, torf.TorfError, AttributeError, KeyError, TypeError):
        return True


def parti(archive: str, envoye_le: str) -> str:
    """L'archive telle qu'elle était au moment de l'envoi (``envoye_le``, date ISO)."""
    try:
        envoi = int(datetime.fromisoformat(envoye_le).timestamp() * 1e9)
        debut = os.path.basename(archive) + "."
        dates = [int(n[len(debut):]) for n in os.listdir(os.path.dirname(archive) or ".")
                 if n.startswith(debut) and n[len(debut):].isdecimal()]
    except (OSError, ValueError, TypeError):
        return archive
    suivantes = [d for d in dates if d > envoi]
    return f"{archive}.{min(suivantes)}" if suivantes else archive


# ── Écriture ─────────────────────────────────────────────────────────────────

def _dater(fichier: str, date_ns: int) -> None:
    """Date lue par ``perime()``. Refusée par certains montages : celle du jour reste."""
    try:
        os.utime(fichier, ns=(date_ns, date_ns))
    except OSError:
        pass


def _provisoire(archive: str) -> str:
    """À côté de l'archive, pour la remplacer d'un coup."""
    descripteur, fichier = tempfile.mkstemp(suffix=".part", dir=os.path.dirname(archive) or ".")
    os.close(descripteur)
    return fichier


def _remplacer(provisoire: str, archive: str, date_ns: "int | None" = None) -> None:
    """``mkstemp`` crée en 0600 : l'archive garde ses droits habituels, si le montage le permet."""
    try:
        if os.path.exists(archive):
            shutil.copymode(archive, provisoire)
        else:
            os.chmod(provisoire, 0o644)
    except OSError:
        pass
    if date_ns is not None:
        _dater(provisoire, date_ns)
    os.replace(provisoire, archive)


def _effacer(fichier: str) -> None:
    if os.path.exists(fichier):
        os.remove(fichier)


def _mettre_de_cote(archive: str) -> None:
    """Garde le .torrent remplacé. Illisible, ou nom trop long : il sera écrasé."""
    if lire_info(archive):
        try:
            os.rename(archive, f"{archive}.{time.time_ns()}")
        except OSError:
            pass


def _annoncees(torrent: dict) -> list:
    brut = torrent.get(b"announce-list") or [[torrent.get(b"announce", b"")]]
    return [[url.decode(errors="replace").rstrip("/") for url in niveau] for niveau in brut]


def _annoncer(fichier: str, annonces: list) -> None:
    """Pose les annonces sans recalculer les morceaux, si elles ont changé."""
    with open(fichier, "rb") as f:
        torrent = bencode2.bdecode(f.read())
    if _annoncees(torrent) == [[url.rstrip("/") for url in niveau] for niveau in annonces]:
        return
    torrent[b"announce-list"] = [[url.encode() for url in niveau] for niveau in annonces]
    torrent[b"announce"] = torrent[b"announce-list"][0][0]
    provisoire = _provisoire(fichier)
    try:
        with open(provisoire, "wb") as f:
            f.write(bencode2.bencode(torrent))
        _remplacer(provisoire, fichier, os.stat(fichier).st_mtime_ns)
    finally:
        _effacer(provisoire)


def _existant(chemin: str, nom: str, archive: str) -> "str | None":
    """L'archive d'abord, puis un .torrent laissé dans le dossier."""
    candidats = [archive]
    if os.path.isdir(chemin):
        dedans = sorted(n for n in os.listdir(chemin) if n.lower().endswith(".torrent"))
        dedans.sort(key=lambda n: n != f"{nom}.torrent")
        candidats += [os.path.join(chemin, n) for n in dedans]
    return next((c for c in candidats if os.path.isfile(c) and correspond_au_disque(c, chemin, nom)
                 and not perime(c, chemin)), None)


def preparer(chemin: str, nom: str, archive: str, annonces: list, *, source: str,
             commentaire: str = "", avancer=None) -> None:
    """Écrit dans ``archive`` le .torrent à envoyer. Le calcul n'est refait que s'il le faut.

    ``annonces`` : adresses par niveau, avec la clé du compte. ``avancer(pourcent)``.
    """
    if not annonces:
        raise TorrentImpossible("adresse du tracker ou PID absent des Paramètres")
    os.makedirs(os.path.dirname(archive), exist_ok=True)
    existant = _existant(chemin, nom, archive)
    if existant:
        if existant != archive:
            _mettre_de_cote(archive)
            shutil.copy2(existant, archive)
        _annoncer(archive, annonces)
        return

    # Date du début : un fichier modifié pendant le calcul rend le .torrent périmé
    debut = time.time_ns()
    # Un .torrent resté dans le dossier porte une clé : jamais partagé
    torrent = torf.Torrent(path=chemin, trackers=annonces, exclude_globs=["*.torrent"])
    torrent.name, torrent.source, torrent.private = nom, source, True
    torrent.comment, torrent.created_by = commentaire, "G3MINI Uploader"

    def suivre(_torrent, _fichier, fait, total):  # ne rend rien : une valeur arrêterait le calcul
        avancer(fait * 100 // total)
    try:
        torrent.generate(threads=FILS, interval=1, callback=suivre if avancer else None)
        provisoire = _provisoire(archive)
        try:
            torrent.write(provisoire, overwrite=True)
            _mettre_de_cote(archive)
            _remplacer(provisoire, archive, debut)
        finally:
            _effacer(provisoire)
    except torf.TorfError as exc:
        raise TorrentImpossible(f"calcul du .torrent impossible : {exc}") from None


def recuperer(lien: str, archive: str, annonces: list, *, cle: str, entetes: dict,
              lever_429: bool = False) -> str:
    """L'archive devient le .torrent du tracker, s'il a le même contenu que celui envoyé.

    « » si c'est fait, sinon la raison : l'archive reste alors intacte. ``lever_429`` : un
    429 lève ``TropDeRequetes``, sans nouvel essai.
    """
    envoye = lire_info(archive)
    provisoire = _provisoire(archive)
    try:
        for essai in range(1, ESSAIS + 1):
            recu = (download_torrent_from_url(lien, provisoire, api_token=cle or None, headers=entetes,
                                              lever_429=lever_429) and lire_info(provisoire))
            if recu:
                break
            if essai < ESSAIS:
                time.sleep(PAUSE * essai)
        else:
            return f"le .torrent du tracker n'a pas pu être téléchargé ({ESSAIS} essais)"
        if not envoye or _contenu(recu) != _contenu(envoye):
            return PAS_LE_MEME
        if annonces:
            _annoncer(provisoire, annonces)
        _remplacer(provisoire, archive, os.stat(archive).st_mtime_ns)
        return ""
    finally:
        _effacer(provisoire)
