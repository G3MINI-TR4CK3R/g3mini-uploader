"""Source-folder scanning: media type detection, episode lookup, scan_source."""
import os
import re
import unicodedata
import uuid
from pathlib import Path

from core.db import db_history_paths_set
from core.saisons import single_season
from core.fluide import deviner, disque, souffler


def _item_size_gb(path: Path, is_file: bool) -> float:
    """Compute local size in GB. Returns 0.0 on error."""
    try:
        if is_file:
            return round(path.stat().st_size / (1024**3), 3)
        total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
        return round(total / (1024**3), 3)
    except Exception:
        return 0.0

_norm = lambda n: n.replace(".", " ").replace("_", " ").replace("-", " ")

_TECH_TOKENS = {
    "FRENCH", "MULTI", "AD", "VFF", "VFQ", "VF", "VO", "VOST", "VOSTFR",
    "1080P", "720P", "4K", "2160P", "480P",
    "WEB", "WEBRIP", "WEBDL", "BLURAY", "HDTV", "DVDRIP", "BDRIP",
    "H264", "H265", "X264", "X265", "HEVC", "AVC", "XVID",
    "AAC", "AC3", "DDP", "DTS", "TRUEHD", "FLAC", "MP3",
    "REPACK", "PROPER", "EXTENDED", "UNRATED", "REMUX",
}

def _series_tokens(name: str) -> list[str]:
    """Extract the first meaningful title tokens from a folder name, ignoring technical tags."""
    tokens = re.split(r'[\.\s_\-]+', name.upper())
    result = []
    for tok in tokens:
        if not tok.isalpha() or len(tok) <= 1:
            break
        if tok in _TECH_TOKENS:
            break
        result.append(tok)
        if len(result) == 3:
            break
    return result

def _same_series(name_a: str, name_b: str) -> bool:
    """Return True if two folder names share the same series title prefix (≥ 2 tokens)."""
    ta, tb = _series_tokens(name_a), _series_tokens(name_b)
    if len(ta) < 1 or len(tb) < 1:
        return False
    n = min(len(ta), len(tb), 2)
    return ta[:n] == tb[:n]
_VIDEO_EXTS = {".mkv", ".mp4", ".avi", ".m2ts"}

_SE_RE     = re.compile(r'S(\d{1,2})E(\d{1,4})', re.IGNORECASE)
_S_RE      = re.compile(r'(?:^|[.\s_\-])S(\d{1,2})(?:[.\s_\-]|$)', re.IGNORECASE)
# Matches standalone Exx without a preceding Sxx — absolute episode numbering (anime)
_ABS_EP_RE = re.compile(r'(?:^|[.\s_\-])E(\d{1,4})(?:[.\s_\-]|$)', re.IGNORECASE)

# Text-based season markers: "Second Season", "Season 2", "Saison 2"
_ORDINAL_SEASON_RE = re.compile(
    r'(?:^|[.\s_\-])'
    r'(?P<ord>First|Second|Third|Fourth|Fifth|Sixth|Seventh|Eighth|Ninth|Tenth)'
    r'[.\s_\-]+Season'
    r'(?:[.\s_\-]|$)',
    re.IGNORECASE,
)
_NUMERIC_SEASON_RE = re.compile(
    r'(?:^|[.\s_\-])S(?:ea|ai)son[.\s_\-]*(\d{1,2})(?:[.\s_\-]|$)',
    re.IGNORECASE,
)
_ORDINAL_MAP = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
    "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
}


def _parse_season_from_text(name: str) -> int | None:
    """Detect text-based season indicators not caught by the SxxExx regex.

    Handles:
    - "Second Season" / "Third Season" … (ordinal + word)
    - "Season 2" / "Saison 2" (keyword + digit)
    Returns the season number as int, or None if not found.
    """
    m = _ORDINAL_SEASON_RE.search(name)
    if m:
        return _ORDINAL_MAP.get(m.group("ord").lower())
    m = _NUMERIC_SEASON_RE.search(name)
    return int(m.group(1)) if m else None


def _parse_season_episode(name: str) -> tuple[int | None, int | None]:
    """Extract (season_num, episode_num) from a release name.

    Returns (season, None) for season packs (SxxEyy absent),
    (None, None) when no season/episode marker found.
    """
    m = _SE_RE.search(name)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = _S_RE.search(name)
    if m:
        return int(m.group(1)), None
    # Text-based: "Second Season", "Season 2", "Saison 2"
    s = _parse_season_from_text(name)
    return (s, None) if s is not None else (None, None)


