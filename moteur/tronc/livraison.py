# -*- coding: utf-8 -*-
"""D'une release préparée à son résultat : envoi, mise en seed, vérification, journal.

Une erreur devient le résultat de la release, et la suivante continue. Une release acceptée
par le tracker, ou peut-être partie, ne devient jamais une simple erreur. Seul un arrêt
voulu remonte, une fois son résultat écrit.
"""
import builtins
import math
import sys
import time
from contextlib import contextmanager
from datetime import datetime

from common.resultat import ArretUtilisateur, QuestionSansReponse, Resultat
from common.trackers.data import TropDeRequetes, build_tracker_announces, get_credentials_for_release
from moteur.tronc import envoi as envois
from moteur.tronc import torrent, verification
from moteur.tronc.journal import Release, propre
from moteur.tronc.questions import SansReponse
from moteur.tronc.seed import Seed, description

PAUSE_VERIFICATION = 5  # secondes entre un envoi incertain et sa vérification


@contextmanager
def _entree_gardee():
    """``exit()`` ferme l'entrée avant de lever ``SystemExit`` : la release suivante ne
    pourrait plus poser de question. ``sys.exit()`` fait la même chose sans la fermer."""
    avant, builtins.exit = builtins.exit, sys.exit
    try:
        yield
    finally:
        builtins.exit = avant


class Arret(Exception):
    """Levée par la préparation : rien n'est parti, pour cette raison."""

    def __init__(self, resultat: Resultat, detail: str = ""):
        super().__init__(detail)
        self.resultat, self.detail = resultat, detail


class Bilan:
    """Le résultat d'une release, lu aussi par ``common.resultat.code_de_sortie()``."""
    voulu = False

    def __init__(self, release: Release):
        self.release = release
        self.resultat: "Resultat | None" = None
        self.detail = self.motif = self.empreinte = ""
        self.existants: tuple = ()
        self.parti: "verification.Parti | None" = None  # de quoi retrouver l'envoi
        self.attendre = 0           # secondes demandées par le tracker (429)
        self.a_reverifier = True    # incertain : une autre vérification a un sens
        self.rien_parti = False

    @property
    def envoi_parti(self) -> bool:
        return self.release.envoi_parti

    def conclure(self, resultat: Resultat, detail: str = "") -> None:
        self.resultat, self.detail = resultat, detail


