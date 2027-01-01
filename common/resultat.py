# -*- coding: utf-8 -*-
"""Résultat de chaque release et codes de sortie de la CLI.

Codes de sortie de ``-u``, ``-f``, ``-scan``, ``-verifier`` et ``-remettre`` (seul endroit où ils sont décrits ;
``web/core/job.py`` les interprète) :

- 0 : tout ce qui devait partir est en seed (des doublons ou des releases
  ignorées à côté de réussites ne changent rien) ; ``-noseed`` et ``-noup``
  demandés comptent comme des réussites ;
- 4 : rien envoyé, uniquement des doublons, des releases ignorées ou à confirmer ;
- 1 : échec et aucun envoi parti (ou rien à traiter) ;
- 3 : échec alors qu'au moins un envoi est parti, ou a pu partir.

``-reseed`` et ``-remettre`` n'envoient rien (donc jamais 3). Avec ``-reseed``,
une release sans rien à remettre (aucune correspondance prouvée) est « ignorée » :
4 s'il n'y a que cela, 1 dès qu'une preuve est faite sans mise en seed, ou qu'une
erreur (tracker, 429, client) a empêché de conclure.
"""
import os
import re
from enum import Enum

SORTIE_OK = 0
SORTIE_ECHEC = 1
SORTIE_EN_LIGNE_SANS_SEED = 3
SORTIE_RIEN_ENVOYE = 4


class Resultat(Enum):
    EN_SEED = "en seed"
    PAS_EN_SEED = "en ligne, pas en seed"
    REFUSE = "refusée par le tracker"
    DOUBLON = "doublon"
    IGNORE = "ignorée"
    ERREUR = "erreur, rien envoyé"
    INCERTAIN = "envoi incertain"
    A_CONFIRMER = "à confirmer, rien envoyé"


class ArretUtilisateur(SystemExit):
    """Arrêt voulu par l'utilisateur (Q, Ctrl-C) : il arrête tout le lot."""

    def __init__(self):
        super().__init__(SORTIE_ECHEC)


class QuestionSansReponse(BaseException):
    """Envoi automatique : personne ne répondra, la release est ignorée.

    Pas une ``Exception`` : aucun ``except Exception`` ne doit la retenir et laisser
    l'envoi continuer."""


def envoi_automatique() -> bool:
    """Posé par le dashboard sur les jobs qu'il lance seul."""
    return os.environ.get("U3D_AUTO") == "1"


def sans_question(raison: str) -> None:
    """À appeler avant toute lecture de la console sur le chemin d'un envoi."""
    if envoi_automatique():
        raise QuestionSansReponse(raison)


def code_de_sortie(releases: list, interrompu: bool = False) -> int:
    """Code de sortie d'un lot (voir l'en-tête du module).

    ``releases`` : objets portant ``resultat``, ``voulu`` et ``envoi_parti``.
    ``interrompu`` : le lot n'est pas allé au bout.
    """
    neutres = (Resultat.DOUBLON, Resultat.IGNORE, Resultat.A_CONFIRMER)
    reussites = [r for r in releases if r.voulu or r.resultat is Resultat.EN_SEED]
    echec = interrompu or not releases or any(
        r not in reussites and r.resultat not in neutres for r in releases
    )
    if echec:
        return SORTIE_EN_LIGNE_SANS_SEED if any(r.envoi_parti for r in releases) else SORTIE_ECHEC
    return SORTIE_OK if reussites else SORTIE_RIEN_ENVOYE


# Valeur d'un secret : s'arrête aux séparateurs et aux codes couleur du terminal
_VALEUR = r"[^\s'\"&)<>\x1b]+"
_SECRETS = [(re.compile(motif, re.IGNORECASE), remplacement) for motif, remplacement in (
    # paramètres sans ambiguïté, où qu'ils soient
    (r"((?:api_?token|api_?key|access_token|refresh_token|client_secret|passkey|rsskey"
     r"|torrent_pass|auth_?key|password|passwd)(?:=|%3D))" + _VALEUR, r"\1***"),
    # noms courants : seulement comme paramètre d'URL
    (r"([?&](?:key|token|pid|pass|secret|auth|sid)=)" + _VALEUR, r"\1***"),
    # téléchargement et flux RSS : la forme d'une clé, « /download/1917.2019.mkv » est un film
    (r"(/(?:download|rss)/\d+\.)[A-Za-z0-9]{16,}(?!\w|[.-]\w)", r"\1***"),
    # clé dans le chemin : annonce, webhooks
    (r"(/announce/|/webhooks?/|hooks\.slack\.com/services/)" + _VALEUR,
     r"\1***"),
    (r"(\bBearer\s+)[\w.~+/=-]{8,}", r"\1***"),
    (r"(Authorization['\"]?\s*[:=]\s*['\"]?(?:(?:Basic|Token)\s+)?)"
     r"(?!Bearer\b|Basic\b|Token\b)[\w.~+/=-]{8,}", r"\1***"),
    # identifiants user:motdepasse@hôte
    (r"(://)[^/\s'\"?#<>]+@", r"\1***@"),
    # configuration ou dictionnaire affiché : 'Gemini_APIKEY': '…', QBIT_PASS='…'
    (r"((?:api_?key|api_?token|access_token|passkey|rsskey|password|passwd|client_secret"
     r"|_PASS|_PID|(?-i:_KEY)|webhook_url)(?:_OTHER)?['\"]?\s*[:=]\s*(['\"]))(?:(?!\2).)+",
     r"\1***"),
)]


def masquer(texte) -> str:
    """Retire les clés d'un texte destiné à un journal, à la console ou à la page.

    Le type d'erreur, le code HTTP, l'hôte et le chemin restent lisibles.
    """
    texte = str(texte)
    for motif, remplacement in _SECRETS:
        texte = motif.sub(remplacement, texte)
    return texte