def _absolute_episode_number(name: str) -> int | None:
    """Return the absolute episode number when name has Exx but no Sxx.

    Returns None when a SxxExx / Sxx marker is already present (standard notation).
    Common in anime releases where teams use overall episode count instead of
    per-season numbering (e.g. Hachimitsu.to.Clover.E18 instead of S01E18).
    """
    if _SE_RE.search(name) or _S_RE.search(name):
        return None
    m = _ABS_EP_RE.search(name)
    return int(m.group(1)) if m else None


def _parse_media_info(name: str) -> dict:
    """Parse resolution, source type, and video codec from a release name using guessit.

    Returns a dict with keys: ``resolution``, ``source_type``, ``encoding``.
    All values are strings (empty string when unknown/not detected).
    Gracefully handles missing guessit dependency.
    """
    try:
        g = deviner(name)
        return {
            "resolution":  str(g.get("screen_size") or ""),
            "source_type": str(g.get("source") or ""),
            "encoding":    str(g.get("video_codec") or ""),
        }
    except Exception:
        return {"resolution": "", "source_type": "", "encoding": ""}

# Patterns for files that should NOT count as "real" movies when deciding
# whether a folder is a multi-movie collection.  A folder with only one
# "real" movie + a sample / trailer is NOT a collection.
_EXTRA_RE = re.compile(
    r"\b(sample|trailer|teaser|featurette|extra|bonus|"
    r"behind.the.scenes|deleted.scenes|interview|short|clip)\b",
    re.I,
)

_INTEGRALE_RE  = re.compile(r"\bINTEGRALE\b", re.I)
_SEASON_RE     = re.compile(r"\bS\d{2}\b", re.I)
_S01E01_RE     = re.compile(r"[Ss]01[Ee]01", re.I)
_SEASON_DIR_RE = re.compile(r"[Ss](?:aison\s*)?(\d+)", re.I)


def strip_accents(text: str) -> str:
    """« Intégrale » (NFC ou NFD) → « Integrale »."""
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn")


# Dossiers annexes, reconnus par leur nom entier (sans casse, accents ni séparateurs).
# Même liste côté CLI : common/utility.py (un test vérifie qu'elles sont identiques).
AUX_DIR_NAMES = frozenset(
    word + plural
    for word in ("bonus", "extra", "featurette", "makingof", "interview", "trailer",
                 "deletedscene", "behindthescene", "sample", "sub", "subtitle", "soustitre")
    for plural in ("", "s")
)

_SAMPLE_RE = re.compile(r"\b(sample|trailer|teaser)\b", re.I)


def is_aux_dir(name: str) -> bool:
    return re.sub(r"[\s._-]", "", strip_accents(name).casefold()) in AUX_DIR_NAMES


def in_aux_dir(file: Path, root: Path) -> bool:
    """True si *file* est rangé, sous *root*, dans un dossier annexe."""
    return any(is_aux_dir(part) for part in file.relative_to(root).parts[:-1])


def s01e01_rank(video: Path, root: Path) -> tuple[bool, int, int]:
    """Clé de préférence : le plus petit rang désigne le vrai épisode.

    Les mots sont comptés, pas seulement détectés : dans une série dont le titre
    contient « short » ou « sample », l'extrait en a un de plus que l'épisode.
    """
    stem = _norm(video.stem)
    return (in_aux_dir(video, root), len(_SAMPLE_RE.findall(stem)), len(_EXTRA_RE.findall(stem)))


def _is_integrale(name: str) -> bool:
    return bool(_INTEGRALE_RE.search(strip_accents(name)))


def _is_season(name: str) -> bool:
    # _SEASON_RE catches season packs (bare Sxx without episode number).
    # _SE_RE catches single-episode folders (SxxExx) — _SEASON_RE fails on them
    # because the word-boundary \b after the digits is blocked by the following 'E'.
    return bool(_SE_RE.search(name)) or bool(_SEASON_RE.search(name)) or _parse_season_from_text(name) is not None


def _filename_is_s01e01(stem: str) -> bool:
    return bool(_S01E01_RE.search(stem))


def _season_number_from_dirname(name: str) -> int | None:
    m = _SEASON_DIR_RE.search(name)
    return int(m.group(1)) if m else None


def pack_is_season1(name: str) -> bool:
    return _season_number_from_dirname(name) == 1


