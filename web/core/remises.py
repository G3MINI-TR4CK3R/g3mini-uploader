"""Remise en seed depuis l'Inventaire : une à la fois, file en mémoire.

Chaque demande lance ``unit3dup -remettre`` avec une fiche sans secret (numéro du
torrent et dossiers où chercher) et lit son journal. Pas de durée maximale (un
gros pack se lit longtemps) : arrêt seulement si le journal n'avance plus.

« Tout remettre en seed » : un aperçu (client et disque, sans appel au tracker), puis
un lot à part, en mémoire lui aussi. Une demande à l'unité passe toujours avant lui.
"""
import logging
import os
import threading
import time
import uuid
from collections import deque

from core import conf, db, resultats, verifications

_log = logging.getLogger("core.remises")

IDENTIFIANT = "remise"        # un seul processus à la fois : son journal, sa fiche, son pid
FILE_MAX = 20
FINIES_MAX = 50
SANS_PROGRES = 40 * 60        # plus long que la limite de la CLI (30 min)
DOSSIERS_MAX = 50             # dossiers parents tirés de l'historique
PERIODE = 10
PAUSE_LOT = 2                 # secondes entre deux remises : un .torrent à télécharger
ESSAIS_429 = 3                # essais d'une release du lot quand le tracker fait attendre
ESSAIS_CLIENT = 5             # lectures impossibles de suite avant d'arrêter le lot
PANNES_TRACKER = 3            # échecs de suite dus au tracker avant d'arrêter le lot
ECHECS_MONTRES = 200
PROFONDEUR = 3                # comme la CLI (unit3dup/media_manager/remise.py)
_EXTENSIONS = (".mkv", ".mp4", ".avi", ".m2ts")

_verrou = threading.Lock()
_reveil = threading.Event()
_demandes: dict = {}          # numéro → état, dans l'ordre des demandes
_fil = None
_lot = None                   # le dernier lot, en cours ou fini
_apercu = None                # le dernier aperçu : exactement ce que le lot fera
_apercu_verrou = threading.Lock()
_reprise = 0.0                # rien du lot avant cette date (time.monotonic)


def _active(demande: dict) -> bool:
    return demande["etat"] in ("attente", "en_cours")


def demander(tracker_id: int) -> "str | None":
    """Met la demande en file : rend la raison d'un refus, sinon ``None``."""
    numero = str(tracker_id)
    if time.time() < verifications.pas_avant():
        return "limite"
    with _verrou:
        if numero in _demandes and _active(_demandes[numero]):
            return None  # double clic
        if _lot and _lot["en_cours"] and _lot["en_cours"]["tracker_id"] == numero:
            return None  # le lot s'en occupe
        if sum(d["etat"] == "attente" for d in _demandes.values()) >= FILE_MAX:
            return "file_pleine"
        _demandes.pop(numero, None)
        _demandes[numero] = {"tracker_id": numero, "etat": "attente"}
        for ancienne in [n for n, d in _demandes.items() if not _active(d)][:-FINIES_MAX]:
            del _demandes[ancienne]
    demarrer()
    _reveil.set()
    return None


def etats() -> dict:
    limite = verifications.pas_avant()
    with _verrou:
        demandes = [dict(d) for d in _demandes.values()]
        lot = _lot_public()
    return {
        "lot": lot,
        "demandes": demandes,
        "actif": any(map(_active, demandes)),
        "pas_avant": limite if limite > time.time() else None,
    }


def _dossiers(tracker_id: str) -> tuple[list, list]:
    """(chemins connus pour ce numéro, dossiers où chercher)."""
    chemins, parents = db.db_history_pour_remise(tracker_id)
    reglages = conf.load_web_config()
    racines = [reglages.get("source_folder"), *(reglages.get("source_folder_bookmarks") or []),
               *parents[:DOSSIERS_MAX]]
    return chemins, _utiles(racines)


def _utiles(racines: list) -> list:
    # Jamais la racine du disque
    utiles = [os.path.abspath(r) for r in racines if isinstance(r, str) and os.path.isabs(r)]
    return list(dict.fromkeys(r for r in utiles if os.path.dirname(r) != r))


