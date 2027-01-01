# -*- coding: utf-8 -*-
"""Les releases du tracker qui font doublon, avec les règles communes (``comparaison``, ``titres``)."""
from types import SimpleNamespace

from moteur.tronc.demande import Demande
from unit3dup.duplicate import Duplicate
from unit3dup.media import Media


class Doublons(Duplicate):
    def __init__(self, media: Media, tracker: str, demande: Demande):
        self._demande = demande
        super().__init__(content=media, tracker_name=tracker, cli=SimpleNamespace(notitle=None))

    def _numero_tmdb(self) -> str:
        return str(self._demande.tmdb_id or "")

    def _dossiers_source(self) -> list:
        return self._demande.dossiers_source

    def trouver(self) -> "list[dict]":
        """Sauf celles que l'utilisateur a vues dans le tableau et acceptées."""
        lignes = self.chercher(lambda mots: self.torrent_info.search(mots).get("data") or [])
        trouves = []
        for ligne in lignes:
            if isinstance(ligne, dict) and str(ligne.get("id")) in self._demande.doublons_confirmes:
                continue
            juge = self.juger(ligne)
            if juge:
                release, verdict = juge
                trouves.append({"numero": release["tracker_id"], "nom": release["name"],
                                "taille": release["size_gb"], "niveau": verdict.niveau, "raison": verdict.raison})
        return trouves