def find_s01e01_upload_file(directory: str, *, search_sibling_s01: bool = False) -> str | None:
    root = Path(directory)
    if not root.is_dir():
        return None
    skip = {"http_cache"}
    found: list[tuple[tuple[bool, int, int], Path]] = []

    def scan_dir(d: Path, base: Path, depth: int = 0) -> None:
        if depth > 2:
            return
        try:
            children = sorted(d.iterdir())
        except PermissionError:
            return
        for child in children:
            if child.name in skip:
                continue
            try:
                if child.is_file() and child.suffix.lower() in _VIDEO_EXTS and child.stat().st_size > 0:
                    if _filename_is_s01e01(child.stem):
                        found.append((s01e01_rank(child, base), child))
                elif child.is_dir() and depth < 2:
                    scan_dir(child, base, depth + 1)
            except PermissionError:
                continue

    scan_dir(root, root)
    # Voisins seulement si rien ici hors d'un dossier annexe (rank[0]) : un titre
    # d'épisode comme « Short Circuit » ne doit pas faire prendre une autre release.
    if all(rank[0] for rank, _ in found) and search_sibling_s01 and root.parent.is_dir():
        try:
            siblings = sorted(root.parent.iterdir())
        except PermissionError:
            siblings = []
        for sib in siblings:
            if not sib.is_dir() or sib == root or sib.name in skip:
                continue
            if pack_is_season1(sib.name) and _same_series(root.name, sib.name):
                scan_dir(sib, sib)
                if not all(rank[0] for rank, _ in found):
                    break
    # min() garde le premier trouvé à rang égal.
    return str(min(found, key=lambda f: f[0])[1]) if found else None


def _find_episode_video(directory: str) -> str | None:
    """Return the path of the largest SxxExx video file inside *directory*.

    A single-episode folder is uploaded with "-u <file>" on its video rather than
    "-f <folder>". The CLI reads the pack pattern on the release name only, so a
    parent folder like "Saison_23/" does not turn the episode into a pack.
    """
    root = Path(directory)
    if not root.is_dir():
        return None
    sxxexx: list[Path] = []
    fallback: list[Path] = []
    try:
        for child in sorted(root.rglob("*")):
            if not (child.is_file() and child.suffix.lower() in _VIDEO_EXTS):
                continue
            try:
                sz = child.stat().st_size
            except OSError:
                continue
            if sz > 0:
                (sxxexx if _SE_RE.search(child.stem) else fallback).append(child)
            if len(sxxexx) + len(fallback) >= 10:
                break
    except PermissionError:
        pass
    candidates = sxxexx or fallback
    if not candidates:
        return None
    try:
        return str(max(candidates, key=lambda p: p.stat().st_size))
    except OSError:
        return str(candidates[0])


def episode_upload_for_item(item: dict) -> str | None:
    path = item.get("path") or ""
    name = item.get("name") or Path(path).name
    t    = item.get("type")
    if t == "integrale":
        return find_s01e01_upload_file(path, search_sibling_s01=True)
    if t == "season":
        # Single-episode folder: return the video file so the caller can use
        # "-u <file>" instead of "-f <folder>".
        if item.get("episode_num") is not None:
            return _find_episode_video(path)
        if pack_is_season1(name):
            return find_s01e01_upload_file(path, search_sibling_s01=False)
    return None


def episode_a_part(item: dict) -> str | None:
    """L'épisode que le job enverra à part : S01E01 avec une saison 1, sauf si l'utilisateur
    n'en veut pas. La vidéo d'un dossier d'un seul épisode n'est pas concernée."""
    if item.get("episode_1") is False and item.get("episode_num") is None:
        return None
    return item.get("episode_upload") or episode_upload_for_item(item)


def _tag(n: str) -> str:
    return n.rsplit("-", 1)[-1] if "-" in n else ""


def _safe_iterdir(path: Path) -> tuple[list, bool]:
    """Return (children, permission_ok). On PermissionError returns ([], False)."""
    try:
        return list(path.iterdir()), True
    except PermissionError:
        return [], False


def _tag_ok(tag: str, valid_tags: list) -> bool:
    """True if tag matches valid_tags (case-insensitive), or if no filtering is configured."""
    if not valid_tags:
        return True
    return tag.upper() in {t.upper() for t in valid_tags}


def _has_video_files(children: list) -> bool:
    """True if the list of paths contains at least one non-empty video file."""
    for c in children:
        try:
            if c.is_file() and c.suffix.lower() in _VIDEO_EXTS and c.stat().st_size > 0:
                return True
        except (PermissionError, OSError):
            continue
    return False


