# -*- coding: utf-8 -*-
"""Contrôle des dossiers du watcher, commun à la CLI et au dashboard.

Sans réseau ni configuration et sans rien importer du projet : le dashboard
charge ce fichier par son chemin.
"""
import os
from pathlib import Path

# Texte affiché par la CLI ; le dashboard a le sien (``config.watcher.error.<code>``)
REFUS = {
    "watcher_path_not_configured": "dossier surveillé non réglé : indiquer son chemin complet",
    "watcher_path_missing": "dossier surveillé introuvable",
    "destination_not_configured": "dossier de destination non réglé : indiquer son chemin complet",
    "destination_missing": "dossier de destination introuvable",
    "destination_same": "la destination est le dossier surveillé : en choisir un autre",
    "destination_inside_watcher": "la destination est dans le dossier surveillé : en choisir une en dehors",
    "watcher_inside_destination": "le dossier surveillé est dans la destination : en choisir une à côté",
}


def chemin_regle(valeur) -> Path | None:
    """Le chemin complet réglé, ou None : vide, « no_path » et un chemin relatif ne le sont pas."""
    texte = str(valeur or "")
    if texte.strip() in ("", "no_path"):
        return None
    try:
        chemin = Path(texte).expanduser()
    except RuntimeError:  # « ~compte » inconnu
        return None
    return chemin if chemin.is_absolute() else None


def _existe(dossier: Path) -> bool:
    try:
        return dossier.is_dir()
    except OSError:
        return False


def _contient(dossier: Path, autre: Path) -> bool:
    """``autre`` est ``dossier`` ou se trouve dedans (chemins déjà résolus)."""
    for chemin in (autre, *autre.parents):
        if chemin == dossier:
            return True
        try:
            if os.path.samefile(chemin, dossier):  # même dossier monté à deux endroits
                return True
        except OSError:
            pass
    return False


def contient(dossier, autre) -> bool:
    """``autre`` est ``dossier`` ou se trouve dedans, liens suivis."""
    return _contient(Path(os.path.realpath(dossier)), Path(os.path.realpath(autre)))


def recouvrement(premier, second) -> bool:
    """Les deux dossiers sont les mêmes ou l'un est dans l'autre."""
    return contient(premier, second) or contient(second, premier)


def refus_watcher(surveille, destination) -> str:
    """Code de refus (clé de ``REFUS``), ou chaîne vide si le watcher peut partir."""
    source, cible = chemin_regle(surveille), chemin_regle(destination)
    if source is None:
        return "watcher_path_not_configured"
    if not _existe(source):
        return "watcher_path_missing"
    if cible is None:
        return "destination_not_configured"
    if not _existe(cible):
        return "destination_missing"
    dedans, autour = contient(source, cible), contient(cible, source)
    if dedans:
        return "destination_same" if autour else "destination_inside_watcher"
    return "watcher_inside_destination" if autour else ""