def _suivre(numero: str, release: dict) -> None:
    with _verrou:
        demande = _demandes.get(numero)
        if demande and release.get("phase"):
            demande["phase"], demande["pourcent"] = release["phase"], release["pourcent"]


def executer_une() -> bool:
    """La plus ancienne demande en attente, sinon la suite du lot. Faux : rien à faire maintenant."""
    if time.time() < verifications.pas_avant():
        return False
    with _verrou:
        demande = next((d for d in _demandes.values() if d["etat"] == "attente"), None)
        if demande is not None:
            demande["etat"] = "en_cours"
    if demande is None:
        return _avancer_lot()
    numero = demande["tracker_id"]
    issue, _ = _remettre_une(numero, lambda: _dossiers(numero), lambda r: _suivre(numero, r))
    with _verrou:
        demande.pop("phase", None)
        demande.pop("pourcent", None)
        demande.update(issue, etat="fini")
    return True


def _remettre_une(numero: str, chercher, suivre) -> tuple[dict, dict]:
    """La remise d'une release : (issue, ce que le journal en dit).

    ``chercher`` rend (chemins connus, dossiers où chercher).
    """
    global _reprise
    issue, release = {"outcome": "erreur", "detail": "arrêtée sans conclure"}, None
    try:
        chemins, racines = chercher()
        release = verifications.lancer_cli(
            IDENTIFIANT, "-remettre",
            {"tracker_id": int(numero), "chemins": chemins, "racines": racines},
            sans_progres=SANS_PROGRES, suivre=suivre,
        )
        if release:
            issue = {"outcome": release["outcome"], "detail": release["detail"]}
            if release["outcome"] != "en_seed" and not release["detail"]:
                issue["detail"] = "arrêtée sans conclure"
            if release.get("attendre"):
                verifications.patienter(time.time(), release["attendre"])
            if release["outcome"] == "en_seed":
                db.db_history_remis_en_seed(numero)
    except Exception:
        _log.exception("Remise en seed")
    finally:
        _reprise = time.monotonic() + PAUSE_LOT
        _invalider_client()
    return issue, release or {}


def _invalider_client() -> None:
    from core.torrent import invalider_etats_gemini
    invalider_etats_gemini()


def _attente() -> float:
    reste = _reprise - time.monotonic()
    with _verrou:
        lot = bool(_lot and _lot["actif"])
    return min(reste, PERIODE) if lot and reste > 0 else PERIODE


def _boucle() -> None:
    while True:
        try:
            _reveil.clear()
            if not executer_une():
                _reveil.wait(_attente())
        except Exception:
            _log.exception("Remise en seed")
            time.sleep(PERIODE)


def demarrer() -> None:
    """Un seul fil ; arrête d'abord le processus laissé par l'instance précédente."""
    global _fil
    with _verrou:
        if _fil is not None:
            return
        _fil = threading.Thread(target=_boucle, daemon=True, name="Remises")
    try:
        resultats.arreter_ancien(IDENTIFIANT)
    except Exception:
        _log.exception("Reprise des remises en seed")
    _fil.start()


# ── Tout remettre en seed ─────────────────────────────────────────────────────

def _lire_client() -> tuple[dict, "str | None"]:
    """État de qBittorrent relu maintenant. Une erreur : une absence ne prouve rien."""
    from core import torrent

    url = (conf.load_unit3dbot().get("TRACKER_CONFIG", {}).get("Gemini_URL") or "").rstrip("/")
    torrent.invalider_etats_gemini()
    return torrent.get_qbit_gemini_etats(url)


def _cle(nom: str) -> str:
    """Un nom sans points, espaces ni extension vidéo."""
    base, extension = os.path.splitext(nom)
    if extension.lower() in _EXTENSIONS:
        nom = base
    return nom.replace(".", "").replace(" ", "")


