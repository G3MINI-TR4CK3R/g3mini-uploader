# -*- coding: utf-8 -*-

import os

import requests

from common import config_settings


def donnees_gemini(reglages) -> dict:
    """Adresse et clés du compte principal, d'après la section ``tracker_config``."""
    return {
        "url": reglages.Gemini_URL,
        "api_key": reglages.Gemini_APIKEY,
        "pass_key": reglages.Gemini_PID,
        "announce": f"{reglages.Gemini_URL}/announce/{reglages.Gemini_PID}",
        "source": "Gemini",
    }


trackers_api_data = {'GEMINI': donnees_gemini(config_settings.tracker_config)}


_VIDEO_EXTS = {
    ".mkv", ".mp4", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v",
    ".mpg", ".mpeg", ".ts", ".m2ts", ".vob", ".iso", ".divx",
}


ATTENTE_429 = 60  # secondes, sans Retry-After lisible
ATTENTE_429_MAX = 24 * 3600  # une valeur aberrante ne bloque pas tout indéfiniment


class TropDeRequetes(Exception):
    """HTTP 429 : ``attendre`` secondes avant de redemander."""

    def __init__(self, reponse):
        try:
            self.attendre = min(max(1, int(reponse.headers.get("Retry-After", ""))), ATTENTE_429_MAX)
        except ValueError:
            self.attendre = ATTENTE_429
        super().__init__("trop de requêtes (HTTP 429)")


def equipes_enregistrees() -> set[str]:
    """Les « Tags de Teams » des Paramètres, en majuscules."""
    tags = getattr(config_settings.uploader_tag, 'TAGS_TEAM', None) or []
    return {t.strip().upper() for t in tags} - {""}


def equipe_enregistree(release_name: str) -> bool:
    """True si la release finit par « -EQUIPE », avec une équipe des « Tags de Teams »."""
    # Le mode -u passe un nom de fichier (« …-EQUIPE.mkv »), -f un nom de dossier.
    # Seule une vraie extension vidéo est retirée : os.path.splitext() prendrait
    # « .x265-EQUIPE » pour une extension.
    nom = os.path.basename(release_name or "")
    sans_extension, ext = os.path.splitext(nom)
    if ext.lower() in _VIDEO_EXTS:
        nom = sans_extension
    _, tiret, equipe = nom.rpartition('-')
    return bool(tiret) and equipe.strip().upper() in equipes_enregistrees()


def _compte_secondaire() -> tuple[str, str]:
    """(PID, clé API) du second compte ; « » pour un champ vide."""
    tags = config_settings.uploader_tag
    return tuple(str(getattr(tags, champ, None) or "").strip() for champ in ("PID_OTHER", "APIKEY_OTHER"))


def refus_compte(release_name: str) -> str:
    """Pourquoi aucun compte ne convient à cette release ; « » si l'un convient.

    Le second compte à moitié rempli : ni mélange, ni retour au compte principal.
    """
    pid, cle = _compte_secondaire()
    if bool(pid) == bool(cle) or equipe_enregistree(release_name):
        return ""
    manque = ("PID alternatif enregistré sans sa clé API" if pid
              else "clé API alternative enregistrée sans son PID")
    return f"{manque} : remplir les deux ou vider les deux dans les Paramètres"


def get_credentials_for_release(release_name: str) -> tuple[str, str]:
    """
    (PID, clé API) du compte de la release, d'après le nom envoyé au tracker.

    Second compte s'il est complet et que l'équipe n'est pas dans les « Tags de Teams ».
    Compte principal sinon, et pour les lectures sans release (nom vide).
    Avant d'envoyer ou de mettre en seed, voir ``refus_compte()``.
    """
    pid, cle = _compte_secondaire()
    if release_name and pid and cle and not equipe_enregistree(release_name):
        return pid, cle
    return (
        config_settings.tracker_config.Gemini_PID or '',
        config_settings.tracker_config.Gemini_APIKEY or '',
    )


def entete_cle(cle) -> dict[str, str]:
    """La clé API va dans un en-tête : dans l'adresse, elle finirait dans les journaux du serveur.

    Un caractère impossible dans un en-tête est retiré : le tracker refusera la clé (401)
    au lieu d'une erreur en plein envoi.
    """
    cle = "".join(c for c in str(cle or "") if "!" <= c <= "~")
    return {"Authorization": f"Bearer {cle}"} if cle else {}


class StatutRefuse(Exception):
    """Le tracker n'a pas servi le .torrent ; ``code`` : sa réponse HTTP."""

    def __init__(self, code: int):
        super().__init__(f"HTTP {code}")
        self.code = code


def download_torrent_from_url(
    url: str,
    destination_path: str,
    *,
    api_token: str | None = None,
    headers: dict | None = None,
    lever_429: bool = False,
    lever_statut: bool = False,
) -> bool:
    """Télécharge un .torrent depuis le tracker (api_token = compte utilisé à l'upload)."""
    try:
        response = requests.get(
            url,
            headers={**(headers or {}), **entete_cle(api_token)},
            timeout=30,
        )
    except requests.RequestException:
        return False
    if response.status_code == 429 and lever_429:
        raise TropDeRequetes(response)
    if response.status_code == 200:
        with open(destination_path, "wb") as file:
            file.write(response.content)
        return True
    if lever_statut:
        raise StatutRefuse(response.status_code)
    return False


def build_tracker_announces(tracker_name_list: list[str], release_name: str) -> list[list[str]]:
    """URLs d'annonce (str pour torf ; encodage bytes au patch bencode)."""
    announces: list[list[str]] = []
    for tracker in tracker_name_list:
        if not tracker:
            continue
        api_data = trackers_api_data[tracker.upper()]
        pid, _ = get_credentials_for_release(release_name)
        if not pid:
            pid = api_data.get("pass_key") or ""
        base_url = (api_data["url"] or "").rstrip("/")
        if not base_url or not pid:
            continue
        announces.append([f"{base_url}/announce/{pid}"])
    return announces