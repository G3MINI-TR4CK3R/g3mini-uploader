# -*- coding: utf-8 -*-
"""Remise en seed d'une release déjà sur le tracker (``-reseed`` et ``-remettre``).

Le titre, TMDB et la taille ne servent qu'à trouver des candidats : seule la preuve
(chaque fichier à la bonne taille, puis toutes les pièces SHA-1) autorise l'ajout.
Rien n'est envoyé au tracker, aucun fichier local n'est modifié, et l'archive des
.torrent n'est pas touchée.
"""
import hashlib
import json
import math
import os
import tempfile
import time
from types import SimpleNamespace

import bencode2
import requests

from common import journal, title
from common.external_services.theMovieDB.core.api import DbOnline
from common.resultat import ArretUtilisateur, Resultat
from common.trackers.data import (entete_cle, StatutRefuse, TropDeRequetes, download_torrent_from_url,
                                  get_credentials_for_release, refus_compte,
                                  trackers_api_data)

from unit3dup import config_settings
from unit3dup.media_manager.common import ESSAIS_TORRENT, PAUSE_TORRENT
from unit3dup.pvtTracker import ENTETES
from unit3dup.release_normalizer import unaccent_integrale

ESSAIS_SANS_LISTE = 5  # .torrent téléchargés au plus par contenu, sans liste de fichiers
PAUSE_ENTRE_TORRENTS = 1  # secondes
PROFONDEUR = 3  # niveaux de dossiers explorés sous une racine
BLOC = 1 << 20
DELAI_LECTURE = 15  # secondes


class _Echec(Exception):
    """Le tracker n'a pas donné de quoi conclure.

    ``tracker`` : « cle » (clé refusée) ou « panne » si le tracker est en cause et non
    cette release ; noté au journal, le dashboard arrête alors le lot.
    """

    def __init__(self, message: str, tracker: str = ""):
        super().__init__(message)
        self.tracker = tracker


class _NonProuve(Exception):
    """Les fichiers locaux ne sont pas ceux du .torrent. ``rang`` : le plus précis gagne."""

    def __init__(self, rang: int, raison: str):
        super().__init__(raison)
        self.rang = rang


_INTROUVABLES = (0, "fichiers introuvables sur le disque")
_INCOMPLETS = (1, "fichiers incomplets ou de taille différente")
_DIFFERENTS = (2, "contenu différent : les pièces ne correspondent pas")


# ── Tracker ───────────────────────────────────────────────────────────────────

def _lire(url: str, cle: str, params: dict | None = None) -> dict:
    try:
        reponse = requests.get(url, headers={**ENTETES, **entete_cle(cle)}, params=params, timeout=DELAI_LECTURE)
    except requests.RequestException as exc:
        # Le texte de l'exception contient la clé : type seulement
        raise _Echec(f"tracker injoignable ({type(exc).__name__})", "panne") from None
    if reponse.status_code == 429:
        raise TropDeRequetes(reponse)
    if reponse.status_code == 404:
        raise _Echec("release introuvable sur le tracker")
    if reponse.status_code != 200:
        code = reponse.status_code
        cause = "cle" if code in (401, 403) else "panne" if code >= 500 else ""
        raise _Echec(f"le tracker répond HTTP {code}", cause)
    try:
        corps = reponse.json()
    except ValueError:
        corps = None
    if not isinstance(corps, dict):
        raise _Echec("réponse illisible du tracker", "panne")
    return corps