def _reperer(noms: dict, connus: dict, racines: list) -> dict:
    """{numéro: (chemins sur le disque, ceux qui sont des dossiers)}, en un seul parcours.

    Tourne dans un vrai fil (``_hors_boucle``) : ni verrou, ni journal.
    """
    par_cle: dict = {}
    for numero, nom in noms.items():
        par_cle.setdefault(_cle(nom), []).append(numero)
    trouves = {n: dict.fromkeys(c for c in connus.get(n, ()) if os.path.exists(c)) for n in noms}

    def noter(nom, chemin):
        for numero in par_cle.get(_cle(nom), ()):
            trouves[numero][chemin] = None

    vus: dict = {}  # dossier réel → niveau le plus haut déjà exploré
    for racine in racines:
        if os.path.exists(racine):
            noter(os.path.basename(racine), racine)
        file = [(racine, 0)]
        for dossier, niveau in file:  # la liste s'allonge pendant le parcours
            reel = os.path.realpath(dossier)
            if vus.get(reel, PROFONDEUR) <= niveau:
                continue
            vus[reel] = niveau
            try:
                with os.scandir(dossier) as entrees:
                    for entree in entrees:
                        noter(entree.name, entree.path)
                        if niveau + 1 < PROFONDEUR and entree.is_dir(follow_symlinks=False):
                            file.append((entree.path, niveau + 1))
            except OSError:
                continue
    return {n: (list(c), [x for x in c if os.path.isdir(x)]) for n, c in trouves.items() if c}


def _existants(chemins: list) -> list:
    return [c for c in chemins if os.path.exists(c)]


def _hors_boucle(fonction, *arguments):
    """Un disque lent ne doit pas geler le dashboard : vrai fil sous eventlet."""
    try:
        from eventlet import patcher, tpool
    except ImportError:
        return fonction(*arguments)
    if not patcher.is_monkey_patched("thread"):
        return fonction(*arguments)
    return tpool.execute(fonction, *arguments)


def apercu(inventaire: list) -> dict:
    """Ce qu'un lot remettrait, sans aucun appel au tracker : les nombres, ou ``refus``."""
    global _apercu
    with _verrou:
        if _lot and _lot["actif"]:
            return {"refus": "lot_en_cours"}
    if not _apercu_verrou.acquire(blocking=False):
        return {"refus": "recherche"}
    try:
        presents, erreur = _lire_client()
        if erreur:
            return {"refus": erreur}
        noms: dict = {}
        for ligne in inventaire:
            numero = str(ligne.get("tracker_id") or "")
            if numero.isdigit() and numero not in presents:
                noms.setdefault(numero, ligne.get("name") or numero)
        connus, parents = db.db_history_chemins()
        reglages = conf.load_web_config()
        racines = _utiles([reglages.get("source_folder"),
                           *(reglages.get("source_folder_bookmarks") or []), *parents])
        trouves = _hors_boucle(_reperer, noms, connus, racines) if noms else {}
        liste = [{"numero": n, "name": nom, "chemins": trouves[n][0], "racines": trouves[n][1],
                  "essais": 0} for n, nom in noms.items() if n in trouves]
        with _verrou:
            _apercu = {"id": uuid.uuid4().hex, "liste": liste,
                       "introuvables": len(noms) - len(liste)}
            return {"apercu": _apercu["id"], "a_remettre": len(liste),
                    "introuvables": _apercu["introuvables"]}
    finally:
        _apercu_verrou.release()


def lancer_lot(identifiant: str) -> "str | None":
    """Lance ce que l'aperçu ``identifiant`` a annoncé : la raison d'un refus, sinon ``None``."""
    global _lot, _apercu
    with _verrou:
        if _lot and _lot["actif"]:
            return "lot_en_cours"
        if _apercu is None or _apercu["id"] != identifiant:
            return "perime"
        if not _apercu["liste"]:
            return "aucun"
        _lot = {
            "id": identifiant, "actif": True, "arret": False, "motif": None, "en_cours": None,
            "reste": deque(_apercu["liste"]), "total": len(_apercu["liste"]),
            "introuvables": _apercu["introuvables"], "remises": 0, "deja": 0, "echecs": [],
            "pannes_client": 0, "pannes_tracker": 0,
        }
        _apercu = None
    demarrer()
    _reveil.set()
    return None


def arreter_lot() -> bool:
    """Plus rien de nouveau ne part ; la release en cours se termine. Faux : aucun lot."""
    with _verrou:
        if not (_lot and _lot["actif"]):
            return False
        _lot["arret"] = True
        if _lot["en_cours"] is None:
            _lot["actif"] = False
    return True


