# -*- coding: utf-8 -*-
"""Traitement d'un lot : une release à la fois, mise en seed juste après son envoi.

Une erreur sur une release devient son résultat et le lot continue ; seul un
arrêt voulu par l'utilisateur (``ArretUtilisateur``, Ctrl-C) arrête tout.
Un envoi resté incertain est vérifié une fois sur le tracker (``verification.py``).
"""
import argparse
import math
import os
import sys
import time

from rich.markup import escape

from common import journal
from common.bittorrent import BittorrentData
from common.resultat import ArretUtilisateur, QuestionSansReponse, Resultat, masquer
from common.trackers.data import get_credentials_for_release

from unit3dup import config_settings
from unit3dup.media import Media
from unit3dup.media_manager import verification
from unit3dup.media_manager.common import UserContent
from unit3dup.pvtTracker import ENTETES

from view import custom_console


def reouvrir_stdin() -> None:
    """``exit()`` ferme stdin avant de lever SystemExit : la suite doit pouvoir lire."""
    if sys.stdin is not None and sys.stdin.closed:
        sys.stdin = open(0, "r", closefd=False)


def description(exc: BaseException) -> str:
    if isinstance(exc, SystemExit):
        return f"arrêt du programme pendant le traitement (code {masquer(exc.code)})"
    return f"{type(exc).__name__}: {masquer(exc)}"


class ClientInjoignable(Exception):
    """La connexion au client torrent a échoué."""


