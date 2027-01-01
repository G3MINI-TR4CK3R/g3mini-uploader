"""Job class, JobResultCollector, background scheduler thread."""
import logging
import os
import pty
import queue
import re
import select
import signal
import subprocess
import threading
import time as _time
import uuid
from datetime import datetime
from pathlib import Path

from core import envoi, numeros, refus, remises, resultats, serie, verifications
from core.conf import (
    VENV_BIN, add_to_history, add_to_queue_state, save_job_transcript,
    remove_from_queue_state, masquer,
)
from core.duplicate import vider_memoire
from core.nom import NOM
from core.stream import ConsoleStream, strip_ansi, _PROGRESS_RE
from extensions import socketio
from shared import _jobs, _jobs_lock, _job_queue, _queue_cv

_log = logging.getLogger("core.job")

# Codes de sortie de la CLI (décrits dans common/resultat.py)
_SORTIE_OK = 0
_SORTIE_ECHEC = 1
_SORTIE_EN_LIGNE_SANS_SEED = 3
_SORTIE_RIEN_ENVOYE = 4
# Réglage refusé par la CLI au démarrage (common/settings.py)
_CHAMP_REFUSE = re.compile(r"(?:Please fix (?:the )?'|(?:Invalid URL|No PID) value for )(\w+)", re.IGNORECASE)

# Résultats qui interdisent de relancer sans que l'utilisateur ait vérifié
A_VERIFIER = frozenset({"incertain", "pas_en_seed"})
_INTERROMPU_PAR_REDEMARRAGE = "interrompu par un redémarrage"

# Libellé, couleur et icône Discord de chaque résultat
_VERT, _ORANGE, _ROUGE, _GRIS = 3066993, 15105570, 15158332, 8421504
_DISCORD = {
    "en_seed":     ("En seed", _VERT, "✅"),
    "pas_en_seed": ("En ligne, pas en seed : ne renvoie pas", _ORANGE, "⚠️"),
    "incertain":   ("Envoi incertain : ne renvoie pas", _ORANGE, "⚠️"),
    "erreur":      ("Erreur", _ROUGE, "❌"),
    "refuse":      ("Refusée par le tracker", _ROUGE, "❌"),
    "doublon":     ("Doublon", _GRIS, "ℹ️"),
    "ignore":      ("Ignorée", _GRIS, "ℹ️"),
    "a_confirmer": ("À confirmer, rien envoyé", _GRIS, "ℹ️"),
    "inconnu":     ("Résultat inconnu", _ROUGE, "❌"),
}

# ── Output parsing regexes ────────────────────────────────────────────────────
_JOB_LINE_RE = {
    "command":        re.compile(r"^▶\s+(.+)$"),
    "response":       re.compile(r"\[RESPONSE\]->\s*'([^']+)'\.*\.*\.*\.*(.+)", re.I),
    "display_name":   re.compile(r"'DISPLAYNAME'\.\.\.\{([^}]+)\}", re.I),
    "tmdb_keywords":  re.compile(r"'TMDB KEYWORDS'\.\.\s*(.+)", re.I),
    "tmdb_id":        re.compile(r"TMDB[- ]ID\s+(\d+)", re.I),
    "your_file":      re.compile(r"Your file - size:\s*'([^']+)'", re.I),
    "tracker_match":  re.compile(r"Tracker - size:", re.I),
    "size_th":        re.compile(r"Size_TH:\s*([\d.]+)\s*%", re.I),
    "exit":           re.compile(r"\[EXIT\s+(\d+)\]"),
    "upload_ok":      re.compile(r"Upload confirmé", re.I),
    "upload_cancel":  re.compile(r"Upload annulé", re.I),
    "watcher_skip":   re.compile(r"Watcher Active\.\.\s*skip", re.I),
    "watcher_path":   re.compile(r"\[Watcher\]\s+'([^']+)'"),
    "nfo":            re.compile(r"\[NFO\]\s*(.+)"),
    "tracker_done":   re.compile(r"Tracker\s+'([^']+)'\s+Done", re.I),
    "error_response": re.compile(r"\[RESPONSE\]->\s*'([^']+)'", re.I),
}