def _list_video_files(children: list) -> list[str]:
    """Return sorted list of non-empty video file paths from the list of directory entries."""
    files: list[str] = []
    for c in children:
        try:
            if c.is_file() and c.suffix.lower() in _VIDEO_EXTS and c.stat().st_size > 0:
                files.append(str(c))
        except (PermissionError, OSError):
            continue
    return sorted(files)


def _is_extra_file(path_str: str) -> bool:
    """True if a video file looks like a trailer / sample / featurette (not a main movie)."""
    return bool(_EXTRA_RE.search(Path(path_str).stem))


def _real_movie_files(video_files: list[str]) -> list[str]:
    """Filter out extras/samples from a list of video file paths.

    Keeps files that do NOT match the _EXTRA_RE pattern.  If filtering would
    leave an empty list, returns the original list unchanged so a folder with
    only a sample is still treated as a movie (edge case).
    """
    real = [f for f in video_files if not _is_extra_file(f)]
    return real if real else video_files


def _is_collection_by_rule(tag: str, tag_valid: bool, col_rule: dict) -> bool:
    """Return True if the folder should be classified as a collection.

    Logic (in priority order):
      1. If collection_tags is non-empty → only True when tag matches one of them.
         This is the primary fix for the reported bug: folders whose tag is NOT
         in collection_tags (e.g., FHD, 4K) are NOT classified as collections.
      2. If require_valid_tag=True  → only True when tag is in valid_tags.
      3. Default → True (any multi-video folder is a collection, legacy behaviour).
    """
    col_tags = [t.strip().upper() for t in (col_rule.get("collection_tags") or []) if t.strip()]
    if col_tags:
        return tag.upper() in col_tags
    if col_rule.get("require_valid_tag", False):
        return tag_valid
    return True


_SKIP_NAMES = {"http_cache"}

# ── Dossiers de rangement (scan récursif) ────────────────────────────────────

_MAX_DEPTH = 5   # niveaux de dossiers ouverts au plus
_DISC_DIRS = {"BDMV", "VIDEO_TS"}
_EXTRA_MAX_BYTES = 500 * 1024**2
# Année, résolution, source ou codec : le nom est celui d'une release.
# À appliquer sur _norm(nom) : « . », « _ » et « - » y sont des espaces.
_RELEASE_RE = re.compile(
    r"(?<!\d)(?:19|20)\d{2}(?!\d)"
    r"|\b(?:(?:480|576|720|1080|2160)[pi]|1440[pi]?|4K|UHD|QHD|FHD"
    r"|WEB|WEB ?RIP|WEB ?DL|BLU ?RAY|BDRIP|BRRIP|B[DR] ?REMUX|BD(?:25|50|MV)|DVD[59]?|DVDRIP"
    r"|HDRIP|HDCAM|HDTV|REMUX|HDLIGHT|4KLIGHT"   # ni CAM ni TS : des mots de titres
    r"|[XH] ?26[45]|HEVC|AVC|AV1|VC ?1|VP9|MPEG ?2|XVID|DIVX"
    r"|\d{1,2}x\d{2,3}|(?:SAISONS|SEASONS) ?\d+)\b",
    re.I,
)
# Nom en style release : sans espace, avec des points, fini par -ÉQUIPE
_TEAM_RE = re.compile(r"(?=[^\s]*\.)[^\s]+-[A-Za-z0-9]+")
# Mots qui ne font pas un titre, en plus de ceux de _RELEASE_RE
_NOT_TITLE = _TECH_TOKENS | {
    "TRUEFRENCH", "SUBFRENCH", "VF2", "VFI", "COMPLETE", "INTEGRALE", "FINAL", "CUSTOM",
    "INTERNAL", "HDR", "HDR10", "DV", "SDR", "10BIT", "NF", "AMZN", "DSNP", "ATVP", "HMAX",
    "EAC3", "DDP5", "DD5", "AAC2", "BLU", "PART", "PARTIE", "VOL", "L",
}
# Marques de saison d'un nom passé par _norm
_SEASON_MARK_RE = re.compile(
    r"(?<![^\W_])(?:S\d{1,2}(?:E\d+)?|(?:Saisons?|Seasons?)\s*\d+"
    r"|(?:First|Second|Third|Fourth|Fifth|Sixth|Seventh|Eighth|Ninth|Tenth)\s+Season)(?![^\W_])",
    re.I,
)


