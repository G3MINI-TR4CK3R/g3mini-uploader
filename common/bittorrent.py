# -*- coding: utf-8 -*-

from dataclasses import dataclass, field
from unit3dup.pvtTorrent import Mytorrent
from unit3dup.media import Media
from common.resultat import Resultat


@dataclass
class BittorrentData:
    tracker_response: str  # lien du .torrent, si le tracker a accepté l'envoi
    torrent_response: Mytorrent | None
    content: Media
    tracker_message: dict
    archive_path: str
    resultat: Resultat | None = None
    detail: str = ""
    envoi_parti: bool = False  # l'envoi est parti, ou a pu partir
    voulu: bool = False  # arrêt demandé par l'utilisateur (-noup, -noseed) : une réussite
    numero: int = 0  # rang dans le journal des résultats
    tracker_id: str = ""  # numéro du torrent sur le tracker
    tmdb_id: int = 0
    info_hash: str = ""  # torrent ajouté à qBittorrent
    # De quoi vérifier plus tard un envoi resté sans réponse
    nom_envoye: str = ""
    tracker: str = ""
    envoye_le: str = ""  # date avec fuseau
    anonyme: bool = False  # valeur postée avec l'envoi
    a_reverifier: bool = True  # incertain : une autre vérification a un sens
    attendre: int = 0  # secondes demandées par le tracker (429)
    motif: str = ""  # catégorie d'un refus, lue dans la réponse (unit3dup/reponse.py)
    existants: list = field(default_factory=list)  # releases déjà en ligne : {"id", "name"}
    nom_enregistre: str = ""  # nom gardé par le tracker, s'il l'a corrigé
    corrections: list = field(default_factory=list)
