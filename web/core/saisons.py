"""Fonctions de la CLI utiles au web : « une saison et une seule », règles de doublons.

Chargées par leur chemin : importer le paquet ``unit3dup`` chargerait la configuration,
et ces modules n'importent rien du projet. Chargés au premier
appel seulement : le web s'importe sans la CLI (bancs de test qui copient ``web/``).
"""
import importlib.util
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=None)
def _charger(nom: str):
    spec = importlib.util.spec_from_file_location(
        f"u3d_{nom}_web", Path(__file__).resolve().parents[2] / "unit3dup" / f"{nom}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def regles():
    """Les règles de doublons de la CLI (``unit3dup/comparaison.py``)."""
    return _charger("comparaison")


def titres():
    """La comparaison des titres de la CLI (``unit3dup/titres.py``)."""
    return _charger("titres")


def completude():
    """« Ce pack est-il complet selon TMDB ? » (``unit3dup/completude.py``)."""
    return _charger("completude")


def single_season(name: str) -> int | None:
    return _charger("release_normalizer").single_season(name)
