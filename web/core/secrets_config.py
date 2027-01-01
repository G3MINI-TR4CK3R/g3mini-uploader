"""Clés et mots de passe des Paramètres : jamais renvoyés au navigateur.

La page apprend seulement si une clé est enregistrée. Elle n'envoie un secret
que pour le remplacer, et l'efface par la liste explicite ``effacer``.
"""
import os
import re
from urllib.parse import urlsplit

from core.conf import _JSON_TO_UPPER, _module_cli

SECRETS = {
    "TRACKER_CONFIG": (
        "Gemini_APIKEY", "Gemini_PID", "TMDB_APIKEY", "TMDB_ACCESS_TOKEN", "YOUTUBE_KEY",
        "IGDB_CLIENT_ID", "IGDB_ID_SECRET", "IMGBB_KEY", "FREE_IMAGE_KEY", "LENSDUMP_KEY",
        "PTSCREENS_KEY", "IMGFI_KEY", "PASSIMA_KEY", "IMARIDE_KEY",
    ),
    "TORRENT_CLIENT_CONFIG": ("QBIT_PASS", "TRASM_PASS", "RTORR_PASS"),
    "OPTIONS": ("PW_API_KEY", "FTPX_PASS"),
    "UPLOADER_TAG": ("PID_OTHER", "APIKEY_OTHER"),
}
WEBHOOK = "web.webhook_url"
# Montre les champs du second compte avant qu'une clé soit enregistrée
ENV_SECOND_COMPTE = "U3D_SECOND_COMPTE"
# Adresses qui peuvent porter « utilisateur:motdepasse@ »
_ADRESSES = {"TRACKER_CONFIG": ("Gemini_URL",), "OPTIONS": ("PW_URL",)}
_A_REMPLIR = {"no_key", "no_pass", "no_pid"}


def _defauts() -> dict:
    """Contenu par défaut, aux noms de sections du dashboard."""
    contenu = _module_cli("defauts").contenu_par_defaut()
    return {_JSON_TO_UPPER.get(section, section): valeurs for section, valeurs in contenu.items()}


def _vide(valeur) -> bool:
    return valeur is None or (isinstance(valeur, str) and not valeur.strip())


def _enregistre(valeur, defaut) -> bool:
    if _vide(valeur):
        return False
    texte = str(valeur).strip().lower()
    return texte not in _A_REMPLIR and texte != str(defaut).lower()


def etats(unit3dbot: dict, web: dict) -> dict:
    """``{"SECTION.CLE": enregistrée ?}``, sans aucune valeur."""
    defauts = _defauts()
    resultat = {}
    for section, cles in SECRETS.items():
        valeurs = unit3dbot.get(section)
        valeurs = valeurs if isinstance(valeurs, dict) else {}
        for cle in cles:
            resultat[f"{section}.{cle}"] = _enregistre(valeurs.get(cle), defauts[section][cle])
    resultat[WEBHOOK] = not _vide(web.get("webhook_url"))
    return resultat


def second_compte(etats_: dict) -> dict:
    """Le bloc est-il montré, et manque-t-il une des deux clés ? D'après ``etats()``."""
    pid, cle = (etats_[f"UPLOADER_TAG.{nom}"] for nom in SECRETS["UPLOADER_TAG"])
    force = os.environ.get(ENV_SECOND_COMPTE, "").strip().lower() in {"1", "true", "yes"}
    return {"visible": force or pid or cle, "incomplet": pid != cle}


def sans_identifiants(adresse):
    """L'adresse sans « utilisateur:motdepasse@ ». Coupe au dernier « @ » : un mot de
    passe mal encodé (avec « / » ou « ? ») ne doit pas passer."""
    if not isinstance(adresse, str):
        return adresse
    return re.sub(r"^([A-Za-z][A-Za-z0-9+.\-]*://)?.*@", r"\1", adresse, flags=re.DOTALL)


