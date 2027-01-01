# -*- coding: utf-8 -*-
"""Envoi automatique : ce qui doit être réuni pour que quelque chose parte.

Il envoie pour de vrai : dans le doute, rien ne part. Les réglages sont relus sur le
disque (jamais le cache de ``load_web_config``). L'heure de la dernière vague est gardée
en base (``app_state``) : ni un redémarrage ni un enregistrement n'en ajoutent une.
"""
import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from core import conf, serie
from core import secrets_config as secrets
from core.fluide import disque
from extensions import socketio

_log = logging.getLogger("core.envoi")

MAXIMUM = 50            # commandes d'envoi par vague, au plus
_CLE = "envoi_auto"     # app_state : repere, derniere, envoyes, suspendu
_publie: "dict | None" = None
_publie_verrou = threading.Lock()
_coupe = False          # coupure demandée, pas encore écrite
generation = 0          # change à chaque enregistrement des réglages
connexions = 0          # pages ouvertes depuis le démarrage
_A_LIRE = object()      # équipes pas encore lues sur le disque


def reglages_enregistres() -> None:
    """Ce que l'envoi automatique a jugé avec les anciens réglages ne vaut plus."""
    global generation
    generation += 1


def page_ouverte() -> None:
    """La prochaine analyse lui sera montrée, même sans changement."""
    global connexions
    connexions += 1


def reglages() -> "dict | None":
    """web_config.json relu sur le disque ; ``None`` s'il est illisible."""
    try:
        return conf._deep_merge(conf._web_defaults(), conf.lire_web_config_brut())
    except conf.ConfigIllisible as exc:
        _log.error("%s", exc)
        return None


def actif(cfg: "dict | None") -> bool:
    return bool(cfg) and (cfg.get("auto_upload") or {}).get("enabled") is True


def intervalle(cfg: dict) -> int:
    """Secondes entre deux vagues : celles de l'auto-scan."""
    try:
        return max(1, int((cfg.get("auto_scan") or {}).get("interval_minutes", 60))) * 60
    except (TypeError, ValueError):
        return 3600


def maximum(cfg: dict) -> "int | None":
    valeur = (cfg.get("auto_upload") or {}).get("max_per_run", 5)
    if type(valeur) is not int or valeur < 1:
        return None
    return min(valeur, MAXIMUM)


def _miennes() -> "set | None":
    """Les « Tags de Teams » ; ``None`` s'ils sont illisibles."""
    try:
        tags = (conf.load_unit3dbot().get("UPLOADER_TAG") or {}).get("TAGS_TEAM")
    except Exception as exc:
        _log.error("Tags de Teams illisibles : %s", type(exc).__name__)
        return None
    if tags is not None and not isinstance(tags, list):
        return None
    return {t.strip().upper() for t in tags or [] if isinstance(t, str) and t.strip()}


def ajoute_suivies(cfg: "dict | None") -> bool:
    """La case « ajouter les teams suivies », telle qu'enregistrée."""
    return bool(cfg) and cfg.get("envoi_teams_suivies") is True


def equipes_suivies() -> set:
    """Les équipes que l'envoi automatique peut envoyer, en majuscules.

    Seule lecture de cette liste pour l'envoi automatique : la source change ici.
    Les « Tags de Teams », plus les « Teams suivies » si la case est allumée. « Tags
    de Teams » vides ou illisibles : rien ne part, même la case allumée (sans cette
    liste, la CLI enverrait les Teams suivies en « Release perso »).
    """
    miennes = _miennes()
    if not miennes:
        return set()
    return miennes | _ajoutees(reglages())


def _ajoutees(cfg: "dict | None") -> set:
    if not ajoute_suivies(cfg):
        return set()
    try:
        return set(conf.tags_propres(conf.load_valid_tags()))
    except Exception as exc:
        _log.error("Teams suivies illisibles : %s", type(exc).__name__)
        return set()


def _second_compte_incomplet() -> bool:
    return secrets.second_compte(secrets.etats(conf.load_unit3dbot(), {}))["incomplet"]


def _doublons_controles() -> bool:
    prefs = conf.completer_unit3dbot(conf.load_unit3dbot()).get("USER_PREFERENCES") or {}
    return str(prefs.get("DUPLICATE_ON", "")).strip().lower() in {"true", "1", "yes"}


