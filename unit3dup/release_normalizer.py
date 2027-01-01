# -*- coding: utf-8 -*-
"""
release_normalizer.py — Normalisation des noms de release pour G3MINI Tracker

Portage Python du script g3mini_rename.sh
Ne renomme aucun fichier — agit uniquement sur le champ release_name.
"""

import os
import re
import unicodedata
from typing import Optional


# ══════════════════════════════════════════════════════════════════════════════
#  HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def _extract_french_en_lang(name: str) -> tuple[str, str]:
    """FRENCH/VFF + EN/ENG → VFF.VO ; retire EN du nom.
    La détection est volontairement case-sensitive : les prépositions minuscules
    (« en », « et », « de »…) ne doivent pas être confondues avec le code langue EN."""
    has_en = bool(re.search(r'(?:^|\s)(?:ENG|EN)(?:\s|$)', name))
    if not has_en:
        return name, ""
    if re.search(r'(?:^|\s)FRENCH(?:\s|$)', name, re.IGNORECASE):
        name = _remove_token(name, "FRENCH")
        name = _remove_token(name, "ENG")
        name = _remove_token(name, "EN")
        return _ws(name), "VFF.VO"
    if re.search(r'(?:^|\s)VFF(?:\s|$)', name, re.IGNORECASE):
        name = _remove_token(name, "VFF")
        name = _remove_token(name, "ENG")
        name = _remove_token(name, "EN")
        return _ws(name), "VFF.VO"
    return name, ""


# Le É de « intégrale » : précomposé (NFC) ou E + accent combinant (NFD).
_INTEGRALE_ACCENT_RE = re.compile(r'(?<=int)(?:\u00e9|e\u0301)(?=grale)', re.IGNORECASE)


def unaccent_integrale(name: str) -> str:
    """INTÉGRALE → INTEGRALE (casse conservée), sans toucher aux autres accents."""
    return _INTEGRALE_ACCENT_RE.sub(
        lambda m: 'e' if m.group(0)[0].islower() else 'E', name
    )


_LANG_NORM_MAP: dict[str, str] = {
    "MULTI": "MULTi", "MULTIC": "MULTi",
    "MULTI.VFF": "MULTi.VFF", "MULTI-VFF": "MULTi.VFF",
    "MULTI.VFQ": "MULTi.VFQ", "MULTI-VFQ": "MULTi.VFQ",
    "MULTI.VF2": "MULTi.VF2", "MULTI-VF2": "MULTi.VF2",
    "MULTI.VFB": "MULTi.VFB", "MULTI-VFB": "MULTi.VFB",
    "FRENCH": "VFF", "VF": "VFF", "VFF": "VFF",
    "VFQ": "VFQ", "VF2": "VF2", "VFB": "VFB",
    "VOF": "VOF", "VOQ": "VOQ", "VOB": "VOB",
    **{f"{p.upper()}.{d}": f"{p}.{d}" for p, ds in (("MULTi", ("VOF", "VOQ", "VOB")),
       ("DUAL", ("VFF", "VFQ", "VF2", "VFB", "VOF", "VOQ", "VOB"))) for d in ds},
    "VOSTFR": "VOSTFR", "SUBFRENCH": "SUBFRENCH",
}


def _normalize_lang(raw: str) -> str:
    r = raw.upper()
    for prefix in ("VFF-", "VFQ-", "VF2-", "VFB-"):
        if r.startswith(prefix):
            return f"MULTi.{prefix[:3]}"
    return _LANG_NORM_MAP.get(r, raw)


_SOURCE_NORM_MAP: dict[str, str] = {
    "BLURAY": "BluRay", "BLU-RAY": "BluRay",
    "BDRIP": "BDRip",
    "4KLIGHT": "4KLight",
    "HDLIGHT": "HDLight", "MHD": "BluRay",
    "WEBRIP": "WEBRip",
    "WEB-DL": "WEB", "WEBDL": "WEB", "WEB": "WEB",
    "HDRIP": "BluRay",
    "HDTV": "HDTV",
    "TVRIP": "TVRip", "TVHDRIP": "TVRip",
    "DVDRIP": "DVDRip", "DVD": "DVD", "DVD5": "DVD5", "DVD9": "DVD9", "VHSRIP": "VHSRip",
    "REMUX": "REMUX",
}


def _normalize_source(raw: str) -> str:
    return _SOURCE_NORM_MAP.get(raw.upper(), raw)


# Lettres latines que la décomposition Unicode ne sépare pas
_LATIN = str.maketrans({'œ': 'oe', 'Œ': 'Oe', 'æ': 'ae', 'Æ': 'Ae', 'ø': 'o', 'Ø': 'O',
                        'ß': 'ss', 'đ': 'd', 'Đ': 'D', 'ł': 'l', 'Ł': 'L'})
_ELISION_RE = re.compile(
    r"(?<![A-Za-z'’])(l|d|j|m|t|s|n|c|qu|jusqu|lorsqu|puisqu|quoiqu|aujourd|dell|nell|dall|sull|all)"
    r"['’](?=[A-Za-z])", re.IGNORECASE)


def _clean_title(t: str) -> str:
    t = t.strip()
    # Transliterate accented chars before stripping non-ASCII (é→e, à→a, ç→c…)
    t = unicodedata.normalize('NFD', t)
    t = ''.join(c for c in t if unicodedata.category(c) != 'Mn')
    t = t.translate(_LATIN)
    t = _ELISION_RE.sub(r'\1.', t)  # L'Homme → L.Homme ; les autres apostrophes tombent
    t = re.sub(r'[:·]', ' ', t)
    t = t.replace("&", "and")
    t = re.sub(r'\s+-\s+', ' ', t)  # " - " subtitle separator → space
    t = t.replace(" ", ".")
    t = re.sub(r'[^a-zA-Z0-9._-]', '', t)
    t = re.sub(r'\.{2,}', '.', t)
    t = t.strip('.')
    return t


_MOTS_ANGLAIS = frozenset(
    "the of and my your his her our their with for from to is are you we he she it in at by love life night day "
    "girl girls boy boys man men woman women king queen dead death war world house home rock roll music".split())
_MOTS_FRANCAIS = frozenset(
    "le la les l un une des du de d au aux et ou mon ma mes ton ta tes sa ses notre nos votre vos leur leurs "
    "pour dans sur avec sans chez est pas qui que qu ce cette c j n".split())


def _et_francais(titre: str) -> str:
    """« & » d'une production française : « et », sauf dans un titre clairement anglais."""
    mots = set(re.findall(r'[^\W\d_]+', titre.lower()))
    if mots & _MOTS_ANGLAIS and not mots & _MOTS_FRANCAIS:
        return titre
    return re.sub(r'(?<!\S)&(?!\S)', 'et', titre)      # « R&B » reste comme avant


def _remove_token(s: str, tok: str) -> str:
    """Supprime toutes les occurrences d'un token (insensible à la casse).
    Gère début, milieu et fin de chaîne. Compacte les espaces résiduels."""
    tok_esc = re.escape(tok)
    result = re.sub(r'(^|\s)' + tok_esc + r'(\s|$)', ' ', s, flags=re.IGNORECASE)
    return re.sub(r' {2,}', ' ', result).strip()


def _ws(s: str) -> str:
    """Compactage simple des espaces."""
    return re.sub(r' {2,}', ' ', s).strip()


def _format_season_token(raw: str) -> str:
    m = re.match(r'S(\d{1,2})', raw, re.IGNORECASE)
    return f"S{int(m.group(1)):02d}" if m else raw.upper()


def _format_episode_token(raw: str) -> str:
    m = re.match(r'S(\d{1,2})E(\d{1,4})', raw, re.IGNORECASE)
    if not m:
        return raw.upper()
    return f"S{int(m.group(1)):02d}E{int(m.group(2)):02d}"


def _extract_tv_season_episode(name: str) -> tuple[str, str, str]:
    """
    Extrait SxxEyy ou Sxx du nom (espaces). Retourne (nom_restant, saison, épisode).
    """
    episode = ""
    season = ""

    m = re.search(r'(?:^|\s)(S\d{1,2}E\d{1,4})(?:\s|$)', name, re.IGNORECASE)
    if m:
        episode = _format_episode_token(m.group(1))
        name = _remove_token(name, m.group(1))
        return _ws(name), season, episode

    m = re.search(r'(?:^|\s)(S\d{1,2})(?:\s|$)', name, re.IGNORECASE)
    if m:
        season = _format_season_token(m.group(1))
        name = _remove_token(name, m.group(1))

    return _ws(name), season, episode


# ══════════════════════════════════════════════════════════════════════════════
#  MEDIAINFO PARSERS
# ══════════════════════════════════════════════════════════════════════════════

def _get_codec_from_mediainfo(mi: str) -> str:
    """Détecte le codec vidéo depuis le texte brut MediaInfo."""
    if not mi:
        return ""
    # Isoler le bloc Video (jusqu'au prochain bloc ou fin)
    m = re.search(r'^Video.*?(?=\n(?:Audio|Text|Menu|General)|\Z)', mi,
                  re.MULTILINE | re.DOTALL)
    if not m:
        return ""
    block = m.group(0)

    # Encoded_Library_Name (underscore ou espace selon version MediaInfo)
    lib_m = re.search(r'Encoded[\s_]library[\s_]name\s*:\s*(.+)', block, re.IGNORECASE)
    if lib_m:
        lib = lib_m.group(1).strip().upper()
        if lib.startswith("X264"):  return "x264"
        if lib.startswith("X265"):  return "x265"

    # Format (première ligne du bloc)
    fmt_m = re.search(r'^Format\s*:\s*(.+)', block, re.MULTILINE | re.IGNORECASE)
    if fmt_m:
        fmt = fmt_m.group(1).strip().upper()
        return {
            "AVC":    "x264",
            "HEVC":   "x265",
            "AV1":    "AV1",
            "VP9":    "VP9",
            "MPEG-2": "MPEG2",
            "MPEG2":  "MPEG2",
            "MPEG":   "MPEG2",
            "VC-1":   "VC1",
            "VC1":    "VC1",
        }.get(fmt, "")
    return ""


def _has_encode_library(mi: str) -> bool:
    """Retourne True uniquement si la writing library confirme un encode x264/x265.
    Ne se base PAS sur le champ Format — réservé aux vrais encodes (pas untouched)."""
    if not mi:
        return False
    m = re.search(r'^Video.*?(?=\n(?:Audio|Text|Menu|General)|\Z)', mi,
                  re.MULTILINE | re.DOTALL)
    if not m:
        return False
    block = m.group(0)
    # Writing library (ligne "Writing library" ou "Encoded library name")
    for pattern in (
        r'Writing\s+library\s*:\s*(.+)',
        r'Encoded[\s_]library[\s_]name\s*:\s*(.+)',
    ):
        lib_m = re.search(pattern, block, re.IGNORECASE)
        if lib_m:
            lib = lib_m.group(1).strip().upper()
            if lib.startswith("X264") or lib.startswith("X265"):
                return True
    return False


def _get_lang_from_mediainfo(mi: str) -> str:
    """Variante prouvée par les pistes AUDIO : VFF, VFQ, VF2, VFB, VOF, VOQ, VOB ou ''.

    « French » sans région ne prouve rien, les sous-titres non plus.
    """
    if not mi:
        return ""
    vff = vfq = vfb = vof = voq = vob = False
    for line in (l for block in _AUDIO_BLOCK_RE.finditer(mi) for l in block.group(0).splitlines()):
        def title(words: str) -> bool:
            return bool(re.search(rf'Title\s*:.*(?<!\w)(?:{words})(?!\w)', line, re.IGNORECASE))

        if re.search(r'Language\s*:\s*French\s*\(FR\)', line, re.IGNORECASE):   vff = True
        elif re.search(r'Language\s*:\s*French\s*\(CA\)', line, re.IGNORECASE): vfq = True
        elif title(r'VF2'):                              vff = vfq = True
        elif title(r'VFF|VFI|TrueFrench|French\s*\(France\)'): vff = True
        elif title(r'VFB|French\s*\(Belgique\)'):        vfb = True
        elif title(r'VOF'):                              vof = True
        elif title(r'VFQ|French\s*\(Canadien\)'):        vfq = True
        elif title(r'VOQ|French\s*\(Québec\)'):          voq = True
        elif title(r'VOB|French\s*\(Belgique\s*VO\)'):    vob = True

    if vff and vfq: return "VF2"
    if vff:         return "VFF"
    if vfq:         return "VFQ"
    if vfb:         return "VFB"
    if vof:         return "VOF"
    if voq:         return "VOQ"
    if vob:         return "VOB"
    return ""


def _get_subfr_from_mediainfo(mi: str) -> str:
    """Retourne 'yes', 'no' ou 'unknown' selon la présence de ST français."""
    if not mi:
        return "unknown"
    in_text = False
    for line in mi.splitlines():
        if re.match(r'^Text\s*$|^Text #', line):
            in_text = True
        elif re.match(r'^(Video|Audio|General|Menu)', line):
            in_text = False
        if in_text and re.search(r'Language\s*:\s*(French|fr)\b', line, re.IGNORECASE):
            return "yes"
    return "no"


def _has_french_audio(mi: str) -> bool:
    """Retourne True si au moins une piste AUDIO est en français.

    Ne regarde que les blocs Audio : un sous-titre français (bloc Text) ne doit
    jamais être confondu avec une piste audio française — c'est précisément la
    distinction SUBFRENCH / VOSTFR.
    """
    if not mi:
        return False
    in_audio = False
    for line in mi.splitlines():
        if re.match(r'^Audio\s*$|^Audio #', line):
            in_audio = True
        elif re.match(r'^(Video|Text|Menu|General)', line):
            in_audio = False
        if not in_audio:
            continue
        if re.search(r'Language\s*:\s*(French|fr)\b', line, re.IGNORECASE):
            return True
        # Certaines releases ne renseignent pas Language mais taguent le Title.
        if re.search(r'Title\s*:.*\b(VFF|VFI|VFQ|VF2|VFB|VOF|VOQ|VOB|TrueFrench|French)\b',
                     line, re.IGNORECASE):
            return True
    return False


def _promote_subfrench_to_vostfr(lang: str, mi: Optional[str]) -> str:
    """SUBFRENCH + ST français + aucune piste audio française → VOSTFR.

    Sans MediaInfo, ou si une piste audio française est présente, le tag source
    est conservé tel quel.
    """
    if lang != "SUBFRENCH" or not mi:
        return lang
    if _get_subfr_from_mediainfo(mi) == "yes" and not _has_french_audio(mi):
        return "VOSTFR"
    return lang


