# -*- coding: utf-8 -*-
"""Films, séries et packs : nom, doutes, .torrent, doublons, fiche TMDB, captures, formulaire.

Mêmes règles et même ordre que la CLI. Aucune lecture de la console ni des variables
``U3D_*`` : tout vient de la demande, et une question passe par ``Questions``.
"""
import os
import re

from common import config_settings
from common.resultat import Resultat
from common.trackers.data import build_tracker_announces, refus_compte, trackers_api_data
from moteur.modules.video import formulaire
from moteur.modules.video.contenu import langue_voulue, lire
from moteur.modules.video.doublons import Doublons
from moteur.modules.video.fiche import NUMERO_MAX, Fiche
from moteur.modules.video.nom import A_LA_MAIN, Nom, origine_francaise
from moteur.tronc import torrent
from moteur.tronc.demande import Demande
from moteur.tronc.envoi import Envoi
from moteur.tronc.journal import Release
from moteur.tronc.livraison import Arret
from moteur.tronc.questions import Questions
from unit3dup.media import Media
from unit3dup.pvtVideo import Video

__all__ = ["lire", "preparer"]

_ANNEE = re.compile(r"(?:^|[._\s])([12][0-9]{3})(?:[._\s]|$)")
# Ce texte est lu par le dashboard : la release repart quand un numéro est retenu
SANS_NUMERO = "envoi automatique : numéro TMDB introuvable, rien n'est parti"


def _annee_des_dossiers(fichier: str) -> "int | None":
    dossier = os.path.dirname(fichier)
    for _ in range(2):
        trouvee = _ANNEE.search(os.path.basename(dossier))
        if trouvee:
            return int(trouvee[1])
        dossier = os.path.dirname(dossier)
    return None


def _refuser_doute(doute: str) -> None:
    suite = "" if doute == A_LA_MAIN else "à confirmer depuis le dashboard, "
    raise Arret(Resultat.A_CONFIRMER, f"{doute} — {suite}rien n'est parti")


def _refuser_sans_compte(nom: str) -> None:
    refus = refus_compte(nom)
    if refus:
        raise Arret(Resultat.ERREUR, f"{refus}, rien n'est parti")


def _suivre(release: Release):
    """Le calcul du .torrent, noté tous les 5 % : chaque note est forcée sur le disque."""
    dernier = -1

    def avancer(pourcent: int) -> None:
        nonlocal dernier
        if pourcent // 5 != dernier:
            dernier = pourcent // 5
            release.progres("torrent", pourcent)
    return avancer


def _demander_numero(demande: Demande, questions: Questions, release: Release, media: Media):
    def demander(titre: str) -> int:
        if demande.auto:
            raise Arret(Resultat.IGNORE, SANS_NUMERO)
        if config_settings.user_preferences.SKIP_TMDB:
            return 0
        while True:
            reponse = questions.poser(release, "tmdb", [], titre=titre, genre=media.category).strip()
            if re.fullmatch(r"[0-9]{1,7}", reponse) and int(reponse) < NUMERO_MAX:
                return int(reponse)
    return demander


def preparer(media: Media, demande: Demande, release: Release, questions: Questions) -> Envoi:
    """Tout sauf l'envoi. ``Arret`` : rien ne part, pour cette raison."""
    preferences = config_settings.user_preferences
    tracker = config_settings.tracker_config.MULTI_TRACKER[0].upper()
    if not langue_voulue(media, preferences.PREFERRED_LANG):
        raise Arret(Resultat.IGNORE, "langue non voulue")

    # Avant le long calcul du .torrent ; avec ``confirmer``, la question suffit
    nom = Nom(media, demande)
    nom.classer()
    prevu = nom.calculer()
    doute = nom.doute(prevu)
    if doute == A_LA_MAIN or doute and not demande.confirmer and not nom.fiche_peut_lever(doute):
        _refuser_doute(doute)
    _refuser_sans_compte(prevu)

    archive = os.path.join(preferences.TORRENT_ARCHIVE_PATH or ".", tracker, f"{media.torrent_name}.torrent")
    torrent.preparer(media.torrent_path, media.torrent_name, archive,
                     build_tracker_announces([tracker], media.torrent_name),
                     source=trackers_api_data[tracker]["source"],
                     commentaire=preferences.TORRENT_COMMENT, avancer=_suivre(release))

    if preferences.DUPLICATE_ON:
        release.progres("doublons", 0)
        trouves = Doublons(media, tracker, demande).trouver()
        if trouves and (preferences.SKIP_DUPLICATE or demande.auto or questions.poser(
                release, "doublon", ["continuer", "ignorer"], doublons=trouves) != "continuer"):
            raise Arret(Resultat.DOUBLON)

    release.progres("tmdb", 0)
    media.tmdb_id = demande.tmdb_id or media.tmdb_id
    recherche = Fiche(media, media.guess_filename.guessit_year or _annee_des_dossiers(media.file_name),
                      _demander_numero(demande, questions, release, media))
    fiche = recherche.media_result
    if not fiche:
        raise Arret(Resultat.IGNORE, "TMDB absent")
    if demande.auto and not fiche.video_id:     # SKIP_TMDB, ou mémoire d'une recherche passée
        raise Arret(Resultat.IGNORE, SANS_NUMERO)
    if media.category == "tv" and fiche.year:
        media.release_year = fiche.year

    release.progres("captures", 0)
    video = Video(media=media, tmdb_id=fiche.video_id, trailer_key=fiche.trailer_key)
    video.build_info()
    genres, genre_tv = recherche.get_classification_hints(fiche)
    release.tmdb_id = int(fiche.video_id or 0)
    complete = getattr(fiche, "result", None) or getattr(recherche, "fiche", None)
    nom.film = media.category == "movie" and complete is not None
    nom.origine = origine_francaise(complete)

    final = nom.calculer()
    champs = formulaire.remplir(media, final, tracker, fiche, video, genres, genre_tv)
    _refuser_sans_compte(final)
    doute = nom.doute(final)
    if doute and (doute == A_LA_MAIN or not demande.confirmer):
        _refuser_doute(doute)
    if demande.confirmer and questions.poser(release, "envoi", ["oui", "non"], nom=final, doute=doute) != "oui":
        raise Arret(Resultat.IGNORE, "upload non confirmé")
    return Envoi(champs, archive, formulaire.nfo(media), tracker)