class JobResultCollector:
    """Builds structured JSON from unit3dup console output."""

    def __init__(self, item: dict):
        self._events: list[dict] = []
        self._commands: list[str] = []
        self._exit_codes: list[int] = []
        self._stdin: list[str] = []
        self.parsed: dict = {
            "display_name":       None,
            "tmdb_keywords":      None,
            "tmdb_id":            None,
            "tracker":            None,
            "tracker_message":    None,
            "your_file_size":     None,
            "size_th_pct":        None,
            "duplicate_scan":     item.get("duplicate"),
            "watcher_destination": None,
            "upload_confirmed":   None,
            "tracker_matches":    [],
            "nfo":                [],
            "errors":             [],
        }

    def _event(self, kind: str, **kw) -> dict:
        ev = {"ts": datetime.now().isoformat(), "kind": kind, **kw}
        self._events.append(ev)
        if len(self._events) > 300:
            self._events = self._events[-300:]
        return ev

    def add_command(self, cmd: list):
        line = " ".join(cmd)
        self._commands.append(line)
        self._event("command", command=line)

    def record_stdin(self, text: str):
        self._stdin.append(text)
        self._event("stdin", text=text)
        if re.fullmatch(r"\d+", text.strip()):
            self.parsed["tmdb_id"] = int(text.strip())

    def set_exit(self, code: int):
        self._exit_codes.append(code)
        self._event("exit", code=code)

    def feed_text(self, text: str):
        for raw in text.splitlines():
            line = strip_ansi(raw).strip()
            if not line or _PROGRESS_RE.search(line):
                continue
            self._parse_line(line)

    def _parse_line(self, line: str):
        m = _JOB_LINE_RE["command"].match(line)
        if m:
            cmd = m.group(1).strip()
            if cmd and cmd not in self._commands:
                self._commands.append(cmd)
            self._event("command_echo", command=cmd)
            return
        m = _JOB_LINE_RE["display_name"].search(line)
        if m:
            self.parsed["display_name"] = m.group(1).strip()
            self._event("display_name", value=self.parsed["display_name"])
            return
        m = _JOB_LINE_RE["tmdb_keywords"].search(line)
        if m:
            kw = m.group(1).strip().rstrip("'").strip()
            self.parsed["tmdb_keywords"] = kw
            self._event("tmdb_keywords", keywords=kw)
            return
        m = _JOB_LINE_RE["tmdb_id"].search(line)
        if m:
            self.parsed["tmdb_id"] = int(m.group(1))
            self._event("tmdb_id", id=self.parsed["tmdb_id"])
            return
        m = _JOB_LINE_RE["response"].search(line)
        if m:
            self.parsed["tracker"] = m.group(1).strip()
            self.parsed["tracker_message"] = m.group(2).strip()
            self._event("tracker_response", tracker=self.parsed["tracker"],
                        message=self.parsed["tracker_message"])
            return
        if _JOB_LINE_RE["tracker_match"].search(line):
            self.parsed["tracker_matches"].append(line)
            self._event("duplicate_match", line=line)
            return
        m = _JOB_LINE_RE["your_file"].search(line)
        if m:
            self.parsed["your_file_size"] = m.group(1).strip()
            self._event("your_file", size=self.parsed["your_file_size"])
            return
        m = _JOB_LINE_RE["size_th"].search(line)
        if m:
            self.parsed["size_th_pct"] = float(m.group(1))
            self._event("size_th", pct=self.parsed["size_th_pct"])
            return
        m = _JOB_LINE_RE["exit"].search(line)
        if m:
            self.set_exit(int(m.group(1)))
            return
        if _JOB_LINE_RE["upload_ok"].search(line):
            self.parsed["upload_confirmed"] = True
            self._event("upload_confirmed")
            return
        if _JOB_LINE_RE["upload_cancel"].search(line):
            self.parsed["upload_confirmed"] = False
            self._event("upload_cancelled")
            return
        m = _JOB_LINE_RE["watcher_path"].search(line)
        if m:
            self.parsed["watcher_destination"] = m.group(1).strip()
            self._event("watcher_path", path=self.parsed["watcher_destination"])
            return
        if _JOB_LINE_RE["watcher_skip"].search(line):
            self._event("watcher_skip", line=line)
            return
        m = _JOB_LINE_RE["nfo"].search(line)
        if m:
            msg = m.group(1).strip()
            self.parsed["nfo"].append(msg)
            self._event("nfo", message=msg)
            return
        m = _JOB_LINE_RE["tracker_done"].search(line)
        if m:
            self._event("tracker_done", tracker=m.group(1).strip())
            return
        if _JOB_LINE_RE["error_response"].search(line) and "error" in line.lower():
            self.parsed["errors"].append(line)
            self._event("error", message=line)
            return
        if "UploadBot" in line and (
            "obligatoire" in line or "required" in line.lower() or "error" in line.lower()
        ):
            self.parsed["errors"].append(line)
            self._event("tracker_error", message=line)

    def to_dict(self, *, status: str, started_at: str | None, ended_at: str | None) -> dict:
        return {
            "status":     status,
            "started_at": started_at,
            "ended_at":   ended_at,
            "commands":   list(self._commands),
            "exit_codes": list(self._exit_codes),
            "stdin":      list(self._stdin),
            "parsed":     dict(self.parsed),
            "events":     list(self._events),
        }


def _parse_transcript_to_result(transcript: str, meta: dict) -> dict:
    item = {
        "id":   meta.get("job_id"),
        "name": meta.get("name"),
        "path": meta.get("path"),
        "type": meta.get("type"),
        "tag":  meta.get("tag"),
    }
    col = JobResultCollector(item)
    col.feed_text(transcript)
    return col.to_dict(
        status=meta.get("status", "unknown"),
        started_at=meta.get("started_at"),
        ended_at=meta.get("ended_at"),
    )


# ── Job ───────────────────────────────────────────────────────────────────────
def _chemins_du_job(item: dict) -> set:
    """Tout ce que le job enverra : dossier, saisons et épisode S01E01 calculé."""
    chemins = [item.get("path"), *item.get("seasons", [])]
    if item.get("type") != "file":
        from core.scanner import episode_upload_for_item
        try:
            chemins.append(item.get("episode_upload") or episode_upload_for_item(item))
        except OSError as exc:
            _log.warning("Épisode du job introuvable : %s", exc)
    return {os.path.abspath(c) for c in chemins if c}


def _commandes(item: dict, binaire: str, extra: list) -> "tuple[list, str | None]":
    """Les commandes d'envoi d'un item, et le dossier où lancer la première."""
    from core.scanner import episode_upload_for_item
    t = item["type"]
    if t == "file":
        return [[binaire, "-u", item["path"]] + extra], None
    ep = item.get("episode_upload") or episode_upload_for_item(item)
    u = ([[binaire, "-u", ep] + extra] if ep else [])
    f = [[binaire, "-f", item["path"]] + extra]
    if t == "integrale":
        cmds = list(u) + f
        for s in item.get("seasons", []):
            cmds.append([binaire, "-f", s] + extra)
        return cmds, None
    if t == "season":
        # Single episode (episode_num set): only -u on the video file.
        # For season packs (episode_num is None): -u S01E01 + -f folder.
        if item.get("episode_num") is not None and u:
            # Run from the episode folder so the CLI only sees the filename —
            # no parent "Saison_XX" in the path that would trigger torrent_pack=True.
            ep_full = Path(u[0][-1])
            return [[binaire, "-u", ep_full.name] + extra], str(ep_full.parent)
        return list(u) + f, None
    return f, None


def chemins_envoyes(item: dict) -> list:
    """Le chemin que vise chaque commande d'envoi d'un item (disque seul)."""
    commandes, cwd = _commandes(item, "", [])
    return [os.path.join(cwd, c[-1]) if i == 0 and cwd else c[-1]
            for i, c in enumerate(commandes)]


def ancienne_collection(item: dict) -> bool:
    """Job d'un film de collection sans son numéro (file d'avant) : la CLI le devinerait."""
    return item.get("type") == "file" and "files" in item and "tmdb_genre" not in item