def visible(unit3dbot: dict) -> dict:
    """Ce que la page peut recevoir : les champs connus, sans les secrets. Un champ
    inconnu pourrait être une clé : il reste dans le fichier."""
    resultat = {}
    for section, defauts in _defauts().items():
        valeurs = unit3dbot.get(section)
        if not isinstance(valeurs, dict):
            continue
        resultat[section] = {
            cle: sans_identifiants(valeur) if cle in _ADRESSES.get(section, ()) else valeur
            for cle, valeur in valeurs.items()
            if cle in defauts and cle not in SECRETS.get(section, ())
        }
    return resultat


def _adresse_permise(valeur, ancienne, defaut=None) -> bool:
    """http ou https. Vide, « à remplir », par défaut ou inchangée : jamais refusée."""
    if _vide(valeur) or valeur == ancienne or valeur == defaut:
        return True
    if not isinstance(valeur, str):
        return False
    if valeur.strip().lower().startswith("no_"):
        return True
    try:
        return urlsplit(valeur.strip()).scheme.lower() in ("http", "https")
    except ValueError:
        return False


def trier_unit3dbot(actuelle: dict, entrante: dict, *, importe: bool = False) -> tuple[dict, list]:
    """Retire de ``entrante`` ce qui ne doit rien changer. Rend aussi les adresses refusées.

    Un secret absent, ``null``, vide ou par défaut (« no_key », envoyé par une page
    restée ouverte ou un import) n'écrase jamais un secret enregistré.
    """
    defauts = _defauts()
    triee, refusees = {}, []
    for nom, valeurs in entrante.items():
        section = _JSON_TO_UPPER.get(nom, nom)
        if not isinstance(valeurs, dict):
            # Une section connue remplacée par autre chose emporterait ses clés
            if section not in defauts:
                triee[section] = valeurs
            continue
        valeurs = dict(valeurs)
        anciennes = actuelle.get(section)
        anciennes = anciennes if isinstance(anciennes, dict) else {}
        for cle in SECRETS.get(section, ()):
            if cle not in valeurs:
                continue
            nouvelle, defaut = valeurs[cle], defauts[section][cle]
            if not _enregistre(nouvelle, defaut) and _enregistre(anciennes.get(cle), defaut):
                del valeurs[cle]  # effacer passe par ``effacer``, jamais par une valeur par défaut
            elif _vide(nouvelle) and not importe:
                del valeurs[cle]
        for cle in _ADRESSES.get(section, ()):
            if cle not in valeurs:
                continue
            ancienne = anciennes.get(cle)
            if ancienne and valeurs[cle] == sans_identifiants(ancienne):
                del valeurs[cle]
            elif not _adresse_permise(valeurs[cle], ancienne, defauts[section][cle]):
                del valeurs[cle]
                refusees.append(f"{section}.{cle}")
        triee[section] = valeurs
    return triee, refusees


def trier_web(actuelle: dict, entrante: dict) -> tuple[dict, list]:
    """Même règle pour le webhook : vide = inchangé, http ou https seulement."""
    triee, refusees = dict(entrante), []
    if "webhook_url" in triee:
        if _vide(triee["webhook_url"]):
            del triee["webhook_url"]
        elif not _adresse_permise(triee["webhook_url"], actuelle.get("webhook_url")):
            del triee["webhook_url"]
            refusees.append(WEBHOOK)
    return triee, refusees


def a_effacer(demande) -> list:
    """Les noms connus de la liste ``effacer`` ; le reste est ignoré."""
    connus = {f"{section}.{cle}" for section, cles in SECRETS.items() for cle in cles} | {WEBHOOK}
    if not isinstance(demande, list):
        return []
    return [nom for nom in demande if isinstance(nom, str) and nom in connus]


def effacer(unit3dbot: dict, noms: list) -> dict:
    """Copie où chaque secret nommé reprend sa valeur par défaut."""
    defauts = _defauts()
    resultat = dict(unit3dbot)
    for nom in noms:
        section, cle = nom.split(".", 1)
        if section in SECRETS:
            valeurs = resultat.get(section)
            valeurs = valeurs if isinstance(valeurs, dict) else {}
            resultat[section] = {**valeurs, cle: defauts[section][cle]}
    return resultat