def _conditions(cfg: "dict | None") -> "str | None":
    """Ce qui manque pour envoyer, accord mis à part ; un code pour la page."""
    if cfg is None:
        return "reglages_illisibles"
    if not (cfg.get("auto_scan") or {}).get("enabled"):
        return "auto_scan_eteint"
    if not cfg.get("source_folder"):
        return "sans_dossier"
    try:
        if not equipes_suivies():
            return "equipes_vides"
        if ajoute_suivies(cfg) and _second_compte_incomplet():
            return "second_compte_incomplet"
        if not _doublons_controles():
            return "doublons_coupes"
    except Exception as exc:
        _log.error("Réglages illisibles : %s", type(exc).__name__)
        return "reglages_illisibles"
    if cfg.get("confirm_mode"):
        return "confirmation"
    return None


def blocage(cfg: "dict | None") -> "str | None":
    """Pourquoi l'envoi activé est suspendu ; ``None`` s'il peut partir."""
    if _coupe or _etat_vagues().get("coupe"):
        return "coupure_non_enregistree"
    raison = _conditions(cfg)
    if raison:
        return raison
    accord = (cfg.get("auto_upload") or {}).get("accord")
    if not isinstance(accord, dict):
        return "accord_absent"
    if (accord.get("dossier") != cfg.get("source_folder")
            or accord.get("sous_dossiers") is not bool(cfg.get("recursive_scan"))):
        return "accord_perime"
    if ajoute_suivies(cfg) and accord.get("suivies") is not True:
        return "accord_suivies"
    if maximum(cfg) is None:
        return "max_invalide"
    return None


def permis(dossier: "str | None" = None, sous_dossiers: "bool | None" = None) -> bool:
    """Vrai si l'envoi automatique peut ajouter un job maintenant.

    ``dossier``, ``sous_dossiers`` : ce que l'analyse a parcouru, qui doit être
    ce que les réglages disent encore.
    """
    cfg = reglages()
    if not actif(cfg) or blocage(cfg):
        return False
    if dossier is None:
        return True
    return (cfg.get("source_folder") == dossier
            and bool(cfg.get("recursive_scan")) == bool(sous_dossiers))


def _equipes_sur_disque(item: dict, chemins_envoyes, tag) -> "set | None":
    """Disque seul, ni verrou ni journal ni réglage : pour ``fluide.disque()``."""
    try:
        if item.get("type") == "collection":
            chemins = item.get("files") or []
        else:
            chemins = chemins_envoyes(item)
        equipes = set()
        for chemin in chemins:
            p = Path(chemin)
            nom = p.stem if p.is_file() else p.name if p.is_dir() else ""
            equipes.add(tag(nom).strip().upper())
        return equipes or None
    except Exception:
        return None


def equipes_envoyees(item: dict, *, direct: bool = False) -> "set | None":
    """Les équipes de tout ce que l'item enverrait ; ``None`` si illisibles.

    ``direct`` : sans vrai fil, pour la file reprise pendant l'import de ``core.job``.
    """
    from core.job import chemins_envoyes    # importés ici, jamais dans le vrai fil
    from core.scanner import _tag
    if direct:
        return _equipes_sur_disque(item, chemins_envoyes, _tag)
    return disque(_equipes_sur_disque, item, chemins_envoyes, _tag)


def toutes_suivies(item: dict, envoyees: "set | None", connues: set) -> bool:
    if envoyees is None:
        _log.warning("Équipe de %r illisible", item.get("name"))
        return False
    return bool(connues) and envoyees <= connues


def equipes_valides(item: dict, envoyees=_A_LIRE) -> bool:
    """Chaque chemin réellement envoyé porte une des ``equipes_suivies()``.

    Recalculé ici : ni le tag du dossier ni ``tag_valid`` (qu'une règle du scan peut
    rendre vrai) ne comptent. Liste vide : rien.
    """
    if envoyees is _A_LIRE:
        envoyees = equipes_envoyees(item)
    return toutes_suivies(item, envoyees, equipes_suivies())


def job_permis(item: dict, envoyees=_A_LIRE) -> bool:
    """Un job automatique peut-il (encore) partir ?

    ``envoyees`` : ses ``equipes_envoyees()``, lues avant de prendre un verrou.
    """
    cfg = reglages()
    if not actif(cfg) or blocage(cfg):
        return False
    racine = os.path.join(os.path.abspath(cfg["source_folder"]), "")
    return (os.path.abspath(item.get("path") or "").startswith(racine)
            and equipes_valides(item, envoyees))


# ── Vagues ────────────────────────────────────────────────────────────────────