def _telecharger(lien: str, cle: str, fichier: str) -> dict:
    """Le .torrent tel que le tracker le sert, announces comprises ; son ``info``.

    Le fichier est effacé aussitôt lu : il porte le PID, et la preuve peut être longue.
    """
    for essai in range(1, ESSAIS_TORRENT + 1):
        cause = "panne"
        os.close(os.open(fichier, os.O_WRONLY | os.O_CREAT, 0o600))
        try:
            if download_torrent_from_url(lien, fichier, api_token=cle, headers=dict(ENTETES),
                                         lever_429=True, lever_statut=True):
                with open(fichier, "rb") as source:
                    octets = source.read()
                info = bencode2.bdecode(octets)[b"info"]
                if b"name" in info:
                    return {"octets": octets, "info": info}
        except TropDeRequetes:
            raise
        except StatutRefuse as exc:
            if exc.code in (401, 403):
                raise _Echec(f"le tracker refuse le .torrent (HTTP {exc.code})", "cle") from None
            cause = "" if exc.code == 404 else "panne"
        except Exception:
            pass  # pas un .torrent (page HTML…)
        finally:
            os.remove(fichier)
        if essai < ESSAIS_TORRENT:
            time.sleep(PAUSE_TORRENT * essai)
    raise _Echec(f"le .torrent du tracker n'a pas pu être téléchargé ({ESSAIS_TORRENT} essais)", cause)


def _attributs(url: str, cle: str, numero) -> dict:
    corps = _lire(f"{url}/api/torrents/{numero}", cle)
    return (corps.get("data") or corps).get("attributes") or {}


def _compte_du_nom(url: str, numero, nom: str, cle: str, attributs: dict) -> tuple[str, str]:
    """(lien du .torrent, clé) du compte de l'équipe de ``nom``.

    ``attributs`` a été lu avec ``cle``. Le lien porte le PID de qui le lit : pour
    l'autre compte, la release est relue avec sa clé.
    """
    refus = refus_compte(nom)
    if refus:
        raise _Echec(f"{refus}, rien n'est remis en seed")
    _, voulue = get_credentials_for_release(nom)
    if voulue != cle:
        attributs = _attributs(url, voulue, numero)
    lien = str(attributs.get("download_link") or "")
    if not lien:
        raise _Echec("le tracker ne donne pas le lien du .torrent")
    return lien, voulue


# ── .torrent ──────────────────────────────────────────────────────────────────

def _composant(brut: bytes) -> str:
    nom = os.fsdecode(brut)
    if nom in ("", ".", "..") or "/" in nom or os.sep in nom or "\0" in nom:
        raise _Echec("chemin refusé dans le .torrent")
    return nom


def _analyser(info: dict) -> tuple[str, list]:
    """(nom, [(composants sous ce nom, taille)]) ; un fichier seul n'a aucun composant."""
    if b"pieces" not in info or b"file tree" in info or info.get(b"meta version") == 2:
        raise _Echec(".torrent BitTorrent v2 ou hybride : non pris en charge")
    nom = _composant(info[b"name"])
    if b"files" in info:
        if any(b"p" in f.get(b"attr", b"") for f in info[b"files"]):
            raise _Echec(".torrent avec fichiers de bourrage : non pris en charge")
        fichiers = []
        for f in info[b"files"]:
            chemin = [_composant(c) for c in f[b"path"]]
            if not chemin:
                raise _Echec("chemin refusé dans le .torrent")
            fichiers.append((chemin, f[b"length"]))
    else:
        fichiers = [([], info[b"length"])]
    total, piece = sum(taille for _, taille in fichiers), info[b"piece length"]
    if total <= 0 or piece <= 0 or len(info[b"pieces"]) != 20 * math.ceil(total / piece):
        raise _Echec(".torrent incohérent")
    return nom, fichiers


# ── Fichiers locaux ───────────────────────────────────────────────────────────

def _candidats(nom: str, chemins: list, racines: list) -> list[str]:
    """Ce qui porte exactement ce nom : chemins connus, puis racines et leurs sous-dossiers."""
    trouves: dict = {}

    def noter(chemin):
        trouves.setdefault(os.path.realpath(chemin), os.path.abspath(chemin))

    for chemin in [*chemins, *racines]:
        if os.path.basename(os.path.normpath(chemin)) == nom and os.path.exists(chemin):
            noter(chemin)
    vus: dict = {}  # dossier réel → niveau le plus haut déjà exploré
    for racine in racines:
        file = [(racine, 0)]
        for dossier, niveau in file:  # la liste s'allonge pendant le parcours
            reel = os.path.realpath(dossier)
            if vus.get(reel, PROFONDEUR) <= niveau:
                continue
            vus[reel] = niveau
            try:
                with os.scandir(dossier) as entrees:
                    for entree in entrees:
                        if entree.name == nom:
                            noter(entree.path)
                        if niveau + 1 < PROFONDEUR and entree.is_dir(follow_symlinks=False):
                            file.append((entree.path, niveau + 1))
            except OSError:
                continue
    return list(trouves.values())