def _has_team_tag(name: str, valid_tags: list, rules: dict) -> bool:
    """Tag d'équipe connu, ou nom en style release. Un tiret seul ne suffit pas."""
    if "-" not in name:
        return False
    col_tags = rules.get("collection", {}).get("collection_tags") or []
    known = {t.strip().casefold() for t in [*valid_tags, *col_tags]} - {""}
    return _tag(name).strip().casefold() in known or bool(_TEAM_RE.fullmatch(name))


def _is_technical(word: str) -> bool:
    return word.upper() in _NOT_TITLE or bool(_RELEASE_RE.fullmatch(word))


def _without_title(name: str, valid_tags: list, rules: dict) -> bool:
    """« Saison 1 », « S01.FRENCH.1080p-GRP », « Intégrale » : aucun titre de série.

    Avant la marque, un mot non technique suffit (« Ad Vitam S01 ») ; après, seul
    le premier mot compte (« Saison 1 - Lost »), la suite décrit la release.
    """
    if _has_team_tag(name, valid_tags, rules):
        name = name.rsplit("-", 1)[0]
    plain = _INTEGRALE_RE.sub("|", _SEASON_MARK_RE.sub("|", _norm(strip_accents(name))))
    before, *after = [re.findall(r"[^\W_]+", part) for part in plain.split("|")]
    if not after:   # aucune marque reconnue
        return False
    return (all(map(_is_technical, before))
            and all(_is_technical(words[0]) for words in after if words))


def _is_rangement(name: str, valid_tags: list, rules: dict) -> bool:
    """True si le nom ne ressemble pas à une release (« Films », « Harry Potter »)."""
    plain = _norm(name)
    if is_aux_dir(name) or _RELEASE_RE.search(plain) or _is_integrale(plain):
        return False
    if _is_season(plain) or _parse_season_episode(name) != (None, None):
        return False
    if _absolute_episode_number(name) is not None:
        return False
    return not _has_team_tag(name, valid_tags, rules)


def _is_disc(path: Path) -> bool:
    """Structure Blu-ray ou DVD : ses fichiers ne sont pas des films à part."""
    children, _ = _safe_iterdir(path)
    return any(p.name.upper() in _DISC_DIRS for p in [path, *children])


def _is_small_extra(path: Path) -> bool:
    """Échantillon, bande-annonce, bonus… : le mot dans le nom ET un petit fichier."""
    # « S01E02.The.Interview » est un épisode, pas un bonus
    words = _SAMPLE_RE if _SE_RE.search(path.stem) else _EXTRA_RE
    try:
        return (path.is_file() and bool(words.search(_norm(path.stem)))
                and path.stat().st_size < _EXTRA_MAX_BYTES)
    except OSError:
        return False


def _is_alias(path: Path, root: Path) -> bool:
    """Lien vers ce que la source contient déjà : seul le vrai chemin est gardé."""
    real, real_root = Path(os.path.realpath(path)), Path(os.path.realpath(root))
    return real != real_root / path.relative_to(root) and real.is_relative_to(real_root)


def video_stem(path: Path) -> str | None:
    """Nom sans extension d'une vidéo (celui du torrent), None pour le reste."""
    try:
        return path.stem if path.suffix.lower() in _VIDEO_EXTS and path.is_file() else None
    except OSError:
        return None


def rangement_entries(source: Path, valid_tags: list, rules: dict) -> list[Path]:
    """Entrées de la source et de ses dossiers de rangement, pour l'inventaire.

    Les moins profondes d'abord ; ni alias ni dossier réel ouvert deux fois.
    """
    entries: list[Path] = []
    opened: set[str] = set()
    queue = [(child, 0) for child in sorted(_safe_iterdir(source)[0])]
    for path, depth in queue:   # la liste grandit pendant la boucle
        if path.name in _SKIP_NAMES or _is_alias(path, source):
            continue
        entries.append(path)
        try:
            if (depth >= _MAX_DEPTH or not path.is_dir()
                    or not _is_rangement(path.name, valid_tags, rules) or _is_disc(path)):
                continue
        except OSError:
            continue
        real = os.path.realpath(path)
        if real not in opened:
            opened.add(real)
            queue.extend((child, depth + 1) for child in sorted(_safe_iterdir(path)[0]))
    return entries