class Lot:
    def __init__(self, cli: argparse.Namespace, resultats: list | None = None):
        self.cli = cli
        # Complétée avant chaque traitement : elle reste juste même si tout s'arrête.
        self.resultats = resultats if resultats is not None else []
        self._client = None
        self._pas_avant = 0.0  # 429 : pas de vérification avant (horloge monotone)

    def ajouter(self, content: Media, resultat: Resultat | None = None, detail: str = "") -> BittorrentData:
        release = BittorrentData(
            tracker_response="", torrent_response=None, content=content,
            tracker_message={}, archive_path="", resultat=resultat, detail=detail,
        )
        self.resultats.append(release)
        journal.preparee(release)
        journal.fin(release)  # sans effet tant que le résultat n'est pas connu
        return release

    def traiter(self, contents: list[Media], etape, selected_tracker: str,
                tracker_archive: str) -> list[BittorrentData]:
        """``etape(release)`` prépare et envoie ; le seed suit si le tracker a accepté."""
        releases = []
        for content in contents:
            release = self.ajouter(content)
            releases.append(release)

            def envoyer():
                dossier = os.path.join(tracker_archive, selected_tracker)
                os.makedirs(dossier, exist_ok=True)
                release.archive_path = os.path.join(dossier, f"{content.torrent_name}.torrent")
                etape(release)
                if release.resultat is None:
                    if release.tracker_response:
                        self.apres_envoi(release, selected_tracker)
                    else:
                        release.resultat = Resultat.IGNORE

            def verifier():
                reste = self._pas_avant - time.monotonic()
                if reste > 0:
                    release.attendre = math.ceil(reste)
                    release.detail += " ; vérification remise à plus tard (HTTP 429)"
                    return
                time.sleep(verification.PAUSE_VERIFICATION)
                verification.verifier(self, release)
                if release.attendre:
                    self._pas_avant = time.monotonic() + release.attendre

            try:
                self.proteger(release, envoyer)
                # Jamais atteint après un arrêt voulu : il remonte
                if release.resultat is Resultat.INCERTAIN:
                    self.proteger(release, verifier)
            finally:
                journal.fin(release)
        return releases

    def proteger(self, release: BittorrentData, action) -> None:
        """Une erreur devient le résultat de la release ; seul un arrêt voulu remonte."""
        try:
            action()
        except (KeyboardInterrupt, ArretUtilisateur):
            self._echec(release, "interrompu par l'utilisateur")
            raise
        except QuestionSansReponse as exc:
            detail = f"envoi automatique : {exc}, rien n'est parti"
            if release.envoi_parti or release.tracker_response:
                self._echec(release, detail)
            else:
                release.resultat, release.detail = Resultat.IGNORE, detail
                custom_console.bot_warning_log(escape(detail))
        except (Exception, SystemExit) as exc:
            reouvrir_stdin()
            self._echec(release, description(exc))

    def _echec(self, release: BittorrentData, detail: str) -> None:
        """Une release en ligne (ou peut-être) ne devient jamais une simple erreur."""
        custom_console.bot_error_log(escape(f"[Lot] {release.content.torrent_name} : {detail}"))
        if release.resultat is not None:
            return
        if release.tracker_response:
            release.resultat = Resultat.PAS_EN_SEED
            release.voulu = bool(self.cli.noseed)
        elif release.envoi_parti:
            release.resultat = Resultat.INCERTAIN
        else:
            release.resultat = Resultat.ERREUR
        release.detail = detail

    def apres_envoi(self, release: BittorrentData, selected_tracker: str) -> None:
        """Récupère le .torrent du tracker (et lui seul), puis le met en seed."""
        raison = self.recuperer(release, release.tracker_response, selected_tracker)
        self.seeder(release, raison)

    def recuperer(self, release: BittorrentData, lien: str, selected_tracker: str,
                  lever_429: bool = False) -> str | None:
        """L'archive devient le .torrent du tracker ; sinon rend la raison."""
        _, api_key = get_credentials_for_release(release.nom_envoye)
        return UserContent.recuperer_torrent(
            lien,
            release.archive_path,
            api_token=api_key or None,
            headers=ENTETES,
            comparer=True,
            tracker_name=selected_tracker,
            release_name=release.nom_envoye,
            lever_429=lever_429,
        )

    def seeder(self, release: BittorrentData, raison: str | None) -> None:
        """Met en seed une release en ligne ; ``raison`` : pourquoi c'est impossible."""
        if raison:
            custom_console.bot_warning_log(f"[Torrent] {raison}")

        if self.cli.noseed:
            release.resultat, release.voulu, release.detail = Resultat.PAS_EN_SEED, True, "-noseed"
            custom_console.bot_warning_log("No seeding active. Done.")
        elif raison:
            release.resultat, release.detail = Resultat.PAS_EN_SEED, raison
        else:
            self._mettre_en_seed(release)

    @staticmethod
    def _connecter():
        try:
            client = UserContent.get_client()
        except ArretUtilisateur:
            raise
        except (Exception, SystemExit) as exc:
            reouvrir_stdin()
            raise ClientInjoignable("client torrent injoignable") from exc
        if client is None:
            raise ClientInjoignable("client torrent injoignable")
        return client

    def _mettre_en_seed(self, release: BittorrentData) -> None:
        nom = config_settings.torrent_client_config.TORRENT_CLIENT
        custom_console.bot_warning_log(f"\nSending torrent to the {nom.upper()} client ... Please wait")
        # Le même client sert tout le lot ; reconnecté une fois si l'appel échoue.
        for essai in (1, 2):
            try:
                if self._client is None:
                    self._client = self._connecter()
                info_hash = self._client.send_to_client(
                    tracker_data_response=release.tracker_response,
                    torrent=release.torrent_response,
                    content=release.content,
                    archive_path=release.archive_path,
                )
                release.info_hash = info_hash or ""
                release.resultat, release.detail = self._client.confirmer(info_hash)
                break
            except ArretUtilisateur:
                raise
            except (Exception, SystemExit) as exc:
                reouvrir_stdin()
                self._client = None
                custom_console.bot_error_log(
                    escape(f"Error sending torrent {release.content.torrent_name}: {description(exc)}")
                )
                if essai == 2:
                    release.resultat = Resultat.PAS_EN_SEED
                    release.detail = ("client torrent injoignable" if isinstance(exc, ClientInjoignable)
                                      else f"le client torrent a échoué : {description(exc)}")

        if release.resultat is not Resultat.EN_SEED and release.detail:
            custom_console.bot_error_log(escape(f"[Torrent] Pas en seed : {release.detail}"))