def _etat_vagues() -> dict:
    from core.db import db_state_get
    return db_state_get(_CLE)


def _noter(**champs) -> None:
    from core.db import db_state_set
    db_state_set(_CLE, {**_etat_vagues(), **champs})


def _repere() -> float:
    """Instant à partir duquel l'intervalle court ; inconnu ou futur : maintenant."""
    repere, maintenant = _etat_vagues().get("repere"), time.time()
    if not isinstance(repere, (int, float)) or repere > maintenant:
        _noter(repere=maintenant)
        return maintenant
    return repere


def reste(secondes: int) -> float:
    """Secondes avant la prochaine vague."""
    return _repere() + secondes - time.time()


def vague_due(secondes: int) -> bool:
    return reste(secondes) <= 1


def noter_vague() -> float:
    """Avant le premier ajout : une panne en cours de vague n'en redonne pas une.

    Rend le repère de la vague, à présenter à ``vague_en_cours()``.
    """
    repere = time.time()
    _noter(repere=repere, derniere=datetime.now().isoformat(), envoyes=0)
    return repere


def vague_en_cours(repere: float, dossier: str, sous_dossiers: bool) -> bool:
    """Faux dès que la vague ne vaut plus : envoi coupé ou suspendu, ou repère
    réécrit (réactivation, reprise après une suspension)."""
    return permis(dossier, sous_dossiers) and _etat_vagues().get("repere") == repere


def maximum_relu() -> int:
    """Le maximum réglé maintenant ; 0 s'il n'est pas lisible."""
    cfg = reglages()
    return (maximum(cfg) if cfg else None) or 0


def noter_envoyes(nombre: int) -> None:
    _noter(envoyes=nombre)


# ── Réglage et état ───────────────────────────────────────────────────────────

def _retirer_les_automatiques(concerne=None) -> None:
    from core.job import _retirer_les_automatiques as retirer
    retirer(concerne)


def verifier() -> "tuple[bool, str | None]":
    """(activé, raison de la suspension) ; à appeler quand un réglage a pu changer.

    Éteint ou suspendu : les envois automatiques en attente sont retirés. Après une
    suspension, la vague suivante attend un intervalle complet. Envoi actif : ceux
    qui ne sont plus permis (équipe retirée) sont retirés aussi.
    """
    from core.job import _automatiques_en_attente
    # Le disque est lu avant de prendre le verrou
    lues = {j.id: equipes_envoyees(j.item) for j in _automatiques_en_attente()}
    with serie.verrou:
        cfg = reglages()
        allume = actif(cfg) or cfg is None
        raison = blocage(cfg) if allume else None
        if not allume or raison:
            _retirer_les_automatiques()
        else:
            _retirer_les_automatiques(
                lambda j: not job_permis(j.item, lues.get(j.id, _A_LIRE)))
        accord = ((cfg or {}).get("auto_upload") or {}).get("accord")
        # Case éteinte : l'accord l'oublie, la rallumer redemandera la fenêtre
        if cfg and not ajoute_suivies(cfg) and isinstance(accord, dict) and accord.get("suivies"):
            conf.save_web_config({"auto_upload": {"accord": {"suivies": False}}})
        if allume:
            suspendu = bool(_etat_vagues().get("suspendu"))
            if raison and not suspendu:
                _noter(suspendu=True)
            elif not raison and suspendu:
                _noter(suspendu=False, repere=time.time())
    publier()
    return allume, raison


def activer(accord) -> "str | None":
    """Active l'envoi avec l'accord donné par la page ; sinon rend le code du refus."""
    global _coupe
    with serie.verrou:
        cfg = reglages()
        raison = _conditions(cfg)
        if raison:
            return raison
        attendu = {"dossier": cfg["source_folder"],
                   "sous_dossiers": bool(cfg.get("recursive_scan")),
                   "intervalle": (cfg.get("auto_scan") or {}).get("interval_minutes")}
        # Types compris : « 1 » n'est pas vrai, « 60 » n'est pas 60
        if not isinstance(accord, dict) or any(
                type(accord.get(cle)) is not type(valeur) or accord.get(cle) != valeur
                for cle, valeur in attendu.items()):
            return "accord_different"
        # Absent de la demande : éteint
        suivies = ajoute_suivies(cfg)
        if accord.get("suivies", False) is not suivies:
            return "accord_different"
        max_ = accord.get("max")
        if type(max_) is not int or not 1 <= max_ <= MAXIMUM:
            return "max_invalide"
        refus = _recouvrement_watcher(cfg["source_folder"])
        if refus:
            return refus
        # La base d'abord : si elle ne s'écrit pas, rien n'est activé
        _noter(repere=time.time(), suspendu=False)
        conf.save_web_config({"auto_upload": {
            "enabled": True, "max_per_run": max_,
            "accord": {"dossier": attendu["dossier"], "sous_dossiers": attendu["sous_dossiers"],
                       "suivies": suivies, "le": datetime.now().isoformat()},
        }})
        reglages_enregistres()
        _coupe = False      # après l'écriture seulement : l'ancien accord ne revit pas
        _noter(coupe=False)
    publier()
    return None


