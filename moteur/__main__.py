# -*- coding: utf-8 -*-
"""``python -m moteur <demande.json> <dossier des verrous>`` : une demande, une release.

Le résultat est dans le journal ; code de sortie : voir ``common/resultat.py``.
"""
import contextlib
import os
import sys

from moteur.tronc.demande import Demande, DemandeInvalide
from moteur.tronc.verrou import Verrou


class Moteur:
    """``entree`` : les réponses du dashboard, une ligne JSON chacune."""

    def __init__(self, entree):
        from moteur.tronc.livraison import Livreur
        self._entree, self.livreur = entree, Livreur()

    def accueil(self) -> None:
        """Le tracker et le client répondent, sinon ``SystemExit`` : rien n'est commencé."""
        from common import config_settings
        from unit3dup.pvtTracker import Unit3d
        trackers = config_settings.tracker_config.MULTI_TRACKER
        if not trackers or not Unit3d(tracker_name=trackers[0]).get_alive(alive=True, perPage=1):
            print("Tracker absent des Paramètres, ou il ne répond pas", flush=True)
            raise SystemExit(1)
        if not self.livreur.client_joignable():
            print("Client torrent injoignable", flush=True)
            raise SystemExit(1)

    def livrer(self, demande: Demande, journal, *, libre: bool = True) -> None:
        """``libre`` : faux si un autre moteur s'occupe déjà de ce chemin."""
        from common.resultat import Resultat
        from moteur.modules import video
        from moteur.tronc.livraison import Arret
        from moteur.tronc.questions import Questions
        media = erreur = None
        try:
            if not libre:
                raise Arret(Resultat.ERREUR, "déjà en cours d'envoi par un autre job, rien n'est parti")
            if demande.categorie != "video":
                raise Arret(Resultat.IGNORE, "catégorie pas encore prise en charge, rien n'est parti")
            media = video.lire(demande.chemin)
        except (Exception, SystemExit) as exc:      # devient le résultat de la release
            erreur = exc
        nom = media.torrent_name if media else os.path.basename(demande.chemin)
        release = journal.release(nom, demande.chemin, display_name=media.display_name if media else "",
                                  tmdb_id=media.tmdb_id if media else 0)

        def preparer():
            if erreur:
                raise erreur
            return video.preparer(media, demande, release, Questions(journal, self._entree, auto=demande.auto))
        self.livreur.livrer(release, preparer)


def _travailler(demande: Demande, verrous: str, entree) -> int:
    # La configuration n'est lue qu'ici : une demande refusée n'y touche pas
    from common.resultat import SORTIE_ECHEC, ArretUtilisateur, code_de_sortie, masquer
    from moteur.tronc.journal import Journal
    journal = Journal(demande.journal, demande.run)
    release, bilans, interrompu = Verrou.de_release(verrous, demande.chemin), [], False
    try:
        moteur = Moteur(entree)
        bilans = moteur.livreur.bilans
        moteur.accueil()
        moteur.livrer(demande, journal, libre=release.prendre())
    except (KeyboardInterrupt, ArretUtilisateur):
        interrompu = True
    except (Exception, SystemExit) as exc:
        interrompu = True       # le code dira si un envoi est parti avant
        journal.echec_avant_release(SORTIE_ECHEC)
        with contextlib.suppress(OSError):      # dashboard arrêté : plus de console
            print(f"Arrêt : {type(exc).__name__} {masquer(exc)}", flush=True)
    finally:
        release.rendre()
    return code_de_sortie(bilans, interrompu)


def main(arguments: list) -> int:
    if len(arguments) != 2:
        print(__doc__)
        return 1
    try:
        demande = Demande.lire(arguments[0])
    except DemandeInvalide as exc:
        print(f"Demande refusée : {exc}", flush=True)
        return 1
    # Seules les questions du moteur lisent l'entrée : un ``input()`` oublié échoue tout de suite
    entree, sys.stdin = sys.stdin, open(os.devnull, encoding="utf-8")
    job = Verrou.de_job(arguments[1], demande.journal)
    if not job.prendre():       # son journal est en cours d'écriture : ne pas y toucher
        print("Ce job est déjà en cours", flush=True)
        return 1
    try:
        return _travailler(demande, arguments[1], entree)
    finally:
        job.rendre()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
