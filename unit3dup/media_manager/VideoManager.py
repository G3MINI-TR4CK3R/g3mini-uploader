# -*- coding: utf-8 -*-
import argparse
import os
import re

from rich.markup import escape

from common.external_services.theMovieDB.core.api import DbOnline
from common.bittorrent import BittorrentData
from common.resultat import ArretUtilisateur, Resultat, envoi_automatique, sans_question
from common.trackers.data import refus_compte
from common.utility import ManageTitles

from unit3dup.media_manager.common import UserContent
from unit3dup.media_manager.lot import Lot
from unit3dup.upload import A_LA_MAIN, UploadBot, origine_francaise
from unit3dup import config_settings
from unit3dup.pvtVideo import Video
from unit3dup.media import Media

from view import custom_console

_PARENT_YEAR_RE = re.compile(r'(?:^|[._\s])([12][0-9]{3})(?:[._\s]|$)')


def _year_from_parents(file_path: str) -> int | None:
    """Remonte les dossiers parents (jusqu'à 2 niveaux) pour trouver une année manquante."""
    path = os.path.dirname(os.path.abspath(file_path)) if file_path else None
    for _ in range(2):
        if not path:
            break
        name = os.path.basename(path)
        m = _PARENT_YEAR_RE.search(name)
        if m:
            return int(m.group(1))
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return None


