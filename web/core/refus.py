# -*- coding: utf-8 -*-
"""Ce que la page sait d'un envoi en plus de son texte : motif du refus,
releases déjà en ligne, nom envoyé, nom corrigé par le tracker.
"""
import json
from pathlib import Path
from urllib.parse import urlsplit

from core import conf

# Les motifs expliqués à l'utilisateur (même liste que ``static/js/outcomes.js``)
MOTIFS = ("cle", "banni", "droits", "quota", "ip", "torrent", "fichiers", "nfo", "trop_gros",
          "categorie", "mediainfo", "nom_pris", "contenu", "maintenance", "limite", "en_cours",
          "tmdb", "titre_tmdb", "inattendu")
# Refus qui passeront : l'envoi automatique reprend la release, un nombre limité de fois
TEMPORAIRES = frozenset({"maintenance", "limite", "en_cours", "quota", "tmdb"})
REPRISES_MAX = 5
# Refus qui valent pour les envois suivants : la série automatique s'arrête.
# Les « bloquants » demandent une réparation.
BLOQUANTS = frozenset({"cle", "banni", "droits", "ip"})
ARRET = BLOQUANTS | {"quota", "maintenance", "limite"}


def temporaire(outcome, motif) -> bool:
    """Refusée pour un temps, et rien de créé sur le tracker."""
    return outcome in ("refuse", "erreur") and motif in TEMPORAIRES


_FRANCAIS = Path(__file__).resolve().parents[1] / "static" / "locales" / "fr.json"


def infos(release: dict) -> dict:
    """Les seuls champs renseignés. Le nom du tracker n'est gardé que s'il a changé.

    De ``fiche`` (journal), seul le nom envoyé sort : jamais le chemin de l'archive.
    """
    trouve = {c: release[c] for c in ("motif", "existants", "corrections") if release.get(c)}
    envoye = release.get("nom_envoye") or (release.get("fiche") or {}).get("nom_envoye")
    if envoye:
        trouve["nom_envoye"] = envoye
    nom = release.get("nom_enregistre")
    if nom and nom != envoye:
        trouve["nom_enregistre"] = nom
    else:
        trouve.pop("corrections", None)
    return trouve


def colonnes(release: "dict | None") -> dict:
    """Ce qui va dans l'historique."""
    trouve = infos(release or {})
    motif = trouve.pop("motif", None)
    return {"motif": motif, "infos": json.dumps(trouve) if trouve else None}


def depuis_colonnes(ligne: dict) -> dict:
    try:
        trouve = json.loads(ligne.get("infos") or "{}")
    except (ValueError, TypeError):
        trouve = {}
    trouve = trouve if isinstance(trouve, dict) else {}
    if ligne.get("motif"):
        trouve["motif"] = ligne["motif"]
    return trouve


def _adresse() -> str:
    """Adresse du tracker réglée, en http ou https seulement, sans rien de secret."""
    try:
        tracker = conf.load_unit3dbot().get("TRACKER_CONFIG", {})
        url = urlsplit(str(tracker.get("Gemini_URL") or "").strip())
    except (ValueError, AttributeError, OSError):
        return ""
    if url.scheme not in ("http", "https") or not url.hostname:
        return ""
    return f"{url.scheme}://{url.netloc.rsplit('@', 1)[-1]}{url.path.rstrip('/')}"


def public(release: dict) -> dict:
    """Pour la page et le webhook. Le lien d'une fiche est bâti ici avec
    l'adresse réglée et le numéro : jamais une adresse reçue."""
    trouve = infos(release)
    if "existants" in trouve:
        adresse = _adresse()
        trouve["existants"] = [
            {"id": r["id"], "name": str(r.get("name", "")),
             **({"url": f"{adresse}/torrents/{r['id']}"} if adresse else {})}
            for r in trouve["existants"]
            if isinstance(r, dict) and type(r.get("id")) is int and r["id"] > 0]
    return trouve


def en_francais(motif) -> str:
    """Explication et quoi faire, pour Discord. Vide si le motif est inconnu."""
    if motif not in MOTIFS:
        return ""
    try:
        textes = json.loads(_FRANCAIS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return " ".join(filter(None, (textes.get(f"outcome.{q}.{motif}") for q in ("motif", "faire"))))