def _is_silent_from_mediainfo(mi: str) -> bool:
    """Retourne True si toutes les pistes audio ont Language: zxx (film muet).
    zxx est le code ISO 639-2 pour 'No linguistic content'."""
    if not mi:
        return False
    in_audio = False
    audio_langs = []
    for line in mi.splitlines():
        if re.match(r'^Audio\s*$|^Audio #', line):
            in_audio = True
        elif re.match(r'^(Video|Text|Menu|General)', line):
            in_audio = False
        if in_audio:
            m = re.search(r'Language\s*:\s*(\S+)', line, re.IGNORECASE)
            if m:
                audio_langs.append(m.group(1).strip().lower())
    return bool(audio_langs) and all(l == 'zxx' for l in audio_langs)


# Priorité audio (plus haut = codec « plus gros », conservé si plusieurs pistes).
_AUDIO_RANK: dict[str, int] = {
    "AAC": 10,
    "AAC2.0": 20,
    "AAC5.1": 25,
    "HE-AAC": 12,
    "HE-AAC2.0": 22,
    "HE-AAC5.1": 27,
    "AC3": 30,
    "AC32.0": 35,
    "AC35.1": 38,
    "DD": 28,
    "DD2.0": 35,
    "DD5.1": 38,
    "DD7.1": 45,
    "DDP": 40,
    "DDP2.0": 50,
    "DDP5.1": 60,
    "DDP7.1": 70,
    "DTS": 80,
    "DTS-HD": 90,
    "DTS-HD.MA": 95,
    "DTS-X": 125,
    "DTS-HD.HRA": 92,
    "DTS-ES": 85,
    "FLAC": 39,
    "OPUS": 5,
    "Atmos": 100,
    "DDP.Atmos":    105,
    "DDP2.0.Atmos": 107,
    "DDP5.1.Atmos": 112,
    "DDP7.1.Atmos": 117,
    "TrueHD": 110,
    "TrueHD.Atmos": 120,
}


def _audio_rank(tag: str) -> int:
    if not tag:
        return 0
    if tag in _AUDIO_RANK:
        return _AUDIO_RANK[tag]
    base = tag.split(".", 1)[0]
    rank = _AUDIO_RANK.get(base, _AUDIO_RANK.get(tag, 0))
    if re.search(r'7\.1|7ch', tag):
        rank += 8
    elif re.search(r'5\.1|6ch', tag):
        rank += 5
    elif re.search(r'2\.0|2ch', tag):
        rank += 2
    return rank


def _pick_best_audio(tags: list[str]) -> str:
    tags = [t for t in tags if t]
    if not tags:
        return ""
    # Atmos + DDP* → keep both as compound "Atmos.DDP5.1" etc.
    atmos = next((t for t in tags if t.upper() == "ATMOS"), None)
    ddp   = next((t for t in tags if t.upper().startswith("DDP")), None)
    if atmos and ddp:
        return f"{ddp}.Atmos"
    return max(tags, key=_audio_rank)


def _audio_has_channel_suffix(tag: str) -> bool:
    if not tag:
        return False
    # Match channel suffix at end OR followed by a dot (e.g. DDP5.1.Atmos)
    return bool(re.search(
        r'(?:HE-AAC|DDP|DD|AC3|AAC)(?:2\.0|5\.1|7\.1)(?:\.|$)|\.(?:2\.0|5\.1|7\.1)(?:\.|$)',
        tag,
        re.IGNORECASE,
    ))


def _audio_codec_family(tag: str) -> str:
    t = tag.upper()
    if t.startswith("HE-AAC"):
        return "HE-AAC"
    if t.startswith("DDP"):
        return "DDP"
    if t.startswith("DD"):
        return "DD"
    if t.startswith("AC3"):
        return "AC3"
    if t.startswith("AAC"):
        return "AAC"
    return tag.split(".", 1)[0].upper()


def _append_channel_to_audio_tag(tag: str, channel: str) -> str:
    return f"{tag}{channel}"


def _resolve_audio_channel_tag(audio: str, mi: Optional[str]) -> str:
    """Ajoute 2.0/5.1/7.1 à DD/DDP/AC3/AAC nu via MediaInfo.

    Préfère les canaux de la piste française ; repli sur toutes les pistes.
    """
    if not audio or not mi or _audio_has_channel_suffix(audio):
        return audio
    family = _audio_codec_family(audio)
    french_tags, all_tags = _get_audio_tags_from_mediainfo_lang(mi)
    # French tracks first, then all tracks
    for tag in (french_tags + [t for t in all_tags if t not in french_tags]):
        if not _audio_has_channel_suffix(tag):
            continue
        tf = _audio_codec_family(tag)
        if tf != family and not (family == "AC3" and tf == "DD"):
            continue
        ch_m = re.search(r'(2\.0|5\.1|7\.1)', tag)
        if ch_m:
            base = "AC3" if family == "AC3" else family
            dot = "." if base.startswith("DTS") else ""
            return _append_channel_to_audio_tag(base + dot, ch_m.group(1))
    return audio


def _attach_orphan_channels_to_audio_tags(found: list[str], name: str) -> str:
    """Associe un 2.0/5.1/7.1 orphelin au dernier tag DD/DDP/AC3/AAC sans canaux."""
    channel_bases = frozenset({"DDP", "DD", "AC3", "AAC"})
    mo = re.search(r'(?:^|\s)(2\.0|5\.1|7\.1)(?:\s|$)', name)
    if not mo:
        return name
    ch = mo.group(1)
    for i in range(len(found) - 1, -1, -1):
        if found[i] not in channel_bases:
            continue
        if _audio_has_channel_suffix(found[i]):
            continue
        found[i] = _append_channel_to_audio_tag(found[i], ch)
        name = re.sub(rf'(?:^|\s){re.escape(ch)}(?:\s|$)', ' ', name)
        return _ws(name)
    return name


def _channel_audio_suffix(ch: int) -> str:
    if ch <= 2:
        return "2.0"
    if ch == 6:
        return "5.1"
    if ch >= 8:
        return "7.1"
    if ch > 0:
        return f"{ch}ch"
    return ""


def _audio_tag_from_mediainfo_block(block: str) -> str:
    fmt = ""
    ch = 0
    title = ""
    for line in block.splitlines():
        m = re.match(r'\s*Format\s*:\s*(.+)', line, re.IGNORECASE)
        if m:
            fmt = m.group(1).strip()
        m = re.match(r'\s*Channel\(s\)\s*:\s*(\d+)', line, re.IGNORECASE)
        if m:
            ch = int(m.group(1))
        m = re.match(r'\s*Commercial name\s*:\s*(.+)', line, re.IGNORECASE)
        if m and not title:
            title = m.group(1).strip()
        m = re.match(r'\s*Title\s*:\s*(.+)', line, re.IGNORECASE)
        if m:
            title = m.group(1).strip()

    blob = f"{fmt} {title}".upper()
    ch_s = _channel_audio_suffix(ch)

    if re.search(r'ATMOS', blob):
        if re.search(r'TRUEHD|MLP', blob):
            return "TrueHD.Atmos"
        if re.search(r'E-AC-3|EAC3|DD\+|ENHANCED AC-3', blob):
            return f"DDP{ch_s}.Atmos" if ch_s else "DDP.Atmos"
        return "Atmos"
    if re.search(r'TRUEHD|MLP FRIENDLY', blob):
        return "TrueHD"
    if re.search(r'MASTER AUDIO|DTS-HD MA', blob):
        return f"DTS-HD.MA{('.' + ch_s) if ch_s else ''}"
    if re.search(r'DTS-HD', blob):
        return f"DTS-HD{('.' + ch_s) if ch_s else ''}"
    if re.search(r'\bDTS\b', fmt, re.IGNORECASE):
        return "DTS"
    if re.search(r'E-AC-3|EAC3|DD\+|ENHANCED AC-3', blob):
        return f"DDP{ch_s}" if ch_s else "DDP"
    if re.search(r'AC-3|AC3|DOLBY DIGITAL', blob):
        return f"DD{ch_s}" if ch_s else "DD"
    if re.search(r'HE-AAC', blob):
        return f"HE-AAC{ch_s}" if ch_s else "HE-AAC"
    if re.search(r'\bAAC\b', fmt, re.IGNORECASE):
        return f"AAC{ch_s}" if ch_s else "AAC"
    return ""


_FRENCH_AUDIO_RE = re.compile(
    r'Language\s*:\s*French\b'
    r'|Language\s*:\s*fr\b'
    r'|Title\s*:.*\b(?:VFF|VFI|TrueFrench|VFQ|VOQ|VFB|VOB|VOF|VF2|VF)\b',
    re.IGNORECASE,
)

_AUDIO_BLOCK_RE = re.compile(
    r'^Audio(?:\s+#\d+)?\s*\n(.*?)(?=^(?:Audio|Video|Text|Menu|General)\b|\Z)',
    re.MULTILINE | re.DOTALL | re.IGNORECASE,
)


def _get_audio_tags_from_mediainfo(mi: str) -> list[str]:
    if not mi:
        return []
    tags: list[str] = []
    for m in _AUDIO_BLOCK_RE.finditer(mi):
        tag = _audio_tag_from_mediainfo_block(m.group(0))
        if tag:
            tags.append(tag)
    return tags


def _get_audio_tags_from_mediainfo_lang(mi: str) -> tuple[list[str], list[str]]:
    """Return (french_tags, all_tags) from MediaInfo audio blocks.

    French tracks are identified by Language: French/fr or a French title tag.
    """
    if not mi:
        return [], []
    french_tags: list[str] = []
    all_tags: list[str] = []
    for m in _AUDIO_BLOCK_RE.finditer(mi):
        block = m.group(0)
        tag = _audio_tag_from_mediainfo_block(block)
        if not tag:
            continue
        all_tags.append(tag)
        if _FRENCH_AUDIO_RE.search(block):
            french_tags.append(tag)
    return french_tags, all_tags


def _get_preferred_audio_from_mediainfo(mi: str) -> str:
    """Return best French audio tag; falls back to best overall if no French track."""
    if not mi:
        return ""
    french_tags, all_tags = _get_audio_tags_from_mediainfo_lang(mi)
    if french_tags:
        return _pick_best_audio(french_tags)
    return _pick_best_audio(all_tags) if all_tags else ""


def _collect_audio_tags_from_name(name: str) -> tuple[str, list[str]]:
    """Détecte tous les tags audio dans le nom ; retourne (nom_restant, tags)."""
    found: list[str] = []

    # Avec leurs canaux ; FLAC et OPUS sont aussi des mots : reconnus avec canaux seulement
    for word, tag, channels in (("DTSX", "DTS-X", "?"), ("DTSHRA", "DTS-HD.HRA", "?"),
                                ("DTSES", "DTS-ES", "?"), ("FLAC", "FLAC", ""), ("OPUS", "OPUS", "")):
        pat = rf'(?<!\S){word}(?:\s+([1-9]\.[0-9])){channels}(?!\S)'
        m = re.search(pat, name, re.IGNORECASE)
        if m:
            found.append(f"{tag}.{m[1]}" if m[1] else tag)
            name = _ws(name[:m.start()] + name[m.end():])

    if re.search(r'DTS-HDMA|DTS[-. ]?HD[-. ]?MA', name, re.IGNORECASE):
        name = re.sub(r'DTS-HDMA|DTS[-. ]?HD[-. ]?MA', ' ', name, flags=re.IGNORECASE)
        name = _ws(name)
        mo = re.search(r'(?:^|\s)([0-9][.][0-9])(?:\s|$)', name)
        dts_ch = f".{mo.group(1)}" if mo else ""
        if mo:
            name = re.sub(r'(?:^|\s)[0-9][.][0-9](?:\s|$)', ' ', name)
        found.append(f"DTS-HD.MA{dts_ch}")

    if re.search(r'(?:^|\s)DTS-HD(?:\s|$)', name, re.IGNORECASE):
        name = _remove_token(name, "DTS-HD")
        mo = re.search(r'(?:^|\s)([0-9][.][0-9])(?:\s|$)', name)
        dts_ch = f".{mo.group(1)}" if mo else ""
        if mo:
            name = re.sub(r'(?:^|\s)[0-9][.][0-9](?:\s|$)', ' ', name)
        found.append(f"DTS-HD{dts_ch}")

    if re.search(r'(?:^|\s)(?:AC3-DTS|DTS-AC3)(?:\s|$)', name, re.IGNORECASE):
        found.append("DTS")
        name = re.sub(r'(?:^|\s)(?:AC3-DTS|DTS-AC3)(?:\s|$)', ' ', name, flags=re.IGNORECASE)

    m = re.search(r'(?<!\S)DTS(?:\s+([1-9]\.[0-9]))?(?!\S)', name, re.IGNORECASE)
    if m:
        found.append(f"DTS.{m[1]}" if m[1] else "DTS")
        name = _ws(name[:m.start()] + name[m.end():])

    m = re.search(r'(?<!\S)TrueHD(?:\s+([1-9]\.[0-9]))?(\s+Atmos(?:\s+([1-9]\.[0-9]))?)?(?!\S)',
                  name, re.IGNORECASE)
    if m:
        channels = m[1] or m[3]
        name = _ws(name[:m.start()] + name[m.end():])
        atmos = bool(m[2])
        # Un « Atmos » isolé est le sien, sauf si une piste DDP est aussi écrite
        if not re.search(r'(?<!\S)DDP', name, re.IGNORECASE):
            atmos = atmos or bool(re.search(r'(?<!\S)Atmos(?!\S)', name, re.IGNORECASE))
            name = _remove_token(name, "Atmos")
        found.append("TrueHD" + (f".{channels}" if channels else "") + (".Atmos" if atmos else ""))

    if re.search(r'(?:^|\s)Atmos(?:\s|$)', name, re.IGNORECASE):
        found.append("Atmos")
        name = _remove_token(name, "Atmos")

    for pat, tag in (
        (r'(?:^|\s)DDP\s*7\.1(?:\s|$)', "DDP7.1"),
        (r'(?:^|\s)DDP\s*5\.1(?:\s|$)', "DDP5.1"),
        (r'(?:^|\s)DDP\s*2\.0(?:\s|$)', "DDP2.0"),
        (r'(?:^|\s)DDP(?:\s|$)', "DDP"),
    ):
        if re.search(pat, name, re.IGNORECASE):
            found.append(tag)
            name = re.sub(pat, ' ', name, flags=re.IGNORECASE)
            name = _ws(name)

    for pat, tag in (
        (r'(?:^|\s)DD(?!P)\s*7\.1(?:\s|$)', "DD7.1"),
        (r'(?:^|\s)DD(?!P)\s*5\.1(?:\s|$)', "DD5.1"),
        (r'(?:^|\s)DD(?!P)\s*2\.0(?:\s|$)', "DD2.0"),
        (r'(?:^|\s)DD(?!P)(?:\s|$)', "DD"),
    ):
        if re.search(pat, name, re.IGNORECASE):
            found.append(tag)
            name = re.sub(pat, ' ', name, flags=re.IGNORECASE)
            name = _ws(name)

    m = re.search(r'(?:^|\s)AC3[-. ]?(2\.0|5\.1|7\.1)(?:\s|$)', name, re.IGNORECASE)
    if m:
        found.append(_append_channel_to_audio_tag("DD", m.group(1)))
        name = re.sub(
            r'(?:^|\s)AC3[-. ]?' + re.escape(m.group(1)) + r'(?:\s|$)',
            ' ',
            name,
            flags=re.IGNORECASE,
        )
        name = _ws(name)
    elif re.search(r'(?:^|\s)AC3(?:\s|$)', name, re.IGNORECASE):
        found.append("DD")
        name = _remove_token(name, "AC3")

    for pat, tag in (
        (r'(?:^|\s)HE-AAC\s*5\.1(?:\s|$)', "HE-AAC5.1"),
        (r'(?:^|\s)HE-AAC\s*2\.0(?:\s|$)', "HE-AAC2.0"),
        (r'(?:^|\s)HE-AAC(?:\s|$)', "HE-AAC"),
    ):
        if re.search(pat, name, re.IGNORECASE):
            found.append(tag)
            name = re.sub(pat, ' ', name, flags=re.IGNORECASE)
            name = _ws(name)
            break

    for pat, tag in (
        (r'(?:^|\s)AAC\s*5\.1(?:\s|$)', "AAC5.1"),
        (r'(?:^|\s)AAC\s*2\.0(?:\s|$)', "AAC2.0"),
        (r'(?:^|\s)AAC(?:\s|$)', "AAC"),
    ):
        if re.search(pat, name, re.IGNORECASE):
            found.append(tag)
            name = re.sub(pat, ' ', name, flags=re.IGNORECASE)
            name = _ws(name)

    name = _attach_orphan_channels_to_audio_tags(found, name)
    name = re.sub(r'(?:^|\s)[0-9][.][0-9](?:\s|$)', ' ', name)
    return _ws(name), found