class Job:
    _TERMINAL = frozenset({"done", "error", "cancelled"})

    def __init__(self, item: dict, unit3dup: str, confirm: bool):
        self.id       = item["id"]
        self.item     = item
        self.chemins  = _chemins_du_job(item)
        self._bin     = unit3dup
        self._confirm = confirm
        self.status   = "pending"
        self._console = ConsoleStream()
        self.lines: list[str] = []
        self._q: queue.Queue = queue.Queue()
        self._proc    = None
        self.started_at: str | None = None
        self.ended_at: str | None   = None
        self._result  = JobResultCollector(item)
        self._episode_cwd: str | None = None
        self._codes: list[int] = []   # un code de sortie par commande lancée
        self._interrompu = False      # timeout, panne du PTY ou redémarrage
        self._interruption = ""       # sa raison, affichée avec le résultat
        self._etat = threading.Lock() # annulation, lancement et conclusion
        self._annule = False
        self._conclu = False
        self._envoi = False           # un envoi est parti, ou a pu partir
        self.outcome: str | None = None
        self.detail = ""
        self.champ = ""               # réglage que la CLI a refusé au démarrage
        self.releases: list[dict] = []
        self.runs: dict[int, str] = {}     # commande lancée -> chemin visé
        self._illisible = False            # journal illisible : tout est incertain
        self._non_lance = ""               # commande impossible à lancer : pourquoi
        self._survivant: int | None = None # commande dont le processus vit encore
        self.historique_manquant = False

    @property
    def interrompu(self) -> bool:
        """Délai dépassé, panne du dashboard ou redémarrage."""
        return self._interrompu

    @property
    def envoi(self) -> bool:
        """Un envoi est parti, ou a pu partir."""
        return self._envoi

    def resultat_du_chemin(self, chemin: str) -> tuple:
        """(outcome, détail, numéro) d'un des chemins du job, pour l'historique."""
        if self._illisible:
            return "incertain", self.detail, None
        if self._survivant is not None and self.runs.get(self._survivant) == os.path.abspath(chemin):
            return "incertain", self.detail, None
        outcome, detail, numero = resultats.resultat_du_chemin(
            chemin, self.releases, self.runs, self._codes)
        if outcome == "erreur" and not detail:
            detail = self._non_lance
        return outcome, detail, numero

    def colonnes_du_chemin(self, chemin: str) -> dict:
        """Motif et précisions à garder dans l'historique pour ce chemin."""
        incertain = self._illisible or (
            self._survivant is not None and self.runs.get(self._survivant) == os.path.abspath(chemin))
        release = None
        if not incertain:
            release = (resultats.release_du_chemin(chemin, self.releases, self.runs)
                       or self._arret_avant(chemin))
        return {**refus.colonnes(release), "attendre": (release or {}).get("attendre", 0)}

    def _arret_avant(self, chemin: str) -> "dict | None":
        """Le refus temporaire qui a arrêté le job avant ce chemin, jamais lancé."""
        if (self._annule or self._interrompu or self._codes[-1:] != [_SORTIE_ECHEC]
                or os.path.abspath(chemin) in self.runs.values()):
            return None
        dernier = len(self._codes) - 1
        trouve = next((r for r in self.releases
                       if r["run"] == dernier and refus.temporaire(r["outcome"], r.get("motif"))), None)
        return trouve and {"motif": trouve["motif"], "attendre": trouve.get("attendre", 0)}

    def _echec_de_lancement(self, exc: Exception):
        raison = getattr(exc, "strerror", None)
        self._non_lance = (f"commande impossible à lancer ({type(exc).__name__}"
                           f"{' : ' + raison if raison else ''})")
        self._interruption = self._non_lance
        self._interrompu = True

    def relancable(self) -> bool:
        """Vrai seulement si aucun envoi n'a même été tenté."""
        # Refus temporaire d'un envoi automatique : repris à un prochain cycle, pas tout de suite
        return (not self._annule and not self._interrompu and not self._envoi
                and self.outcome == "erreur" and self._codes == [_SORTIE_ECHEC]
                and not (self.item.get("auto")
                         and any(r.get("motif") in refus.TEMPORAIRES for r in self.releases)))

    def releases_publiques(self) -> list[dict]:
        return [{**{k: r[k] for k in ("name", "outcome", "detail", "tracker_id")},
                 **refus.public(r)}
                for r in self.releases]

    def verifications(self) -> list[dict]:
        """État des vérifications des envois restés incertains."""
        if "incertain" not in [self.outcome, *(r["outcome"] for r in self.releases)]:
            return []
        try:
            return verifications.etats_du_job(self.id)
        except Exception:
            _log.exception("Job %s : vérifications illisibles", str(self.id)[:8])
            return []

    def appliquer_verification(self, run, chemin: str, outcome: str, detail: str, numero) -> None:
        """Résultat trouvé plus tard : le job est recalculé comme à sa conclusion."""
        for r in self.releases:
            if (r["run"], r["path"]) == (run, chemin):
                r.update(outcome=outcome, detail=detail, tracker_id=numero or r["tracker_id"])
                for perime in ("motif", "existants"):  # ils disaient l'ancien résultat
                    r.pop(perime, None)
        self.outcome, detail = resultats.bilan(self.releases)
        self.detail = " — ".join(x for x in (self._interruption, detail) if x)
        # La commande dont tout est maintenant en seed n'a plus échoué
        if (run < len(self._codes) and self._codes[run] == _SORTIE_EN_LIGNE_SANS_SEED
                and all(r["outcome"] in ("en_seed", "doublon", "ignore")
                        for r in self.releases if r["run"] == run)):
            self._codes[run] = _SORTIE_OK
        if self.status != "cancelled":
            self.status = "done" if self._reussi() else "error"

    def _reussi(self) -> bool:
        return (self.outcome == "en_seed" and not self._interrompu and bool(self._codes)
                and all(c in (_SORTIE_OK, _SORTIE_RIEN_ENVOYE) for c in self._codes))

    def result_json(self) -> dict:
        d = self._result.to_dict(
            status=self.status,
            started_at=self.started_at,
            ended_at=self.ended_at,
        )
        # La CLI connaît ces valeurs : le journal fait foi sur le texte affiché
        for champ in ("display_name", "tmdb_id"):
            valeur = next((r[champ] for r in self.releases if r[champ]), None)
            if valeur:
                d["parsed"][champ] = valeur
        d.update(outcome=self.outcome, detail=self.detail,
                 releases=[dict(r) for r in self.releases])
        return d

    def to_dict(self, *, include_lines: bool = True) -> dict:
        d = {
            "id":          self.id,
            "name":        self.item["name"],
            "path":        self.item["path"],
            "type":        self.item["type"],
            "tag":         self.item.get("tag", ""),
            "tag_valid":   self.item.get("tag_valid", False),
            "seasons":     len(self.item.get("seasons", [])),
            "status":      self.status,
            "started_at":  self.started_at,
            "ended_at":    self.ended_at,
            "retry_count": self.item.get("_retry_count", 0),
            "tmdb_id":     self.item.get("tmdb_id", 0) or 0,
            "outcome":     self.outcome,
            "detail":      self.detail,
            "releases":    self.releases_publiques(),
            "verifications": self.verifications(),
            "champ":       self.champ,
        }
        if include_lines:
            d["lines"] = self._console.display_lines()[-300:]
        return d

    def console_transcript(self) -> str:
        return self._console.transcript()

    def send_stdin(self, text: str, *, saisi: bool = False) -> tuple[bool, str]:
        """``saisi`` : tapé par l'utilisateur, et non renvoyé par la page."""
        if self.status in self._TERMINAL:
            return False, "job_finished"
        if not self._proc or self._proc.poll() is not None:
            return False, "no_process"
        if text:
            self._result.record_stdin(text)
            if saisi and re.fullmatch(r"[1-9]\d{0,8}", text.strip()):
                self.item["tmdb_saisi"] = int(text)     # retenu seulement si c'est le numéro envoyé
            self._q.put(text)
        return True, "ok"

    def _cleanup_session(self):
        if self._proc and self._proc.poll() is None:
            _arreter(self._proc)
        self._proc = None
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                break

    def _essayer(self, quoi: str, action, *args) -> bool:
        """Une panne est journalisée sans empêcher la suite de la conclusion."""
        try:
            action(*args)
            return True
        except Exception:
            _log.exception("Job %s : échec (%s)", str(self.id)[:8], quoi)
            return False

    def _finalize(self, *, webhook_en_fond: bool = False):
        self._essayer("transcript", save_job_transcript, self)
        # Tant qu'un envoi n'est pas dans l'historique, file et journal restent :
        # ils empêchent de relancer le job, et le redémarrage réécrit l'entrée
        if not (self._envoi and self.historique_manquant) and self._essayer(
                "file d'attente", remove_from_queue_state, self.id):
            resultats.effacer(self.id)
        self._essayer("processus", self._cleanup_session)
        if self._envoi:
            # Le tracker a peut-être une release de plus : les « aucun doublon »
            # retenus avant cet envoi ne valent plus rien
            self._essayer("mémoire des doublons", vider_memoire)
        if webhook_en_fond:
            threading.Thread(target=_fire_webhook, args=(self,), daemon=True).start()
        else:
            self._essayer("webhook", _fire_webhook, self)

    def _push(self, text: str):
        text = masquer(text)
        self._result.feed_text(text)
        self._console.feed(strip_ansi(text))  # update lines/transcript, no per-event emit
        self.lines = self._console.display_lines()
        _emettre("job_output", {"id": self.id, "text": text})

    def _set_status(self, s: str):
        self.status = s
        _emettre("job_status", {
            "id": self.id, "status": s, "ended_at": self.ended_at, "outcome": self.outcome,
            "detail": self.detail, "releases": self.releases_publiques(),
            "verifications": self.verifications(), "champ": self.champ,
        })

    def _commands(self) -> list[list[str]]:
        # Un job automatique n'a personne pour répondre
        extra = ["-confirm"] if self._confirm and not self.item.get("auto") else []
        commandes, cwd = _commandes(self.item, self._bin, extra)
        if cwd:
            self._episode_cwd = cwd
        return commandes

    def _run_pty(self, cmd: list[str], cwd: str | None = None, rang: int = 0,
                 cible: str = "") -> "int | None":
        """Code de sortie de la commande ; ``None`` si le job a été annulé avant."""
        try:
            master, slave = pty.openpty()
        except Exception as exc:
            self._push(f"[PTY ERROR] {exc}\n")
            self._echec_de_lancement(exc)
            return 1
        proc = None
        try:
            env = {**os.environ, "TERM": "xterm-256color", "FORCE_COLOR": "0",
                   "U3D_RESULT_FILE": str(resultats.chemin(self.id)),
                   "U3D_RESULT_RUN": str(rang),
                   "U3D_DOUBLONS_CONFIRMES": ",".join(self.item.get("doublons_confirmes") or [])}
            # Envoi automatique : la CLI renonce au lieu de poser une question
            auto = bool(self.item.get("auto"))
            env.pop("U3D_AUTO", None)
            if auto:
                env["U3D_AUTO"] = "1"
            # La CLI ne prend pas un dossier source pour un dossier de série
            from core.conf import load_web_config
            config = load_web_config()
            env["U3D_SOURCE_FOLDERS"] = os.pathsep.join(filter(None, [
                config.get("source_folder"), *(config.get("source_folder_bookmarks") or [])]))
            custom_name = (self.item.get("custom_name") or "").strip()
            # Only inject U3D_CUSTOM_RELEASE_NAME for the main -f <item_path> command.
            # Sub-commands (-u S01E01 or -f season) must NOT inherit the integrale name.
            is_main_folder_cmd = (
                len(cmd) >= 3 and cmd[1] == "-f"
                and os.path.normpath(cmd[-1]) == os.path.normpath(self.item.get("path", ""))
            )
            # Dossier d'un seul épisode : sa commande « -u » est l'envoi principal
            seul = (self.item.get("type") == "season" and self.item.get("episode_num") is not None
                    and cmd[1:2] == ["-u"])
            if custom_name and (self.item.get("type") == "file" or is_main_folder_cmd or seul):
                env["U3D_CUSTOM_RELEASE_NAME"] = custom_name
            sub_custom_names = self.item.get("sub_custom_names") or {}
            if sub_custom_names:
                import json as _json_env
                env["U3D_CUSTOM_NAME_MAP"] = _json_env.dumps(sub_custom_names)
            # Noms validés dans la fenêtre : seuls eux passent malgré un doute
            if self.item.get("noms_confirmes"):
                import json as _json_env
                env["U3D_NOMS_CONFIRMES"] = _json_env.dumps(self.item["noms_confirmes"])
            tmdb_origin = (self.item.get("tmdb_origin") or "").strip()
            if tmdb_origin:
                env["U3D_TMDB_ORIGIN"] = tmdb_origin
            tmdb_id_val = self.item.get("tmdb_id") or 0
            if isinstance(tmdb_id_val, (int, float)) and int(tmdb_id_val) > 0:
                env["U3D_TMDB_ID"] = str(int(tmdb_id_val))
            # Film d'une collection : film ou série comme la fiche confirmée
            if self.item.get("tmdb_genre") in ("movie", "tv"):
                env["U3D_TMDB_GENRE"] = self.item["tmdb_genre"]
            with self._etat:  # une annulation voit le processus, ou l'empêche
                if not self._annule:
                    self.runs[rang] = cible
                    resultats.noter_lancement(self.id, rang, cible)
                    proc = subprocess.Popen(
                        # Sans entrée, une lecture oubliée échoue au lieu d'attendre
                        cmd, stdin=subprocess.DEVNULL if auto else slave,
                        stdout=slave, stderr=slave,
                        close_fds=True, preexec_fn=os.setsid,
                        env=env,
                        **({"cwd": cwd} if cwd else {}),
                    )
                    self._proc = proc
            os.close(slave)
            if proc is None:
                return None
            resultats.noter_processus(self.id, proc.pid)
            timeout_min = _get_job_timeout_minutes()
            deadline    = (_time.time() + timeout_min * 60) if timeout_min > 0 else None
            while True:
                # ── Timeout watchdog ────────────────────────────────────────
                if deadline and _time.time() > deadline:
                    self._push(f"\n[TIMEOUT {timeout_min}min — job annulé automatiquement]\n")
                    self._interrompu = True
                    self._interruption = f"délai de {timeout_min} min dépassé"
                    _arreter(proc)
                    break
                poll = proc.poll()
                try:
                    r, _, _ = select.select([master], [], [], 0.05)
                except (OSError, ValueError):
                    break
                if r:
                    try:
                        chunk = os.read(master, 8192)
                        self._push(chunk.decode("utf-8", errors="replace"))
                    except OSError:
                        break
                try:
                    inp = self._q.get_nowait()
                    os.write(master, (inp + "\n").encode())
                    # record_stdin already called in send_stdin() when queued
                except queue.Empty:
                    pass
                if poll is not None:
                    for _ in range(20):
                        try:
                            r2, _, _ = select.select([master], [], [], 0.1)
                        except (OSError, ValueError):
                            break
                        if not r2:
                            break
                        try:
                            d = os.read(master, 8192)
                            if d:
                                self._push(d.decode("utf-8", errors="replace"))
                        except OSError:
                            break
                    break
            proc.wait()
            return proc.returncode
        except Exception as exc:
            self._push(f"[ERREUR] {exc}\n")
            if proc is None:
                self._echec_de_lancement(exc)
            self._interrompu = True
            return 1
        finally:
            try:
                os.close(master)
            except OSError:
                pass
            # Le résultat ne se lit qu'une fois le processus vraiment mort
            if proc is not None and proc.poll() is None:
                _arreter(proc)
                proc.wait()

    def run(self):
        with self._etat:
            if self._annule or self.status != "pending":
                return
            resultats.effacer(self.id)  # rien d'un job précédent de même identifiant
            self.status = "running"
        try:
            self.started_at = datetime.now().isoformat()
            self._set_status("running")
            self._lancer_commandes()
        except Exception as exc:
            _log.exception("Job %s interrompu", str(self.id)[:8])
            self._interrompu = True
            self._interruption = f"erreur interne du dashboard ({type(exc).__name__})"
        self._conclure()

    def _lancer_commandes(self):
        commandes = self._commands()
        for i, cmd in enumerate(commandes):
            if self._annule:
                break
            cwd_for_cmd = self._episode_cwd if i == 0 else None
            # Display the full path in the log/console even when we run with cwd.
            display_cmd = cmd
            if cwd_for_cmd and len(cmd) >= 3 and cmd[1] == "-u":
                from pathlib import Path as _Path
                display_cmd = cmd[:-1] + [str(_Path(cwd_for_cmd) / cmd[-1])]
            self._result.add_command(display_cmd)
            self._push(f"\n▶ {' '.join(display_cmd)}\n{'─'*60}\n")
            # Une commande unique vaut pour le chemin du job (épisode seul en dossier)
            cible = self.item["path"] if len(commandes) == 1 else cmd[-1]
            rc = self._run_pty(cmd, cwd=cwd_for_cmd, rang=i, cible=os.path.abspath(cible))
            if rc is None:
                break
            self._codes.append(rc)
            self._result.set_exit(rc)
            if rc != _SORTIE_OK:
                self._push(f"\n[EXIT {rc}]\n")
            # Après un doublon ou un envoi sans seed, les autres commandes partent quand même
            if self._interrompu or rc not in (
                _SORTIE_OK, _SORTIE_EN_LIGNE_SANS_SEED, _SORTIE_RIEN_ENVOYE
            ):
                break

    def _conclure(self, *, webhook_en_fond: bool = False, survivant: bool = False):
        """Une seule fois par job : résultat, statut, historique, webhook.

        ``survivant`` : l'ancien processus n'a pas pu être arrêté.
        """
        with self._etat:
            if self._conclu:
                return
            self._conclu = True
            annule = self._annule
        try:
            self._lire_resultat(survivant)
        except Exception:
            _log.exception("Job %s : résultat illisible", str(self.id)[:8])
            self.releases, self._illisible, self._envoi = [], True, True
            self.outcome, self.detail = "incertain", "erreur interne du dashboard"

        self.ended_at = datetime.now().isoformat()
        # Avant de rendre la place au job suivant
        self._essayer("série", self._suivre_la_serie)
        self._essayer("numéro TMDB", numeros.suivre, self.item, self.releases)
        self._essayer("message", self._annoncer)
        self.status = "cancelled" if annule else "done" if self._reussi() else "error"
        # Annulé sans aucun envoi : la release reste comme avant
        if self._envoi or not annule:
            chemins: list = []
            self.historique_manquant = not self._essayer(
                "historique", lambda: chemins.extend(add_to_history(self)))
            self._essayer("vérification", verifications.ajouter, self, chemins)
        else:   # l'envoi automatique n'y revient plus, même si ce job était manuel
            from core.db import db_history_ne_plus_reprendre
            self._essayer("reprise", db_history_ne_plus_reprendre,
                          [self.item["path"], *self.item.get("seasons", []), *self.chemins])
        self._set_status(self.status)  # après : les vérifications prévues sont connues
        self._finalize(webhook_en_fond=webhook_en_fond)

    def _suivre_la_serie(self):
        """Un envoi réussi lève l'arrêt ; un refus qui vaut pour tous arrête les automatiques."""
        arret = next((r for r in self.releases if r["outcome"] in ("refuse", "erreur")
                      and r.get("motif") in refus.ARRET), None)
        if arret and self.item.get("auto"):
            serie.arreter(arret["motif"], arret.get("attendre", 0))
            _retirer_les_automatiques()
        elif any(r["outcome"] in ("en_seed", "pas_en_seed") for r in self.releases):
            serie.reprendre()

    def _lire_resultat(self, survivant: bool):
        journal = resultats.lire(self.id)
        self._illisible = journal is None
        self.releases = journal or []
        self.runs = {**resultats.lancements(self.id), **self.runs}
        for release in self.releases:
            release["name"] = release["name"] or self.item["name"]
        self.outcome, detail = resultats.bilan(journal)
        if self.outcome == "inconnu" and self._non_lance:
            self.outcome = "erreur"
        if self.outcome == "inconnu":
            refuses = _CHAMP_REFUSE.findall("".join(self._console.display_lines()))
            self.champ = refuses[-1] if refuses else ""
        self._envoi = survivant or resultats.a_envoye(journal)
        if survivant:
            self.outcome, detail = "incertain", "l'ancien processus tourne encore"
            self._survivant = max(self.runs, default=None)
            self._illisible = self._illisible or self._survivant is None
        self.detail = " — ".join(x for x in (self._interruption, detail) if x)

    def _annoncer(self):
        if self.outcome in A_VERIFIER or (
                self.outcome == "inconnu" and _SORTIE_EN_LIGNE_SANS_SEED in self._codes):
            self._push(
                "\n[RÉSULTAT] En ligne ou peut-être en ligne, mais pas en seed : "
                "ne relance pas sans vérifier.\n"
            )
        elif any(r["outcome"] == "a_confirmer" for r in self.releases):
            a_la_main = any("à la main" in r["detail"] for r in self.releases if r["outcome"] == "a_confirmer")
            quoi = ("à envoyer à la main sur le site" if a_la_main
                    else "à confirmer : relance une analyse et confirme le nom")
            if self.outcome == "a_confirmer":
                self._push(f"\n[RÉSULTAT] Rien envoyé, {quoi}.\n")
            else:       # le pack, par exemple, est parti : seul l'épisode à part reste
                self._push(f"\n[RÉSULTAT] En ligne, sauf une release {quoi}.\n")
        elif self.outcome in ("doublon", "ignore"):
            self._push("\n[RÉSULTAT] Rien envoyé : doublon ou ignoré.\n")

    def conclure_apres_redemarrage(self, *, annule: bool, survivant: bool):
        """Job interrompu après un envoi (ou annulé) : conclu, jamais relancé."""
        self._annule = annule
        self._interrompu = True
        self._interruption = _INTERROMPU_PAR_REDEMARRAGE
        self._push(f"[RÉSULTAT] Job {_INTERROMPU_PAR_REDEMARRAGE}, pas relancé.\n")
        self._conclure(webhook_en_fond=True, survivant=survivant)

    def abandonner_apres_redemarrage(self):
        """Film d'une collection mis en file sans son numéro : annulé, la release reste proposée."""
        self._annule = True
        self._interruption = "mis en file sans numéro TMDB, relance une analyse"
        self._push(f"[RÉSULTAT] Job pas lancé : {self._interruption}.\n")
        self._conclure(webhook_en_fond=True)

    def cancel(self):
        with self._etat:
            if self._annule or self._conclu:
                return
            self._annule = True
            en_attente = self.status == "pending"
            if en_attente:
                self.status = "cancelled"  # le scheduler ne le lancera plus
            else:
                resultats.marquer_annule(self.id)
            proc = self._proc
        if en_attente:
            with _queue_cv:
                if self.id in _job_queue:
                    _job_queue.remove(self.id)
            self._conclure()
        elif proc and proc.poll() is None:
            _arreter(proc)  # le fil du job conclut quand le processus est mort