def _scan_dir(
    p: Path,
    valid_tags: list,
    rules: dict,
    hist: set[str],
    *,
    include_history: bool,
    describe_dirs: bool = True,
    media: bool = True,
) -> tuple[list, list]:
    """Scan one directory level. Returns (items, skipped_paths).

    *hist* is a set of paths already in history (path column only) — lighter
    than loading full history rows just to check membership.

    Avec ``describe_dirs=False``, la taille des dossiers reste à None : l'appelant
    la calcule pour les lignes qu'il garde. Avec ``media=False``, les infos média
    (guessit) sont laissées à l'appelant.
    """
    items:   list[dict] = []
    skipped: list[str]  = []

    def media_info(nom: str) -> dict:
        return _parse_media_info(nom) if media else {}

    def dir_size(d: Path) -> float | None:
        return _item_size_gb(d, False) if describe_dirs else None

    children, ok = _safe_iterdir(p)
    if not ok:
        skipped.append(str(p))
        return items, skipped

    for child in sorted(children):
        if child.name in _SKIP_NAMES:
            continue
        name     = child.name
        path_str = str(child)

        try:
            is_file = child.is_file()
            is_dir  = child.is_dir()
        except PermissionError:
            skipped.append(path_str)
            continue

        # ── Video file ────────────────────────────────────────────────────
        if is_file and child.suffix.lower() in _VIDEO_EXTS:
            try:
                if child.stat().st_size == 0:
                    continue
            except PermissionError:
                skipped.append(path_str)
                continue
            tag       = _tag(child.stem)
            tag_valid = _tag_ok(tag, valid_tags)
            mi        = media_info(name)
            if path_str in hist:
                if not include_history:
                    continue
                items.append({
                    "id": str(uuid.uuid4()), "path": path_str, "name": name,
                    "type": "file", "seasons": [],
                    "tag": tag, "tag_valid": True,
                    "status": "history", "history": {},
                    "size_gb": _item_size_gb(child, True),
                    **mi,
                })
            else:
                # Tag invalide/absent → toujours "pending" (sélectionnable) mais non coché
                # dans l'UI (tag_valid=False indique à l'UI de laisser décoché par défaut).
                items.append({
                    "id": str(uuid.uuid4()), "path": path_str, "name": name,
                    "type": "file", "seasons": [],
                    "tag": tag, "tag_valid": tag_valid,
                    "status": "pending",
                    "size_gb": _item_size_gb(child, True),
                    **mi,
                })
            continue

        if not is_dir:
            continue

        # ── Directory ────────────────────────────────────────────────────
        sub_children, sub_ok = _safe_iterdir(child)
        if not sub_ok:
            skipped.append(path_str)
            continue
        if not sub_children:
            continue

        tag = _tag(name)
        mi  = media_info(name)

        if path_str in hist:
            if not include_history:
                continue
            items.append({
                "id": str(uuid.uuid4()), "path": path_str, "name": name,
                "type": "unknown", "seasons": [],
                "tag": tag, "tag_valid": True,
                "status": "history", "history": {},
                "size_gb": dir_size(child),
                **mi,
            })
            continue

        integrale = rules.get("integrale", {}).get("enabled") and _is_integrale(name)
        # « S01.INTEGRALE » : une seule saison, traitée en pack si la règle saison est active
        one_season = (integrale and rules.get("complete_or_season", {}).get("enabled")
                      and single_season(name) is not None)

        if integrale and not one_season:
            tag_valid = _tag_ok(tag, valid_tags)
            seasons = []
            if rules["integrale"].get("upload_seasons"):
                sub_list, _ = _safe_iterdir(child)
                for sub in sorted(sub_list):
                    if not sub.is_dir() or sub.name in _SKIP_NAMES or is_aux_dir(sub.name):
                        continue
                    sub2, _ = _safe_iterdir(sub)
                    if sub2:
                        seasons.append(str(sub))
            # Chercher S01E01 indépendamment de la validité du tag
            ep = find_s01e01_upload_file(path_str, search_sibling_s01=True)
            items.append({
                "id": str(uuid.uuid4()), "path": path_str, "name": name,
                "type": "integrale", "seasons": seasons,
                "episode_upload": ep,
                "tag": tag, "tag_valid": tag_valid,
                "status": "pending",   # toujours sélectionnable, tag_valid guide l'UI
                "size_gb": dir_size(child),
                **mi,
            })

        elif rules.get("complete_or_season", {}).get("enabled") and (one_season or _is_season(name)):
            req       = rules["complete_or_season"].get("require_valid_tag", True)
            tag_valid = not req or _tag_ok(tag, valid_tags)
            ep        = find_s01e01_upload_file(path_str) if pack_is_season1(name) else None
            items.append({
                "id": str(uuid.uuid4()), "path": path_str, "name": name,
                "type": "season", "seasons": [],
                "episode_upload": ep,
                "tag": tag, "tag_valid": tag_valid,
                "status": "pending",   # toujours sélectionnable
                "size_gb": dir_size(child),
                **mi,
            })
        else:
            # Un dossier annexe n'est pas un film : il reste visible mais ignoré.
            video_files = [] if is_aux_dir(name) else _list_video_files(sub_children)
            n_videos    = len(video_files)
            if n_videos == 0:
                # Dossier sans vidéo — peut être un sous-dossier source en mode récursif
                items.append({
                    "id": str(uuid.uuid4()), "path": path_str, "name": name,
                    "type": "unknown", "seasons": [],
                    "tag": tag, "tag_valid": False, "status": "skip",
                    "size_gb": dir_size(child),
                    **mi,
                })
            elif n_videos == 1:
                # Un seul fichier vidéo dans le dossier — traité comme film simple
                tag_valid = _tag_ok(tag, valid_tags)
                items.append({
                    "id": str(uuid.uuid4()), "path": path_str, "name": name,
                    "type": "file", "seasons": [],
                    "tag": tag, "tag_valid": tag_valid,
                    "status": "pending",   # toujours sélectionnable
                    "size_gb": dir_size(child),
                    **mi,
                })
            else:
                # 2+ fichiers vidéo : peut être une collection ou un film avec extras.
                # 1) Filtrer les extras/samples pour ne compter que les "vrais" films.
                real_files = _real_movie_files(video_files)
                tag_valid  = _tag_ok(tag, valid_tags)
                col_rule   = rules.get("collection", {})

                if len(real_files) <= 1:
                    # Après filtrage des extras il reste ≤ 1 film → pas une collection
                    items.append({
                        "id": str(uuid.uuid4()), "path": path_str, "name": name,
                        "type": "file", "seasons": [],
                        "tag": tag, "tag_valid": tag_valid,
                        "status": "pending",
                        "size_gb": dir_size(child),
                        **mi,
                    })
                elif col_rule.get("enabled", True) and _is_collection_by_rule(tag, tag_valid, col_rule):
                    # Plusieurs films réels ET la règle collection le confirme
                    partis = [f for f in real_files if f in hist]
                    restants = [f for f in real_files if f not in hist]
                    if not restants:        # tous envoyés, un par un
                        if include_history:
                            items.append({
                                "id": str(uuid.uuid4()), "path": path_str, "name": name,
                                "type": "collection", "seasons": [], "files": [],
                                "tag": tag, "tag_valid": tag_valid, "status": "history",
                                "history": {}, "size_gb": dir_size(child), **mi,
                            })
                        continue
                    items.append({
                        "id": str(uuid.uuid4()), "path": path_str, "name": name,
                        "type": "collection", "seasons": [],
                        "files": restants,     # films à envoyer (sans extras)
                        **({"films_partis": partis} if partis else {}),
                        "tag": tag, "tag_valid": tag_valid,
                        "status": "pending",
                        "size_gb": dir_size(child),
                        **mi,
                    })
                else:
                    # Règle collection non satisfaite (tag non reconnu comme collection)
                    # → traiter comme film simple (le dossier sera uploadé tel quel)
                    items.append({
                        "id": str(uuid.uuid4()), "path": path_str, "name": name,
                        "type": "file", "seasons": [],
                        "tag": tag, "tag_valid": tag_valid,
                        "status": "pending",
                        "size_gb": dir_size(child),
                        **mi,
                    })

    return items, skipped


