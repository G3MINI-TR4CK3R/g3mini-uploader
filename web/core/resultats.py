"""Lecture du journal des résultats écrit par la CLI (``common/journal.py``).

Un fichier par job dans ``web/logs/resultats/``, pour toutes ses commandes. Son
nom est une empreinte : l'identifiant du job vient parfois du navigateur. À côté,
le processus lancé (``.pid``) et la demande d'annulation (``.annule``) servent au
redémarrage.
"""
import hashlib
import json
import logging
import os
import signal
import time
from pathlib import Path

from core import conf

_log = logging.getLogger("core.resultats")

# Du plus grave au plus anodin : le premier présent donne le résultat du job.
PRIORITE = ("incertain", "pas_en_seed", "erreur", "refuse", "en_seed", "a_confirmer", "doublon", "ignore")
EN_LIGNE = frozenset({"en_seed", "pas_en_seed", "incertain"})
DELAI_ARRET = 5.0  # secondes entre SIGTERM et SIGKILL


def chemin(job_id, suffixe: str = ".jsonl") -> Path:
    empreinte = hashlib.sha256(str(job_id).encode("utf-8", "surrogatepass")).hexdigest()
    return conf.RESULTATS_DIR / (empreinte + suffixe)


# ── Journal ───────────────────────────────────────────────────────────────────

def lire(job_id) -> "list[dict] | None":
    """Une entrée par release. ``None`` : le fichier existe mais est illisible."""
    try:
        octets = chemin(job_id).read_bytes()
    except FileNotFoundError:
        return []
    except OSError as exc:
        _log.error("Journal des résultats illisible : %s", exc)
        return None
    releases: dict = {}
    for ligne in octets.split(b"\n"):
        try:
            ev = json.loads(ligne)
            cle = (ev["run"], ev["release"])
            etape = ev["etape"]
        except (ValueError, KeyError, TypeError):
            continue  # ligne vide ou tronquée
        r = releases.setdefault(cle, {
            "run": cle[0], "name": "", "path": "", "display_name": "", "tmdb_id": 0, "tracker_id": "",
            "outcome": None, "detail": "", "envoi": False, "etape": "preparee",
        })
        for champ, source in (("name", "nom"), ("path", "chemin"), ("display_name", "display_name"),
                              ("tmdb_id", "tmdb_id"), ("tracker_id", "tracker_id")):
            if ev.get(source):
                r[champ] = ev[source]
        if etape == "en_ligne":
            r.update({c: ev[c] for c in ("nom_enregistre", "corrections") if ev.get(c)})
        if etape in ("envoi", "en_ligne"):
            r["envoi"], r["etape"] = True, etape
            if etape == "envoi" and ev.get("nom_envoye"):  # de quoi vérifier plus tard
                r["fiche"] = {"nom_envoye": ev["nom_envoye"], "archive": ev.get("archive", ""),
                              "tracker": ev.get("tracker", ""), "nom": ev.get("nom", ""),
                              "envoye_le": ev.get("date", ""),
                              "anonyme": ev.get("anonyme") is True}
        elif etape == "progres":
            r["phase"], r["pourcent"] = ev.get("phase"), ev.get("pourcent")
        elif etape == "fin" and ev.get("resultat") in PRIORITE:
            r["outcome"], r["detail"] = ev["resultat"], ev.get("detail", "")
            r["a_reverifier"] = ev.get("a_reverifier", True)
            r["attendre"] = ev.get("attendre", 0)
            r.update({c: ev[c]
                      for c in ("deja", "panne_tracker", "motif", "existants") if ev.get(c)})
            if ev.get("envoi_parti") is False:  # la CLI sait que rien n'est parti
                r["envoi"] = False

    for r in releases.values():
        etape = r.pop("etape")
        if r["outcome"] is None:
            r["outcome"] = {"envoi": "incertain", "en_ligne": "pas_en_seed"}.get(etape, "erreur")
        if r["outcome"] in EN_LIGNE:
            r["envoi"] = True
    return list(releases.values())


def noter_lancement(job_id, run: int, cible: str) -> None:
    """Le dashboard note dans le journal le chemin visé par la commande ``run``."""
    ligne = json.dumps({"etape": "lancement", "run": run, "chemin": cible})
    try:
        fd = os.open(chemin(job_id), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, f"\n{ligne}\n".encode("ascii"))
        finally:
            os.close(fd)
    except OSError as exc:
        _log.warning("Lancement non noté : %s", exc)


def lancements(job_id) -> dict:
    """{run: chemin visé} des commandes réellement lancées."""
    try:
        octets = chemin(job_id).read_bytes()
    except OSError:
        return {}
    runs = {}
    for ligne in octets.split(b"\n"):
        try:
            ev = json.loads(ligne)
            if ev["etape"] == "lancement":
                runs[ev["run"]] = ev["chemin"]
        except (ValueError, KeyError, TypeError):
            continue
    return runs


