# -*- coding: utf-8 -*-
"""Envoi incertain : aller voir sur le tracker si la release y est, et la mettre en seed.

Rien n'est jamais envoyé au tracker ici : des lectures seulement. La recherche se
fait avec ``requests`` (pas ``Tracker._get``, qui dort sur un 429 et quitte), avec
la clé du compte qui a fait l'envoi.
"""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import requests
from rich.markup import escape

from common import journal
from common.bittorrent import BittorrentData
from common.resultat import Resultat
from common.trackers.data import (TropDeRequetes, entete_cle, get_credentials_for_release,
                                  refus_compte, trackers_api_data)

from unit3dup import config_settings
from unit3dup.media_manager.common import PAS_LE_MEME, UserContent
from unit3dup.pvtTracker import ENTETES

from view import custom_console

PAUSE_VERIFICATION = 5  # secondes entre un envoi incertain et sa vérification, pendant le lot
ECART_HORLOGES = timedelta(minutes=2)
DELAI_RECHERCHE = 15  # secondes


class _Incertain(Exception):
    """Toujours pas de réponse. ``revoir`` : une autre vérification a un sens."""

    def __init__(self, raison: str, revoir: bool = True, attendre: int = 0):
        super().__init__(raison)
        self.revoir, self.attendre = revoir, attendre


def _lire(url: str, cle: str, params: dict | None = None) -> dict:
    try:
        reponse = requests.get(url, headers={**ENTETES, **entete_cle(cle)}, params=params,
                               timeout=DELAI_RECHERCHE)
    except requests.RequestException as exc:
        # Le texte de l'exception contient la clé : type seulement
        raise _Incertain(f"tracker injoignable ({type(exc).__name__})") from None
    if reponse.status_code == 429:
        raise TropDeRequetes(reponse)
    if reponse.status_code != 200:
        raise _Incertain(f"le tracker répond HTTP {reponse.status_code}")
    try:
        corps = reponse.json()
    except ValueError:
        corps = None
    if not isinstance(corps, dict):
        raise _Incertain("réponse illisible du tracker")
    return corps


def _pseudo(url: str, cle: str) -> str:
    """Pseudo du compte de cette clé (comme l'inventaire : réglage, sinon /api/user)."""
    reglages = config_settings.tracker_config
    regle = str(reglages.Gemini_USERNAME or "").strip()
    if cle == reglages.Gemini_APIKEY and regle:
        return regle
    corps = _lire(f"{url}/api/user", cle)
    noeud = corps.get("data") or {}
    attributs = noeud.get("attributes") or {}
    return str(attributs.get("username") or attributs.get("name")
               or noeud.get("username") or noeud.get("name")
               or corps.get("username") or corps.get("name") or "")


def _date(texte) -> datetime | None:
    """Date avec fuseau, ou None : sans fuseau, rien ne se compare."""
    try:
        date = datetime.fromisoformat(str(texte).replace("Z", "+00:00"))
    except ValueError:
        return None
    return date if date.tzinfo else None


