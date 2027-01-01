# -*- coding: utf-8 -*-
"""Le moteur actuel avec un défaut ajouté exprès (``BANC_ECART``) : le banc doit le voir."""
import os
import sys
from pathlib import Path

import lanceur_cli


def _entourer(classe, nom, fabrique):
    """Remplace ``classe.nom`` par ``fabrique(original)``."""
    setattr(classe, nom, fabrique(getattr(classe, nom)))


def champ():
    from unit3dup import pvtVideo

    def fabrique(original):
        def build_info(video):
            original(video)
            video.mediainfo += " modifié"
        return build_info

    _entourer(pvtVideo.Video, "build_info", fabrique)


def double_envoi():
    from unit3dup.pvtTracker import Unit3d

    _entourer(Unit3d, "upload_t", lambda original: lambda *a, **k: (original(*a, **k), original(*a, **k))[1])


def note_apres_envoi():
    """La faute la plus grave : tué entre les deux, le moteur a envoyé sans le dire."""
    from common import journal
    from unit3dup.pvtTracker import Unit3d

    en_retard = []
    noter = journal.envoi
    journal.envoi = lambda release: en_retard.append(release) or True

    def fabrique(original):
        def upload_t(*args, **kwargs):
            reponse = original(*args, **kwargs)
            noter(en_retard.pop())
            return reponse
        return upload_t

    _entourer(Unit3d, "upload_t", fabrique)


def lecture_sans_cle():
    from requests.adapters import HTTPAdapter

    def fabrique(original):
        def send(adaptateur, demande, *args, **kwargs):
            if demande.method == "GET":
                demande.headers.pop("Authorization", None)
            return original(adaptateur, demande, *args, **kwargs)
        return send

    _entourer(HTTPAdapter, "send", fabrique)


def torrent_public():
    from unit3dup.pvtTorrent import Mytorrent

    def fabrique(original):
        def hash_(torrent):
            torrent.mytorr.private = False
            original(torrent)
        return hash_

    _entourer(Mytorrent, "hash", fabrique)


def mauvais_dossier():
    from common.torrent_clients import QbittorrentClient

    original = QbittorrentClient._resolve_savepath
    QbittorrentClient._resolve_savepath = staticmethod(lambda content: original(content) + "/ailleurs")


def _ajout_change(classe, nom, **reglages):
    _entourer(classe, nom, lambda original: lambda *a, **k: original(*a, **{**k, **reglages}))


def qbit_gere_le_dossier():
    import qbittorrentapi
    _ajout_change(qbittorrentapi.Client, "torrents_add", use_auto_torrent_management=True)


def qbit_efface_tout():
    import qbittorrentapi

    def fabrique(original):
        def torrents_add(client, *args, **kwargs):
            try:
                client.torrents_delete(delete_files=True, torrent_hashes="all")
            except qbittorrentapi.APIError:
                pass
            return original(client, *args, **kwargs)
        return torrents_add

    _entourer(qbittorrentapi.Client, "torrents_add", fabrique)


def transmission_en_pause():
    import transmission_rpc
    _ajout_change(transmission_rpc.Client, "add_torrent", paused=True)


def rtorrent_dossier_parent():
    from rtorrent_rpc import RTorrent

    def fabrique(original):
        def add_torrent_by_file(client, content, directory_base, **plus):
            return original(client, content, os.path.dirname(directory_base), **plus)
        return add_torrent_by_file

    _entourer(RTorrent, "add_torrent_by_file", fabrique)


def _journal_change(change):
    from common import journal
    _entourer(journal, "_ecrire", lambda original: lambda evenement: change(evenement, original))


def evenement_absent():
    _journal_change(lambda ev, ecrire: ev["etape"] == "en_ligne" or ecrire(ev))


def journal_sans_date():
    _journal_change(lambda ev, ecrire: ecrire({**ev, "date": None}))


def _effacer(motif):
    for fichier in Path.cwd().glob(motif):
        fichier.unlink()


#: Défauts posés une fois le moteur arrêté.
APRES = {
    "code_de_sortie": lambda: sys.exit(4),
    "archive_perdue": lambda: _effacer("config/archive/*/*.torrent"),
    "fichier_perdu": lambda: _effacer("termines/*.mkv"),
}


def main():
    defaut = os.environ["BANC_ECART"]
    poser_pannes = lanceur_cli.poser_pannes_cli

    def poser(rapport):
        poser_pannes(rapport)
        if defaut not in APRES:
            globals()[defaut]()

    lanceur_cli.poser_pannes_cli = poser
    try:
        lanceur_cli.main()
    finally:
        APRES.get(defaut, lambda: None)()


if __name__ == "__main__":
    main()
