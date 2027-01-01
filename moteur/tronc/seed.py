# -*- coding: utf-8 -*-
"""La mise en seed : « en seed » seulement si le client le confirme (qBittorrent) ou a pris
le torrent sans erreur (Transmission, rTorrent)."""
from types import SimpleNamespace

from common import config_settings
from common.resultat import ArretUtilisateur, Resultat, masquer
from common.torrent_clients import QbittorrentClient, RTorrentClient, TransmissionClient

CLIENTS = {"qbittorrent": QbittorrentClient, "transmission": TransmissionClient, "rtorrent": RTorrentClient}
INJOIGNABLE = "client torrent injoignable"


class _Injoignable(Exception):
    pass


def description(exc: BaseException) -> str:
    if isinstance(exc, SystemExit):
        return f"arrêt du programme pendant le traitement (code {masquer(exc.code)})"
    return f"{type(exc).__name__}: {masquer(exc)}"


class Seed:
    """Un seul client pour toutes les releases ; reconnecté une fois si l'appel échoue."""

    def __init__(self):
        self._client = None

    @staticmethod
    def _connecter():
        try:
            client = CLIENTS[config_settings.torrent_client_config.TORRENT_CLIENT.lower()]()
            connecte = client.connect()
        except ArretUtilisateur:
            raise
        except (Exception, SystemExit) as exc:
            raise _Injoignable from exc
        if connecte is None:
            raise _Injoignable
        return client

    def joignable(self) -> bool:
        """Connecte le client maintenant ; il servira à toutes les releases."""
        try:
            self._client = self._client or self._connecter()
        except _Injoignable:
            return False
        return True

    def mettre(self, chemin: str, nom: str, archive: str) -> "tuple[Resultat, str, str]":
        """(résultat, détail, empreinte du torrent si le client la donne)."""
        contenu = SimpleNamespace(torrent_path=chemin, file_name=chemin, torrent_name=nom)
        for essai in (1, 2):
            try:
                if self._client is None:
                    self._client = self._connecter()
                empreinte = self._client.send_to_client(
                    tracker_data_response="", torrent=None, content=contenu, archive_path=archive)
                return *self._client.confirmer(empreinte), empreinte or ""
            except ArretUtilisateur:
                raise
            except (Exception, SystemExit) as exc:
                self._client = None
                raison = INJOIGNABLE if isinstance(exc, _Injoignable) else (
                    f"le client torrent a échoué : {description(exc)}")
        return Resultat.PAS_EN_SEED, raison, ""