def _automatiques_en_attente() -> list:
    with _jobs_lock:
        return [j for j in _jobs.values() if j.item.get("auto") and j.status == "pending"]


def _retirer_les_automatiques(concerne=None) -> None:
    """Retire de la file les envois automatiques en attente (tous, ou ceux que
    ``concerne`` désigne), sans rien noter : leurs releases ne comptent pas comme
    tentées."""
    attente = _automatiques_en_attente()
    if concerne:
        attente = [j for j in attente if concerne(j)]
    retires = []
    for job in attente:
        with job._etat:
            if job.status != "pending":
                continue
            job._annule = job._conclu = True
            job.status = "cancelled"    # le scheduler ne le lancera plus
        with _queue_cv:
            if job.id in _job_queue:
                _job_queue.remove(job.id)
        with _jobs_lock:
            _jobs.pop(job.id, None)
        job._essayer("file d'attente", remove_from_queue_state, job.id)
        retires.append(job.id)
    if retires:
        _emettre("jobs_cleared", {"ids": retires})


def _emettre(evenement: str, donnees) -> None:
    try:
        socketio.emit(evenement, donnees)
    except AttributeError:
        pass  # redémarrage : la file est reprise avant que Socket.IO soit prêt
    except Exception:
        _log.exception("Émission Socket.IO impossible (%s)", evenement)