class Livreur:
    def __init__(self):
        self.bilans: "list[Bilan]" = []     # complétée avant chaque release : juste même si tout s'arrête
        self._seed = Seed()
        self._pas_avant = 0.0               # 429 : pas de vérification avant (horloge monotone)

    def client_joignable(self) -> bool:
        return self._seed.joignable()

    def livrer(self, release: Release, preparer) -> Bilan:
        """``preparer()`` rend un ``Envoi``, ou lève ``Arret``. Elle n'envoie jamais rien."""
        bilan = Bilan(release)
        self.bilans.append(bilan)
        try:
            self._proteger(bilan, lambda: self._envoyer(bilan, preparer()))
            if bilan.resultat is Resultat.INCERTAIN:
                self._proteger(bilan, lambda: self._verifier(bilan, PAUSE_VERIFICATION))
        finally:
            self._finir(bilan)
        return bilan

    def reprendre(self, release: Release, parti: verification.Parti) -> Bilan:
        """Revérifie un envoi resté incertain. Rien n'est envoyé."""
        bilan = Bilan(release)
        self.bilans.append(bilan)
        bilan.parti, bilan.resultat, release.envoi_parti = parti, Resultat.INCERTAIN, True
        try:
            self._proteger(bilan, lambda: self._verifier(bilan))
        finally:
            self._finir(bilan)
        return bilan

    def _proteger(self, bilan: Bilan, action) -> None:
        try:
            with _entree_gardee():
                action()
        except Arret as exc:
            bilan.conclure(exc.resultat, exc.detail)
        except (SansReponse, QuestionSansReponse) as exc:    # la seconde : code repris de la CLI
            detail = (f"envoi automatique : {exc}" if isinstance(exc, QuestionSansReponse)
                      else f"question sans réponse ({exc})")
            self._echec(bilan, detail if bilan.envoi_parti else f"{detail}, rien n'est parti", Resultat.IGNORE)
        except (KeyboardInterrupt, ArretUtilisateur):
            self._echec(bilan, "interrompu par l'utilisateur")
            raise
        except (Exception, SystemExit) as exc:
            self._echec(bilan, description(exc))

    @staticmethod
    def _echec(bilan: Bilan, detail: str, sans_envoi: Resultat = Resultat.ERREUR) -> None:
        if bilan.resultat is not None:
            return
        if bilan.release.acceptee:
            bilan.conclure(Resultat.PAS_EN_SEED, detail)
        else:
            bilan.conclure(Resultat.INCERTAIN if bilan.envoi_parti else sans_envoi, detail)

    def _envoyer(self, bilan: Bilan, envoi: envois.Envoi) -> None:
        release = bilan.release
        bilan.parti = verification.Parti(
            release.chemin, release.nom, envoi.nom, envoi.tracker, envoi.archive,
            datetime.now().astimezone().isoformat(), envoi.anonyme)
        reponse = envois.envoyer(release, envoi)
        if reponse.resultat is None:
            self._seeder(bilan, self._recuperer(bilan.parti, reponse.lien))
            return
        bilan.conclure(reponse.resultat, reponse.detail)
        bilan.motif, bilan.existants, bilan.attendre = reponse.motif, reponse.existants, reponse.attendre
        bilan.rien_parti = reponse.resultat is not Resultat.INCERTAIN

    @staticmethod
    def _recuperer(parti: verification.Parti, lien: str, lever_429: bool = False) -> str:
        """« » si l'archive est devenue le .torrent du tracker, le seul qui va dans le client."""
        _, cle = get_credentials_for_release(parti.nom_envoye)
        return torrent.recuperer(lien, parti.archive, build_tracker_announces([parti.tracker], parti.nom_envoye),
                                 cle=cle, entetes=envois.ENTETES, lever_429=lever_429)

    def _seeder(self, bilan: Bilan, empeche: str) -> None:
        if empeche:
            bilan.conclure(Resultat.PAS_EN_SEED, empeche)
            return
        resultat, detail, bilan.empreinte = self._seed.mettre(
            bilan.parti.chemin, bilan.parti.nom, bilan.parti.archive)
        bilan.conclure(resultat, detail)

    def _verifier(self, bilan: Bilan, pause: float = 0) -> None:
        """Une lecture du tracker, une seule. Sans preuve, la release reste incertaine."""
        reste = self._pas_avant - time.monotonic()
        if reste > 0:
            bilan.attendre = math.ceil(reste)
            bilan.detail += " ; vérification remise à plus tard (HTTP 429)"
            return
        time.sleep(pause)
        try:
            numero, lien = verification.retrouver(bilan.parti)
            try:
                empeche = (self._recuperer(bilan.parti, lien, lever_429=True) if lien
                           else "le tracker ne donne pas le lien du .torrent")
            except TropDeRequetes as exc:
                raise verification.Introuvable(str(exc), attendre=exc.attendre) from None
            if empeche == torrent.PAS_LE_MEME:
                raise verification.Introuvable(empeche, revoir=False)
        except verification.Introuvable as exc:
            bilan.detail = f"{bilan.detail} ; {exc}" if bilan.detail else str(exc)
            bilan.a_reverifier, bilan.attendre = exc.revoir, exc.attendre
            if exc.attendre:
                self._pas_avant = time.monotonic() + exc.attendre
            return
        bilan.release.en_ligne(numero)
        bilan.resultat, bilan.detail = None, ""
        self._seeder(bilan, empeche)

    @staticmethod
    def _finir(bilan: Bilan) -> None:
        if bilan.resultat is None:      # arrêt hors de toute prévision
            Livreur._echec(bilan, "arrêt inattendu")
        precisions = {"motif": bilan.motif, "existants": bilan.existants}
        if bilan.resultat is Resultat.INCERTAIN:
            precisions.update(a_reverifier=bilan.a_reverifier, attendre=bilan.attendre)
        elif bilan.attendre:
            precisions["attendre"] = bilan.attendre
        bilan.release.fin(bilan.resultat.name.lower(), bilan.detail, rien_parti=bilan.rien_parti, **precisions)
        print(propre(f"[Bilan] {bilan.release.nom} : {bilan.resultat.value}"
                     + (f" — {bilan.detail}" if bilan.detail else "")), flush=True)
