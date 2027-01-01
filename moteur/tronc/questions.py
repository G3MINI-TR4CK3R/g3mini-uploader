# -*- coding: utf-8 -*-
"""Poser une question au dashboard : un événement du journal, et une réponse écrite.

La question part dans le journal (étape « question »), avec un numéro. La réponse arrive
sur l'entrée du moteur, une ligne JSON : ``{"question": 3, "reponse": "oui"}``. Sans
personne pour répondre (envoi automatique, dashboard arrêté), ``SansReponse`` : la release
est laissée, jamais envoyée au hasard.
"""
import itertools
import json

from moteur.tronc.journal import propres


class SansReponse(BaseException):
    """Pas une ``Exception`` : aucun ``except Exception`` ne doit la retenir et laisser
    l'envoi continuer."""


class Questions:
    def __init__(self, journal, entree, *, auto: bool = False):
        self._journal, self._entree, self._auto = journal, entree, auto
        self._numeros = itertools.count(1)

    def poser(self, release, code: str, choix: list, **precisions) -> str:
        """La réponse, toujours l'un des ``choix`` (liste vide : texte libre)."""
        if self._auto:
            raise SansReponse(code)
        numero = next(self._numeros)
        if not self._journal.ecrire("question", release=release.numero, question=numero,
                                    code=code, choix=choix, **propres(precisions)):
            raise SansReponse(code)
        for ligne in iter(self._entree.readline, ""):
            try:
                recu = json.loads(ligne)
                reponse = recu["reponse"] if recu["question"] == numero else None
            except (ValueError, KeyError, TypeError):
                continue
            # Réponse à une autre question, ou hors des choix : ce n'est pas un accord
            if isinstance(reponse, str) and (reponse in choix if choix else reponse.strip()):
                return reponse
        raise SansReponse(code)


def reponse(numero: int, texte: str) -> str:
    """La ligne que le dashboard écrit au moteur."""
    return json.dumps({"question": numero, "reponse": texte}) + "\n"