def _lancees(cible: str, releases: list, runs: dict) -> tuple:
    """(commandes lancées pour ce chemin, sa release la plus grave ou None)."""
    voulu = os.path.abspath(cible)
    lances = {run for run, vise in runs.items() if vise == voulu}
    concernees = ([r for r in releases if r["path"] == voulu]
                  or [r for r in releases if r["run"] in lances])
    pire = min(concernees, key=lambda r: PRIORITE.index(r["outcome"]), default=None)
    return lances, pire


def release_du_chemin(cible: str, releases: list, runs: dict) -> "dict | None":
    """La release dont vient le résultat de ce chemin."""
    return _lancees(cible, releases, runs)[1]


def resultat_du_chemin(cible: str, releases: list, runs: dict, codes: list) -> tuple:
    """(outcome, détail, numéro) d'un chemin du job, sans jamais emprunter à un autre.

    Sa release ; à défaut celles des commandes lancées pour lui ; à défaut il
    n'est jamais parti.
    """
    lances, r = _lancees(cible, releases, runs)
    if r:
        return r["outcome"], r["detail"], r["tracker_id"] or None
    if lances:  # la commande a tourné sans rien noter : son code, s'il est connu
        obtenus = {codes[run] if run < len(codes) else None for run in lances}
        if 3 in obtenus:
            return "incertain", "", None
        return "erreur" if obtenus == {1} else "inconnu", "", None
    return "erreur", "pas envoyée : le job s'est arrêté avant", None


def a_envoye(releases: "list | None") -> bool:
    """Vrai si un envoi est parti, ou a pu partir (journal illisible compris)."""
    return releases is None or any(r["envoi"] for r in releases)


def bilan(releases: "list | None") -> tuple[str, str]:
    """(résultat du job, détail). Sans aucune release : « inconnu »."""
    if releases is None:
        return "incertain", "journal des résultats illisible"
    for outcome in PRIORITE:
        concernees = [r for r in releases if r["outcome"] == outcome]
        if concernees:
            return outcome, next((r["detail"] for r in concernees if r["detail"]), "")
    return "inconnu", ""


def effacer(job_id) -> None:
    for suffixe in (".jsonl", ".pid", ".annule"):
        try:
            chemin(job_id, suffixe).unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            _log.warning("Suppression impossible : %s", exc)


def marquer_annule(job_id) -> None:
    try:
        chemin(job_id, ".annule").touch(mode=0o600)
    except OSError as exc:
        _log.warning("Annulation non notée : %s", exc)


def est_annule(job_id) -> bool:
    return chemin(job_id, ".annule").exists()


def purger(jours: int, ids_en_file) -> None:
    """Retire les fichiers orphelins trop anciens, jamais ceux d'un job en file."""
    if jours <= 0:
        return
    proteges = {chemin(i).stem for i in ids_en_file}
    limite = time.time() - jours * 86400
    for fichier in conf.RESULTATS_DIR.iterdir():
        try:
            if fichier.stem not in proteges and fichier.stat().st_mtime < limite:
                fichier.unlink()
        except OSError:
            pass


# ── Processus lancé ───────────────────────────────────────────────────────────

def heure_de_demarrage(pid: int) -> "str | None":
    """Champ « starttime » de /proc ; ``None`` si le processus n'existe plus."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        champs = stat.rsplit(")", 1)[1].split()
        return None if champs[0] in ("Z", "X") else champs[19]
    except (OSError, IndexError):
        return None


def noter_processus(job_id, pid: int) -> None:
    depart = heure_de_demarrage(pid)
    if depart is None:
        return
    try:
        fichier = chemin(job_id, ".pid")
        fichier.write_text(f"{pid} {depart}", encoding="ascii")
        fichier.chmod(0o600)
    except OSError as exc:
        _log.warning("Processus du job non noté : %s", exc)


def arreter_ancien(job_id) -> bool:
    """Arrête le processus laissé par l'instance précédente. Faux s'il résiste."""
    try:
        texte = chemin(job_id, ".pid").read_text(encoding="ascii")
        pid, depart = texte.split()
        pid = int(pid)
    except (OSError, ValueError):
        return True
    # Même pid ET même heure de démarrage : sinon c'est un autre processus
    for signe in (signal.SIGTERM, signal.SIGKILL):
        if pid <= 1 or heure_de_demarrage(pid) != depart:
            return True
        _log.warning("Arrêt du processus %d resté d'une instance précédente", pid)
        try:
            if os.getpgid(pid) == pid:
                os.killpg(pid, signe)
            else:
                os.kill(pid, signe)
        except ProcessLookupError:
            return True
        except OSError as exc:
            _log.error("Arrêt impossible : %s", exc)
        fin = time.monotonic() + DELAI_ARRET
        while time.monotonic() < fin and heure_de_demarrage(pid) == depart:
            time.sleep(0.05)
    return heure_de_demarrage(pid) != depart
