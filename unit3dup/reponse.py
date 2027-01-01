# -*- coding: utf-8 -*-
"""Lecture de la réponse du tracker à un envoi. Pur : ni réseau ni configuration.

Une réponse qui ne prouve pas que rien n'a été créé reste « incertain ».
Le texte reçu n'est pas sûr : il est nettoyé et borné avant d'être gardé.
"""
import json
import re
import time
import unicodedata
from dataclasses import dataclass
from email.utils import parsedate_to_datetime

from common.resultat import Resultat, masquer

TEXTE_MAX = 2000
NOM_MAX = 255
ATTENTE_MAX = 24 * 3600

_LIEN_RE = re.compile(r"https?://[^\s'\"<>)]+")
# « Nom déjà pris », message entier de Laravel : un nom refusé peut citer « Taken »
_NOM_PRIS_RE = re.compile(r"La valeur du champ name a déjà été prise\.?|The name has already been taken\.?")
# (code HTTP, repère dans le texte du tracker, motif)
_MOTIFS = [(code, re.compile(repere), motif) for code, repere, motif in (
    (401, r"", "cle"),
    (403, r"droits d'upload", "droits"),
    (403, r"en attente de modération", "quota"),
    (403, r"has been restricted", "ip"),
    (404, r"Torrent File For Upload", "torrent"),
    (404, r"Invalid Filenames", "fichiers"),
    (404, r"NFO File", "nfo"),
    (404, r"MediaInfo is required", "mediainfo"),
    (404, r"No query results for model .*Category", "categorie"),
)]


@dataclass(frozen=True)
class Reponse:
    resultat: Resultat | None  # None : envoi accepté
    detail: str = ""           # un message par ligne
    motif: str = ""
    lien: str = ""             # .torrent à télécharger (contient une clé)
    message: str = ""
    attendre: int = 0          # secondes demandées (429)
    existants: tuple = ()      # releases déjà en ligne : {"id", "name"}
    nom: str = ""              # nom enregistré par le tracker
    corrections: tuple = ()


def _propre(texte, limite: int = TEXTE_MAX) -> str:
    """Une ligne, sans clé, lien ni caractère de contrôle."""
    if not isinstance(texte, str):
        return ""
    # Un caractère invisible au milieu d'une clé la cacherait à « masquer »
    texte = "".join(c for c in texte if unicodedata.category(c) != "Cf")
    texte = "".join(" " if unicodedata.category(c).startswith("C") else c for c in texte)
    return " ".join(_LIEN_RE.sub("<lien>", masquer(texte)).split())[:limite]


def _attente(valeur) -> int:
    """Retry-After, en secondes ou en date ; 0 s'il est absent ou illisible."""
    try:
        valeur = str(valeur).strip()
        if valeur.isdigit():
            secondes = int(valeur)
        else:
            secondes = round(parsedate_to_datetime(valeur).timestamp() - time.time())
    except (TypeError, ValueError, OverflowError):
        return 0
    return min(max(0, secondes), ATTENTE_MAX)


def _existants(data) -> tuple:
    trouves = []
    for release in data if isinstance(data, list) else []:
        if not isinstance(release, dict):
            continue
        numero, nom = release.get("id"), _propre(release.get("name"), NOM_MAX)
        if type(numero) is int and numero > 0 and nom:
            trouves.append({"id": numero, "name": nom})
    return tuple(trouves[:10])


def _messages(data) -> list:
    """Messages de « data » (texte, ou champ → messages), sans son « code »."""
    if isinstance(data, str):
        valeurs = [data]
    elif isinstance(data, dict):
        valeurs = []
        for champ, valeur in data.items():
            if champ != "code":
                valeurs += valeur if isinstance(valeur, list) else [valeur]
    else:
        valeurs = []
    return [m for m in map(_propre, valeurs) if m]


def _nom_seul_deja_pris(data) -> bool:
    if not isinstance(data, dict) or set(data) != {"name"}:
        return False
    noms = data["name"] if isinstance(data["name"], list) else [data["name"]]
    return bool(noms) and all(isinstance(m, str) and _NOM_PRIS_RE.fullmatch(m.strip()) for m in noms)


def _motif(code: int, data, texte: str) -> str:
    if isinstance(data, dict):
        if data.get("code") == "title-tmdb-mismatch":
            return "titre_tmdb"
        if data.get("code") == "tmdb-unavailable" and set(data) == {"name", "code"}:
            return "tmdb"
        return "mediainfo" if set(data) - {"code"} == {"mediainfo"} else ""
    return next((motif for c, repere, motif in _MOTIFS if c == code and repere.search(texte)), "")


def lire(code: int, entetes, texte: str) -> Reponse:
    try:
        corps = json.loads(texte)
    except (ValueError, TypeError, RecursionError):
        corps = None
    corps = corps if isinstance(corps, dict) else {}
    succes, data = corps.get("success"), corps.get("data")
    message = _propre(corps.get("message"))

    if code == 200 and succes is True and isinstance(data, str) and _LIEN_RE.match(data):
        corrections = corps.get("name_corrections")
        corrections = [_propre(c, NOM_MAX) for c in corrections[:20]] if isinstance(corrections, list) else []
        return Reponse(None, lien=data, message=message, nom=_propre(corps.get("name"), NOM_MAX),
                       corrections=tuple(filter(None, corrections)))
    # Seul refus en 200 : un compte banni, un message et rien d'autre
    if code == 200 and set(corps) == {"message"} and message:
        return Reponse(Resultat.REFUSE, message, "banni" if "banni" in message.lower() else "")
    if 300 <= code < 400:
        return Reponse(Resultat.ERREUR, f"le tracker répond par une redirection (HTTP {code}), rien n'est "
                                        f"parti : vérifie l'adresse du tracker ou la clé", "inattendu")
    if code == 503 and corps == {"message": "Service Unavailable"}:
        return Reponse(Resultat.ERREUR, "tracker en maintenance (HTTP 503), rien n'est parti", "maintenance")
    if not 400 <= code < 500 or succes is True:
        # 5xx, ou réponse illisible : la release a pu être enregistrée. Corps jamais repris
        return Reponse(Resultat.INCERTAIN, f"envoi incertain, réponse HTTP {code} du tracker")

    if code == 413:
        return Reponse(Resultat.REFUSE, "envoi trop gros pour le site (HTTP 413), rien n'est parti", "trop_gros")
    if code == 429:
        en_cours = "même contenu est en cours" in message
        return Reponse(Resultat.ERREUR, f"{message or 'trop de requêtes'} (HTTP 429), rien n'est parti",
                       "en_cours" if en_cours else "limite", attendre=_attente(entetes.get("Retry-After")))
    if code == 409:
        existants = _existants(data)
        lignes = [message, *(f"{r['name']} (n° {r['id']})" for r in existants)]
        detail = "\n".join(filter(None, lignes))[:TEXTE_MAX] or f"HTTP {code}, réponse inattendue du site"
        # Sans release lisible, rien ne prouve un doublon : la release reste proposée
        return Reponse(Resultat.DOUBLON if existants else Resultat.REFUSE, detail, "contenu",
                       existants=existants)

    messages = _messages(data) or ([message] if message else [])
    if not messages:
        return Reponse(Resultat.REFUSE, f"HTTP {code}, réponse inattendue du site", "inattendu")
    detail = "\n".join(messages)[:TEXTE_MAX]
    if _nom_seul_deja_pris(data):
        return Reponse(Resultat.DOUBLON, f"déjà présent sur le tracker : {detail}"[:TEXTE_MAX], "nom_pris")
    return Reponse(Resultat.REFUSE, detail, _motif(code, data, detail))
