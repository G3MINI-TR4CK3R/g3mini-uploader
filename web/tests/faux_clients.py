# -*- coding: utf-8 -*-
"""Faux Transmission et faux rTorrent : juste ce que l'envoi leur demande.

Même forme que ``FauxQbit`` : ``torrents`` (infohash → nom, dossier, étiquettes),
``ajouts`` (une entrée par ajout) et ``demandes`` (tout ce qui peut changer le client). ``reglages`` : section « client » de la configuration.
"""
import base64
import json
import re
import socketserver
import threading
import xmlrpc.client

import bencode2

from faux_services import QbitInjoignable, _Serveur, infohash


def _nom(torrent: bytes) -> str:
    return bencode2.bdecode(torrent)[b"info"][b"name"].decode()


class FauxTransmission(_Serveur):
    """RPC JSON de Transmission : l'identifiant de session est exigé (409), comme le vrai."""

    SESSION = "session-bidon"

    def __init__(self):
        self.torrents, self.ajouts, self.demandes = {}, [], []
        super().__init__()
        self.reglages = {"TORRENT_CLIENT": "transmission", "TRASM_PORT": self.port}

    def post(self, req):
        demande = json.loads(req.lire())
        if req.headers.get("X-Transmission-Session-Id") != self.SESSION:
            return req.repondre(409, "", entetes=[("X-Transmission-Session-Id", self.SESSION)])
        rendu = {}
        if demande["method"] not in ("session-get", "torrent-get"):
            self.demandes.append((demande["method"], {
                c: v for c, v in (demande.get("arguments") or {}).items() if c != "metainfo"}))
        if demande["method"] == "session-get":
            rendu = {"version": "4.0.5 (bidon)", "rpc-version": 17, "rpc-version-semver": "5.3.0"}
        elif demande["method"] == "torrent-add":
            recu = demande["arguments"]
            torrent = base64.b64decode(recu["metainfo"])
            empreinte, nom = infohash(torrent), _nom(torrent)
            self.ajouts.append(empreinte)
            self.torrents[empreinte] = {"name": nom, "savepath": recu.get("download-dir", ""),
                                        "tags": ",".join(recu.get("labels") or [])}
            rendu = {"torrent-added": {"id": len(self.ajouts), "name": nom, "hashString": empreinte}}
        return req.repondre(200, {"result": "success", "arguments": rendu, "tag": demande.get("tag")})


class FauxRtorrent:
    """XML-RPC de rTorrent dans une enveloppe SCGI."""

    def __init__(self):
        self.torrents, self.ajouts, self.demandes = {}, [], []
        service = self

        class Requete(socketserver.StreamRequestHandler):
            def handle(self):
                entetes = self.rfile.read(int(self._jusqu_a(b":")))
                self.rfile.read(1)  # la virgule
                taille = int(re.search(rb"CONTENT_LENGTH\0(\d+)\0", entetes)[1])
                arguments, methode = xmlrpc.client.loads(self.rfile.read(taille))
                corps = xmlrpc.client.dumps((service._repondre(methode, arguments),),
                                            methodresponse=True).encode()
                self.wfile.write(b"Status: 200 OK\r\nContent-Type: text/xml\r\n"
                                 b"Content-Length: %d\r\n\r\n" % len(corps) + corps)

            def _jusqu_a(self, fin):
                lu = b""
                while not lu.endswith(fin):
                    lu += self.rfile.read(1)
                return lu[:-1]

        class Serveur(socketserver.ThreadingTCPServer):
            daemon_threads = True

        self.serveur = Serveur(("127.0.0.1", 0), Requete)
        self.port = self.serveur.server_address[1]
        self.reglages = {"TORRENT_CLIENT": "rtorrent", "RTORR_PORT": self.port}
        threading.Thread(target=self.serveur.serve_forever, args=(0.05,), daemon=True).start()

    def _repondre(self, methode, arguments):
        if methode == "system.listMethods":
            return ["system.listMethods", "load.raw_start_verbose"]
        self.demandes.append((methode, {"commandes": [
            re.sub(r"(addtime,)\d+", r"\1<heure>", str(a)) for a in arguments
            if not isinstance(a, xmlrpc.client.Binary)]}))
        if methode != "load.raw_start_verbose":
            return 0
        _, torrent, *reglages = arguments
        torrent = torrent.data
        commandes = dict(r.split("=", 1) for r in reglages)
        empreinte = infohash(torrent)
        self.ajouts.append(empreinte)
        self.torrents[empreinte] = {
            "name": _nom(torrent), "savepath": commandes.get("d.directory_base.set", "").strip('"'),
            "tags": commandes.get("d.custom1.set", "").strip('"')}
        return 0

    def fermer(self):
        self.serveur.shutdown()
        self.serveur.server_close()


class TransmissionInjoignable(QbitInjoignable):
    def __init__(self):
        super().__init__()
        self.reglages = {"TORRENT_CLIENT": "transmission", "TRASM_PORT": self.port}


class RtorrentInjoignable(QbitInjoignable):
    def __init__(self):
        super().__init__()
        self.reglages = {"TORRENT_CLIENT": "rtorrent", "RTORR_PORT": self.port}