# ══════════════════════════════════════════════════════════════════════════════
#  CONSTANTES DE PARSING
# ══════════════════════════════════════════════════════════════════════════════

# Séparateurs utilisés en step 5b pour décoller les tokens collés.
# Ordre important : plus long avant plus court dans chaque famille.
_TAGS = (
    r'BluRay|BDRip|WEBRip|WEB|4KLight|HDLight|HDRip|TVRip|DVDRip|VHSRip|HDTV|REMUX|CAM'
    r'|2160p|1080p|1080i|720p|576p|576i|480p|480i|4K|UHD'
    r'|HDR10P|HDR10|SDR|DV|HLG|PQ10|HDR'
    r'|HMAX'
    r'|x265|x264|H265|H264|HEVC|AVC|AV1|VP9|VC1'
    r'|DTS-HDMA|DTS-HD|DTS|AC3|DDP|DD|TrueHD|Atmos|AAC'
    r'|MULTi|VFF|VFQ|VF2|VFB|VOSTFR|SUBFRENCH|VOF|VOQ|VOB|FRENCH'
    r'|EXTENDED|PROPER|REPACK|UNRATED|UNCUT|REMASTERED|RESTORED|INTERNAL|NoTAG|iNTEGRALE|CUSTOM'
    r'|8bit|10bit|12bit'
)
_RE_TAGS_SPLIT = re.compile(f'({_TAGS})({_TAGS})', re.IGNORECASE)

# Du plus spécifique au moins spécifique
_LANG_PATTERNS = [
    r'VFF-[A-Za-z]+(?:-[A-Za-z]+)*',
    r'VFQ-[A-Za-z]+(?:-[A-Za-z]+)*',
    r'VFB-[A-Za-z]+(?:-[A-Za-z]+)*',
    r'VF2-[A-Za-z]+(?:-[A-Za-z]+)*',
    r'DUAL\.(?:VFF|VFQ|VF2|VFB|VOF|VOQ|VOB)',
    r'MULTi\.VFF', r'MULTi\.VFQ', r'MULTi\.VF2', r'MULTi\.VFB', r'MULTi\.(?:VOF|VOQ|VOB)',
    r'MULTi',
    r'FRENCH', r'VFF', r'VFQ', r'VF2', r'VFB', r'VF',
    r'VOF', r'VOQ', r'VOB',
    r'VOSTFR', r'SUBFRENCH',
]

# Non-French language codes that indicate a secondary audio track.
# Standalone token (surrounded by whitespace) alongside a French lang → MULTi.
# EN/ENG are excluded here — handled separately by _extract_french_en_lang.
_SECONDARY_LANG_RE = re.compile(
    r'(?:^|\s)(ES|SP|IT|DE|PT|BR|RU|PL|NL|SV|DA|FI|HU|CS|TR|RO|SK|HR|BG|EL|HE|TH|UK|AR|ZH|JA|KO)(?:\s|$)',
)
# French mono-language variants that can be promoted to MULTi when a secondary code is found.
_FRENCH_MONO_LANGS = frozenset({"VFF", "VFQ", "VF2", "VFB", "VOF", "VOQ", "VOB"})

_EXTRAS_MAP = {
    'PROPER':        'PROPER',
    'REPACK':        'REPACK',
    'EXTENDED':      'EXTENDED',
    'THEATRICAL':    'THEATRICAL',
    'UNRATED':       'UNRATED',
    'UNCUT':         'UNCUT',
    'REMASTERED':    'REMASTERED',
    'RESTORED':      'RESTORED',
    'INTERNAL':      'iNTERNAL',
    'NOTAG':         'NoTAG',
    'INTEGRALE':     'iNTEGRALE',
    'LIMITED':       'LIMITED',
    'IMAX EDITION':  'iMAX.EDITION',
    'IMAX':          'iMAX',
}

_CODEC_LIST = [
    ("x265",   "x265"),
    ("x264",   "x264"),
    ("H\\.265", "H265"),
    ("H\\.264", "H264"),
    ("H265",   "H265"),
    ("H264",   "H264"),
    ("HEVC",   "HEVC"),
    ("AVC",    "AVC"),
    ("AV1",    "AV1"),
    ("VP9",    "VP9"),
    ("MPEG-2", "MPEG2"),
    ("MPEG2",  "MPEG2"),
    ("VC-1",   "VC1"),
    ("VC1",    "VC1"),
]

# Sources testées du plus spécifique au moins spécifique.
# "UHD BluRay" (espace) car les points ont été convertis en step 3.
# NOTE: 4KLight et HDLight sont gérés SÉPARÉMENT (source_qual) avant cette liste.
_SOURCE_LIST = [
    "UHD BluRay",
    "BluRay", "Blu-Ray", "mHD",
    "BDRip",
    "WEB-DL", "WEBRip",
    "HDTV", "HDRip", "TVRip", "VHSRip",
    "WEB", "DVDRip", "DVD9", "DVD5", "DVD",
]

# Qualificatifs de source : peuvent coexister avec une source principale.
# Ex: "4KLight BluRay" → source = "4KLight.BluRay"
_SOURCE_QUAL_LIST = ["4KLight", "HDLight"]

# Platforms
_PLATFORM_LIST = ["AMZN", "NF", "DSNP", "HULU", "ATVP", "PCOK", "HMAX", "MAX", "HBO", "CR", "ADN"]

# Teams whose name contains a hyphen — would otherwise be split at the last hyphen.
# Add any new hyphenated team names here (case-insensitive comparison).
_HYPHENATED_TEAMS: frozenset[str] = frozenset({
    "Tsundere-Raws",
})

_NON_TEAM_SUFFIXES = {
    # Extensions / contenants
    "MKV", "MP4", "AVI", "M2TS", "TS", "ISO",
    # Resolution / video tags
    "2160P", "1080P", "1080I", "720P", "576P", "480P", "4K", "UHD", "HMAX",
    "X264", "X265", "H264", "H265", "AVC", "HEVC", "AV1", "VP9", "VC1", "MPEG2",
    # Sources
    "WEB", "WEBRIP", "WEBDL", "BLURAY", "BDRIP", "BRRIP", "HDRIP", "HDTV", "HDTVRIP", "TVRIP", "DVDRIP", "REMUX",
    # Langues
    "FRENCH", "MULTI", "MULTIC", "VFF", "VFQ", "VF2", "VFB", "VOSTFR", "SUBFRENCH", "VOF", "VOQ", "VOB",
    "EN", "ENG",
    # Audio
    "DTS", "DTSHD", "DTSHDMA", "AC3", "DD", "DDP", "TRUEHD", "ATMOS", "AAC", "AD",
    # HDR / extras courants
    "HDR", "HDR10", "HDR10P", "DV", "HLG", "SDR", "NOTAG",
    # Qualificatifs de contenu
    "DOC", "CUSTOM",
    # Autres tags : jamais une team
    "576I", "480I", "DVD", "DVD5", "DVD9", "BDMV", "VHSRIP", "35MM", "MPEG", "FLAC", "OPUS",
    "VOSTCA", "SUBFORCED", "FASTSUB", "FANSUB", "EXTENDED", "THEATRICAL", "UNCUT", "UNRATED",
    "REMASTERED", "PROPER", "REPACK", "IMAX", "INTERNAL",
}
# Fin d'un tag à tiret : « WEB-DL » ne donne pas la team « DL »
_HYPHEN_TAG_END_RE = re.compile(
    r'(?<![A-Za-z0-9])(?:WEB-(?:DL|Rip)|(?:DVD|BD|BR|TV|HDTV|VHS)-Rip|Blu-Ray|DTS-(?:HD(?:[ .-]?MA)?|X|ES)|HE-AAC)$',
    re.IGNORECASE)
_NO_TEAM = frozenset({"notag", "nogrp", "noname"})
_TRACKER_TAG_RE = re.compile(
    r'\[\s*(?:www\.)?[\w-]+(?:\.[\w-]+)*\.(?:site|com|net|org|am|to|ws|io|lol|pw|cc|red)\s*\]',
    re.IGNORECASE)


def _is_team_suffix_candidate(suffix: str) -> bool:
    s = suffix.upper()
    # Tokens épisode/saison et autres suffixes techniques ne sont pas des teams.
    if re.fullmatch(r'S\d{1,2}E\d{1,4}', s):
        return False
    if re.fullmatch(r'S\d{1,2}', s):
        return False
    return s not in _NON_TEAM_SUFFIXES


# ══════════════════════════════════════════════════════════════════════════════
#  MOTS DU TITRE QUI RESSEMBLENT À DES TAGS
# ══════════════════════════════════════════════════════════════════════════════

_YEAR_RE = re.compile(r'\(?(?:19|20)\d{2}\)?')
# Jamais des mots d'un titre
_SURE_TAG_RE = re.compile(
    r'2160p|1080[pi]|720p|576[pi]|480[pi]|VHSRip|DVD[59]|BDMV|VOSTCA|FASTSUB|FANSUB|SUBFORCED|4K|UHD|4KLight|HDLight|mHD|BluRay|BDRip|WEBRip|WEBDL|HDRip|HDTV'
    r'|TVRip|DVDRip|REMUX|[xh]26[45]|HEVC|AVC|AV1|MULTiC?|VFF|VFQ|VF2|VFB|VFI|VOF|VOQ|VOSTFR'
    r'|SUBFRENCH|TRUEFRENCH|HDR(?:10P?)?|10bit|DTS|DDP?|AC3|TrueHD|AAC', re.IGNORECASE)
_PLATFORMS = frozenset("amzn nf dsnp hulu atvp pcok max hbo cr adn".split())
# Des mots qui sont aussi des tags
_WORD_TAGS = _PLATFORMS | frozenset(
    "french fr vf web dvd dual imax proper repack extended unrated uncut remastered restored internal "
    "limited theatrical custom doc hybrid dv mute subforced fastsub fansub complete final dc vl ad en "
    "eng hmax sdr hlg atmos netflix disney appletv paramount cut edition version extreme integrale "
    "saison season es sp it de pt br ru pl nl sv da fi hu cs tr ro sk hr bg el he th uk ar zh ja ko"
    .split())
_ARTICLES = frozenset("the a an le la les un une".split())
_SOURCE_WORDS = r'BluRay|Blu-Ray|BDRip|WEB-DL|WEBRip|WEB|HDTV|TVRip|DVDRip|DVD[59]?|VHSRip'
_BETWEEN = "|".join([_SURE_TAG_RE.pattern, *sorted(_PLATFORMS)])
_TWO_SOURCES_RE = re.compile(
    rf'(?<!\S)({_SOURCE_WORDS})((?: (?:{_BETWEEN}))*) ({_SOURCE_WORDS})(?!\S)', re.IGNORECASE)


def _support(source: str) -> str:
    """« BluRay » et « BDRip » : un seul support, comme « WEB » et « WEBRip »."""
    s = source.lower()
    return "blu" if s[0] == "b" else "tv" if "tv" in s else s[:3]


# Une source ou une langue écrite une seconde fois après l'année désigne le tag
_FAMILIES = (re.compile(r'WEB(?:Rip|DL)?|DVD(?:Rip)?|BluRay|HDTV', re.IGNORECASE),
             re.compile(r'FRENCH|TRUEFRENCH|MULTi|VF\w*|VO\w*', re.IGNORECASE))


def _is_tag_like(word: str) -> bool:
    return bool(_SURE_TAG_RE.fullmatch(word) or word.lower() in _WORD_TAGS)