def _chercher(release: BittorrentData, taille: int) -> dict:
    """La release du tracker qui est la nôtre : même nom, même taille, et une preuve."""
    donnees = trackers_api_data.get(release.tracker.upper())
    if not donnees or not donnees["url"]:
        raise _Incertain("tracker absent de la configuration", revoir=False)
    url = donnees["url"].rstrip("/")
    refus = refus_compte(release.nom_envoye)
    if refus:
        raise _Incertain(refus)
    _, cle = get_credentials_for_release(release.nom_envoye)
    corps = _lire(f"{url}/api/torrents/filter", cle,
                  {"name": release.nom_envoye, "perPage": 100})

    trouvee = None
    for torrent in corps.get("data") or []:
        attributs = torrent.get("attributes") or {}
        if (str(attributs.get("name", "")).casefold() == release.nom_envoye.casefold()
                and str(attributs.get("size")) == str(taille)):
            trouvee = torrent
            break
    if trouvee is None:
        raise _Incertain("introuvable sur le tracker (ou pas encore approuvée)")

    attributs = trouvee["attributes"]
    envoyeur = str(attributs.get("uploader") or "").strip()
    if envoyeur and envoyeur.casefold() != "anonymous":
        pseudo = _pseudo(url, cle)
        if not pseudo:
            raise _Incertain("pseudo du compte introuvable : rien ne prouve que l'envoi vient de nous")
        if envoyeur.casefold() != pseudo.casefold():
            raise _Incertain("sur le tracker, mais envoyée par un autre compte", revoir=False)
    elif not release.anonyme:
        raise _Incertain("sur le tracker sans envoyeur nommé, alors que notre envoi n'était pas "
                         "anonyme : rien ne prouve que l'envoi vient de nous", revoir=False)
    else:
        creee, envoyee = _date(attributs.get("created_at")), _date(release.envoye_le)
        if not creee or not envoyee or creee < envoyee - ECART_HORLOGES:
            raise _Incertain("sur le tracker, mais rien ne prouve que l'envoi vient de nous",
                             revoir=False)
    return trouvee


def verifier(lot, release: BittorrentData) -> None:
    """Met en seed la release d'un envoi incertain, si le tracker prouve qu'elle y est.

    Sinon elle reste incertaine, avec la raison. Une fois la preuve faite, la
    suite est celle d'un envoi réussi (``Lot``).
    """
    cause = release.detail
    nom = release.content.torrent_name
    try:
        info = UserContent._lire_info(release.archive_path)
        if not info:
            raise _Incertain("archive .torrent absente ou illisible", revoir=False)
        if not UserContent._correspond_au_disque(release.archive_path, release.content):
            raise _Incertain("fichiers absents ou modifiés sur le disque", revoir=False)
        taille = sum(f[b"length"] for f in info.get(b"files", [info]))
        trouvee = _chercher(release, taille)

        lien = str(trouvee["attributes"].get("download_link") or "")
        raison = (lot.recuperer(release, lien, release.tracker, lever_429=True) if lien
                  else "le tracker ne donne pas le lien du .torrent")
        if raison == PAS_LE_MEME:
            raise _Incertain(raison, revoir=False)
    except (_Incertain, TropDeRequetes) as exc:
        if isinstance(exc, TropDeRequetes):
            exc = _Incertain(str(exc), attendre=exc.attendre)
        release.detail = f"{cause} ; {exc}" if cause else str(exc)
        release.a_reverifier, release.attendre = exc.revoir, exc.attendre
        custom_console.bot_warning_log(escape(f"[Vérification] {nom} : {exc}"))
        return

    custom_console.bot_log(escape(f"[Vérification] {nom} : retrouvée sur le tracker"))
    release.tracker_response, release.tracker_id = lien, str(trouvee.get("id") or "")
    release.resultat, release.detail = None, ""
    journal.en_ligne(release)
    lot.seeder(release, raison)


def revoir(lot, chemin_fiche: str) -> None:
    """``-verifier`` : revérifie la release décrite par la fiche du dashboard (sans secret)."""
    with open(chemin_fiche, encoding="utf-8") as fichier:
        fiche = json.load(fichier)
    content = SimpleNamespace(
        torrent_name=fiche["nom"], torrent_path=fiche["chemin"], file_name=fiche["chemin"],
        display_name=fiche.get("display_name", ""), tmdb_id=fiche.get("tmdb_id", 0),
    )
    release = lot.ajouter(content)
    release.archive_path = UserContent.torrent_parti(fiche["archive"], fiche["envoye_le"])
    release.tracker = fiche["tracker"]
    release.nom_envoye, release.envoye_le = fiche["nom_envoye"], fiche["envoye_le"]
    release.anonyme = fiche.get("anonyme") is True
    release.resultat, release.envoi_parti = Resultat.INCERTAIN, True
    try:
        lot.proteger(release, lambda: verifier(lot, release))
    finally:
        journal.fin(release)
