"""Lignes d'une analyse en cours, et leur vérification par paquets."""
import threading
import time

from core.fluide import Rythme, souffler

PAQUET = 20
_ECHECS_DE_SUITE = 3   # paquets sans aucune réponse du tracker avant d'arrêter


class Suivi:
    """Ce que la page lit pendant l'analyse. Chaque ligne porte un numéro de version."""

    def __init__(self) -> None:
        self._verrou = threading.Lock()
        self._lignes: dict = {}   # id → (version, copie), dans l'ordre du tableau
        self.version = 0
        self.fait = 0
        self.total = 0
        self._reprise = 0.0
        self._attendu = ""

    def publier(self, items: list) -> None:
        """Range des copies : une ligne publiée n'est plus jamais modifiée."""
        with self._verrou:
            for item in items:
                ancienne = self._lignes.get(item.get("id"))
                if ancienne is None or ancienne[1] != item:
                    self.version += 1
                    self._lignes[item.get("id")] = (self.version, dict(item))
            self.total = len(self._lignes)

    def lignes(self, depuis: int = 0) -> list:
        with self._verrou:
            return [dict(ligne) for version, ligne in self._lignes.values() if version > depuis]

    def etat(self, depuis: int) -> dict:
        reste = self._reprise - time.monotonic()
        with self._verrou:
            n = self.version
        return {"n": n, "items": self.lignes(depuis), "phase": "verification" if n else "",
                "fait": self.fait, "total": self.total,
                "reprise_dans": max(1, round(reste)) if reste > 0 else 0,
                "attendu": self._attendu}

    def patienter(self, secondes: float, annule, attendu: str) -> bool:
        """Attend la fin d'une limite. False si l'analyse est annulée entre-temps."""
        self._attendu = attendu
        self._reprise = time.monotonic() + secondes
        while not annule.is_set() and time.monotonic() < self._reprise:
            time.sleep(max(0, min(1.0, self._reprise - time.monotonic())))   # pas de wait(timeout) : eventlet
        self._reprise = 0.0
        return not annule.is_set()


def verifier(suivi: Suivi, annule, controler, enrichir=None) -> str:
    """Vérifie les lignes publiées, paquet par paquet, dans l'ordre du tableau.

    ``enrichir(paquet, rythme)`` cherche les identifiants TMDB ; ``controler`` est
    ``apply_duplicate_checks``. Rend "", "annule" ou "reseau".
    Si TMDB limite sans fin, la suite est vérifiée sans lui.
    """
    items = suivi.lignes()
    tracker, tmdb = Rythme(annule), Rythme(annule)
    pannes = 0
    for debut in range(0, len(items), PAQUET):
        if annule.is_set():
            return "annule"
        paquet = items[debut:debut + PAQUET]
        while enrichir:
            paquet = enrichir(paquet, tmdb)
            if not tmdb.attente:
                break
            attente = tmdb.prendre_attente()
            if attente is None:
                enrichir = None
            elif not suivi.patienter(attente, annule, "tmdb"):
                return "annule"
        if annule.is_set():
            return "annule"
        reussites, echecs = tracker.reussites, tracker.echecs
        while True:
            # Repartir des lignes d'avant le contrôle : les recherches réussies
            # sont en mémoire et ne sont pas redemandées
            copies, limite, _ = controler([dict(i) for i in paquet], rythme=tracker)
            suivi.publier(copies)
            if not limite:
                break
            attente = tracker.prendre_attente()
            if attente is None:
                return "reseau"
            if not suivi.patienter(attente, annule, "tracker"):
                return "annule"
        suivi.fait = debut + len(paquet)
        if tracker.reussites > reussites:
            pannes = 0
        elif tracker.echecs > echecs:
            pannes += 1
            if pannes >= _ECHECS_DE_SUITE:
                return "reseau"
        souffler()
    if annule.is_set():
        return "annule"
    # Petit dossier : fini avant trois pannes, mais le tracker n'a jamais répondu
    return "reseau" if pannes and not tracker.reussites else ""