def _protect_title(name: str, tmdb_title: Optional[str] = None) -> tuple[str, list[str]]:
    """Masque les mots qui sont sûrement du titre, pour qu'aucune étape ne les prenne.

    Sans preuve, rien n'est masqué. Retourne aussi les mots masqués ; « QyQ » marque la fin
    de l'année, pour ranger derrière elle les mots inconnus qui la suivent.
    """
    parts = re.split(r'([\s-]+)', name)
    words = parts[::2]
    bare = [w.strip('()') for w in words]

    def mark(i: int) -> bool:
        if re.fullmatch(r'S\d{1,2}(?:E\d{1,4})*|INTEGRALE', bare[i], re.IGNORECASE):
            return True
        m = re.fullmatch(r'(?:saisons?|seasons?)(\d*)', bare[i], re.IGNORECASE)
        if not m or not (m[1] or bare[i + 1:i + 2] and bare[i + 1].isdigit()):
            return False
        after = bare[i + (1 if m[1] else 2):]
        # « La Saison 2 des Amours 2012 » est un titre
        return not (i and bare[i - 1].lower() in _ARTICLES and after and not _is_tag_like(after[0])
                    and any(map(_YEAR_RE.fullmatch, after)))

    end = next((i for i in range(len(words))
                if mark(i) or (i and _SURE_TAG_RE.fullmatch(bare[i]))), len(words))
    marked = end < len(words) and mark(end)
    years = [i for i in range(1, end) if _YEAR_RE.fullmatch(words[i])]
    # « 2005-2010 » est une période, pas un titre suivi d'une année
    if any(_YEAR_RE.fullmatch(words[i - 1]) and '-' in parts[2 * i - 1] for i in years):
        years = []
    year = ([i for i in years if words[i].startswith('(')] or years or [None])[-1]
    end = end if year is None else year

    wanted = _title_key(tmdb_title) if tmdb_title else []
    plain = [_unaccent(w).lower() for w in bare]

    def in_tmdb(i: int) -> bool:
        """Le titre TMDB contient ce mot au même endroit : même début, ou même voisin
        (« Francais.FRENCH » n'est pas « The French Lieutenant's Woman »)."""
        return any((not i and not k) or (i and k and plain[i - 1] == wanted[k - 1])
                   or (i + 1 < end and plain[i + 1] in wanted[k + 1:k + 2])
                   for k, w in enumerate(wanted) if w == plain[i])

    shout = not any(c.islower() for c in ''.join(words[:end]))   # titre tout en majuscules
    kept: list[str] = []
    depth = 0
    for i in range(end):
        word = words[i]
        low = word.lower()
        inside = depth > 0 or word.count('(') != word.count(')')
        depth += word.count('(') - word.count(')')
        if inside:      # une parenthèse de plusieurs mots est retirée d'un bloc
            continue
        if (year is None and low == "french" and (not i or word != "FRENCH")
                and re.fullmatch(r'VF[FQ2B]', (bare + [""])[i + 1], re.IGNORECASE)):
            proven = True   # « La.French.VFF » : le doublage est déjà écrit
        elif wanted:    # TMDB dit quels mots sont dans le titre
            proven = (in_tmdb(i) and (_is_tag_like(word) or bool(_YEAR_RE.fullmatch(word)))
                      and sum(k.lower() == low for k in kept) < wanted.count(low))
        elif _YEAR_RE.fullmatch(word):
            proven = year is not None or (not i and bool(bare[1:]) and (end == 1 or _is_tag_like(bare[1])))
        elif not i and re.fullmatch(r'\d(\.\d)?|1[0-8]\d\d', word):
            proven = year is not None or end == 1     # « 2.0 », « 1899 » : sinon titre vide
        elif year is None and not marked:
            proven = False
        elif low in _WORD_TAGS or _RE_TAGS_SPLIT.search(word) and not _SURE_TAG_RE.search(word):
            last = i + 1 == end
            article = i > 0 and bare[i - 1].lower() in _ARTICLES
            again = any(f.fullmatch(word) and any(map(f.fullmatch, bare[end + 1:])) for f in _FAMILIES)
            elsewhere = any(map(_FAMILIES[1].fullmatch, bare[:i] + bare[i + 1:]))
            if i and not article and _FAMILIES[1].fullmatch(word) and not elsewhere:
                proven = False      # seule langue écrite : « Film.French.Dolby.Vision.2021 »
            elif not i or word.istitle():
                proven = (article or (not last and not _is_tag_like(bare[i + 1]))
                          or (last and (not i or low in _PLATFORMS or again
                                        or low in ("web", "dvd")
                                        and not any(map(_is_tag_like, bare[1:i])))))
            else:
                proven = shout and again and (article or last)
        else:
            proven = False
        if proven:
            parts[2 * i] = f'Qx{len(kept)}xQ'
            kept.append(word)
    # « The.Web », « Le.DVD.Perdu » dans le titre d'un épisode ou d'un film sans année
    for i in range(1, len(words)):
        after = (bare + [""])[i + 1]
        if (parts[2 * i] == words[i] and bare[i - 1].lower() in _ARTICLES
                and (words[i] == "Web" or words[i].upper() == "DVD" and after and not _is_tag_like(after)
                     and not after.isdigit())):
            parts[2 * i] = f'Qx{len(kept)}xQ'
            kept.append(words[i])
    if year is not None:
        parts[2 * year] += ' QyQ'
    return ''.join(parts), kept


def _restore_title(text: str, kept: list[str]) -> str:
    return re.sub(r'Qx(\d+)xQ', lambda m: kept[int(m[1])], text)


_GLUED = r'(?= (?:WEB|WEBRip|HDTV)(?!\S))'   # collé à la source
_NOT_NAMED = r'(?! (?i:Collection|Edition|Cut)(?!\S))'   # « Criterion.Edition » reste tel quel
# Tags qui peuvent aussi être des mots : (motif, champ, écriture ; None = telle qu'écrite)
_LATE_TAGS = [(re.compile(rf'(?<!\S)(?:{pattern})(?!\S)'), field, value) for pattern, field, value in (
    (r'(?i:DOCU|DOCUMENTARY)', "rename", "DOC"),
    (r'(?i:DoVi)', "rename", "DV"),
    (r'(?i:Hybrid)', "drop", None),
    (r'(?i:AMZ|AMAZN)' + _GLUED, "rename", "AMZN"),
    (r'(?i:ATV)' + _GLUED, "platform", "ATVP"),
    (r'(?i:Disney)' + _GLUED, "platform", "DSNP"),
    (r'iT' + _GLUED, "platform", "iT"),
    (r'(?i:MUBI)', "platform", "MUBI"),
    (r'(?i:PMTP)', "platform", "PMTP"),
    (r'(?i:TF1P)', "platform", "TF1P"),
    (r'(?i:M6P)', "platform", "M6P"),
    (r'(?i:CNLP|CNPL)', "platform", "CNLP"),
    (r'(?i:T[EËë]NK)', "platform", "TENK"),
    (r'(?i:TV5M)', "platform", "TV5M"),
    (r'(?i:TV5MP|TV5P)', "platform", "TV5MP"),
    (r'(?i:FTV|FRTV)', "platform", "FTV"),
    (r'(?i:TEVA)', "platform", "TEVA"),
    (r'(?i:BCORE)', "platform", "BCORE"),
    (r'(?i:DiRFiX)', "fix", "DiRFiX"),
    (r'\d{1,3}(?i:st|nd|rd|th) (?i:Anniversary(?: Edition)?)', "edition", None),
    (r'(?i:Directors Version)' + _NOT_NAMED, "edition", None),
    (r'(?i:Directors Cut)' + _NOT_NAMED, "edition", "DIRECTORS.CUT"),
    (r'(?i:Criterion)' + _NOT_NAMED, "edition", "CRiTERiON"),
    (r'COLOR' + _NOT_NAMED, "edition", "COLOR"),
    (r'BW' + _NOT_NAMED, "edition", "BW"),
    (r'(?i:35mm)', "source", "35mm"),
    (r'(?i:BDMV)', "disc", "BDMV"),
    (r'ISO', "disc", "ISO"),
    (r'(?i:FASTSUB)', "subs", "FASTSUB"),
    (r'(?i:FANSUB)', "subs", "FANSUB"),
    (r'MUTE|MUET', "lang", "MUTE"),
    (r'(?i:SUBFORCED)', "lang", "SUBFORCED"),
)]


def _take_late_tags(name: str) -> tuple[str, dict[str, list[str]]]:
    """Retire les tags ambigus placés parmi les tags : après l'année, ou après un tag sûr.

    Après SxxEyy vient le titre de l'épisode : un mot n'y est un tag que si tous ses voisins,
    jusqu'aux tags sûrs qui l'entourent, sont des tags, et si son écriture ou sa place le prouve.
    """
    found: list[tuple[str, str]] = []

    def is_tag(word: str) -> bool:
        return (word.startswith('QzQ') or _is_tag_like(word)
                or any(pattern.fullmatch(word) for pattern, _, _ in _LATE_TAGS))

    def among_tags(m: re.Match, field: str, value: Optional[str]) -> bool:
        words = name.split()
        i = len(name[:m.start()].split())
        sure = [k for k, w in enumerate(words) if k and _SURE_TAG_RE.fullmatch(w)]
        mark = next((k for k, w in enumerate(words)
                     if re.fullmatch(r'S\d{1,2}(?:E\d{1,4})*|INTEGRALE', w, re.IGNORECASE)), None)
        if mark is None:
            return 'QyQ' in words[:i] or any(k < i for k in sure)
        before = [k for k in sure if mark < k < i]
        start = before[-1] if before else mark
        end = next((k for k in sure if k >= i + len(m[0].split())), len(words))
        if i <= mark or not all(map(is_tag, words[start + 1:i] + words[i + len(m[0].split()):end])):
            return False
        if before or field in ("fix", "subs", "drop"):
            return True
        glued = bool(re.match(_GLUED, name[m.end():]))
        return field != "disc" and (glued or m[0].isupper() or m[0] == value)

    # Un « MUTE » à côté d'une langue écrite la contredit : il reste où il est
    spoken = any(re.search(rf'(?<!\S)(?:{p})(?!\S)', name, re.IGNORECASE) for p in _LANG_PATTERNS)

    for pattern, field, value in _LATE_TAGS:
        if value == "MUTE" and spoken:
            continue
        for m in reversed(list(pattern.finditer(name))):
            if not among_tags(m, field, value):
                continue
            written = value or m[0].replace(' ', '.')
            if field != "rename":
                found.append((field, written))
                written = f'QzQ{len(found) - 1}'     # compte comme un tag pour le suivant
            name = name[:m.start()] + written + name[m.end():]
    late: dict[str, list[str]] = {}
    for number in re.findall(r'QzQ(\d+)', name):     # dans l'ordre du nom
        field, written = found[int(number)]
        late.setdefault(field, []).append(written)
    return _ws(re.sub(r'QzQ\d+', ' ', name)), late


def _join_lang_pairs(name: str) -> str:
    """« DUAL VFF », « VO VFF » → DUAL.VFF ; « FRENCH VFF » → VFF.

    Ces mots peuvent être du titre : jamais le premier, et écrits en majuscules ou placés
    après l'année (collés à elle pour DUAL et VO, ou après un tag sûr pour FRENCH). Après un
    article (« The Dual », « La French »), ce sont des mots du titre.
    """
    def is_title(before: list[str]) -> bool:
        return not before or before[-1].lower() in _ARTICLES

    def dual(m: re.Match) -> str:
        before = name[:m.start()].split()
        return f'DUAL.{m[2].upper()}' if not is_title(before) and (m[1].isupper() or before[-1] == 'QyQ') else m[0]

    def french(m: re.Match) -> str:
        before = name[:m.start()].split()
        after_tags = 'QyQ' in before or any(map(_SURE_TAG_RE.fullmatch, before[1:]))
        return '' if not is_title(before) and (m[1].isupper() or after_tags) else m[0]

    name = re.sub(r'(?<!\S)(DUAL(?= (?:VFF|VFQ|VF2|VFB|VOF|VOQ|VOB)(?!\S))|VO(?= (?:VFF|VFQ|VFB)(?!\S))) (\w+)',
                  dual, name, flags=re.IGNORECASE)
    return _ws(re.sub(r'(?<!\S)(FRENCH) (?=(?:VFF|VFQ|VF2|VFB)(?!\S))', french, name, flags=re.IGNORECASE))


# ══════════════════════════════════════════════════════════════════════════════
#  NOMS À CONFIRMER
# ══════════════════════════════════════════════════════════════════════════════

_VFF_RE = re.compile(r'(?<![A-Za-z0-9])VFF(?![A-Za-z0-9])', re.IGNORECASE)
# VFF écrit dans un nom (TRUEFRENCH, FRENCH, VF, FR et MULTi ne prouvent rien)
_WRITTEN_VFF_RE = re.compile(r'(?<![A-Za-z0-9])(?:VFF|VFI|VF2)(?![A-Za-z0-9])', re.IGNORECASE)
# Plusieurs épisodes ou saisons : « S01E01E02 », « S01E01-S01E02 », « S01E01&E02 », « S01-S03 », « 1x01-02 ».
# La fenêtre (dashboard-jobs.js) utilise la même expression.
_MULTI_RE = re.compile(
    r'(?<![A-Za-z0-9])(?:'
    r'S\d{1,2}[ ._]?E\d{1,4}(?:(?:[ ._]?(?:(?:[-&+~,]|a|à|et|to)[ ._]?)?(?:S\d{1,2}[ ._]?)?E|[-&+~,])\d{1,4})+'
    r'|S\d{1,2}(?:(?:[ ._]?(?:[-&+~,]|a|à|et|to)[ ._]?|[ ._])S\d{1,2}|-\d{1,2})+'
    r'|\d{1,2}x\d{2,3}(?:-(?:\d{1,2}x)?\d{2,3})+'
    r'|E\d{1,4}(?:[-&+~]E?\d{1,4}|[ ._]E\d{1,4})+'
    r')(?![A-Za-z0-9])', re.IGNORECASE)
_WRITTEN_SEASON_RE = re.compile(
    r'(?<![A-Za-z0-9])(?:S\d{1,2}(?:[ ._]?E\d+)*|\d{1,2}x\d{2,3}|(?:saisons?|seasons?)[ ._-]*\d+|INTEGRALE)'
    r'(?![A-Za-z0-9])', re.IGNORECASE)
_A_YEAR_RE = re.compile(r'(?<!\d)(?:19|20)\d\d(?!\d)')
# « E05 », « EP05 », « Episode 5 », « - 028 » : un numéro d'épisode, où qu'il soit
_MARKED_NUMBER_RE = re.compile(
    r'(?:(?<![A-Za-z0-9])(?P<mark>(?:E|EP|Episode[ ._-]?)\d{1,4})|[ ._]-[ ._]+(?P<dash>\d{1,4}))(?:v\d)?(?![A-Za-z0-9])',
    re.IGNORECASE)
# Après eux, un nombre est technique (« DTS 640 »), plus un numéro
_END_OF_TITLE = frozenset({"french", "web", "dvd", "vf", "multi"})
CONFIRMABLES = ("doublage", "film_ou_episode")
A_LA_MAIN_CODES = ("plusieurs", "numero")


def _several(name: str) -> "re.Match | None":
    """Plusieurs épisodes ou saisons écrits ; une intégrale a sa règle (saison 0, épisode 0)."""
    if re.search(r'(?<![A-Za-z0-9])INTEGRALE(?![A-Za-z0-9])', unaccent_integrale(name), re.IGNORECASE):
        return None
    return _MULTI_RE.search(name)