def _arreter(proc) -> None:
    """SIGTERM au groupe du processus, puis SIGKILL à ce qui vit encore."""
    def signaler(signe):
        try:
            os.killpg(proc.pid, signe)  # setsid : le pid est aussi celui du groupe
        except OSError:
            pass

    signaler(signal.SIGTERM)
    minuteur = threading.Timer(resultats.DELAI_ARRET, signaler, args=(signal.SIGKILL,))
    minuteur.daemon = True
    minuteur.start()


# ── Webhook ───────────────────────────────────────────────────────────────────

def _fire_webhook(job: "Job") -> None:
    """POST a JSON payload to webhook_url (if configured) after each job completes."""
    import logging as _logging
    _wlog = _logging.getLogger("core.job.webhook")
    try:
        from core.conf import load_web_config
        url = (load_web_config().get("webhook_url") or "").strip()
    except Exception:
        return
    if not url:
        return
    payload = {
        "job_id":     job.id,
        "name":       job.item.get("name", ""),
        "path":       job.item.get("path", ""),
        "type":       job.item.get("type", ""),
        "tag":        job.item.get("tag", ""),
        "status":     job.status,
        "started_at": job.started_at,
        "ended_at":   job.ended_at,
        "retry_count": job.item.get("_retry_count", 0),
        "outcome":    job.outcome,
        "detail":     job.detail,
        "releases":   job.releases_publiques(),
    }
    # Le motif de la release qui donne son détail au job (``resultats.bilan``)
    payload["motif"] = next((r.get("motif", "") for r in payload["releases"]
                             if r["outcome"] == job.outcome and r["detail"]), "")
    try:
        import requests
        from datetime import datetime as _dt
        fmt = (load_web_config().get("webhook_format") or "raw").strip()
        if fmt == "discord":
            libelle, color, icon = _DISCORD.get(job.outcome, _DISCORD["inconnu"])
            if job.status == "cancelled":
                suite = "" if job.outcome == "inconnu" else f" — {libelle}"
                libelle, color, icon = f"Annulé{suite}", _ORANGE, "⚠️"
            complements = []
            plusieurs = len(payload["releases"]) > 1
            explication = "\n".join(
                (f"{r['name']} : " if plusieurs else "") + texte
                for r in payload["releases"] if (texte := refus.en_francais(r.get("motif"))))
            if explication:
                complements.append({"name": "Explication", "value": explication[:1000], "inline": False})
            if job.detail:
                complements.append({"name": "Détail", "value": job.detail[:1000], "inline": False})
            if len(job.releases) > 1:
                lignes = "\n".join(
                    f"{r['name']} : {_DISCORD[r['outcome']][0]}" for r in job.releases
                )
                complements.append({"name": "Releases", "value": lignes[:1000], "inline": False})
            discord_payload = {
                "embeds": [{
                    "title": f"{icon} {job.item.get('name', '')}",
                    "color": color,
                    "fields": [
                        {"name": "Statut",  "value": libelle,                  "inline": True},
                        {"name": "Type",    "value": job.item.get("type", ""), "inline": True},
                        {"name": "Tag",     "value": job.item.get("tag", "") or "—", "inline": True},
                        {"name": "Retry",   "value": str(payload.get("retry_count", 0)), "inline": True},
                        *complements,
                    ],
                    "timestamp": job.ended_at or _dt.now().isoformat(),
                    "footer": {"text": NOM},
                }]
            }
            resp = requests.post(url, json=discord_payload, timeout=10, allow_redirects=False)
        else:
            resp = requests.post(url, json=payload, timeout=10, allow_redirects=False)
        if 300 <= resp.status_code < 400:
            _wlog.warning("Webhook non remis : redirection non suivie, HTTP %s", resp.status_code)
        else:
            _wlog.info("Webhook envoyé  HTTP %s", resp.status_code)
    except Exception as exc:
        # L'URL est un secret, et le texte de l'exception la contient
        _wlog.warning("Webhook échoué : %s", type(exc).__name__)


