# -*- coding: utf-8 -*-
"""L'envoi au tracker : le SEUL endroit du moteur qui publie quelque chose.

Noter, envoyer une fois, lire la réponse. Aucun nouvel essai ici ni ailleurs : sans réponse
claire, l'envoi est « incertain », et seule une lecture du tracker peut conclure.
"""
import re
from dataclasses import dataclass
from urllib.parse import urljoin

import requests
import urllib3

from common.resultat import Resultat
from common.trackers.data import entete_cle, get_credentials_for_release, refus_compte, trackers_api_data
from moteur.tronc.journal import DejaPartie, EnvoiInterdit, Release
from unit3dup.reponse import Reponse, lire

ENTETES = {"User-Agent": "Unit3D-up/0.0 (Linux 5.10.0-23-amd64)", "Accept": "application/json"}
DELAI = (10, 130)  # secondes : connexion, réponse


@dataclass(frozen=True)
class Envoi:
    """Ce qu'un module a préparé. ``formulaire["name"]`` décide du compte."""
    formulaire: dict
    archive: str                 # .torrent à envoyer
    nfo: "bytes | None" = None   # déjà dans l'encodage attendu par le site
    tracker: str = "GEMINI"

    @property
    def nom(self) -> str:
        return str(self.formulaire.get("name") or "")

    @property
    def anonyme(self) -> bool:
        return bool(int(self.formulaire.get("anonymous") or 0))


def _jamais_connecte(exc: requests.RequestException) -> bool:
    if isinstance(exc, requests.ConnectTimeout):
        return True
    if not isinstance(exc, requests.ConnectionError) or not exc.args:
        return False
    # Couvre aussi l'échec de résolution du nom
    return isinstance(getattr(exc.args[0], "reason", None), urllib3.exceptions.NewConnectionError)


def envoyer(release: Release, envoi: Envoi) -> Reponse:
    """Envoie une fois. ``resultat`` de la réponse : ``None`` si le tracker a accepté.

    Tout autre résultat qu'« incertain » prouve que cet appel n'a rien créé. Une exception après
    ``release.envoi()`` ne prouve rien : ``release.envoi_parti`` reste vrai.
    """
    refus = refus_compte(envoi.nom)
    if refus:
        return Reponse(Resultat.ERREUR, f"{refus}, rien n'est parti")
    _, cle = get_credentials_for_release(envoi.nom)
    with open(envoi.archive, "rb") as fichier:
        joints = {"torrent": ("upload.torrent", fichier.read(), "application/x-bittorrent")}
    if envoi.nfo is not None:
        joints["nfo"] = ("file.nfo", envoi.nfo, "text/plain; charset=cp437")

    with requests.Session() as session:
        # Préparée avant d'être notée : une erreur ici ne passe pas pour un envoi
        demande = session.prepare_request(requests.Request(
            "POST", urljoin(trackers_api_data[envoi.tracker.upper()]["url"], "api/torrents/upload"),
            data=envoi.formulaire, files=joints, headers={**ENTETES, **entete_cle(cle)}))
        reglages = session.merge_environment_settings(demande.url, {}, None, None, None)
        try:
            release.envoi(envoi.nom, envoi.tracker, anonyme=envoi.anonyme, archive=envoi.archive)
        except DejaPartie as exc:
            # « ignorée » ne cache pas, dans le journal, le résultat du premier envoi
            return Reponse(Resultat.IGNORE, f"pas renvoyée : {exc}")
        except EnvoiInterdit as exc:
            return Reponse(Resultat.ERREUR, f"envoi refusé, rien n'est parti : {exc}")
        try:
            # Une redirection suivie changerait l'envoi en lecture
            recue = session.send(demande, timeout=DELAI, allow_redirects=False, **reglages)
        except requests.RequestException as exc:
            # Le texte de l'exception contient l'adresse : son genre seulement
            genre = type(exc).__name__
            if _jamais_connecte(exc):
                return Reponse(Resultat.ERREUR, f"connexion au tracker impossible, rien n'est parti ({genre})")
            return Reponse(Resultat.INCERTAIN, f"envoi incertain, pas de réponse du tracker ({genre})")

    reponse = lire(recue.status_code, recue.headers, recue.text)
    if reponse.resultat is None:
        numero = re.search(r"/download/(\d+)", reponse.lien)
        corrige = reponse.nom != envoi.nom or reponse.corrections
        release.en_ligne(numero[1] if numero else "",
                         **({"nom_enregistre": reponse.nom, "corrections": reponse.corrections} if corrige else {}))
    return reponse