class VideoManager:

    def __init__(self, contents: list[Media], cli: argparse.Namespace, lot: Lot | None = None):
        """
        Initialize the VideoManager with the given contents

        Args:
            contents (list): List of content media objects
            cli (argparse.Namespace): user flag Command line
            lot (Lot): suivi des résultats et mise en seed
        """

        self.torrent_found:bool = False
        self.contents: list[Media] = contents
        self.cli: argparse = cli
        self.lot = lot or Lot(cli)

    def process(self, selected_tracker: str, tracker_name_list: list, tracker_archive: str) -> list[BittorrentData]:
        """
           Process the video contents to filter duplicates and create torrents

           Returns:
               list: un BittorrentData (avec son résultat) par contenu
        """

        # -multi : no announce_list . One announce for multi tracker
        if self.cli.mt:
            tracker_name_list = [selected_tracker.upper()]

        return self.lot.traiter(
            self.contents,
            lambda release: self._traiter(release, selected_tracker, tracker_name_list),
            selected_tracker,
            tracker_archive,
        )

    def _traiter(self, release: BittorrentData, selected_tracker: str, tracker_name_list: list) -> None:
        content = release.content
        torrent_filepath = release.archive_path

        # Filter contents based on existing torrents or duplicates
        if not UserContent.is_preferred_language(content=content):
            release.resultat, release.detail = Resultat.IGNORE, "langue non voulue"
            return

        if self.cli.watcher:
            if os.path.exists(torrent_filepath):
                custom_console.bot_log(f"Watcher Active.. skip the old upload '{content.file_name}'")
                release.resultat, release.detail = Resultat.IGNORE, "déjà traitée par le watcher"
                return

        # Avant le torrent (long hachage, archive du watcher) ; avec -confirm, la question suffit
        unit3d_up = UploadBot(content=content, tracker_name=selected_tracker, cli = self.cli)
        unit3d_up.classer()
        if not self.cli.noup:
            raison = unit3d_up.raison_a_confirmer()
            # Avec -confirm, la question suffit ; une numérotation à la main ne se confirme pas
            if raison == A_LA_MAIN or (raison and not getattr(self.cli, 'confirm', False)
                                       and not unit3d_up.fiche_peut_lever(raison)):
                self._a_confirmer(release, raison)
                return

        # Compte à moitié réglé : refus avant le long hachage, sauf si -notitle change le nom
        if not self.cli.noup and not self.cli.notitle and refus_compte(""):
            refus = refus_compte(unit3d_up._nom_prevu())
            if refus:
                self._sans_compte(release, refus)
                return

        release.torrent_response = UserContent.torrent(content=content, tracker_name_list=tracker_name_list,
                                                       selected_tracker=selected_tracker, this_path=torrent_filepath)

        # Skip(S) if it is a duplicate or let the user choose to continue (C)
        if (self.cli.duplicate or config_settings.user_preferences.DUPLICATE_ON
                and UserContent.is_duplicate(content=content, tracker_name=selected_tracker,
                                             cli=self.cli)):
            release.resultat = Resultat.DOUBLON
            return

        # Override TMDB ID from dashboard env var (set by web/core/job.py)
        _env_tmdb = os.environ.get("U3D_TMDB_ID", "").strip()
        if _env_tmdb.isdigit() and int(_env_tmdb) > 0:
            content.tmdb_id = int(_env_tmdb)

        # Search for VIDEO ID — utilise l'année du nom de fichier ou des dossiers parents
        year_hint = content.guess_filename.guessit_year or _year_from_parents(content.file_name)
        db_online = DbOnline(media=content, category=content.category, no_title=self.cli.notitle,
                             year=year_hint)
        db = db_online.media_result

        # If it is 'None' we skipped the imdb search (-notitle)
        if not db:
            release.resultat, release.detail = Resultat.IGNORE, "TMDB absent"
            return
        # Sans numéro (SKIP_TMDB, cache d'une recherche passée) : pas d'envoi sans personne
        if envoi_automatique() and not db.video_id:
            release.resultat = Resultat.IGNORE
            release.detail = "envoi automatique : numéro TMDB introuvable, rien n'est parti"
            custom_console.bot_warning_log(escape(release.detail))
            return

        if content.category == "tv" and db.year:
            content.release_year = db.year

        # Update display name with Serie Title when requested by the user (-notitle)
        if self.cli.notitle:
            # Add generated metadata to the display_title
            if self.cli.gentitle:
                content.display_name = (f"{db_online.media_result.result.get_title()} "
                                        f"{db_online.media_result.year} ")
                content.display_name+= " " + content.generate_title
            else:
                # otherwise keep the old meta_data and add the new display_title to it
                 print()
                 content.display_name = (f"{db_online.media_result.result.get_title()}"
                                         f" {db_online.media_result.year} {content.guess_title}")

        # Get meta from the media video
        video_info = Video(media=content, tmdb_id=db.video_id, trailer_key=db.trailer_key)
        video_info.build_info()
        # print the title will be shown on the torrent page
        custom_console.bot_log(f"'DISPLAYNAME'...{{{content.display_name}}}\n")

        genre_ids, tv_show_type = db_online.get_classification_hints(db)
        release.tmdb_id = db.video_id

        fiche = getattr(db, "result", None) or getattr(db_online, "fiche", None)
        unit3d_up.film = content.category == "movie" and fiche is not None
        unit3d_up.origine = origine_francaise(fiche)

        # Get the data
        payload = unit3d_up.data(
            show_id=db.video_id,
            imdb_id=db.imdb_id,
            show_keywords_list=db.keywords_list,
            video_info=video_info,
            genre_ids=genre_ids,
            tv_show_type=tv_show_type,
        )
        if payload is None:
            if getattr(unit3d_up, "raison", ""):      # pas une erreur : rien à relancer
                self._retirer_archive_watcher(torrent_filepath)
                self._a_confirmer(release, unit3d_up.raison)
                return
            release.resultat = Resultat.ERREUR
            upload_name = unit3d_up.tracker.data.get("name")
            if len(unit3d_up.supports) > 1:
                release.detail = (f"deux supports dans le nom « {upload_name} » ({' et '.join(unit3d_up.supports)}) : "
                                  f"n'en garder qu'un, rien n'est parti")
            else:
                release.detail = (f"type introuvable : le nom « {upload_name} » n'indique aucune "
                                  f"source reconnue (WEB, BluRay, DVD, HDTV…), rien n'est parti")
            custom_console.bot_error_log(escape(release.detail))
            return

        # ── Confirmation interactive (-confirm) ───────────────────────
        release_name = unit3d_up.tracker.data.get("name", content.display_name)
        refus = "" if self.cli.noup else refus_compte(release_name)
        if refus:       # le nom final n'est pas celui prévu
            self._retirer_archive_watcher(torrent_filepath)
            self._sans_compte(release, refus)
            return
        raison = "" if self.cli.noup else unit3d_up.raison_a_confirmer(release_name)
        if raison != A_LA_MAIN and getattr(self.cli, 'confirm', False):
            if raison:      # répondre oui vaut confirmation
                custom_console.bot_warning_log(f"  À vérifier : {raison}")
            if not self._confirmer(content, release_name):
                release.resultat, release.detail = Resultat.IGNORE, "upload non confirmé"
                if raison:
                    self._retirer_archive_watcher(torrent_filepath)
                return
        elif raison:        # après la fiche TMDB (ou un nom changé par -notitle)
            self._retirer_archive_watcher(torrent_filepath)
            self._a_confirmer(release, raison)
            return

        # Don't upload if -noup is set to True
        if self.cli.noup:
            custom_console.bot_warning_log(f"No Upload active. Done.")
            release.resultat, release.detail, release.voulu = Resultat.IGNORE, "-noup", True
            return

        nfo_path, nfo_generated = self._trouver_nfo(content)

        # Send to the tracker
        # Vérifier que le NFO existe avant l'envoi
        if nfo_path:
            if os.path.isfile(nfo_path):
                custom_console.bot_log(f"[NFO] Envoi du fichier NFO au tracker: {nfo_path}")
            else:
                custom_console.bot_warning_log(f"[NFO] Fichier NFO introuvable avant l'envoi: {nfo_path}")
                nfo_path = None
        else:
            custom_console.bot_warning_log(f"[NFO] Aucun fichier NFO à envoyer")

        try:
            unit3d_up.send(release, nfo_path=nfo_path)
        finally:
            # Supprimer UNIQUEMENT le NFO temporaire généré par le script (ne pas supprimer les .nfo existants)
            if nfo_generated and nfo_path and os.path.isfile(nfo_path):
                try:
                    os.remove(nfo_path)
                    custom_console.bot_log(f"[NFO] Fichier NFO temporaire supprimé: {nfo_path}")
                except Exception as e:
                    custom_console.bot_warning_log(f"[NFO] Impossible de supprimer le NFO temporaire: {e}")

    @staticmethod
    def _a_confirmer(release: BittorrentData, raison: str) -> None:
        release.resultat = Resultat.A_CONFIRMER
        suite = "" if raison == A_LA_MAIN else "à confirmer depuis le dashboard, "
        release.detail = f"{raison} — {suite}rien n'est parti"
        custom_console.bot_warning_log(escape(release.detail))

    @staticmethod
    def _sans_compte(release: BittorrentData, refus: str) -> None:
        release.resultat, release.detail = Resultat.ERREUR, f"{refus}, rien n'est parti"
        custom_console.bot_error_log(escape(release.detail))

    def _retirer_archive_watcher(self, torrent_filepath: str) -> None:
        """L'archive écrite pendant ce passage ferait passer la release pour « déjà traitée »."""
        if self.cli.watcher and os.path.isfile(torrent_filepath):
            os.remove(torrent_filepath)

    @staticmethod
    def _confirmer(content: Media, release_name: str) -> bool:
        sans_question("confirmation demandée")
        custom_console.rule("[bold cyan]Validation release[/bold cyan]")
        custom_console.bot_log(f"  Fichier      : {content.display_name}")
        custom_console.bot_question_log(
            f"\n  Release name : {release_name}\n\n"
            f"  Confirmer l'upload ? [o/N] : "
        )
        try:
            answer = input().strip().lower()
        except KeyboardInterrupt:
            custom_console.bot_error_log("\nOpération annulée par l'utilisateur.")
            raise ArretUtilisateur() from None
        if answer not in ("o", "oui", "y", "yes"):
            custom_console.bot_warning_log(f"  ✗ Upload annulé → {release_name}\n")
            custom_console.rule()
            return False
        custom_console.bot_log(f"  ✓ Upload confirmé → {release_name}\n")
        custom_console.rule()
        return True

    @staticmethod
    def _trouver_nfo(content: Media) -> tuple[str | None, bool]:
        """Recherche ou génère le NFO. Retourne (chemin, True si créé par nous → à supprimer)."""
        nfo_path = None
        nfo_generated = False   # True si c'est nous qui l'avons créé → à supprimer après

        # Déterminer le chemin du fichier média et son répertoire
        # Pour un torrent pack, utiliser directement le dossier pour trouver le NFO
        if content.torrent_pack:
            media_file_path = content.torrent_path
        else:
            media_file_path = content.file_name if content.file_name else content.torrent_path

        if not media_file_path:
            custom_console.bot_warning_log(f"[NFO] Aucun chemin média disponible pour générer le NFO")
        else:
            # Convertir en chemin absolu
            media_file_path = os.path.abspath(media_file_path)

            # Déterminer si c'est un fichier ou un dossier
            if os.path.isdir(media_file_path):
                # Cas d'un dossier (release pack)
                media_dir = media_file_path

                # Chercher un fichier .nfo dans le dossier (n'importe quel .nfo)
                nfo_files = [f for f in os.listdir(media_dir) if f.lower().endswith('.nfo')]

                if nfo_files:
                    # Utiliser le premier .nfo trouvé dans le dossier
                    nfo_path = os.path.join(media_dir, nfo_files[0])
                    custom_console.bot_log(f"[NFO] Fichier NFO existant trouvé et utilisé: {nfo_path}")
                    # nfo_generated reste False → on ne supprimera pas ce fichier
                else:
                    # Aucun NFO trouvé → en générer un temporaire
                    nfo_filename = f"{content.torrent_name}.nfo"
                    nfo_path = os.path.join(media_dir, nfo_filename)
                    custom_console.bot_log(f"[NFO] Aucun NFO trouvé, génération du fichier NFO temporaire: {nfo_path}")
                    from common.mediainfo import MediaFile
                    try:
                        # Chercher le premier fichier vidéo dans le dossier
                        video_files = [f for f in os.listdir(media_dir) 
                                     if ManageTitles.filter_ext(f)]
                        if video_files:
                            video_file_path = os.path.join(media_dir, video_files[0])
                            media_file = MediaFile(video_file_path)
                            if Video.generate_nfo_file(media_file, nfo_path):
                                custom_console.bot_log(f"[NFO] Fichier NFO temporaire généré avec succès")
                                nfo_generated = True  # Marquer comme temporaire → à supprimer après
                            else:
                                custom_console.bot_warning_log(f"[NFO] Échec de la génération du NFO")
                                nfo_path = None
                        else:
                            custom_console.bot_warning_log(f"[NFO] Aucun fichier vidéo trouvé dans le dossier pour générer le NFO")
                            nfo_path = None
                    except Exception as e:
                        custom_console.bot_warning_log(f"[NFO] Erreur lors de la génération du NFO: {e}")
                        nfo_path = None
            elif os.path.isfile(media_file_path):
                # Cas d'un fichier unique
                file_dir = os.path.dirname(media_file_path)
                file_base = os.path.splitext(os.path.basename(media_file_path))[0]
                nfo_candidate = os.path.join(file_dir, f"{file_base}.nfo")

                if os.path.isfile(nfo_candidate):
                    nfo_path = nfo_candidate
                    custom_console.bot_log(f"[NFO] Fichier NFO existant trouvé et utilisé: {nfo_path}")
                else:
                    # Générer un NFO temporaire
                    nfo_path = nfo_candidate
                    custom_console.bot_log(f"[NFO] Aucun NFO trouvé, génération du fichier NFO temporaire: {nfo_path}")
                    from common.mediainfo import MediaFile
                    try:
                        media_file = MediaFile(media_file_path)
                        if Video.generate_nfo_file(media_file, nfo_path):
                            custom_console.bot_log(f"[NFO] Fichier NFO temporaire généré avec succès")
                            nfo_generated = True
                        else:
                            custom_console.bot_warning_log(f"[NFO] Échec de la génération du NFO")
                            nfo_path = None
                    except Exception as e:
                        custom_console.bot_warning_log(f"[NFO] Erreur lors de la génération du NFO: {e}")
                        nfo_path = None
            else:
                custom_console.bot_warning_log(f"[NFO] Chemin média invalide (ni fichier ni dossier): {media_file_path}")

        return nfo_path, nfo_generated