# ── Ajout d'un job ────────────────────────────────────────────────────────────
EN_COURS = "un job est déjà en cours sur ce chemin"


def _en_cours(job: "Job", sauf: "Job | None") -> bool:
    """Un autre job tient un de ses chemins, en file ou en cours."""
    return any(autre is not sauf and autre.status in ("pending", "running")
               and autre.chemins & job.chemins for autre in _jobs.values())


def _deja_pris(job: "Job", sauf: "Job | None") -> "str | None":
    """Pourquoi ce job risque un second envoi ; ``None`` sinon."""
    from core.conf import load_queue_state
    from core.db import db_history_en_ligne
    for autre in _jobs.values():
        if autre is sauf or not autre.chemins & job.chemins:
            continue
        if autre.envoi:
            return "un job de la liste a déjà envoyé ce chemin"
    bruts = {c for c in [job.item.get("path"), *job.item.get("seasons", [])] if c}
    if db_history_en_ligne(job.chemins | bruts):
        return "déjà en ligne ou peut-être en ligne"
    # En file sans être dans la liste : envoyé, mais absent de l'historique (panne d'écriture)
    for jid, item in load_queue_state().items():
        if jid not in _jobs and _chemins_du_job(item) & job.chemins:
            return "envoyé, mais absent de l'historique"
    return None


