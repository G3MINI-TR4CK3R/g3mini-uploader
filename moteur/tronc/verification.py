# -*- coding: utf-8 -*-
"""Envoi incertain : chercher sur le tracker si la release y est, avec la preuve qu'elle
vient de nous. Des lectures seulement : rien n'est jamais envoyé ici.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta

import requests

from common import config_settings
from common.trackers.data import (TropDeRequetes, entete_cle, get_credentials_for_release, refus_compte,
                                  trackers_api_data)
from moteur.tronc import torrent
from moteur.tronc.envoi import ENTETES

ECART_HORLOGES = timedelta(minutes=2)
DELAI = 15  # secondes


class Introuvable(Exception):
    """Toujours pas de réponse. ``revoir`` : une autre vérification a un sens."""

    def __init__(self, raison: str, revoir: bool = True, attendre: int = 0):
        super().__init__(raison)
        self.revoir, self.attendre = revoir, attendre


@dataclass(frozen=True)
class Parti:
    """L'envoi à retrouver, tel qu'il est noté dans le journal."""
    chemin: str
    nom: str          # du fichier ou dossier
    nom_envoye: str
    tracker: str
    archive: str
    envoye_le: str    # date ISO avec fuseau
    anonyme: bool = False


def _lire(url: str, cle: str, params: "dict | None" = None) -> dict:
    try:
        reponse = requests.get(url, headers={**ENTETES, **entete_cle(cle)}, params=params, timeout=DELAI)
    except requests.RequestException as exc:
        raise Introuvable(f"tracker injoignable ({type(exc).__name__})") from None
    if reponse.status_code == 429:
        trop = TropDeRequetes(reponse)
        raise Introuvable(str(trop), attendre=trop.attendre)
    if reponse.status_code != 200:
        raise Introuvable(f"le tracker répond HTTP {reponse.status_code}")
    try:
        corps = reponse.json()
    except ValueError:
        corps = None
    if not isinstance(corps, dict):
        raise Introuvable("réponse illisible du tracker")
    return corps


def _pseudo(url: str, cle: str) -> str:
    """Pseudo du compte de cette clé : le réglage, sinon le tracker."""
    reglages = config_settings.tracker_config
    regle = str(reglages.Gemini_USERNAME or "").strip()
    if cle == reglages.Gemini_APIKEY and regle:
        return regle
    corps = _lire(f"{url}/api/user", cle)
    noeud = corps.get("data") or {}
    attributs = noeud.get("attributes") or {}
    return str(attributs.get("username") or attributs.get("name") or noeud.get("username")
               or noeud.get("name") or corps.get("username") or corps.get("name") or "")


def _date(texte) -> "datetime | None":
    """Date avec fuseau, ou ``None`` : sans fuseau, rien ne se compare."""
    try:
        date = datetime.fromisoformat(str(texte).replace("Z", "+00:00"))
    except ValueError:
        return None
    return date if date.tzinfo else None


def _prouver(attributs: dict, envoi: Parti, url: str, cle: str) -> None:
    """Même nom et même taille ne suffisent pas : un autre a pu l'envoyer."""
    envoyeur = str(attributs.get("uploader") or "").strip()
    if envoyeur and envoyeur.casefold() != "anonymous":
        pseudo = _pseudo(url, cle)
        if not pseudo:
            raise Introuvable("pseudo du compte introuvable : rien ne prouve que l'envoi vient de nous")
        if envoyeur.casefold() != pseudo.casefold():
            raise Introuvable("sur le tracker, mais envoyée par un autre compte", revoir=False)
    elif not envoi.anonyme:
        raise Introuvable("sur le tracker sans envoyeur nommé, alors que notre envoi n'était pas "
                          "anonyme : rien ne prouve que l'envoi vient de nous", revoir=False)
    else:
        creee, envoyee = _date(attributs.get("created_at")), _date(envoi.envoye_le)
        if not creee or not envoyee or creee < envoyee - ECART_HORLOGES:
            raise Introuvable("sur le tracker, mais rien ne prouve que l'envoi vient de nous", revoir=False)


def retrouver(envoi: Parti) -> "tuple[str, str]":
    """(numéro sur le tracker, lien du .torrent ou « »). ``Introuvable`` : pas de preuve."""
    info = torrent.lire_info(envoi.archive)
    if not info:
        raise Introuvable("archive .torrent absente ou illisible", revoir=False)
    if not torrent.correspond_au_disque(envoi.archive, envoi.chemin, envoi.nom):
        raise Introuvable("fichiers absents ou modifiés sur le disque", revoir=False)
    taille = str(torrent.taille(info))

    donnees = trackers_api_data.get(envoi.tracker.upper())
    if not donnees or not donnees["url"]:
        raise Introuvable("tracker absent de la configuration", revoir=False)
    url = donnees["url"].rstrip("/")
    refus = refus_compte(envoi.nom_envoye)
    if refus:
        raise Introuvable(refus)
    _, cle = get_credentials_for_release(envoi.nom_envoye)
    corps = _lire(f"{url}/api/torrents/filter", cle, {"name": envoi.nom_envoye, "perPage": 100})
    for trouvee in corps.get("data") or []:
        attributs = trouvee.get("attributes") or {}
        if (str(attributs.get("name", "")).casefold() == envoi.nom_envoye.casefold()
                and str(attributs.get("size")) == taille):
            _prouver(attributs, envoi, url, cle)
            return str(trouvee.get("id") or ""), str(attributs.get("download_link") or "")
    raise Introuvable("introuvable sur le tracker (ou pas encore approuvée)")