def _lot_public() -> "dict | None":
    """Sous ``_verrou``."""
    if _lot is None:
        return None
    public = {c: _lot[c] for c in ("id", "actif", "arret", "motif", "total", "introuvables",
                                   "remises", "deja")}
    public.update(
        fait=_lot["remises"] + _lot["deja"] + len(_lot["echecs"]),
        restantes=len(_lot["reste"]), en_cours=_lot["en_cours"] and dict(_lot["en_cours"]),
        nb_echecs=len(_lot["echecs"]), echecs=_lot["echecs"][:ECHECS_MONTRES],
    )
    return public


def _liberer(lot: dict) -> bool:
    """Sous ``_verrou``, après une release du lot."""
    lot["en_cours"] = None
    if lot["arret"] or not lot["reste"]:
        lot["actif"] = False
    return True


def _avancer_lot() -> bool:
    global _reprise
    with _verrou:
        lot = _lot
        if not (lot and lot["actif"]) or time.monotonic() < _reprise:
            return False
        element = lot["reste"].popleft()
        numero = element["numero"]
        lot["en_cours"] = {"tracker_id": numero, "name": element["name"]}

    try:
        presents, erreur = _lire_client()
        chemins = _hors_boucle(_existants, element["chemins"])
    except Exception:
        _log.exception("Remise en seed")
        presents, erreur, chemins = {}, "injoignable", []
    with _verrou:
        if lot["arret"]:
            lot["reste"].appendleft(element)
            return _liberer(lot)
        if numero in presents:  # apparue depuis l'aperçu
            lot["deja"] += 1
            lot["pannes_client"] = 0
            return _liberer(lot)
        if erreur:  # ni absente ni présente : rien ne part
            lot["reste"].appendleft(element)
            lot["pannes_client"] += 1
            if lot["pannes_client"] >= ESSAIS_CLIENT:
                lot["motif"], lot["arret"] = erreur, True
            _reprise = time.monotonic() + PERIODE
            return _liberer(lot)
        lot["pannes_client"] = 0
        if not chemins:  # disparue depuis l'aperçu : aucune demande au tracker
            _noter_echec(lot, element, "fichiers introuvables sur le disque")
            lot["pannes_tracker"] = 0
            return _liberer(lot)

    def suivre(release):
        with _verrou:
            if release.get("phase") and lot["en_cours"]:
                lot["en_cours"].update(phase=release["phase"], pourcent=release["pourcent"])

    issue, release = _remettre_une(
        numero, lambda: (chemins, element["racines"]), suivre)
    with _verrou:
        _conclure(lot, element, issue, release)
        return _liberer(lot)


def _conclure(lot: dict, element: dict, issue: dict, release: dict) -> None:
    """Sous ``_verrou`` : ranger la release du lot, ou arrêter le lot si le tracker est en cause."""
    element["essais"] += 1
    panne, attendre = release.get("panne_tracker"), release.get("attendre")
    if release.get("deja") or issue["outcome"] == "en_seed":
        lot["deja" if release.get("deja") else "remises"] += 1
    elif panne == "cle":
        return _arreter_sur(lot, element, "cle")
    elif attendre and element["essais"] < ESSAIS_429:  # à refaire après l'attente
        lot["reste"].appendleft(element)
        return
    elif panne or attendre:
        lot["pannes_tracker"] += 1
        if lot["pannes_tracker"] >= PANNES_TRACKER:
            return _arreter_sur(lot, element, "panne")
        _noter_echec(lot, element, issue["detail"])
        return
    else:
        _noter_echec(lot, element, issue["detail"])
    lot["pannes_tracker"] = 0


def _arreter_sur(lot: dict, element: dict, motif: str) -> None:
    lot["reste"].appendleft(element)
    lot["motif"], lot["arret"] = motif, True
    _log.warning("Remise en seed arrêtée : %s", motif)


def _noter_echec(lot: dict, element: dict, detail: str) -> None:
    lot["echecs"].append({"name": element["name"], "detail": detail})
    if len(lot["echecs"]) > ECHECS_MONTRES:  # pas affiché : au moins au journal
        _log.warning("Remise en seed, échec : %s — %s",
                     " ".join(element["name"].split()), " ".join(detail.split()))