def ajouter_job(job: "Job", *, force: bool = False, sauf: "Job | None" = None) -> "str | None":
    """Met le job en file, ou rend la raison d'un refus.

    ``force`` passe outre ce qui est déjà en ligne, jamais un envoi en file ou en cours.

    Contrôle et ajout sous le même verrou : un double clic donne un seul job.
    """
    with _jobs_lock:
        if _en_cours(job, sauf):
            return EN_COURS
        if not force:
            raison = _deja_pris(job, sauf)
            if raison:
                return raison
        # Deux jobs ne doivent pas partager un identifiant, donc un journal
        if job.id in _jobs:
            job.id = str(uuid.uuid4())
            job.item = {**job.item, "id": job.id}
        _jobs[job.id] = job
    try:
        add_to_queue_state(job.id, job.item)  # avant la file : la fin du job l'en retire
    except Exception:
        with _jobs_lock:
            _jobs.pop(job.id, None)
        raise
    with _queue_cv:
        _job_queue.append(job.id)
        _queue_cv.notify()
    return None


# ── Scheduler ─────────────────────────────────────────────────────────────────
_running_count = 0  # protected by _queue_cv

# TTL cache for max_concurrent_jobs — avoids a disk read on every scheduler tick
_max_concurrent_cache: dict = {"value": 1, "ts": 0.0}
_MAX_CONCURRENT_TTL = 5.0  # seconds