def _pieces_egales(fichiers: list, piece: int, pieces: bytes, avancer) -> bool:
    total, lu, numero = sum(t for _, t in fichiers), 0, 0
    empreinte, reste = hashlib.sha1(), piece
    for chemin, taille in fichiers:
        with open(chemin, "rb") as source:
            while taille:
                bloc = source.read(min(BLOC, taille, reste))
                if not bloc:
                    return False
                empreinte.update(bloc)
                taille, reste, lu = taille - len(bloc), reste - len(bloc), lu + len(bloc)
                if not reste:
                    if empreinte.digest() != pieces[numero:numero + 20]:
                        return False
                    empreinte, reste, numero = hashlib.sha1(), piece, numero + 20
                avancer(lu * 100 // total)
    return reste == piece or empreinte.digest() == pieces[numero:numero + 20]


def _suivi(release, phase: str):
    """Note la progression dans le journal, au plus une ligne par pour cent."""
    tranche = [-1]

    def avancer(pourcent: int) -> None:
        if pourcent > tranche[0]:
            tranche[0] = pourcent
            journal.progres(release, phase, pourcent)

    return avancer


def _prouver(release, info: dict, nom: str, fichiers: list, chemins: list, racines: list) -> str:
    """Le chemin local dont le contenu est exactement celui du .torrent."""
    echec = _INTROUVABLES
    for candidat in _candidats(nom, chemins, racines):
        attendus = [(os.path.join(candidat, *parties) if parties else candidat, taille)
                    for parties, taille in fichiers]
        presents = [(c, t) for c, t in attendus if os.path.isfile(c)]
        if len(presents) < len(attendus) or any(os.path.getsize(c) != t for c, t in presents):
            if presents:
                echec = max(echec, _INCOMPLETS)
            continue
        try:
            if _pieces_egales(attendus, info[b"piece length"], info[b"pieces"],
                              _suivi(release, "lecture")):
                return candidat
        except OSError as exc:
            echec = max(echec, (1, f"lecture des fichiers impossible ({type(exc).__name__})"))
            continue
        echec = max(echec, _DIFFERENTS)
    raise _NonProuve(*echec)


# ── Client ────────────────────────────────────────────────────────────────────

_ETATS = {"en_seed": "en seed", "arrete": "arrêté", "erreur": "en erreur",
          "fichiers_manquants": "fichiers manquants", "verification": "en vérification",
          "telechargement": "en téléchargement", "deplacement": "en déplacement"}


def _qbittorrent() -> bool:
    return str(config_settings.torrent_client_config.TORRENT_CLIENT or "").lower() == "qbittorrent"


def _deja_la(release, etat: str) -> None:
    """Le torrent est dans le client : on n'y touche pas, on dit où il en est."""
    release.deja = True
    release.resultat = Resultat.EN_SEED if etat == "en_seed" else Resultat.PAS_EN_SEED
    release.detail = f"déjà dans le client : {_ETATS.get(etat, etat)} (rien changé)"


def _prouver_et_seeder(lot, release, lien: str, cle: str, chemins: list, racines: list) -> None:
    with tempfile.TemporaryDirectory(prefix="u3d-remise-") as dossier:
        torrent = _telecharger(lien, cle, os.path.join(dossier, "release.torrent"))
    info = torrent["info"]
    nom, fichiers = _analyser(info)
    empreinte = hashlib.sha1(bencode2.bencode(info)).hexdigest()

    if lot._client is None:
        lot._client = lot._connecter()
    etat = lot._client.etat_du_torrent(empreinte)
    if etat:
        return _deja_la(release, etat)

    candidat = _prouver(release, info, nom, fichiers, chemins, racines)
    release.content = SimpleNamespace(**{**vars(release.content), "torrent_name": nom,
                                         "torrent_path": candidat, "file_name": candidat})
    _seeder_qbittorrent(lot._client, release, torrent["octets"], empreinte)


def _seeder_qbittorrent(client, release, octets: bytes, empreinte: str) -> None:
    """Ajout arrêté, revérification, démarrage seulement si qBittorrent a tout."""
    etat = client.etat_du_torrent(empreinte)  # ajouté pendant la lecture ?
    if etat:
        return _deja_la(release, etat)
    try:
        if not client.ajouter_arrete(octets, release.content):
            etat = client.etat_du_torrent(empreinte)
            if etat:
                return _deja_la(release, etat)
            release.resultat, release.detail = Resultat.PAS_EN_SEED, "qBittorrent a refusé l'ajout"
            return
        release.resultat, release.detail = client.reverifier_et_demarrer(
            empreinte, _suivi(release, "client"))
    except ArretUtilisateur:
        raise
    except Exception as exc:
        release.resultat = Resultat.PAS_EN_SEED
        release.detail = (f"le client torrent a échoué ({type(exc).__name__}) ; "
                          "un torrent ajouté reste arrêté")


# ── Bouton de l'Inventaire (-remettre) ────────────────────────────────────────

def remettre(lot, chemin_fiche: str) -> None:
    """``-remettre`` : la fiche du dashboard donne le numéro et où chercher (sans secret).

    L'Inventaire liste les envois du compte principal : sa clé, quel que soit le tag.
    """
    with open(chemin_fiche, encoding="utf-8") as fichier:
        fiche = json.load(fichier)
    numero = int(fiche["tracker_id"])
    content = SimpleNamespace(torrent_name=f"torrent {numero}", torrent_path="", file_name="",
                              display_name="", tmdb_id=0)
    release = lot.ajouter(content)
    release.tracker_id = str(numero)

    def action():
        if not _qbittorrent():
            release.resultat, release.detail = Resultat.ERREUR, "réservé à qBittorrent"
            return
        donnees = trackers_api_data["GEMINI"]
        url, cle = str(donnees["url"] or "").rstrip("/"), donnees["api_key"]
        try:
            attributs = _attributs(url, cle, numero)
            content.torrent_name = str(attributs.get("name") or content.torrent_name)
            lien = str(attributs.get("download_link") or "")
            if not lien:
                raise _Echec("le tracker ne donne pas le lien du .torrent")
            _prouver_et_seeder(lot, release, lien, cle, fiche.get("chemins") or [],
                               fiche.get("racines") or [])
        except TropDeRequetes as exc:
            release.resultat, release.detail, release.attendre = Resultat.ERREUR, str(exc), exc.attendre
        except _NonProuve as exc:
            release.resultat, release.detail = Resultat.PAS_EN_SEED, str(exc)
        except _Echec as exc:
            release.resultat, release.detail = Resultat.ERREUR, str(exc)
            release.panne_tracker = exc.tracker

    try:
        lot.proteger(release, action)
    finally:
        journal.fin(release)


# ── -reseed ───────────────────────────────────────────────────────────────────

def _fichiers_locaux(chemin: str) -> list[tuple[str, int]]:
    tous = ([chemin] if os.path.isfile(chemin) else
            [os.path.join(dossier, nom) for dossier, _, noms in os.walk(chemin) for nom in noms])
    return [(os.path.basename(f), os.path.getsize(f)) for f in tous if os.path.isfile(f)]


def _fichiers_annonces(torrent: dict) -> list[tuple[str, int]] | None:
    """(nom, taille) des fichiers que la recherche annonce, ou None."""
    try:
        return [(str(f["name"]).rsplit("/", 1)[-1], int(f["size"]))
                for f in torrent["attributes"]["files"]] or None
    except (KeyError, TypeError, ValueError):
        return None


def _candidats_du_tracker(lot, content, url: str, cle: str) -> list[dict]:
    """Releases qui pourraient être ce contenu : même TMDB (ou titre), taille possible."""
    trouve = DbOnline(media=content, category=content.category,
                      no_title=lot.cli.notitle).media_result
    params = {"perPage": 100}
    if trouve.video_id:
        params["tmdbId"] = trouve.video_id
    else:
        titre = title.Guessit(lot.cli.notitle or content.display_name).guessit_title
        params["name"] = unaccent_integrale(titre).replace("-", " ")
    corps = _lire(f"{url}/api/torrents/filter", cle, params)

    presents = _fichiers_locaux(content.torrent_path)
    locale = sum(taille for _, taille in presents)  # avant l'ensemble : les doublons comptent
    presents = set(presents)
    seul = os.path.isfile(content.torrent_path)
    candidats = []
    for torrent in corps.get("data") or []:
        attributs = torrent.get("attributes") or {}
        try:
            taille = int(attributs.get("size"))
        except (TypeError, ValueError):
            continue
        # Un dossier peut contenir plus que le .torrent (NFO…), jamais moins
        annonces = _fichiers_annonces(torrent)
        # Sans un seul téléchargement : un fichier annoncé absent ici, ce n'est pas elle
        if annonces and not presents.issuperset(annonces):
            continue
        if attributs.get("download_link") and (taille == locale if seul else taille <= locale):
            autre_nom = str(attributs.get("name", "")).casefold() != content.torrent_name.casefold()
            candidats.append(((autre_nom, locale - taille), torrent))
    return [torrent for _, torrent in sorted(candidats, key=lambda c: c[0])]


def _reseed_une(lot, release, tracker_name: str) -> None:
    content = release.content
    if lot._pas_avant > time.monotonic():
        release.resultat = Resultat.ERREUR
        release.detail = "non interrogée : le tracker demande d'attendre (HTTP 429)"
        return
    url = str(trackers_api_data[tracker_name.upper()]["url"] or "").rstrip("/")
    _, cle = get_credentials_for_release(content.torrent_name)
    non_prouve, erreur = None, None
    sans_liste, laisses = 0, 0
    try:
        for rang, torrent in enumerate(_candidats_du_tracker(lot, content, url, cle)):
            if _fichiers_annonces(torrent) is None:
                if sans_liste == ESSAIS_SANS_LISTE:
                    laisses += 1
                    continue
                sans_liste += 1
            if rang:
                time.sleep(PAUSE_ENTRE_TORRENTS)
            release.content = content
            release.tracker_id = str(torrent.get("id") or "")
            chemins = [content.torrent_path]
            try:
                attributs = torrent["attributes"]
                lien, cle_du_nom = _compte_du_nom(url, torrent.get("id"), str(attributs.get("name") or ""),
                                                  cle, attributs)
                _prouver_et_seeder(lot, release, lien, cle_du_nom,
                                   chemins, [c for c in chemins if os.path.isdir(c)])
                # Le bilan garde le nom local, et dit quelle release du tracker c'est
                distante = f"release du tracker : {torrent['attributes'].get('name')}"
                release.detail = f"{distante} ; {release.detail}" if release.detail else distante
                release.content = content
                return
            except _NonProuve as exc:
                if non_prouve is None or exc.rang > non_prouve.rang:
                    non_prouve = exc
            except _Echec as exc:
                erreur = exc
    except TropDeRequetes as exc:
        lot._pas_avant = time.monotonic() + exc.attendre
        release.resultat, release.detail, release.attendre = Resultat.ERREUR, str(exc), exc.attendre
        return
    except _Echec as exc:
        erreur = exc
    release.content, release.tracker_id = content, ""
    if laisses:
        erreur = _Echec(f"limite de {ESSAIS_SANS_LISTE} téléchargements atteinte : "
                        f"{laisses} candidat(s) non essayé(s)")
    if erreur:
        release.resultat, release.detail = Resultat.ERREUR, str(erreur)
    else:
        release.resultat = Resultat.IGNORE
        release.detail = str(non_prouve or "aucune release correspondante sur le tracker")


def reseed(lot, contents: list, tracker_name: str) -> None:
    """Une release à la fois : une erreur sur l'une n'arrête pas les autres."""
    for content in contents:
        release = lot.ajouter(content)
        try:
            lot.proteger(release, lambda: _reseed_une(lot, release, tracker_name))
        finally:
            journal.fin(release)
