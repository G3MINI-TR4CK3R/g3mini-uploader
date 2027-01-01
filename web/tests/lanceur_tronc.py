# -*- coding: utf-8 -*-
"""Le moteur actuel prépare la release ; le tronc du nouveau fait tout le reste.

.torrent, envoi, réponse, mise en seed, vérification et journal : ceux de ``moteur/tronc``.
Pour le banc de comparaison, en attendant que le nouveau moteur prépare lui-même les vidéos.
"""
import json
import os

import lanceur_cli

_NOM = []       # release en cours, pour les pannes qui en visent une


def brancher():
    from common import journal as ancien_journal
    from common.bittorrent import BittorrentData
    from common.resultat import Resultat
    from common.trackers.data import build_tracker_announces, trackers_api_data
    from moteur.tronc import torrent
    from moteur.tronc.envoi import Envoi
    from moteur.tronc.journal import Journal
    from moteur.tronc.livraison import Arret, Livreur
    from moteur.tronc.verification import Parti
    from unit3dup import config_settings
    from unit3dup.media_manager import verification
    from unit3dup.media_manager.common import UserContent
    from unit3dup.media_manager.lot import Lot
    from unit3dup.pvtTracker import Uploader
    from unit3dup.upload import UploadBot

    journal = Journal(os.environ["U3D_RESULT_FILE"], int(os.environ.get("U3D_RESULT_RUN") or 0))
    livreur = Livreur()
    prets = []

    def calculer(content, tracker_name_list, selected_tracker, this_path):
        torrent.preparer(content.torrent_path, content.torrent_name, this_path,
                         build_tracker_announces(tracker_name_list, content.torrent_name),
                         source=trackers_api_data[tracker_name_list[0]]["source"],
                         commentaire=config_settings.user_preferences.TORRENT_COMMENT)

    def retenir(bot, release, nfo_path=None):
        prets.append(Envoi(dict(bot.tracker.data), release.archive_path,
                           Uploader.encode_utf8(nfo_path) if nfo_path else None, bot.tracker_name))

    def traiter(lot, contents, etape, selected_tracker, tracker_archive):
        faites = []
        for content in contents:
            ancienne = BittorrentData("", None, content, {}, "")
            lot.resultats.append(ancienne)
            faites.append(ancienne)
            release = journal.release(content.torrent_name, content.torrent_path,
                                      display_name=content.display_name or "", tmdb_id=int(content.tmdb_id or 0))
            _NOM[:] = [content.torrent_name]
            ancienne.archive_path = os.path.join(tracker_archive, selected_tracker,
                                                 f"{content.torrent_name}.torrent")

            def preparer():
                prets.clear()
                try:
                    etape(ancienne)
                finally:
                    release.tmdb_id = int(ancienne.tmdb_id or content.tmdb_id or 0)
                    release.display_name = content.display_name or ""
                if not prets:
                    raise Arret(ancienne.resultat or Resultat.IGNORE, ancienne.detail)
                return prets.pop()

            try:
                livreur.livrer(release, preparer)
            finally:
                bilan = livreur.bilans[-1]
                ancienne.resultat, ancienne.detail = bilan.resultat, bilan.detail
                ancienne.envoi_parti, ancienne.info_hash = bilan.envoi_parti, bilan.empreinte
        return faites

    def ajouter(lot, content, resultat=None, detail=""):
        """Releases écartées avant tout traitement."""
        ancienne = BittorrentData("", None, content, {}, "", resultat=resultat, detail=detail)
        lot.resultats.append(ancienne)
        release = journal.release(content.torrent_name, content.torrent_path,
                                  display_name=content.display_name or "", tmdb_id=int(content.tmdb_id or 0))
        release.fin(resultat.name.lower(), detail)
        return ancienne

    def revoir(lot, chemin_fiche):
        with open(chemin_fiche, encoding="utf-8") as fichier:
            fiche = json.load(fichier)
        release = journal.release(fiche["nom"], fiche["chemin"])
        lot.resultats.append(livreur.reprendre(release, Parti(
            fiche["chemin"], fiche["nom"], fiche["nom_envoye"], fiche["tracker"],
            torrent.parti(fiche["archive"], fiche["envoye_le"]), fiche["envoye_le"],
            fiche.get("anonyme") is True)))

    def interdit(*args, **kwargs):
        raise AssertionError("le moteur actuel fait encore le travail du tronc")

    for classe, nom in ((Uploader, "upload_t"), (UserContent, "recuperer_torrent"), (UserContent, "get_client"),
                        (Lot, "apres_envoi"), (ancien_journal, "_ecrire")):
        setattr(classe, nom, interdit)
    ancien_journal.echec_avant_release = journal.echec_avant_release
    UserContent.torrent = staticmethod(calculer)
    UploadBot.send = retenir
    Lot.traiter, Lot.ajouter = traiter, ajouter
    verification.revoir = revoir


def poser_pannes(rapport):
    """Les pannes du lanceur actuel qui visent une fonction remplacée."""
    from moteur.tronc import envoi, torrent

    point, _, repere = os.environ.get("BANC_PANNE", "").partition(":")

    def casser(module, nom, erreur):
        original = getattr(module, nom)

        def fonction(*args, **kwargs):
            if repere in _NOM[0]:
                rapport["panne_cli"] = True
                raise erreur
            return original(*args, **kwargs)
        setattr(module, nom, fonction)

    panne = RuntimeError("panne du banc, api_token=cle_bidon")
    if point == "ctrl_c_envoi":
        casser(envoi, "lire", KeyboardInterrupt())
    elif point == "reponse":
        casser(envoi, "lire", panne)
    elif point == "apres_envoi":
        casser(torrent, "recuperer", panne)


def main():
    poser = lanceur_cli.poser_pannes_cli

    def tout_poser(rapport):
        brancher()
        poser(rapport)
        poser_pannes(rapport)

    lanceur_cli.poser_pannes_cli = tout_poser
    lanceur_cli.main()


if __name__ == "__main__":
    main()