def scan_source(
    source: str,
    valid_tags: list,
    rules: dict,
    *,
    include_history: bool = False,
    recursive: bool = False,
) -> tuple[list, str | None, list[str]]:
    """Scan source folder. Returns (items, error, skipped_paths).

    If recursive=True, les dossiers de rangement (nom sans marque de release) sont
    remplacés par leur contenu, sur _MAX_DEPTH niveaux ; un dossier ``unknown``
    du premier niveau est aussi ouvert, quel que soit son nom, mais d'un niveau.
    """
    p = Path(source)
    if not p.exists():
        return [], f"Dossier introuvable: {source}", []

    hist = db_history_paths_set()
    # Parcours hors de la boucle eventlet, puis guessit nom par nom en rendant la main
    items, skipped = disque(_parcourir, p, valid_tags, rules, hist, include_history, recursive)

    for item in items:
        item.update(_parse_media_info(item.get("name", "")))
        souffler()
        s, e = _parse_season_episode(item.get("name", ""))
        item["season_num"]  = s
        item["episode_num"] = e
        # Absolute episode (Exx without Sxx) — season TBD via TMDB lookup
        if s is None and e is None:
            abs_ep = _absolute_episode_number(item.get("name", ""))
            if abs_ep is not None:
                item["episode_num"]      = abs_ep
                item["absolute_episode"] = True

    return items, None, skipped


