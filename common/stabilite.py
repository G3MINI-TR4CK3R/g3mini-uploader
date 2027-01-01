# -*- coding: utf-8 -*-
"""Une release est-elle entière ? Commun à l'envoi automatique et au dossier surveillé.

Une copie peut garder les dates d'origine : seule compte l'observation. Une release est
prête quand rien (noms, tailles, dates) n'a bougé entre deux regards espacés de ``ATTENTE``.

Sans réseau ni configuration et sans rien importer du projet : le dashboard charge ce
fichier par son chemin.
"""
import os
import time

ATTENTE = 60    # secondes sans changement
# Fichiers d'un téléchargement en cours (qBittorrent, navigateurs, aria2)
PARTIELS = (".part", ".partial", ".!qb", ".crdownload", ".tmp", ".aria2")

# Codes des raisons, traduits par la page (``jobs.auto.<code>``)
COPIE, TELECHARGEMENT = "copie", "telechargement"
RAISONS = {COPIE: "en cours de copie", TELECHARGEMENT: "téléchargement en cours"}


def _fiche(chemin: str) -> tuple:
    try:
        etat = os.stat(chemin)
    except FileNotFoundError:       # lien cassé : il ne grandira pas
        etat = os.lstat(chemin)
    return etat.st_size, etat.st_mtime_ns


def lire(chemin: str) -> "tuple[tuple | None, str | None]":
    """(empreinte, raison) d'un fichier ou d'un dossier, sur le disque seulement.

    ``raison`` : ce qui suffit à dire que la release n'est pas prête. Empreinte
    ``None`` : illisible ou vide, donc pas prête non plus.
    """
    fichiers = []
    try:
        if os.path.isdir(chemin):
            def refuser(erreur):
                raise erreur
            vus = set()         # liens suivis : jamais deux fois le même dossier
            for dossier, sous, noms in os.walk(chemin, onerror=refuser, followlinks=True):
                reel = os.path.realpath(dossier)
                if reel in vus:
                    sous.clear()
                    continue
                vus.add(reel)
                for nom in noms:
                    complet = os.path.join(dossier, nom)
                    fichiers.append((os.path.relpath(complet, chemin), *_fiche(complet)))
        else:
            fichiers.append((os.path.basename(chemin), *_fiche(chemin)))
            # « film.mkv.part » à côté de « film.mkv »
            voisins = {n.lower() for n in os.listdir(os.path.dirname(chemin) or ".")}
            nom = os.path.basename(chemin).lower()
            if any(nom + fin in voisins for fin in PARTIELS):
                return tuple(fichiers), TELECHARGEMENT
    except OSError:                 # un fichier renommé ou retiré pendant la lecture
        return None, COPIE
    if any(nom.lower().endswith(PARTIELS) for nom, *_ in fichiers):
        return tuple(sorted(fichiers)), TELECHARGEMENT
    return (tuple(sorted(fichiers)), None) if fichiers else (None, COPIE)


def noms_incomplets(torrents) -> set:
    """Noms, en minuscules, des torrents de qBittorrent pas encore complets.

    Les chemins ne se comparent pas (qBittorrent peut tourner dans Docker) : le nom, et
    celui du dossier ou du fichier sur le disque.
    """
    noms = set()
    for torrent in torrents:
        # « missingFiles » : un ancien torrent, dont les fichiers ne sont plus là
        if torrent.get("progress", 1) < 1 and torrent.get("state") != "missingFiles":
            noms.add(str(torrent.get("name") or ""))
            noms.add(os.path.basename(str(torrent.get("content_path") or "").rstrip("/\\")))
    return {n.lower() for n in noms if n}


def en_telechargement(chemin: str, empreinte: tuple, incomplets: set) -> bool:
    """Le client télécharge encore cette release, ou un de ses fichiers."""
    if not incomplets:
        return False
    noms = {os.path.basename(chemin), *(os.path.basename(f[0]) for f in empreinte)}
    for nom in list(noms):
        noms.add(os.path.splitext(nom)[0])
    return any(nom.lower() in incomplets for nom in noms)


class Suivi:
    """Ce qui a été vu, et depuis quand. En mémoire : un redémarrage refait l'attente."""

    def __init__(self, attente: float = ATTENTE, horloge=time.monotonic):
        self.attente, self._horloge = attente, horloge
        self._vus: dict = {}        # chemin -> (empreinte, vue pour la première fois)

    def observer(self, chemin: str, lu: tuple) -> "str | None":
        """Raison de ne pas prendre la release maintenant ; ``None`` : prête.

        ``lu`` : ce que rend ``lire(chemin)``.
        """
        empreinte, raison = lu
        if empreinte is None:
            self._vus.pop(chemin, None)
            return raison
        vue = self._vus.get(chemin)
        if vue is None or vue[0] != empreinte:
            vue = self._vus[chemin] = (empreinte, self._horloge())
        return raison or (COPIE if self._horloge() - vue[1] < self.attente else None)

    def reste(self, chemin: str) -> float:
        """Secondes avant de pouvoir être prête, si plus rien ne bouge."""
        vue = self._vus.get(chemin)
        ecoule = self._horloge() - vue[1] if vue else 0
        return max(0.0, self.attente - ecoule)

    def garder(self, chemins) -> None:
        """Oublie tout le reste."""
        for chemin in set(self._vus) - set(chemins):
            del self._vus[chemin]