# TTL cache for job_timeout_minutes
_timeout_cache: dict = {"value": 0, "ts": 0.0}
_TIMEOUT_TTL = 30.0  # seconds


def _get_job_timeout_minutes() -> int:
    """Return configured job timeout (minutes); 0 = disabled. Cached 30 s."""
    now = _time.time()
    if now - _timeout_cache["ts"] < _TIMEOUT_TTL:
        return _timeout_cache["value"]
    try:
        from core.conf import load_web_config
        v = max(0, int(load_web_config().get("job_timeout_minutes", 0)))
    except (TypeError, ValueError):
        v = 0
    _timeout_cache["value"] = v
    _timeout_cache["ts"]    = now
    return v


def _max_concurrent() -> int:
    import time as _t
    from core.conf import load_web_config
    now = _t.time()
    if now - _max_concurrent_cache["ts"] < _MAX_CONCURRENT_TTL:
        return _max_concurrent_cache["value"]
    try:
        v = max(1, int(load_web_config().get("max_concurrent_jobs", 1)))
    except (TypeError, ValueError):
        v = 1
    _max_concurrent_cache["value"] = v
    _max_concurrent_cache["ts"]    = now
    return v


def _auto_retry(job: "Job") -> None:
    """Create and enqueue a new job if auto-retry is configured and budget allows."""
    from core.conf import load_web_config, VENV_BIN
    cfg = load_web_config()
    if not cfg.get("auto_retry_on_error"):
        return
    max_retries = max(1, int(cfg.get("auto_retry_max", 1)))
    retry_count = job.item.get("_retry_count", 0)
    if retry_count >= max_retries:
        return
    u3d_bin  = str(VENV_BIN) if VENV_BIN.exists() else "unit3dup"
    confirm  = cfg.get("confirm_mode", False)
    new_item = {**job.item, "id": str(uuid.uuid4()), "status": "pending",
                "_retry_count": retry_count + 1}
    new_job  = Job(new_item, u3d_bin, confirm)
    envoyees = envoi.equipes_envoyees(new_item) if new_item.get("auto") else None
    with serie.verrou:
        arret = new_item.get("auto") and (serie.etat()
                                          or not envoi.job_permis(new_item, envoyees))
        raison = "envoi automatique arrêté" if arret else ajouter_job(new_job, sauf=job)
    if raison:
        _log.info("Pas de relance automatique de %s : %s", job.id[:8], raison)
        return
    socketio.emit("job_list", [new_job.to_dict()])
    _log.info(
        "Auto-retry %d/%d : %s → %s", retry_count + 1, max_retries,
        job.id[:8], new_job.id[:8],
    )


def _run_job_in_thread(job: "Job") -> None:
    global _running_count
    try:
        job.run()
    finally:
        with _queue_cv:
            _running_count -= 1
            _queue_cv.notify_all()
    # Auto-retry after releasing the slot so the new job can start immediately
    if job.status == "error" and job.relancable():
        _auto_retry(job)


def _scheduler():
    global _running_count
    while True:
        with _queue_cv:
            _queue_cv.wait_for(
                lambda: bool(_job_queue) and _running_count < _max_concurrent()
            )
            jid = _job_queue.pop(0)
            _running_count += 1
        with _jobs_lock:
            job = _jobs.get(jid)
        if job and job.status == "pending":
            threading.Thread(
                target=_run_job_in_thread, args=(job,),
                daemon=True, name=f"Job-{job.id[:8]}"
            ).start()
        else:
            with _queue_cv:
                _running_count -= 1
                _queue_cv.notify_all()


threading.Thread(target=_scheduler, daemon=True, name="Scheduler").start()


def _restore_queue():
    from core.conf import load_queue_state, load_web_config
    state = load_queue_state()
    if not state:
        return
    cfg     = load_web_config()
    u3d_bin = str(VENV_BIN) if VENV_BIN.exists() else "unit3dup"
    confirm = cfg.get("confirm_mode", False)
    restored = 0
    for job_id, item in state.items():
        # Only restore if not already in _jobs (fresh start)
        with _jobs_lock:
            if job_id in _jobs:
                continue
            job = Job(item, u3d_bin, confirm)
            job.id = job_id  # keep original ID
            _jobs[job_id] = job
        try:
            annule = resultats.est_annule(job_id)
            # D'abord arrêter l'ancien processus, ensuite lire ce qu'il a écrit
            arrete = resultats.arreter_ancien(job_id)
            if annule or not arrete or resultats.a_envoye(resultats.lire(job_id)):
                job.conclure_apres_redemarrage(annule=annule, survivant=not arrete)
                continue
            resultats.effacer(job_id)  # rien n'est parti : le job repart de zéro
            if ancienne_collection(item):
                job.abandonner_apres_redemarrage()
                continue
        except Exception as exc:
            _log.exception("Reprise du job impossible, pas relancé")
            if job.status == "pending":  # affiché en erreur, jamais « en attente » hors file
                job.outcome = "incertain"
                job.detail = f"reprise impossible au redémarrage ({type(exc).__name__})"
                job._envoi = job._conclu = True
                job.ended_at = datetime.now().isoformat()
                job.status = "error"
            continue
        envoyees = envoi.equipes_envoyees(item, direct=True) if item.get("auto") else None
        with serie.verrou:
            # Coupé, suspendu ou équipe retirée : retiré, sans compter comme tenté
            if item.get("auto") and not envoi.job_permis(item, envoyees):
                with _jobs_lock:
                    _jobs.pop(job_id, None)
                job._essayer("file d'attente", remove_from_queue_state, job_id)
                continue
            with _queue_cv:
                if job_id not in _job_queue:
                    _job_queue.append(job_id)
                    _queue_cv.notify()
        restored += 1
    if restored:
        import logging
        logging.getLogger("core.job").info("Queue restaurée : %d job(s) pending", restored)


_restore_queue()
verifications.demarrer()
remises.demarrer()