def _recouvrement_watcher(dossier: str) -> str:
    """Watcher en marche : ses dossiers ne doivent pas faire partir une release deux fois.
    Arrêté, son démarrage fait le contrôle."""
    from core.watcher import _watcher, recouvrement_source
    en_marche = _watcher.dossiers_en_marche()
    return recouvrement_source(dossier, en_marche) if en_marche else ""


def couper() -> "str | None":
    """Immédiat : sous le verrou de chaque ajout, les jobs en attente retirés.

    Rend un code si la coupure n'a pas pu être écrite : rien ne part quand même.
    """
    global _coupe
    raison = None
    with serie.verrou:
        _coupe = True       # la file d'abord : elle se vide même si rien ne s'écrit
        _retirer_les_automatiques()
        try:
            _noter(coupe=True)      # tient après un redémarrage
        except Exception:
            _log.exception("Coupure non notée en base")
        try:
            conf.save_web_config({"auto_upload": {"enabled": False, "accord": None}})
        except Exception as exc:
            _log.error("Coupure de l'envoi automatique non enregistrée : %s", type(exc).__name__)
            raison = "ecriture_impossible"
        else:
            _coupe = False
            _noter(coupe=False)
    publier()
    return raison


def _avec_fuseau(date: "str | None") -> "str | None":
    """La page l'affiche à l'heure du navigateur ; sans fuseau : heure du serveur."""
    try:
        return datetime.fromisoformat(date).astimezone().isoformat()
    except (TypeError, ValueError):
        return None


def _prevu(cfg: "dict | None") -> "dict | None":
    """Les réglages enregistrés que la fenêtre d'accord montre et renvoie."""
    if cfg is None:
        return None
    return {"dossier":       cfg.get("source_folder") or "",
            "sous_dossiers": bool(cfg.get("recursive_scan")),
            "intervalle":    (cfg.get("auto_scan") or {}).get("interval_minutes"),
            "minutes":       intervalle(cfg) // 60,      # ce qui est vraiment appliqué
            "equipes":       sorted(equipes_suivies()),
            "suivies":       ajoute_suivies(cfg),
            # Ce que la case ajoute aux « Tags de Teams »
            "ajoutees":      sorted(_ajoutees(cfg) - (_miennes() or set()))}


def etat() -> dict:
    """``envoi`` de ``/api/autoscan/status``."""
    cfg = reglages()
    allume = actif(cfg) or cfg is None
    raison = blocage(cfg) if allume else None
    auto = (cfg or {}).get("auto_upload") or {}
    accord = auto.get("accord") if isinstance(auto.get("accord"), dict) else {}
    vagues = _etat_vagues()
    prochaine = None
    if allume and not raison and isinstance(vagues.get("repere"), (int, float)):
        maintenant = time.time()
        quand = max(min(vagues["repere"], maintenant) + intervalle(cfg), maintenant)
        prochaine = datetime.fromtimestamp(quand).astimezone().isoformat()
    return {
        "actif":     allume,
        "raison":    raison,
        "dossier":   accord.get("dossier"),
        "max":       maximum(cfg or {}),
        "derniere":  _avec_fuseau(vagues.get("derniere")),
        "prochaine": prochaine,
        "envoyes":   vagues.get("envoyes", 0),
        # Ce qui manque pour activer, envoi éteint compris
        "manque":    _conditions(cfg),
        "prevu":     _prevu(cfg),
    }


def publier() -> None:
    """Prévient la page quand l'état change."""
    global _publie
    try:
        nouveau = etat()
        with _publie_verrou:
            if nouveau == _publie:
                return
            _publie = nouveau
        socketio.emit("auto_scan_envoi", nouveau)
    except AttributeError:
        pass    # redémarrage : Socket.IO n'est pas encore prêt
    except Exception:
        _log.exception("État de l'envoi automatique non publié")