def _parcourir(
    p: Path, valid_tags: list, rules: dict, hist: set, include_history: bool, recursive: bool,
) -> tuple[list, list]:
    """Lectures de disque seules : tourne dans un vrai fil (voir ``fluide.disque``)."""
    options = {"include_history": include_history, "describe_dirs": not recursive, "media": False}
    items, skipped = _scan_dir(p, valid_tags, rules, hist, **options)

    real_root = Path(os.path.realpath(p))
    opened = {str(real_root)}   # dossiers réels déjà ouverts
    aliases: list[tuple] = []   # liens internes, jugés une fois les vrais chemins listés

    def block(item: dict) -> None:
        """Sans titre, l'envoi partirait sous un nom vide de sens."""
        if (item["type"] in ("season", "integrale") and item["status"] == "pending"
                and _without_title(item["name"], valid_tags, rules)):
            item["status"] = "skip"

    def expand(item: dict, depth: int, may_open: bool = True, alias: bool = False) -> list[dict]:
        """Lignes qui remplacent *item*."""
        path, name = Path(item["path"]), item["name"]
        if not alias and _is_alias(path, p):
            aliases.append((item, depth, may_open))
            return []
        # Un dossier de l'historique reste entier : ouvert, il proposerait ses fichiers à l'envoi
        if (not may_open or depth >= _MAX_DEPTH or item["status"] == "history"
                or not path.is_dir()):
            return [item]
        real = os.path.realpath(path)
        if is_aux_dir(name) or is_aux_dir(Path(real).name):
            return [item]
        unknown = item["type"] == "unknown"
        rangement = _is_rangement(name, valid_tags, rules) and not _is_disc(path)
        if not (rangement or (depth == 0 and unknown)):
            return [item]
        if real in opened:
            return []
        opened.add(real)
        sub_items, sub_skipped = _scan_dir(path, valid_tags, rules, hist, **options)
        skipped.extend(sub_skipped)
        for video in sub_items:
            block(video)
            # Visible mais non envoyable
            if video["status"] == "pending" and _is_small_extra(Path(video["path"])):
                video["status"] = "skip"
        # Sous une release (« Film.2020/CD1 »), on n'ouvre pas plus bas
        lines = [line for sub in sub_items for line in expand(sub, depth + 1, rangement)]
        if lines:
            return lines
        # Rien n'en sort. Un dossier avec des vidéos, toutes masquées par l'historique,
        # disparaît : entier, il reproposerait des films déjà envoyés.
        return [item] if unknown else []

    def represented(link: str, lines: list[dict]) -> bool:
        """La cible, ou un dossier qui la contient, est envoyable ou déjà dans l'historique."""
        listed = {os.path.realpath(i["path"]) for i in lines if i["status"] != "skip"}
        target = Path(os.path.realpath(link))
        while target != real_root:
            if str(target) in listed or str(p / target.relative_to(real_root)) in hist:
                return True
            target = target.parent
        return False

    if recursive:
        for item in items:
            block(item)
        lines = [line for item in items for line in expand(item, 0)]
        for item, depth, may_open in aliases:   # la liste peut grandir pendant la boucle
            if not represented(item["path"], lines):
                lines += expand(item, depth, may_open, alias=True)
        # Une seule ligne par fichier réel, envoyable de préférence
        by_real: dict[str, dict] = {}
        for line in lines:
            real = os.path.realpath(line["path"])
            if real not in by_real or (by_real[real]["status"] == "skip" != line["status"]):
                by_real[real] = line
        items = list(by_real.values())
        for item in items:
            if item["size_gb"] is None:
                item["size_gb"] = _item_size_gb(Path(item["path"]), False)

    return items, skipped