def _bare_number(name: str) -> tuple[str, bool]:
    """(numéro, suivi d'un titre) d'un nombre qui peut être un épisode, dans un nom
    sans saison ni année (« Naruto.28 », « Ocean's.11 ») ; ("", False) sinon.
    """
    stem = re.sub(r'\.(mkv|mp4|avi|ts|m2ts|iso)$', '', name, flags=re.IGNORECASE)
    if _WRITTEN_SEASON_RE.search(_unaccent(stem)) or _A_YEAR_RE.search(stem) or _several(stem):
        return "", False
    stem = re.sub(r'-(?!\d+$)[A-Za-z0-9@_]+$', '', stem)         # la team

    def after(rest: str) -> bool:
        words = [w for w in re.split(r'[\s._()\[\]-]+', rest) if w]
        return bool(words) and not _is_tag_like(words[0])

    marked = _MARKED_NUMBER_RE.search(stem)
    if marked:
        return marked["mark"] or marked["dash"], after(stem[marked.end():])
    words = [w for w in re.split(r'[\s._()\[\]-]+', stem) if w]
    for i, word in enumerate(words):
        if _SURE_TAG_RE.fullmatch(word) or word.lower() in _END_OF_TITLE:
            break
        following = words[i + 1:i + 2]
        if (i and re.fullmatch(r'\d{2,4}(?:v\d)?', word, re.IGNORECASE)
                and word not in ("480", "576", "720", "1080", "2160")
                and words[i - 1].upper() not in ("H", "X", "HDR")
                and (word[0] == "0" or not following or _is_tag_like(following[0]))):
            return word, bool(following) and not _is_tag_like(following[0])
    return "", False


def numbering_doubt(name: str) -> bool:
    """Plusieurs épisodes ou saisons, ou nombre sans saison : aucun numéro n'est calculé."""
    return bool(_several(name) or _bare_number(name)[0])


def written_numbering(name: str) -> Optional[tuple[int, Optional[int]]]:
    """(saison, épisode) du seul SxxEyy écrit, ou (saison, None) du seul Sxx ; sinon None."""
    marks = re.findall(r'(?<![A-Za-z0-9])S(\d{1,2})(?:E(\d{1,4}))?(?![A-Za-z0-9])', name, re.IGNORECASE)
    if _MULTI_RE.search(name) or len(marks) != 1:
        return None
    season, episode = marks[0]
    return int(season), int(episode) if episode else None


def _may_be_film(source: str, number: str) -> bool:
    """Un nombre de 3 chiffres au plus peut être du titre (« Room.237 », que guessit lit S2E37)."""
    if len(re.search(r'\d+', number)[0]) <= 3:
        return True
    from common.title import Guessit
    from common.utility import ManageTitles

    return Guessit(ManageTitles.clean_text(source)).guessit_season is None


def _numbering(upload_name: str, source: str, chosen: bool) -> tuple[str, str]:
    """(catégorie imposée « tv » ou « movie » ou "", doute de numérotation ou "")."""
    several = _several(source)
    number = "" if several else _bare_number(source)[0]
    if not (several or number):
        return "", ""
    written = written_numbering(upload_name)
    # Plusieurs épisodes : seul un nom choisi tranche ; sinon le SxxEyy affiché fait foi
    if written and (chosen or (not several and written[1] is not None)):
        return "tv", ""
    if several:
        return "", "plusieurs"
    if not _may_be_film(source, number):
        return "", "numero"
    if chosen and _A_YEAR_RE.search(upload_name):
        return "movie", ""
    return "movie", "film_ou_episode"


def numbering_category(upload_name: str, path: str, chosen: bool = False) -> str:
    """Catégorie que la numérotation impose à l'outil ; "" s'il garde la sienne."""
    return _numbering(upload_name, os.path.basename(os.path.abspath(path)) if path else "", chosen)[0]


def _proof_mediainfo(path: str) -> str:
    """MediaInfo qui sert de preuve : le fichier, ou la première vidéo du dossier hors annexes."""
    try:
        from common.mediainfo import MediaFile
        from common.utility import ManageTitles

        if os.path.isdir(path):
            videos = sorted(os.path.relpath(os.path.join(root, f), path)
                            for root, _, files in os.walk(path) for f in files if ManageTitles.filter_ext(f))
            main = [v for v in videos if not any(map(ManageTitles.is_aux_dir, v.split(os.sep)[:-1]))]
            path = os.path.join(path, (main or videos)[0])
        return (MediaFile(path).info or "") if os.path.isfile(path) else ""
    except Exception:
        return ""       # pas de MediaInfo : rien n'est prouvé


def release_doubts(upload_name: str, path: str, fiche_film: bool = False, chosen: bool = False) -> list[str]:
    """Ce qui empêche d'envoyer *path* sous *upload_name* : la CLI et la fenêtre rendent ces codes.

    « doublage » (VFF écrit sans preuve) et « film_ou_episode » se confirment ; « plusieurs »
    et « numero » non : sans nom corrigé, la release est à envoyer à la main.
    *fiche_film* : TMDB connaît ce film. *chosen* : nom saisi ou validé par l'utilisateur.
    """
    path = os.path.abspath(path) if path else ""
    source = os.path.basename(path)
    doubts = []
    if (_VFF_RE.search(upload_name)
            and not any(map(_WRITTEN_VFF_RE.search, (source, os.path.basename(os.path.dirname(path)))))
            and _get_lang_from_mediainfo(_proof_mediainfo(path) if path else "") not in ("VFF", "VF2")):
        doubts.append("doublage")
    code = _numbering(upload_name, source, chosen)[1]
    if code:
        doubts.append(code if code != "film_ou_episode" or fiche_film else "numero")
    return doubts


# ══════════════════════════════════════════════════════════════════════════════
#  SAISONS ET DOSSIER DE SÉRIE
# ══════════════════════════════════════════════════════════════════════════════

# Marque de saison écrite : « S01 », « Saison 1 », « Season.1 » (jamais un nombre du titre)
_SEASON_MARK = r'(?<![A-Za-z0-9])(?:S|(?:Saisons?|Seasons?)[\s._-]*)\d{1,2}(?![A-Za-z0-9])'
# Dans le doute, une plage ou une liste : un nombre suit la marque, séparé par des signes ou
# par un ou deux mots courts (« S01-08 », « S01.02 », « Saison 1 au 5 », « Saison 1 à la 5 »)
_SEASON_RANGE = _SEASON_MARK + r'(?:[^A-Za-z0-9]+[A-Za-z]{1,3}){0,2}[^A-Za-z0-9]+\d{1,2}(?![A-Za-z0-9])'
# Dossier de saison sans titre devant : « Saison 1 », « S01.FRENCH… »
_SEASON_FOLDER_RE = re.compile(r'(?:saison|season|s)[\s._-]*\d{1,2}(?![A-Za-z0-9])', re.IGNORECASE)
_FOLDER_ID_RE = re.compile(r'\{[^}]*\}|\[[^\]]*\]')
# Mots de rangement : une année ou un identifiant ne suffit pas (« Séries (2024) »)
_STORAGE_WORDS = frozenset("series serie films film movies movie tv animes".split())


def _unaccent(text: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFD', text) if unicodedata.category(c) != 'Mn')


def single_season(name: str) -> Optional[int]:
    """Numéro de la seule saison écrite dans *name*, None sinon (aucune, plage, liste, SxxEyy).

    Partagée par la CLI, le scan et les doublons (web/core/saisons.py).
    """
    plain = _unaccent(name)
    marks = re.findall(_SEASON_MARK, plain, re.IGNORECASE)
    if (len(marks) != 1 or re.search(_SEASON_RANGE, plain, re.IGNORECASE)
            or re.search(r'(?<![A-Za-z0-9])S\d{1,2}[\s._-]*E\d', plain, re.IGNORECASE)):
        return None
    return int(re.search(r'\d+$', marks[0]).group())


def _title_key(name: str) -> list[str]:
    """Mots d'un titre, pour comparer : sans accents, identifiants ni année finale."""
    words = re.findall(r'[a-z0-9]+', _unaccent(_FOLDER_ID_RE.sub('', name)).lower().replace("'", ""))
    if len(words) > 1 and re.fullmatch(r'(?:19|20)\d{2}', words[-1]):
        words.pop()
    return words


def _videos_agree(season_dir: str, folder: str) -> bool:
    """True si les vidéos « Titre.SxxEyy » de la saison portent le titre *folder*."""
    from common.utility import ManageTitles

    titles = []
    for _, dirs, files in os.walk(season_dir):
        dirs[:] = [d for d in dirs if not ManageTitles.is_aux_dir(d)]
        for file in filter(ManageTitles.filter_ext, files):
            m = re.match(r'(.*?)(?<![A-Za-z0-9])S\d{1,2}[\s._]*E\d', file, re.IGNORECASE)
            if m and _title_key(m.group(1)):
                titles.append(_title_key(m.group(1)))
    return bool(titles) and all(t == _title_key(folder) for t in titles)


def series_folder_name(season_dir: str, excluded: tuple | list = ()) -> Optional[str]:
    """Nom du dossier de série qui contient *season_dir*, ou None au moindre doute.

    *excluded* : dossiers source, qui ne sont jamais des dossiers de série.
    """
    from common.utility import ManageTitles

    path = os.path.abspath(season_dir)
    parent = os.path.dirname(path)
    folder = os.path.basename(parent)
    if not _SEASON_FOLDER_RE.match(os.path.basename(path)):
        return None
    if os.path.realpath(parent) in {os.path.realpath(e) for e in excluded if e}:
        return None
    title, year = _title_from_series_folder(folder)
    if not title or re.fullmatch(r'(?:19|20)\d{2}', title):
        return None
    # Une preuve : les vidéos portent ce titre, ou le dossier a « (année) » ou un identifiant
    marked = (re.search(r'\((?:19|20)\d{2}\)|[{\[]\s*(?:tmdb|tvdb)', folder, re.IGNORECASE)
              and not _STORAGE_WORDS.intersection(_title_key(folder)))
    technical = re.search(
        rf'(?<![a-z0-9])(?:{_TAGS}|saisons?|seasons?|s\d{{1,2}}|integrale)(?![a-z0-9])',
        _unaccent(_FOLDER_ID_RE.sub('', folder)), re.IGNORECASE,
    )
    if not (_videos_agree(path, folder) or (marked and not technical)):
        return None
    try:
        # Un dossier de série ne contient que des saisons et des annexes
        for entry in os.scandir(parent):
            if entry.name.startswith(('.', '@')):
                continue
            if entry.is_dir():
                if not (_SEASON_FOLDER_RE.match(entry.name) or ManageTitles.is_aux_dir(entry.name)
                        or re.fullmatch(r'specials?|sp[eé]ciaux', entry.name, re.IGNORECASE)):
                    return None
            elif ManageTitles.filter_ext(entry.name):
                return None
    except OSError:
        return None
    return folder


def _title_from_series_folder(folder: str, francais: bool = False) -> tuple[str, str]:
    """(titre, année) tirés du nom d'un dossier de série."""
    name = _FOLDER_ID_RE.sub('', folder)
    name = _ws(name.replace('.', ' ').replace('_', ' '))
    year = ""
    m = re.search(r'\s\(?((?:19|20)\d{2})\)?$', name.strip())
    name = name.strip()
    if m:
        year, name = m.group(1), name[:m.start()]
    return _clean_title(_et_francais(name) if francais else name), year


# ══════════════════════════════════════════════════════════════════════════════
#  HELPERS HAUT NIVEAU
# ══════════════════════════════════════════════════════════════════════════════

def _apply_lang(
    name: str,
    mi: Optional[str],
    original: str,
    is_silent: bool,
) -> tuple[str, str]:
    """Steps 8a-9c : normalise MULTi, extrait la langue depuis le nom puis MediaInfo."""
    # 8a. Normalisation casse MULTi
    name = re.sub(r'\b[Mm][Uu][Ll][Tt][Ii][Cc]?\b', 'MULTi', name)

    # 8b. Compound "MULTi VFF" → "MULTi.VFF" etc.
    name = re.sub(r'MULTi\s+FRENCH',                        'MULTi.VFF', name, flags=re.IGNORECASE)
    name = re.sub(r'MULTi\s+VFF-[A-Za-z]+(?:-[A-Za-z]+)*', 'MULTi.VFF', name)
    name = re.sub(r'MULTi\s+VFQ-[A-Za-z]+(?:-[A-Za-z]+)*', 'MULTi.VFQ', name)
    name = re.sub(r'MULTi\s+VF2-[A-Za-z]+(?:-[A-Za-z]+)*', 'MULTi.VF2', name)
    name = re.sub(r'MULTi\s+VFB-[A-Za-z]+(?:-[A-Za-z]+)*', 'MULTi.VFB', name)
    name = re.sub(r'MULTi\s+(VFF|VFQ|VF2|VFB|VOF|VOQ|VOB)(?!\S)',
                  lambda m: f'MULTi.{m[1].upper()}', name, flags=re.IGNORECASE)

    # 9. Langue
    lang = ""
    lang_compound = False
    name, lang_french_en = _extract_french_en_lang(name)
    if lang_french_en:
        lang = lang_french_en
        # VFF.VO → MULTi.VFF si des sous-titres français sont présents dans le MediaInfo.
        # VFF.VO ne s'applique qu'en l'absence de ST français.
        if lang == "VFF.VO" and mi and _get_subfr_from_mediainfo(mi) == "yes":
            lang = "MULTi.VFF"
    for p in _LANG_PATTERNS:
        if lang:
            break
        m = re.search(r'(?:^|\s)(' + p + r')(?:\s|$)', name, re.IGNORECASE)
        if m:
            matched = m.group(1)
            lang = _normalize_lang(matched)
            name = _remove_token(name, matched)
            if '-' in matched:
                lang_compound = True
            break

    # 9b. VFF-ENG composé : MULTi.VFF seulement si ST français présents
    if lang == "MULTi.VFF" and lang_compound and mi:
        subfr = _get_subfr_from_mediainfo(mi)
        if subfr == "no":
            orig_upper = original.upper().replace('.', ' ')
            mo = re.search(r'VFF-[A-Z]+(?:-[A-Z]+)*', orig_upper)
            lang = mo.group(0) if mo else "VFF"

    # 9b3. SUBFRENCH mais ST français sans audio français → VOSTFR
    lang = _promote_subfrench_to_vostfr(lang, mi)

    # 9c. Fallback mediainfo : lang vide ou MULTi plain
    if (not lang or lang == "MULTi") and (is_silent or (mi and _is_silent_from_mediainfo(mi))):
        lang = "MUTE"
    elif (not lang or lang == "MULTi") and mi:
        mi_lang = _get_lang_from_mediainfo(mi)
        lang = f"MULTi.{mi_lang}" if mi_lang else "MULTi.VFF"
    elif lang == "MULTi":
        # Aucun MediaInfo disponible : convention française par défaut
        lang = "MULTi.VFF"

    # 9d. Codes langue secondaires → MULTi
    # Si la langue est un mono-français (VFF, VFQ…) et qu'un code langue non-français
    # standalone est trouvé dans le nom (ex : SP, IT, DE…), on passe à MULTi.VFF.
    if lang in _FRENCH_MONO_LANGS:
        sm = _SECONDARY_LANG_RE.search(name)
        if sm:
            lang = f"MULTi.{lang}"
            # Retire tous les codes secondaires du nom pour qu'ils n'atterrissent pas dans le titre.
            name = _SECONDARY_LANG_RE.sub(' ', name)
            name = _ws(name)

    # 9e. Nettoyage des tokens EN/ENG résiduels (ex: VOSTFR EN → VOSTFR)
    # Case-sensitive : ne jamais supprimer "en" minuscule (préposition française).
    if lang:
        name = _ws(re.sub(r'(?:^|\s)ENG(?:\s|$)', ' ', name))
        name = _ws(re.sub(r'(?:^|\s)EN(?:\s|$)',  ' ', name))

    return name, lang


# ══════════════════════════════════════════════════════════════════════════════
#  EXTRACTION DOSSIER PARENT
# ══════════════════════════════════════════════════════════════════════════════

_RESOLUTIONS = ("2160p", "4K", "1080p", "1080i", "720p", "576p", "576i", "480p", "480i")


def _extract_parent_metadata(parent_name: str) -> dict:
    """
    Extrait depuis un nom de dossier parent les tokens manquants :
    team, lang, audio, res, source, hdr, codec.
    Utilisé comme fallback quand le fichier épisode ne contient pas toutes les infos.
    """
    name = parent_name
    result: dict = {}

    # Extension éventuelle (dossier sans extension normalement)
    name = re.sub(r'\.(mkv|mp4|avi|ts|m2ts|iso)$', '', name, flags=re.IGNORECASE)

    # Team (dernier tiret)
    m = re.search(r'-([A-Za-z0-9@_]+)$', name)
    if m and _is_team_suffix_candidate(m.group(1)):
        result['team'] = m.group(1)
        name = name[:m.start()]

    # Séparateurs → espaces
    name = name.replace('.', ' ').replace('_', ' ')
    name = re.sub(r'\s+-\s+', ' ', name)
    name = _ws(name)

    # Recoller les tokens de canaux audio fragmentés (5 1 → 5.1, etc.)
    name = re.sub(r'(?<!\d)(7) (1)(?!\d)', '7.1', name)
    name = re.sub(r'(?<!\d)(5) (1)(?!\d)', '5.1', name)
    name = re.sub(r'(?<!\d)(2) (0)(?!\d)', '2.0', name)

    # Pré-normalisation (aliases symboliques)
    name = re.sub(r'HDR10\+',                               'HDR10P',   name, flags=re.IGNORECASE)
    name = re.sub(r'(?<!\w)WEB-DL(?!\w)',                  'WEB',      name, flags=re.IGNORECASE)
    name = re.sub(r'(?<!\w)WEBDL(?!\w)',                    'WEB',      name, flags=re.IGNORECASE)
    name = re.sub(r'E-?AC-?3',                              'DDP',      name, flags=re.IGNORECASE)
    name = re.sub(r'DD\+',                                  'DDP',      name, flags=re.IGNORECASE)
    name = re.sub(r'TRUE[\s._-]*HD',                        'TrueHD',   name, flags=re.IGNORECASE)
    name = re.sub(r'DTS[\s_-]*HD[\s_-]*MA',                'DTS-HDMA', name, flags=re.IGNORECASE)
    name = re.sub(r'TRUEFRENCH',                            'VFF',      name, flags=re.IGNORECASE)
    name = re.sub(r'(?<!\w)VFI(?!\w)',                      'VFF',      name, flags=re.IGNORECASE)
    name = re.sub(r'MULTi-(VFF|VFQ|VF2|VFB)',
                  lambda mo: f'MULTi.{mo.group(1).upper()}', name, flags=re.IGNORECASE)
    # MULTi + lang séparés par espace (après dots→espaces) → MULTi.LANG
    name = re.sub(r'MULTi\s+FRENCH',       'MULTi.VFF',    name, flags=re.IGNORECASE)
    name = re.sub(r'MULTi\s+(VFF)(\s|$)',  r'MULTi.VFF\2', name)
    name = re.sub(r'MULTi\s+(VFQ)(\s|$)',  r'MULTi.VFQ\2', name)
    name = re.sub(r'MULTi\s+(VF2)(\s|$)',  r'MULTi.VF2\2', name)
    name = re.sub(r'MULTi\s+(VFB)(\s|$)',  r'MULTi.VFB\2', name)
    name = re.sub(r'MULTi\s+(VOF|VOQ|VOB)(?!\S)', r'MULTi.\1', name)
    name = re.sub(r'(?<!\w)VOSTCA(?!\w)', 'VOSTFR', name, flags=re.IGNORECASE)
    name = _join_lang_pairs(name)
    name = re.sub(
        r'(?i)(BluRay|BDRip|WEBRip|WEB|HDTV|HDRip|TVRip|DVDRip)-(2160p|1080p|1080i|720p|576p|480p)',
        r'\1 \2', name,
    )

    # Séparation des tokens collés
    prev = None
    while name != prev:
        prev = name
        name = _RE_TAGS_SPLIT.sub(r'\1 \2', name)
    name = _protect_title(_ws(name))[0]   # un mot d'un titre n'est pas un tag

    # Bit depth — capturer 10bit avant de retirer
    if re.search(r'(?:^|\s)10[- ]?bits?(?:\s|$)', name, re.IGNORECASE):
        result['bit_depth'] = '10bit'
    name = re.sub(r'(?:^|\s)10[- ]?bits?(?:\s|$)', ' ', name, flags=re.IGNORECASE)
    name = re.sub(r'(?:^|\s)(?:8|12)[- ]?bits?(?:\s|$)', ' ', name, flags=re.IGNORECASE)
    name = _ws(name)

    # CUSTOM — capturer avant extras
    if re.search(r'(?:^|\s)CUSTOM(?:\s|$)', name, re.IGNORECASE):
        result['custom'] = 'CUSTOM'
    name = _remove_token(name, 'CUSTOM')

    # Saison / épisode (retirer, inutiles pour le titre)
    name = re.sub(r'(?:^|\s)S\d{1,2}E\d{1,4}(?:\s|$)', ' ', name, flags=re.IGNORECASE)
    name = re.sub(r'(?:^|\s)S\d{1,2}(?:\s|$)', ' ', name, flags=re.IGNORECASE)
    name = _ws(name)

    # Année (retirer)
    name = re.sub(r'(?:^|\s)[12][0-9]{3}(?:\s|$)', ' ', name)
    name = _ws(name)

    # Extras (retirer)
    for kw in _EXTRAS_MAP:
        name = re.sub(rf'(?:^|\s){kw}(?:\s|$)', ' ', name, flags=re.IGNORECASE)
    name = _ws(name)

    # Langue
    name, lang_fe = _extract_french_en_lang(name)
    if lang_fe:
        result['lang'] = lang_fe
    else:
        for p in _LANG_PATTERNS:
            m = re.search(r'(?:^|\s)(' + p + r')(?:\s|$)', name, re.IGNORECASE)
            if m:
                result['lang'] = _normalize_lang(m.group(1))
                name = _remove_token(name, m.group(1))
                break
    name = _remove_token(name, "ENG")
    name = _remove_token(name, "EN")

    # HDR
    hdr_parts = []
    for h in ("HDR10P", "HDR10", "SDR", "DV", "HLG", "PQ10", "HDR"):
        if re.search(rf'(?:^|\s){re.escape(h)}(?:\s|$)', name, re.IGNORECASE):
            hdr_parts.append(h)
            name = _remove_token(name, h)
    if hdr_parts:
        result['hdr'] = '.'.join(hdr_parts)

    # Résolution
    for r in _RESOLUTIONS:
        if re.search(rf'(?:^|\s){re.escape(r)}(?:\s|$)', name, re.IGNORECASE):
            result['res'] = r
            name = _remove_token(name, r)
            break
    if result.get('res') in ("2160p", "4K"):
        name = _remove_token(name, "UHD")

    # Source
    source_qual = ""
    for sq in _SOURCE_QUAL_LIST:
        if re.search(rf'(?:^|\s){re.escape(sq)}(?:\s|$)', name, re.IGNORECASE):
            source_qual = _normalize_source(sq)
            name = _remove_token(name, sq)
            break
    for s in _SOURCE_LIST:
        pat = re.escape(s).replace(r'\ ', r'\s+')
        if re.search(rf'(?:^|\s){pat}(?:\s|$)', name, re.IGNORECASE):
            src = "BluRay" if s.upper() in ("UHD BLURAY", "UHD.BLURAY") else _normalize_source(s)
            result['source'] = src     # HDLight, 4KLight : retirés à côté d'une source
            name = re.sub(rf'(?:^|\s){pat}(?:\s|$)', ' ', name, flags=re.IGNORECASE)
            name = _ws(name)
            break
    else:
        if source_qual:
            result['source'] = source_qual

    if re.search(r'(?:^|\s)REMUX(?:\s|$)', name, re.IGNORECASE):
        result['remux'] = "REMUX"
        name = _remove_token(name, "REMUX")

    # Plateformes (retirer)
    for p in _PLATFORM_LIST:
        name = _remove_token(name, p)

    # Audio
    name, audio_tags = _collect_audio_tags_from_name(name)
    if audio_tags:
        result['audio'] = _pick_best_audio(audio_tags)

    # Codec
    for c_pat, c_norm in _CODEC_LIST:
        if re.search(rf'(?:^|\s){c_pat}(?:\s|$)', name, re.IGNORECASE):
            result['codec'] = c_norm
            name = re.sub(rf'(?:^|\s){c_pat}(?:\s|$)', ' ', name, flags=re.IGNORECASE)
            name = _ws(name)
            break

    return result


# ══════════════════════════════════════════════════════════════════════════════
#  PARSER PRINCIPAL
# ══════════════════════════════════════════════════════════════════════════════

def _parse_release(
    original: str,
    mi: Optional[str] = None,
    is_silent: bool = False,
    tv_year: Optional[int] = None,
    torrent_pack: bool = False,
    parent_names: Optional[list[str]] = None,
    tmdb_title: Optional[str] = None,
    is_documentary: bool = False,
    series_folder: Optional[str] = None,
    is_film: bool = False,
    francais: bool = False,
) -> str:
    name = unaccent_integrale(original)
    name = _TRACKER_TAG_RE.sub('', name).strip(' ._-') or name

    # ── 1. Extension ─────────────────────────────────────────────────────────
    ext = ""
    m = re.search(r'\.(mkv|mp4|avi|ts|m2ts|iso)$', name, re.IGNORECASE)
    if m:
        ext = "." + m.group(1)
        name = name[:-len(ext)]

    # Titre d'épisode après un numéro sans saison, ou « 1x01-02 » : le nom reste tel quel
    multi = _several(name)
    if _bare_number(original)[1] or (multi and multi[0][0] not in "Ss"):
        return name
    # Plusieurs épisodes ou saisons : traités comme le premier, et réécrits tels quels à la fin
    if multi:
        first = re.match(r'S(\d+)(?:[ ._]?E(\d+))?', multi[0], re.IGNORECASE)
        mark = f"S{int(first[1]):02d}" + (f"E{int(first[2]):02d}" if first[2] else "")
        name = f"{name[:multi.start()]}{mark}{name[multi.end():]}"

    # ── 2. Team ───────────────────────────────────────────────────────────────
    # Extrait avant la normalisation des séparateurs.
    # name_team = nom sans les parens de fin (ex: "(58 minutes pour vivre)")
    team = ""
    name_team = re.sub(r'[\s._]*\([^)]*\)\s*$', '', name)

    # Whitelist pour les teams dont le nom contient un tiret (ex: Tsundere-Raws).
    # Prioritaire sur la regex standard qui s'arrêterait au dernier tiret.
    for _ht in _HYPHENATED_TEAMS:
        _suffix = f'-{_ht}'
        if name_team.lower().endswith(_suffix.lower()):
            team = _ht
            cut = len(name_team) - len(_suffix)
            name = name_team[:cut] + name[cut + len(_suffix):]
            break

    if not team:
        # Après le codec, une team garde ses tirets (« x264-Mon-Equipe »), sauf s'ils portent un tag
        m = re.search(r'(?<![A-Za-z0-9])(?:[xH]\.?26[45]|HEVC|AVC|AV1|VP9|VC-?1|MPEG-?2)'
                      r'-([A-Za-z0-9@_]+(?:-[A-Za-z0-9@_]+)+)$', name_team, re.IGNORECASE)
        if not (m and all(_is_team_suffix_candidate(w) and not _is_tag_like(w)
                          for w in m.group(1).split('-'))):
            m = re.search(r'-([A-Za-z0-9@_]+)$', name_team)
    else:
        m = None  # team already found via whitelist
    if m and _HYPHEN_TAG_END_RE.search(name_team):
        m = None
    if m and _is_team_suffix_candidate(m.group(1)):
        team = m.group(1)  # gardée entière
        name = name[:m.start(1) - 1] + name[m.end(1):]
    else:
        # Cas spécial : "-NoTag" explicite → retirer du nom pour éviter le double
        # (reconstruction forcera -NoTag car team=="", mais ne doit apparaître qu'une fois)
        if m and m.group(1).upper() == "NOTAG":
            name = name.replace(f'-{m.group(1)}', '')
        m2 = re.search(r'\.([A-Za-z0-9]{2,12})$', name_team)
        if m2 and not _HYPHEN_TAG_END_RE.search(name_team):
            suffix = m2.group(1)
            # Ni année ni tag avant le point : ce n'est qu'un titre (« Le.Grand.Bleu »)
            before = re.split(r'[\s._-]+', name_team)[:-1]
            if (_is_team_suffix_candidate(suffix) and not _YEAR_RE.fullmatch(suffix)
                    and any(_is_tag_like(w) or _YEAR_RE.fullmatch(w) for w in before)):
                team = suffix
                # Coupe au niveau de name_team (avant les éventuelles parens de fin)
                cut_pos = name_team.rfind(f'.{suffix}')
                if cut_pos >= 0:
                    name = name[:cut_pos] + name[cut_pos + len(suffix) + 1:]

    # ── 3. Normalisation séparateurs : points, underscores & " - " → espaces ───
    name = name.replace('.', ' ').replace('_', ' ')
    name = re.sub(r'\s+-\s+', ' ', name)  # " - " (séparateur TV) → espace
    name = _ws(name)

    # 3b. Recoller les channel tokens détruits (ex: "7 1" → "7.1")
    name = re.sub(r'(?<!\d)(7) (1)(?!\d)', '7.1', name)
    name = re.sub(r'(?<!\d)(5) (1)(?!\d)', '5.1', name)
    name = re.sub(r'(?<!\d)(2) (0)(?!\d)', '2.0', name)
    name = re.sub(r'(?<!\d)(1) (0)(?!\d)', '1.0', name)

    # ── 4. [Crochets] → contenu conservé, parenthèses de titre gardées ────────
    name = re.sub(r'\[([^\]]*)\]', r'\1', name)
    name = _ws(name)

    # ── 4b. Les mots sûrement du titre sont mis à l'abri des étapes suivantes ──
    name, kept = _protect_title(name, tmdb_title)

    # ── 5. Pré-normalisation : aliases symboliques et textuels ────────────────
    name = re.sub(r'HDR10\+',                               'HDR10P',   name, flags=re.IGNORECASE)
    name = re.sub(r'HDR10PLUS',                             'HDR10P',   name, flags=re.IGNORECASE)
    name = re.sub(r'(?<=\s)MULTI[\s._-]?SUBS?(?![A-Za-z])',      ' ',        name, flags=re.IGNORECASE)
    name = re.sub(r'(?<!\w)VOSTCA(?!\w)',                  'VOSTFR',   name, flags=re.IGNORECASE)
    name = re.sub(r'(?<!\w)Blu-Ray(?!\w)',                 'BluRay',   name, flags=re.IGNORECASE)
    name = re.sub(r'(?<!\w)BR[- ]?Rip(?!\w)',              'BDRip',    name, flags=re.IGNORECASE)
    name = re.sub(r'(?<!\w)HDTV[- ]?Rip(?!\w)',            'TVRip',    name, flags=re.IGNORECASE)
    name = re.sub(r'(?<!\w)(WEB|DVD|BD|TV|VHS)[- ]Rip(?!\w)', r'\1Rip',   name, flags=re.IGNORECASE)
    # Codecs audio à tiret, mis en un mot avant la découpe (« ES » seul est une langue)
    name = re.sub(r'DTS[-:]X(?!\w)',                        'DTSX',     name, flags=re.IGNORECASE)
    name = re.sub(r'DTS-ES(?!\w)',                          'DTSES',    name, flags=re.IGNORECASE)
    name = re.sub(r'DTS[\s_-]*HD[\s_-]*HRA',                'DTSHRA',   name, flags=re.IGNORECASE)
    name = re.sub(r'DOLBY[\s._-]*VISION',                   'DV',       name, flags=re.IGNORECASE)
    name = re.sub(r'DD\+',                                  'DDP',      name, flags=re.IGNORECASE)
    name = re.sub(r'E-?AC-?3',                              'DDP',      name, flags=re.IGNORECASE)
    name = re.sub(r'TRUE[\s._-]*HD',                        'TrueHD',   name, flags=re.IGNORECASE)
    name = re.sub(r'TRUEFRENCH',                            'VFF',      name, flags=re.IGNORECASE)
    name = re.sub(r'DTS[\s_-]*HD[\s_-]*MA',                'DTS-HDMA', name, flags=re.IGNORECASE)
    name = re.sub(r'DTS[\s_-]*HD[\s_-]*RA',                'DTS-HDMA', name, flags=re.IGNORECASE)
    name = re.sub(r'WEB-Rip',                               'WEBRip',   name, flags=re.IGNORECASE)
    name = re.sub(r'(?<!\w)WEB-DL(?!\w)',                  'WEB',      name, flags=re.IGNORECASE)
    name = re.sub(r'(?<!\w)WEBDL(?!\w)',                    'WEB',      name, flags=re.IGNORECASE)
    # SOURCE-RESOLUTION collés par tiret (ex: WEBDL-1080p → WEB 1080p)
    name = re.sub(
        r'(?i)(BluRay|BDRip|WEBRip|WEB|HDTV|HDRip|TVRip|DVDRip)-(2160p|1080p|1080i|720p|576p|480p)',
        r'\1 \2', name,
    )
    name = re.sub(r'(?<!\w)H\s+264(?!\w)',                  'H264',     name, flags=re.IGNORECASE)
    name = re.sub(r'(?<!\w)H\s+265(?!\w)',                  'H265',     name, flags=re.IGNORECASE)
    # 4KLight (variable separators) → 4KLight
    name = re.sub(r'4K[\s._-]*LIGHT',                       '4KLight',  name, flags=re.IGNORECASE)
    # MULTi-VFF/VFQ/VF2/VFB (tiret) → MULTi.VFF etc.
    name = re.sub(r'MULTi-(VFF|VFQ|VF2|VFB)',
                  lambda mo: f'MULTi.{mo.group(1).upper()}',            name, flags=re.IGNORECASE)
    # VFI → VFF (case-insensitive, word-boundary)
    name = re.sub(r'(?<!\w)VFI(?!\w)',                      'VFF',      name, flags=re.IGNORECASE)
    # FR-ENG-... → MULTi.VFF
    name = re.sub(r'(^|\s)FR-[A-Za-z]+(?:-[A-Za-z]+)+(\s|$)',
                  r'\1MULTi.VFF\2',                                     name, flags=re.IGNORECASE)
    # FR seul → FRENCH
    name = re.sub(r'(^|\s)FR(\s|$)',                        r'\1FRENCH\2', name, flags=re.IGNORECASE)
    # VF seul → FRENCH (VFF/VFQ/VF2/VFB non affectés grâce à (?!\w))
    name = re.sub(r'(?<!\w)VF(?!\w)',                       'FRENCH',      name, flags=re.IGNORECASE)
    # FRENCH.EN / FRENCH-EN (avant séparation 5b) → FRENCH EN
    name = re.sub(r'(?:^|\s)FRENCH[.\s_-]+EN(?:\s|$)',      r' FRENCH EN ', name, flags=re.IGNORECASE)
    # « DDP 6CH » → DDP 5.1
    name = re.sub(r'(?<![A-Za-z])(DDP|DD|AC3|AAC|DTS-HDMA|DTS|TrueHD)\s*([268])CH(?!\S)',
                  lambda m: f"{m[1]} {({'2': '2.0', '6': '5.1', '8': '7.1'})[m[2]]}", name, flags=re.IGNORECASE)
    name = _ws(name)

    # ── 5a. Tirets séparateurs de champs (vieilles releases sans points) ───────
    # À ce stade, tous les tokens composés avec tiret intentionnel (DTS-HDMA,
    # VC-1, MPEG-2…) ont déjà été normalisés. Les tirets restants entre
    # caractères alphanumériques sont des séparateurs de champs (ex: -2001-VFF-).
    _HYPHEN_COMPOUNDS = ['DTS-HDMA', 'DTS-HD', 'VC-1', 'MPEG-2', 'CBR-CBZ', 'HE-AAC']
    _ph_save = {t: f'\x00{i}\x00' for i, t in enumerate(_HYPHEN_COMPOUNDS)}
    for token, ph in _ph_save.items():
        name = re.sub(re.escape(token), ph, name, flags=re.IGNORECASE)
    name = re.sub(r'(?<=[A-Za-z0-9])-(?=[A-Za-z0-9])', ' ', name)
    for token, ph in _ph_save.items():
        name = name.replace(ph, token)
    name = _ws(name)

    # ── 5b. Séparation des tokens collés (boucle jusqu'à stabilité) ───────────
    prev = None
    while name != prev:
        prev = name
        name = _RE_TAGS_SPLIT.sub(r'\1 \2', name)
    name = _ws(name)

    # ── 5d. Bit depth ────────────────────────────────────────────────────────
    # 10bit : conservé, placé après la résolution dans le nom final.
    # 8bit / 12bit : retirés (pas de convention G3MINI pour ces valeurs).
    bit_depth = ""
    if re.search(r'(?:^|\s)10[- ]?bits?(?:\s|$)', name, re.IGNORECASE):
        bit_depth = "10bit"
        name = re.sub(r'(?:^|\s)10[- ]?bits?(?:\s|$)', ' ', name, flags=re.IGNORECASE)
    name = re.sub(r'(?:^|\s)(?:8|12)[- ]?bits?(?:\s|$)', ' ', name, flags=re.IGNORECASE)
    name = _ws(name)

    # ── 5c. SAISON N, SEASON N → S0N ──────────────────────────────────────────
    # « Season 2 » reste s'il est suivi d'une année (« Open Season 2 2008 ») ou d'un épisode
    name = re.sub(
        r'(?<!\S)(?:Saison|Season(?!\s*\d+\s+(?:\(?(?:19|20)\d{2}|E\d|[EÉ]pisode)))\s*(\d{1,2})(?!\S)',
        lambda m: f'S{int(m.group(1)):02d}', name, flags=re.IGNORECASE,
    )

    # Émission datée : la date suit le numéro d'épisode, ce n'est pas l'année
    date = ""
    m = re.search(r'(?<!\S)S\d{1,2}E\d{1,4} (\d\d \d\d (?:19|20)\d\d)(?!\S)', name, re.IGNORECASE)
    if m:
        date = m[1].replace(' ', '.')
        name = _ws(name[:m.start(1)] + name[m.end(1):])

    name, late = _take_late_tags(_join_lang_pairs(name))

    # ── 6. Année ──────────────────────────────────────────────────────────────
    year = ""
    m = re.search(r'\(([12][0-9]{3})\)', name)
    if m:
        year = m.group(1)
        name = name.replace(f'({year})', '')
    else:
        m = re.search(r'(?:^|\s)([12][0-9]{3})(?:\s|$)', name)
        if m:
            year = m.group(1)
            name = re.sub(rf'(?:^|\s){re.escape(year)}(?:\s|$)', ' ', name)
    name = _ws(name)
    number = _bare_number(original)[0]
    if year == number:      # « 1089 » : un numéro d'épisode, pas une année
        year = ""

    if not year and tv_year:
        year = str(tv_year)

    # Fallback année sur les dossiers parents (noms bruts, points non convertis), sauf
    # avec un dossier de série : au-dessus de lui, une année est celle d'un rangement
    if not year and parent_names and not series_folder:
        _PARENT_YEAR_RE = re.compile(r'(?:^|[._\s])([12][0-9]{3})(?:[._\s]|$)')
        for pname in parent_names:
            m = _PARENT_YEAR_RE.search(pname)
            if m:
                year = m.group(1)
                break

    # ── 6c. DOC ───────────────────────────────────────────────────────────────
    doc = is_documentary  # pre-set from TMDB genre detection (genre_id 99)
    if re.search(r'(?:^|\s)DOC(?:\s|$)', name, re.IGNORECASE):
        doc = True
        name = _remove_token(name, 'DOC')
        name = _ws(name)

    # ── 6b. Saison / épisode (séries) ─────────────────────────────────────────
    if re.search(r'(?:^|\s)COMPLETE(?:\s|$)', name, re.IGNORECASE):
        name = _remove_token(name, "COMPLETE")
        name = _ws(name)
    # Capture text before SxxExx as the series title prefix.
    # Everything after SxxExx is the episode subtitle and must not appear in the title.
    _m_ep = re.search(r'(?:^|\s)(S\d{1,2}E\d{1,4})(?:\s|$)', name, re.IGNORECASE)
    _ep_title_prefix: str | None = _ws(name[:_m_ep.start(1)]) if _m_ep else None
    name, season, episode = _extract_tv_season_episode(name)
    # « S01.INTEGRALE » : une seule saison, donc S01.COMPLETE
    if (season and re.search(r"(?:^|\s)INTEGRALE(?:\s|$)", name, re.IGNORECASE)
            and single_season(original) is not None):
        name = _remove_token(name, "INTEGRALE")
        torrent_pack = True
    is_integrale = bool(re.search(r"(?:^|\s)INTEGRALE(?:\s|$)", name, re.IGNORECASE))
    is_tv = bool(season or episode or is_integrale)
    is_season_pack = bool(season) and not episode and (torrent_pack or is_integrale)

    # ── 7. Extras ─────────────────────────────────────────────────────────────
    fixes = "".join(f".{w}" for w in late.get("fix", []))
    integrale_tag = ""
    extras = "".join(f".{w}" for w in late.get("edition", []))
    for kw, display in _EXTRAS_MAP.items():
        if re.search(rf'(?:^|\s){kw}(?:\s|$)', name, re.IGNORECASE):
            if kw == "INTEGRALE":
                integrale_tag = f'.{display}'
            elif kw in ("PROPER", "REPACK"):
                # REAL est le tag seulement collé à l'année, à un tag sûr ou, en majuscules, à SxxEyy
                real = re.search(rf'([A-Za-z0-9]+)[ ._](REAL)[ ._]{kw}(?![A-Za-z0-9])', original, re.IGNORECASE)
                if (real and re.search(rf'(?<!\S)REAL {kw}(?!\S)', name, re.IGNORECASE)
                        and (re.fullmatch(r'(?:19|20)\d\d', real[1]) or _SURE_TAG_RE.fullmatch(real[1])
                             or real[2].isupper()
                             and re.fullmatch(r'S\d{1,2}(?:E\d{1,4})*|INTEGRALE', real[1], re.IGNORECASE))):
                    fixes += ".REAL"
                    name = _ws(re.sub(rf'(?<!\S)REAL (?={kw}(?!\S))', '', name, count=1, flags=re.IGNORECASE))
                fixes += f'.{display}'
            else:
                extras += f'.{display}'
            name = _remove_token(name, kw)
    if re.search(r'(?:^|\s)VL(?:\s|$)', name):
        extras += '.EXTENDED'
        name = _remove_token(name, 'VL')
    # DC EXTREME → DIRECTORS.CUT.EXTREME (avant DC seul)
    if re.search(r'(?:^|\s)DC\s+EXTREME(?:\s|$)', name, re.IGNORECASE):
        extras += '.DIRECTORS.CUT.EXTREME'
        name = re.sub(r'(?:^|\s)DC\s+EXTREME(?:\s|$)', ' ', name, flags=re.IGNORECASE)
    elif re.search(r'(?:^|\s)DC(?:\s|$)', name):
        extras += '.DIRECTORS.CUT'
        name = _remove_token(name, 'DC')

    # Tokens épisode-spécifiques redondants avec le numéro d'épisode → supprimés
    name = _ws(re.sub(r'(?<!\S)FINAL(?!\S)(?!\s+CUT)', '', name, flags=re.IGNORECASE))

    # ── 7b. CUSTOM ────────────────────────────────────────────────────────────
    custom = ""
    if re.search(r'(?:^|\s)CUSTOM(?:\s|$)', name, re.IGNORECASE):
        custom = "CUSTOM"
        name = _remove_token(name, "CUSTOM")

    # ── 8a-9c. MULTi + Langue ─────────────────────────────────────────────────
    # MUTE et SUBFORCED tiennent lieu de langue si aucune autre n'est écrite
    other_lang = any(re.search(rf'(?<!\S)(?:{p})(?!\S)', name, re.IGNORECASE) for p in _LANG_PATTERNS)
    if late.get("lang") and not other_lang:
        lang = late["lang"][0]
    else:
        name, lang = _apply_lang(name, mi, original, is_silent)
        lang = ".".join([lang, *late.get("lang", [])]).strip('.')
    written_mute = "MUTE" in late.get("lang", [])

    # VFF supposé : une autre variante prouvée par l'audio le remplace (MULTi reste devant)
    if mi and not _WRITTEN_VFF_RE.search(original):
        proven = _get_lang_from_mediainfo(mi)
        if proven:
            lang = _VFF_RE.sub(proven, lang)

    # ── 9d. AD (Audio Description) ───────────────────────────────────────────
    ad = ""
    if re.search(r'(?:^|\s)AD(?:\s|$)', name):
        ad = "AD"
        name = _remove_token(name, "AD")

    # ── 10. HDR / SDR — tous les tokens collectés ─────────────────────────────
    hdr_parts = []
    hybrid = ""
    if re.search(r'(?:^|\s)Hybrid(?:\s|$)', name, re.IGNORECASE):
        hybrid = "Hybrid"
        name = _remove_token(name, "Hybrid")
    for h in ("HDR10P", "HDR10", "HDR", "SDR", "HLG", "PQ10", "DV"):
        if re.search(rf'(?:^|\s){re.escape(h)}(?:\s|$)', name, re.IGNORECASE):
            hdr_parts.append(h)
            name = _remove_token(name, h)
    hdr = '.'.join(hdr_parts)
    if hybrid and hdr:
        hdr = f"Hybrid.{hdr}"
    elif hybrid:
        hdr = "Hybrid"

    # ── 11. Résolution ────────────────────────────────────────────────────────
    res = ""
    for r in _RESOLUTIONS:
        if re.search(rf'(?:^|\s){re.escape(r)}(?:\s|$)', name, re.IGNORECASE):
            res = r
            name = _remove_token(name, r)
            break
    # UHD est redondant si 2160p/4K déjà capturé
    if res in ("2160p", "4K"):
        name = _remove_token(name, "UHD")
        name = _remove_token(name, "4K")

    # ── 12. Source ────────────────────────────────────────────────────────────
    source = ""
    source_qual = ""   # qualificatif de source : 4KLight, HDLight (peut coexister avec BluRay)
    remux = ""
    full_disc = ""

    if re.search(r'(?:^|\s)FULL\s+DISC(?:\s|$)', name, re.IGNORECASE):
        full_disc = "FULL"
        name = re.sub(r'(?:^|\s)FULL\s+DISC(?:\s|$)', ' ', name, flags=re.IGNORECASE)

    # Qualificatifs de source extraits en priorité : peuvent coexister avec
    # une source principale (ex: "4KLight BluRay" → "4KLight.BluRay").
    for q in _SOURCE_QUAL_LIST:
        if re.search(rf'(?:^|\s){re.escape(q)}(?:\s|$)', name, re.IGNORECASE):
            source_qual = _normalize_source(q)
            name = _remove_token(name, q)
            name = _ws(name)
            break

    # Deux supports parmi les tags : les garder tous les deux, le type sera refusé avant l'envoi
    other_source = ""
    m = _TWO_SOURCES_RE.search(name)
    before = name[:m.start()].split()[-1:] if m else []
    # « Madame.Web.VFF.BluRay » : WEB et DVD sont peut-être du titre s'ils ne suivent pas un tag
    if (m and _support(m[1]) != _support(m[3])
            and (m[1].upper() not in ("WEB", "DVD") or before == ["QyQ"]
                 or before and _SURE_TAG_RE.fullmatch(before[0]))):
        other_source = _normalize_source(m[3])
        name = _ws(name[:m.start(3)] + name[m.end(3):])

    # "UHD BluRay" avec espace car les points ont été convertis en step 3
    for s in _SOURCE_LIST:
        pat = re.escape(s).replace(r'\ ', r'\s+')  # espace → \s+ pour robustesse
        if re.search(rf'(?:^|\s){pat}(?:\s|$)', name, re.IGNORECASE):
            if s.upper() in ("UHD BLURAY", "UHD.BLURAY"):
                source = "BluRay"
            else:
                source = _normalize_source(s)
            name = re.sub(rf'(?:^|\s){pat}(?:\s|$)', ' ', name, flags=re.IGNORECASE)
            name = _ws(name)
            break

    # HDLight, 4KLight, mHD : retirés à côté d'une source, seuls ils restent
    if source:
        name = _remove_token(name, "mHD")
    elif source_qual:
        source = source_qual

    if re.search(r'(?:^|\s)REMUX(?:\s|$)', name, re.IGNORECASE):
        remux = "REMUX"
        name = _remove_token(name, "REMUX")

    for word in late.get("source", []):
        if source:
            extras += f".{word}"
        else:
            source = word
    disc = "".join(f".{w}" for w in late.get("disc", []))
    if disc:
        full_disc = ""      # BDMV ou ISO remplace FULL

    platform = ""
    for p in _PLATFORM_LIST:
        # Match standalone token OR parenthesized notation: CR or (CR)
        if re.search(rf'(?:^|[\s(]){re.escape(p)}(?:[\s)]|$)', name, re.IGNORECASE):
            platform = p
            name = re.sub(rf'\(\s*{re.escape(p)}\s*\)', ' ', name, flags=re.IGNORECASE)
            name = _remove_token(name, p)
            name = _ws(name)
            break

    platform = ".".join(filter(None, [platform, *late.get("platform", [])]))

    for leftover in ("Netflix", "Disney", "AppleTV", "Paramount"):
        name = _remove_token(name, leftover)

    # ── 13. Audio — un seul tag (le plus prioritaire) ─────────────────────────
    name, audio_tags = _collect_audio_tags_from_name(name)
    audio = _pick_best_audio(audio_tags)

    if not audio and mi:
        audio = _get_preferred_audio_from_mediainfo(mi)
    elif audio and mi:
        audio = _resolve_audio_channel_tag(audio, mi)

    if lang == "MUTE" and not written_mute:
        audio = ""

    # ── 14. Codec vidéo ───────────────────────────────────────────────────────
    codec = ""
    for c_pat, c_norm in _CODEC_LIST:
        if re.search(rf'(?:^|\s){c_pat}(?:\s|$)', name, re.IGNORECASE):
            codec = c_norm
            # Suppression via le pattern (c_pat peut contenir des chars regex)
            name = re.sub(rf'(?:^|\s){c_pat}(?:\s|$)', ' ', name, flags=re.IGNORECASE)
            name = _ws(name)
            break

    # x265 + HEVC dans le même nom : HEVC est redondant, on le retire du résidu.
    if codec and re.fullmatch(r'x265', codec, re.IGNORECASE):
        if re.search(r'(?:^|\s)HEVC(?:\s|$)', name, re.IGNORECASE):
            name = re.sub(r'(?:^|\s)HEVC(?:\s|$)', ' ', name, flags=re.IGNORECASE)
            name = _ws(name)

    # ── 15. Fallback mediainfo si codec manquant ──────────────────────────────
    if not codec and mi:
        codec = _get_codec_from_mediainfo(mi)

    # ── Fallback dossier parent ───────────────────────────────────────────────
    # Utilisé UNIQUEMENT pour les champs techniques absents du nom de fichier :
    # lang, source, résolution, codec vidéo, team.
    # L'audio vient exclusivement de MediaInfo ; le titre et l'année viennent
    # du fichier lui-même ou de TMDB — jamais du dossier parent.
    parent_meta: dict = {}
    # Le dossier de série donne un titre, pas de tags (« X-Men » n'est pas la team « Men »)
    if parent_names and parent_names[0] != series_folder:
        parent_meta = _extract_parent_metadata(parent_names[0])
        if not team:      team      = parent_meta.get('team',      '')
        if not lang:      lang      = parent_meta.get('lang',      '')
        if not audio:     audio     = parent_meta.get('audio',     '')
        if not res:       res       = parent_meta.get('res',       '')
        if not source:    source    = parent_meta.get('source',    '')
        if not hdr:       hdr       = parent_meta.get('hdr',       '')
        if not codec:     codec     = parent_meta.get('codec',     '')
        if not bit_depth: bit_depth = parent_meta.get('bit_depth', '')
        if not custom:    custom    = parent_meta.get('custom',    '')

    # ── 16. Adaptation codec selon source (convention G3MINI) ─────────────────
    #   REMUX        → HEVC / AVC
    #   WEB          → H265 / H264  (sauf si MI ou nom original confirme x264/x265)
    #   WEBRip/BDRip/TVRip → x265 / x264
    #   BluRay/HDLight/DVDRip → inchangé
    #
    # Exception prioritaire : si le nom ORIGINAL contient explicitement x264 ou
    # x265, on conserve la notation telle quelle sans aucune conversion.
    _orig_has_x26x = bool(re.search(r'(?:^|[.\s_\-])x26[45](?:[.\s_\-]|$)', original, re.IGNORECASE))
    if codec and not _orig_has_x26x:
        is265 = bool(re.fullmatch(r'x265|HEVC|H\.?265', codec, re.IGNORECASE))
        is264 = bool(re.fullmatch(r'x264|AVC|H\.?264',  codec, re.IGNORECASE))
        # Détermine la source "nue" pour la logique de codec (sans le qualificatif)
        base_source = source
        is_disc = bool((disc or full_disc) and source == "BluRay" or re.fullmatch(r'DVD[59]?', source))
        # Si le MI confirme un encode via writing library (x264/x265), on ne
        # remplace pas par H264/H265 même sur source WEB.
        mi_is_encode = _has_encode_library(mi) if mi else False
        # « BluRay.H264 » hors remux et disque : un encode, donc x264
        bluray_encode = (base_source == "BluRay" and not is_disc
                         and re.search(r'(?<![A-Za-z0-9])H[.\s]?26[45](?![0-9])', original, re.IGNORECASE)
                         and not re.search(r'COMPLETE[\s._-]+(?:UHD[\s._-]+)?BLU', original, re.IGNORECASE))
        if is265:
            if remux == "REMUX" or is_disc:                     codec = "HEVC"
            elif base_source == "WEB" and not mi_is_encode:    codec = "H265"
            elif base_source in ("WEBRip", "BDRip", "TVRip") or bluray_encode:  codec = "x265"
        elif is264:
            if remux == "REMUX" or is_disc:                     codec = "AVC"
            elif base_source == "WEB" and not mi_is_encode:    codec = "H264"
            elif base_source in ("WEBRip", "BDRip", "TVRip") or bluray_encode:  codec = "x264"

    # ── 17. Titre = résidu avant l'année (ou titre TMDB si fourni) ───────────
    name = _restore_title(re.sub(r'\([^)]*\)', '', name), kept)
    head, _, tail = name.partition('QyQ')
    extra = ""
    if episode:
        name = _restore_title(_ep_title_prefix or "", kept).replace('QyQ', '') or head + tail
    elif _clean_title(head):           # les mots inconnus restent après l'année
        name, extra = head, _clean_title(tail).strip('.-')
    else:
        name = head + tail
    name = _ws(name)
    francais = francais or "VOF" in (lang or "").split(".")
    title = _clean_title(_et_francais(tmdb_title) if francais else tmdb_title) if tmdb_title else ""
    # « Blade Runner 2049 » : TMDB dit que le nombre est dans le titre, pas l'année
    if year and tv_year and title.endswith(year):
        year = str(tv_year)
    title = title or _clean_title(_et_francais(name) if francais else name)
    if not title and any(map(str.isalpha, name)):
        title = name.replace(' ', '.')   # aucune lettre latine : jamais de titre vide
    if not title and season and series_folder:
        title, folder_year = _title_from_series_folder(series_folder, francais)
        year = folder_year or year

    # ── Reconstruction ────────────────────────────────────────────────────────
    new = title
    if year:
        new += f".{year}"
    # Le titre TMDB ne doit pas faire disparaître un numéro d'épisode
    if number and not is_film and not re.search(rf'(?<![A-Za-z0-9]){number}(?![0-9])', title):
        new += f".{number}"
    if is_tv:
        if episode:
            new += "." + (re.sub(r'[ _]', '.', multi[0]) if multi else episode)
            if date:
                new += f".{date}"
        elif season:
            new += "." + (re.sub(r'[ _]', '.', multi[0]) if multi else season)
            if is_season_pack:
                new += ".COMPLETE"
    new += integrale_tag + fixes
    if doc:
        new += ".DOC"
    if extra:
        new += f".{extra}"
    if extras:
        new += extras        # commence déjà par '.'
    if custom:
        new += f".{custom}"
    if lang:
        new += f".{lang}"
    if ad:
        new += ".AD"
    for word in late.get("subs", []):
        new += f".{word}"
    if res:         new += f".{res}"
    if bit_depth and res not in ("2160p", "4K"):    new += f".{bit_depth}"
    hdr = ".".join(h for h in hdr.split(".") if h != "SDR")   # y compris du dossier parent
    if hdr:         new += f".{hdr}"
    if platform:    new += f".{platform}"
    if source:      new += f".{source}"
    if other_source:    new += f".{other_source}"
    new += disc
    if full_disc:   new += f".{full_disc}"
    if remux:       new += f".{remux}"
    if audio:       new += "." + re.sub(r'^((?:HE-)?AAC)(?=\d\.)', r'\1.', audio)
    if codec:       new += f".{codec}"
    # Sans team, « -NoTAG » dans le nom envoyé seulement (le fichier source ne change pas)
    new += f"-{team}" if team and team.lower() not in _NO_TEAM else "-NoTAG"

    new = re.sub(r'\.{2,}', '.', new)
    # Strip any residual video extension (should never appear in a release name)
    new = re.sub(r'\.(mkv|mp4|avi|ts|m2ts|iso)$', '', new, flags=re.IGNORECASE)
    return new


# ══════════════════════════════════════════════════════════════════════════════
#  POINT D'ENTRÉE PUBLIC
# ══════════════════════════════════════════════════════════════════════════════

def normalize_release_name(
    release_name: str,
    mediainfo_text: Optional[str] = None,
    is_silent: bool = False,
    tv_year: Optional[int] = None,
    torrent_pack: bool = False,
    parent_names: Optional[list[str]] = None,
    tmdb_title: Optional[str] = None,
    is_documentary: bool = False,
    series_folder: Optional[str] = None,
    is_film: bool = False,
    francais: bool = False,
) -> str:
    """``francais`` : production française (fiche TMDB), « & » y devient « et »."""
    return _parse_release(
        release_name,
        mediainfo_text,
        is_silent,
        tv_year=tv_year,
        torrent_pack=torrent_pack,
        parent_names=parent_names,
        tmdb_title=tmdb_title,
        is_documentary=is_documentary,
        series_folder=series_folder,
        is_film=is_film,
        francais=francais,
    )
