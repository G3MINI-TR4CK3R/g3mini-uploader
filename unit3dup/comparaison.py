# -*- coding: utf-8 -*-
"""Règles de doublons, communes à la CLI et au dashboard : sans réseau ni configuration.

Chaque release (locale ou du tracker) est lue une fois dans une ``Fiche``, puis
``comparer`` rend un verdict. Le titre n'est pas jugé ici : l'appelant l'a établi,
par le numéro TMDB ou par ``titres.py``.

Le dashboard charge ce module par son chemin (``core.saisons``) : importer le paquet
``unit3dup`` chargerait la configuration. D'où l'absence d'import du projet.
"""
import importlib.util
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple


@lru_cache(maxsize=20_000)
def _deviner(nom: str) -> dict:
    from guessit import guessit
    return dict(guessit(nom))


def _lire(nom: str, lecture) -> dict:
    try:
        return lecture(nom)
    except Exception:
        return {}


# ── Source et codec ──────────────────────────────────────────────────────────
# Valeurs de guessit et du champ ``type`` du tracker, ramenées à une famille.
_SOURCES = {
    # Disque Blu-ray, quel que soit le traitement
    "bluray": "bluray", "ultrahdbluray": "bluray", "uhdbluray": "bluray", "bdrip": "bluray", "bdmux": "bluray", "remux": "bluray",
    "bdremux": "bluray",
    # Streaming
    "webdl": "web", "webrip": "web", "web": "web",
    # Télévision
    "hdtv": "tv", "pdtv": "tv", "sdtv": "tv", "dsr": "tv",
    "dvdrip": "dvd", "dvd": "dvd",
    "hddvd": "hddvd",
    # Basse qualité, avant la sortie
    "cam": "cam", "ts": "cam", "tc": "cam", "scr": "cam", "r5": "cam", "dvdscr": "cam",
}

# H.264 et H.265 d'une même release sont deux envois distincts sur le tracker
_CODECS = {
    "h264": "avc", "x264": "avc", "avc": "avc", "avc1": "avc",
    "h265": "hevc", "x265": "hevc", "hevc": "hevc",
    "av1": "av1",
    "vp9": "vp9",
    "vc1": "vc1",
    "mpeg2": "mpeg2",
    "xvid": "xvid", "divx": "divx",
}


def _cle(valeur) -> str:
    return re.sub(r"[ ._-]", "", str(valeur or "").lower())


def groupe_source(source: str) -> str:
    """Famille d'une source, "" si inconnue."""
    return _SOURCES.get(_cle(source), "")


# Tags que guessit ne lit pas toujours (« WEB.HDR », « WEB.HDLight ») ; « Web » peut être un titre
_SOURCE_ECRITE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:WEB|(?i:WEB[ ._-]?(?:DL|RIP)|BLU[ ._-]?RAY|BDRIP|BD[ ._-]?REMUX|HDTV|DVDRIP))(?![A-Za-z0-9])")
# Encodages légers d'un Blu-ray, sauf si une autre source est écrite
_LEGER_RE = re.compile(r"(?<![A-Z0-9])(?:HDLIGHT|4KLIGHT|MHD)(?![A-Z0-9])", re.I)


def _source_du_nom(nom: str, g: dict) -> "tuple[str, bool]":
    """(famille de la source d'un nom, déduite) : lue par guessit (*g*), sinon par motif,
    sinon déduite de « HDLight »."""
    lue, technique = g.get("source"), nom[_debut_technique(nom)[0]:]
    ecrites = lue if isinstance(lue, list) else [lue] if lue else _SOURCE_ECRITE_RE.findall(technique)
    if not ecrites and _LEGER_RE.search(technique):
        return "bluray", True
    familles = {groupe_source(source) for source in ecrites}
    return (familles.pop() if len(familles) == 1 else ""), False


def _resolution_du_nom(nom: str, lue) -> str:
    """Résolution d'un nom d'après celle de guessit (*lue*) : « 4KLight » est un 2160p,
    « 4K.Remastered » parle de la restauration."""
    lue = str(lue or "")
    if not lue:
        return "2160p" if re.search(r"(?<![A-Z0-9])4KLIGHT(?![A-Z0-9])", nom, re.I) else ""
    if lue == "2160p" and re.search(r"(?<![A-Z0-9])4K[ ._-]+(?:REMASTER|RESTOR)", nom, re.I) and "2160" not in nom:
        return ""
    return lue


def groupe_codec(codec: str) -> str:
    """Famille d'un codec vidéo, "" si inconnu."""
    return _CODECS.get(_cle(codec), "")


def codec_du_nom(nom: str, lecture=_deviner) -> str:
    """Codec vidéo écrit dans un nom (guessit, sinon motif)."""
    codec = str(_lire(nom, lecture).get("video_codec") or "")
    if codec:
        return codec
    m = re.search(r"(?<![a-z0-9])(h[ .]?26[45]|x26[45]|hevc|avc|av1)(?![a-z0-9])", nom or "", re.I)
    return m.group(1) if m else ""


# ── TEAM ─────────────────────────────────────────────────────────────────────
# Fins de termes composés (« WEB-DL », « Blu-Ray », « HE-AAC »), langues et « NoTAG »
_PAS_UNE_TEAM = frozenset((
    "DL", "RAY", "RIP", "AAC", "AC3", "EAC3", "HD", "HDR", "DV", "MA", "X", "SUB", "SUBS",
    "NOTAG", "NOGRP", "NOGROUP", "VF", "VFF", "VFQ", "VFI", "VF2", "VOSTFR", "VO", "FR", "FRENCH",
))


def team(nom: str, lecture=_deviner) -> str:
    """TEAM d'une release, "" si elle n'en a pas."""
    tige = re.sub(r"\.(mkv|mp4|avi|m2ts|ts)$", "", (nom or "").strip(), flags=re.I)
    tige = re.sub(r"(\s*[\[({][^\])}]*[\])}])+$", "", tige)

    def valable(texte: str) -> str:
        texte = texte.strip()
        if (re.search(r"[\s.]", texte) or texte.isdigit() or texte.upper() in _PAS_UNE_TEAM
                or re.fullmatch(r"\d{3,4}[pi]|[48]K|UHD|SD", texte, re.I)):
            return ""
        return texte

    fin = valable(tige.rsplit("-", 1)[1]) if "-" in tige else ""
    return fin or valable(str(_lire(nom, lecture).get("release_group") or ""))


# ── Versions ─────────────────────────────────────────────────────────────────
def _sans_accents(texte: str) -> str:
    lettres = []
    for c in unicodedata.normalize("NFD", texte or ""):
        # Accents des lettres latines seulement : ailleurs la marque change la lettre
        if not (unicodedata.combining(c) and lettres and lettres[-1].isascii()):
            lettres.append(c)
    return unicodedata.normalize("NFC", "".join(lettres))


# Écritures d'un même tag (la langue se compare à part : ``_langue``)
def _ecritures(*paires) -> list:
    return [(re.compile(rf"(?<![A-Z0-9])(?:{motif})(?![A-Z0-9])", re.I), tag) for motif, tag in paires]


_HDR10P = _ecritures((r"HDR10[ ._]?(?:\+|P(?:LUS)?)", "HDR10P"))
_TAGS = _HDR10P + _ecritures(
    (r"DOLBY[ ._]?VISION|DOVI", "DV"), (r"HDR10", "HDR"),
    (r"VERSION[ ._-]LONGUE|EXTENDED(?:[ ._-](?:CUT|EDITION|VERSION))?", "EXTENDED"),
    (r"DIRECTOR(?:['’ ._]?S)?[ ._-]?(?:CUT|EDITION)", "DIRECTORS"), (r"FINAL[ ._-]CUT", "FINALCUT"),
    (r"THEATRICAL(?:[ ._-](?:CUT|EDITION|VERSION))?", "THEATRICAL"),
    (r"WEB[ ._-]?DL", "WEB"), (r"WEB[ ._-]?RIP", "WEBRIP"),
)
_MEME_TAG = _TAGS + _ecritures(
    (r"BD[ .-]?REMUX", "BLURAY REMUX"), (r"BLU[ .-]?RAY|B[DR][ .-]?RIP", "BLURAY"),
) + [(re.compile(r"(?<![0-9])\d[ .][01](?![0-9])"), " ")]     # canaux audio : « DD5.1 »
# Ce qui ne distingue pas deux versions à taille égale : image et codec (comparés à part), audio, HDLight, version cinéma
_NEUTRES = re.compile(
    r"\d{3,4}[PI]|[HX]26[45]|[HX]|26[45]|HEVC|AVC|AV1|(?:HE-?)?AAC\d*|E?AC-?3|DDP?\d*|DD\+|DTS(?:-?HD)?|MA|TRUEHD\d*"
    r"|ATMOS|FLAC\d*|OPUS\d*|HDLIGHT|4KLIGHT|MHD|HD|THEATRICAL|MKV|MP4|AVI")
_VERSION_AVANT_ANNEE = re.compile(
    r"(?<![A-Z0-9])(FRENCH|VF|VO|EXTENDED|UNRATED|UNCUT|DIRECTORS|FINALCUT|CUT|REMASTERED|IMAX|VERSION|THEATRICAL"
    r"|RESTORED|UNCENSORED|CRITERION|BLACK[ .]AND[ .]WHITE|OPEN[ .]MATTE"
    r"|3D|HDR|DV|REMUX|WEB|WEBRIP|HDTV|DVDRIP|REPACK|PROPER)(?![A-Z0-9])")
_ANNEE_RE = re.compile(r"(?<![0-9])(?:19|20)\d\d(?![0-9P])")


def _mots(texte: str) -> set:
    return {m for m in re.split(r"[^A-Z0-9+-]+", texte) if m.strip("-+") and not _NEUTRES.fullmatch(m)}


def _meme_ecriture(texte: str, ecritures=_MEME_TAG) -> str:
    for motif, commun in ecritures:
        texte = motif.sub(commun, texte)
    return texte


def _sans_team(nom: str, tag: str) -> str:
    return re.sub(rf"-{re.escape(tag)}(?:\.(?:MKV|MP4|AVI))?$", "", nom, flags=re.I)


def version(nom: str, tag: str) -> "tuple[set, set] | None":
    """Ce qui distingue une version, langue à part : tout mot inconnu placé après l'année compte.
    Avant l'année, le titre peut être traduit : seuls les mots de version comptent.
    None sans année : on ne sait pas où finit le titre."""
    nom = _sans_team(_ecrire_langues(_sans_accents(nom)).upper(), tag)
    annees = list(_ANNEE_RE.finditer(nom))
    if not annees:
        return None
    avant, apres = nom[:annees[-1].start()], nom[annees[-1].end():]
    # Avant l'année, « FRENCH » peut être du titre : ``_langue`` ne le lit pas, il compte ici
    apres, avant = _MOTS_LANGUE.sub(" ", apres), _MOTS_LANGUE_SURS.sub(" ", avant)
    # « DC » avant l'année est du titre (« DC League »)
    mots = {"DIRECTORS" if mot == "DC" else mot for mot in _mots(_meme_ecriture(apres))}
    if _LEGER_RE.search(apres) and not mots & {"WEB", "WEBRIP", "HDTV", "DVDRIP"}:
        mots.add("BLURAY")
    return mots, set(_VERSION_AVANT_ANNEE.findall(_meme_ecriture(avant)))


# ── Langue ───────────────────────────────────────────────────────────────────
# Une langue est un ensemble : « MULTI », les doublages « VFF », « VFQ », « VFB », « VOF »,
# « VOQ » et « VF » (français non précisé), « ST » (sous-titres français seuls), « VO » ;
# « DOUTE » : écriture contradictoire.
_ECRITURES_LANGUE = [(re.compile(rf"(?<![A-Za-z])(?:{motif})(?![A-Za-z])", re.I), commun) for motif, commun in (
    (r"SUB(?:BED)?[ ._-]?FR(?:ENCH)?|FRENCH[ ._-]SUB(?:BED|S)?|VOST[ ._-]?FR", "VOSTFR"),
    (r"MULTI[ ._-]?SUB(?:BED|TITLES?|S)?", "SUBS"),
    (r"ENG(?:LISH)?[ ._-]SUB(?:BED|S)?|SUB(?:BED|S)?[ ._-]ENG(?:LISH)?", "SUBENG"),
    (r"TRUE[ ._-]FRENCH", "TRUEFRENCH"),
)]
_LANGUES = {
    "VFF": ("VFF",), "TRUEFRENCH": ("VFF",), "VFI": ("VFI",), "VF2": ("VFF", "VFQ"), "VFQ": ("VFQ",),
    "VFB": ("VFB",), "VOF": ("VOF",), "VOQ": ("VOQ",), "VOSTFR": ("ST",),
}
_LANGUES_OU_TITRE = {"FRENCH": "VF", "VF": "VF", "VO": "VO", "ENGLISH": "VO"}   # aussi des mots de titre
_MULTI_RE = re.compile(r"MULTI\d*", re.I)
_MOTS_LANGUE = re.compile(
    rf"(?<![A-Z0-9])(?:{'|'.join([*_LANGUES, *_LANGUES_OU_TITRE])}|MULTI\d*)(?![A-Z0-9])")
_MOTS_LANGUE_SURS = re.compile(rf"(?<![A-Z0-9])(?:{'|'.join(_LANGUES)}|MULTI\d*)(?![A-Z0-9])")

_MARQUE_SERIE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:S\d{1,2}(?:[ ._-]?E\d+)*|(?:Saisons?|Seasons?)[ ._-]*\d{1,2}|INTEGRALE)(?![A-Za-z0-9])"
    r"(?:[ ._-]*(?:S\d{1,2}|E\d+|\d{1,2})(?![A-Za-z0-9]))*", re.I)
# Ce qui ouvre la partie technique d'un nom de série ; « Web » peut être un mot du titre
_TECHNIQUE_RE = re.compile(
    r"(?i:\d{3,4}[pi]|(?:19|20)\d\d|4K|UHD|4KLIGHT|HDLIGHT|BLURAY|BDRIP|BRRIP|WEBDL|WEBRIP|HDTV|DVDRIP|REMUX"
    r"|[HX]26[45]|[HX]|HEVC|AVC|AV1|HDR\w*|REPACK)|WEB|web")
_ENTRE_DEUX_RE = re.compile(
    r"\d+|COMPLETE|INCOMPLETE|INTEGRALE|PROPER|FINAL|AD|SUBS|NF|AMZN|DSNP|HMAX|MAX|ATVP|CR|ADN|(?:PART(?:IE)?|PT|VOL(?:UME)?)\d*"
    r"|E?AC3|AAC\d*|DDP?\d*|DTS|ATMOS",
    re.I)


def _debut_technique(nom: str) -> "tuple[int, bool]":
    """Où chercher les tags : après la marque de saison, sinon après l'année, sinon partout."""
    marque = _MARQUE_SERIE_RE.search(nom)
    if marque:
        return marque.end(), True
    annees = list(_ANNEE_RE.finditer(nom))
    return (annees[-1].end() if annees else 0), False


def _de_langue(mot: str) -> bool:
    return mot.upper() in _LANGUES or mot.upper() in _LANGUES_OU_TITRE


def _classer_multi(mots: list, limite: int = 0) -> list:
    """« Multi » collé à une langue ou aux tags techniques (*limite*) devient « MULTI »,
    sinon c'est un mot du titre ; « MULTi » n'est jamais un titre."""
    def tag(i, mot):
        return mot[:4].isupper() or 0 < limite <= i + 1 or any(
            _de_langue(voisin) for voisin in mots[max(i - 1, 0):i] + mots[i + 1:i + 2])

    return ["MULTI" if _MULTI_RE.fullmatch(m) and tag(i, m) else m for i, m in enumerate(mots)]


def _doute_avec_vostfr(mots: list, ecartes: list) -> bool:
    """Un mot écarté comme titre pourrait-il être la vraie langue d'un nom qui dit VOSTFR ?
    « Multi » et « VF » : partout, sauf si une année les sépare ; « FRENCH », vrai mot de
    titre : seulement sans mot du titre entre les deux."""
    zone = groupe = 0
    places = []
    for mot in mots:
        if _ANNEE_RE.fullmatch(mot):
            zone += 1
        elif not (_de_langue(mot) or mot == "MULTI" or _ENTRE_DEUX_RE.fullmatch(mot) or _TECHNIQUE_RE.fullmatch(mot)):
            groupe += 1
        places.append((zone, groupe))
    vostfr = [place for place, mot in zip(places, mots) if mot.upper() == "VOSTFR"]
    zones, groupes = {z for z, _ in vostfr}, {g for _, g in vostfr}
    return any(places[i][1] in groupes if mots[i].upper() == "FRENCH" else places[i][0] in zones
               for i in ecartes if mots[i].upper() not in ("VO", "ENGLISH"))


def _mots_de_langue(nom: str) -> list:
    """Les mots de *nom* qui disent une langue, sans ceux d'un titre (« French Exit »).
    « DOUTE » : « Multi », « VF » ou « FRENCH » avec VOSTFR, titre ou langue ;
    « TITRE? » : « ENGLISH » à la fin d'un titre d'épisode."""
    debut, serie = _debut_technique(nom)

    def decouper(texte):
        return [m for m in re.split(r"[^A-Za-z0-9]+", texte) if m]

    def sur(mot):
        return mot == "MULTI" or mot.upper() in _LANGUES

    avant, apres = _classer_multi(decouper(nom[:debut])), decouper(nom[debut:])
    if debut and not serie:     # film : tout ce qui suit l'année est technique
        limite = 0
    else:
        limite = next((i for i, m in enumerate(apres) if _TECHNIQUE_RE.fullmatch(m)), len(apres))
    apres = _classer_multi(apres, limite if limite < len(apres) else 0)
    trouves = [m for m in avant if sur(m)]
    # Écrits en capitales au milieu d'un nom qui ne l'est pas : des tags, pas le titre
    capitales = any(re.search(r"[a-z]", m) for m in avant + apres[:limite] if not sur(m) and not _de_langue(m))
    titre = not serie           # sans marque de saison, le titre commence le nom
    sous_titres = any(m.upper() == "VOSTFR" for m in apres)
    dernier = max((i for i, m in enumerate(apres[:limite])  # dernier mot du titre avant les tags
                   if not (sur(m) or _de_langue(m) or _ENTRE_DEUX_RE.fullmatch(m))), default=-1)
    ecartes = []
    for i, mot in enumerate(apres):
        if i >= limite or sur(mot):
            trouves.append(mot)
        elif not _de_langue(mot):
            titre = titre or not _ENTRE_DEUX_RE.fullmatch(mot)
            if _MULTI_RE.fullmatch(mot):
                ecartes.append(i)
        elif mot.isupper() and capitales:
            # « Titre.In.ENGLISH » : un titre peut finir ainsi
            trouves.append("TITRE?" if mot == "ENGLISH" and titre else mot)
        elif not titre and not (sous_titres and mot.upper() == "FRENCH") and i > dernier:
            trouves.append(mot)     # « S01.French.1080p », mais pas « S01E04.French.Kiss.1080p »
        else:
            ecartes.append(i)
    if _doute_avec_vostfr(apres, ecartes) or _doute_avec_vostfr(avant, [
            i for i, m in enumerate(avant)
            if m.upper() in _LANGUES_OU_TITRE or m != "MULTI" and _MULTI_RE.fullmatch(m)]):
        trouves.append("DOUTE")
    return trouves


@lru_cache(maxsize=20_000)
def _langue(nom: str) -> frozenset:
    """Langues écrites dans un nom ; vide si rien n'est écrit."""
    nom = _ecrire_langues(_sans_accents(nom))
    langues, mots = set(), [mot.upper() for mot in _mots_de_langue(nom)]
    for mot in mots:
        if mot in _LANGUES:
            langues.update(_LANGUES[mot])
        elif mot in _LANGUES_OU_TITRE:
            langues.add(_LANGUES_OU_TITRE[mot])
        elif _MULTI_RE.fullmatch(mot):
            langues.add("MULTI")
    if "ST" in langues and ("FRENCH" in mots or "DOUTE" in mots) and not langues & (_DOUBLAGES_PRECIS | {"MULTI", "VFI"}):
        return frozenset(("DOUTE",))    # doublage français, ou sous-titres français ?
    if not langues and "TITRE?" in mots:
        return frozenset(("DOUTE",))
    if "VFI" in langues:    # seule : un doublage français parmi d'autres ; avec la VFQ : la VFF
        langues = langues - {"VFI"} | ({"VFF"} if langues & {"VFQ", "VFB"} else {"VF"})
    if langues & _DOUBLAGES_PRECIS:
        langues.discard("VF")
    elif "MULTI" in langues:
        langues.add("VF")
    if langues & _DOUBLAGES:
        langues.discard("ST")
        if "VO" in langues:
            langues = langues - {"VO"} | {"MULTI"}
    elif "ST" in langues:
        langues.discard("VO")
    return frozenset(langues)


_DOUBLAGES_PRECIS = frozenset(("VFF", "VFQ", "VFB", "VOF", "VOQ"))
_DOUBLAGES = _DOUBLAGES_PRECIS | {"VF"}


def _ecrire_langues(nom: str) -> str:
    for motif, commun in _ECRITURES_LANGUE:
        nom = motif.sub(commun, nom)
    return nom


def _comparer_langues(ici: frozenset, la: frozenset) -> str:
    """"" (même langue, ou rien d'écrit des deux côtés), "doute" ou "non"."""
    def cle(langues):
        return langues - {"VF"} | {"VFF"} if "VF" in langues else langues

    if cle(ici) == cle(la):
        return ""
    if not ici or not la or "DOUTE" in ici | la:
        return "doute"
    doublages = ici & _DOUBLAGES, la & _DOUBLAGES
    if not all(doublages):      # l'une est doublée, pas l'autre ; sinon VO et VOSTFR
        return "non" if any(doublages) else "doute"
    # « VF » ne dit pas lequel ; une VO française peut être appelée VFF
    if (ici | la) & {"VF", "VOF", "VOQ"} or doublages[0] & doublages[1]:
        return "doute"
    return "non"


# ── Édition, image, source, correction ───────────────────────────────────────
# Même principe que la langue : des ensembles. Un mot parmi deux qui se ressemblent
# (« Uncut » et « Unrated », « HDR10+ » et « HDR ») a une valeur commune : dans le doute.
_EDITIONS = {
    "EXTENDED": ("EXTENDED",), "DIRECTORS": ("DIRECTORS",), "DC": ("DIRECTORS",), "FINALCUT": ("FINALCUT",),
    "IMAX": ("IMAX",), "UNRATED": ("UNRATED",), "UNCUT": ("UNRATED", "UNCUT"),
    "UNCENSORED": ("UNRATED", "UNCENSORED"), "THEATRICAL": ("NORMALE",),
}
_RELIEF = {"3D": ("3D",)}
_IMAGES = {"HDR": ("HDR",), "HDR10P": ("HDR", "HDR10P"), "HLG": ("HDR", "HLG"), "DV": ("DV",), "SDR": ("NORMALE",)}
# Une autre version, ou la même mieux décrite : jamais « non »
_DOUTES_RE = re.compile(r"REMASTER(?:ED)?|RESTORED|CRITERION|(?:REPACK|PROPER|RERIP)\d*|WEBRIP")
_TRAITEMENTS = {
    "REMUX": "remux", "BDREMUX": "remux",
    **dict.fromkeys(("X264", "X265", "BDRIP", "BRRIP", "DVDRIP", "HDLIGHT", "4KLIGHT", "MHD"), "encode"),
    **dict.fromkeys(("DISQUE", "ISO", "BDMV", "BD25", "BD50", "BD66", "BD100", "DVD5", "DVD9"), "disque"),
}
_DISQUE = _ecritures((r"COMPLETE[ ._-](?:UHD[ ._-])?BLU[ ._-]?RAY", "COMPLETE DISQUE"), (r"FULL[ ._-]?DIS[CK]", "DISQUE"))
# Une année, « Web », « H » ou « X » sont aussi des mots de titre
_TITRE_OU_TECHNIQUE_RE = re.compile(r"WEB|[HX]|\d+BIT", re.I)


@lru_cache(maxsize=20_000)
def _mots_techniques(nom: str, tag: str) -> "tuple[frozenset, frozenset]":
    """(mots sûrs, mots qui finissent un titre) : les seconds sont peut-être des tags
    (« Film.Extended.2020 », « S01E05.The.Final.Cut »). Le reste du titre est ignoré."""
    nom = _meme_ecriture(_sans_team(_ecrire_langues(_sans_accents(nom)), tag), _DISQUE + _TAGS)
    debut, serie = _debut_technique(nom)
    marque = _MARQUE_SERIE_RE.search(nom)
    avant, apres = ([m.upper() for m in re.split(r"[^A-Za-z0-9]+", texte) if m]
                    for texte in (nom[:marque.start() if marque else debut], nom[debut:]))

    def neutre(mot):
        return bool(_de_langue(mot) or _MULTI_RE.fullmatch(mot) or _ENTRE_DEUX_RE.fullmatch(mot)
                    or _TITRE_OU_TECHNIQUE_RE.fullmatch(mot))

    def tag_connu(mot):
        return any(mot in table for table in (_EDITIONS, _RELIEF, _IMAGES, _TRAITEMENTS)) or _DOUTES_RE.fullmatch(mot)

    def fin(mots):
        """Les mots qui suivent le dernier mot du titre, et s'il y a un titre."""
        dernier = max((i for i, m in enumerate(mots) if not (tag_connu(m) or neutre(m))), default=-1)
        return mots[dernier + 1:], dernier >= 0

    limite = 0
    if serie or not debut:      # un titre d'épisode, ou le titre d'un film sans année ; « The.Remux » en est un
        limite = next((i for i, m in enumerate(apres)
                       if _TECHNIQUE_RE.fullmatch(m) and m != "REMUX" and not neutre(m)), len(apres))
    zone, titre = apres[:limite], not debut
    if not re.search(r"E\d+[^A-Za-z0-9]*$", nom[:debut], re.I) and serie:     # un pack n'a pas de titre d'épisode
        titre = fin(zone)[1]
    else:
        zone, trouve = fin(zone)
        titre = titre or trouve
    surs, indices = apres[limite:], fin(avant)[0]
    (indices if titre else surs).extend(zone)
    return frozenset(surs), frozenset(indices) - {"DC"}


def _ecart(ici: set, la: set, complets: tuple) -> str:
    """"" (même version), "doute" ou "non". Rien d'écrit vaut la version normale, si le
    nom qui se tait est complet (*complets* : ici, là)."""
    a, b = ici - {"NORMALE"}, la - {"NORMALE"}
    if a == b:
        return ""
    if a and b:
        return "doute" if a & b else "non"
    muet, complet = (la, complets[1]) if a else (ici, complets[0])
    return "non" if muet or complet else "doute"


def _traitement(f: "Fiche", mots: frozenset, fin_du_titre: frozenset) -> str:
    """"encode", "remux" ou "disque" ; "?" : dans le doute (« S01.COMPLETE.BLURAY »,
    « The.Remux ») ; "" si rien ne le dit."""
    lus = {_TRAITEMENTS[mot] for mot in mots if mot in _TRAITEMENTS}
    if f.source_nom in ("web", "tv"):
        return "encode"
    if "remux" in lus:
        return "remux"
    if "encode" in lus:
        return "encode"
    if "disque" in lus:
        if "COMPLETE" not in mots or not (f.genre == "serie" or _MARQUE_SERIE_RE.search(f.nom)):
            return "disque"
        return "" if any(re.fullmatch("[HX]?26[45]", mot) for mot in mots) else "?"
    annonce = {"remux": "remux", "fulldisc": "disque", "iso": "disque"}.get(_cle(f.type), "")
    return annonce or ("?" if {_TRAITEMENTS.get(mot) for mot in fin_du_titre} & {"remux", "disque"} else "")


def _comparer_versions(locale: "Fiche", distante: "Fiche", oubli: bool) -> str:
    """Édition, image, source et correction : "", "doute" ou "non".
    *oubli* : même release à part cette mention, qu'un des deux noms a pu oublier."""
    (surs_ici, fin_ici), (surs_la, fin_la) = (_mots_techniques(f.nom, f.team) for f in (locale, distante))
    # Écrit au même endroit des deux côtés : le titre
    fin_ici, fin_la = fin_ici - fin_la, fin_la - fin_ici
    tous_ici, tous_la = surs_ici | fin_ici, surs_la | fin_la
    complets = (False, False) if oubli else (locale.complet, distante.complet)
    resultats = set()
    for table in (_EDITIONS, _RELIEF, _IMAGES):
        def lire(mots):
            return {valeur for mot in mots if mot in table for valeur in table[mot]}

        ecart = _ecart(lire(tous_ici), lire(tous_la), complets)
        if ecart and _ecart(lire(surs_ici), lire(surs_la), complets) != "non":
            ecart = "doute"     # seul un mot peut-être du titre les sépare
        resultats.add(ecart)
    if {m for m in tous_ici if _DOUTES_RE.fullmatch(m)} != {m for m in tous_la if _DOUTES_RE.fullmatch(m)}:
        resultats.add("doute")
    traitements = {_traitement(locale, surs_ici, fin_ici), _traitement(distante, surs_la, fin_la)}
    if len(traitements) == 2 and traitements != {"", "encode"}:
        resultats.add("doute" if traitements & {"", "?"} else "non")
    return "non" if "non" in resultats else "doute" if "doute" in resultats else ""


def _meme_nom(ici: str, la: str) -> bool:
    def cle(nom):
        nom = re.sub(r"\.(mkv|mp4|avi|m2ts|ts)$", "", _sans_accents(nom).strip(), flags=re.I)
        nom = _meme_ecriture(nom, _HDR10P)     # le « + » compte
        return re.sub(r"[\W_]+", ".", nom.casefold()).strip(".")

    return cle(ici) == cle(la)


# ── Même fichier ─────────────────────────────────────────────────────────────
_VIDEOS = (".mkv", ".mp4", ".avi", ".m2ts", ".ts")


def video_locale(chemin) -> "tuple[str, int] | None":
    """(nom, taille exacte) de la vidéo, si l'élément local n'en contient qu'une."""
    p = Path(chemin)
    try:
        videos = [p] if p.is_file() else [f for f in p.rglob("*") if f.suffix.lower() in _VIDEOS]
        return (videos[0].name, videos[0].stat().st_size) if len(videos) == 1 else None
    except OSError:
        return None


def _seule_video(fichiers) -> "tuple[str, int] | None":
    """(nom, taille) de la vidéo d'une release du tracker qui n'en contient qu'une."""
    try:
        videos = [(str(f["name"]).replace("\\", "/").rsplit("/", 1)[-1], int(f["size"])) for f in fichiers or []
                  if str(f["name"]).lower().endswith(_VIDEOS)]
    except (KeyError, TypeError, ValueError):
        return None
    return videos[0] if len(videos) == 1 else None


# ── Saisons ──────────────────────────────────────────────────────────────────
# guessit lit une saison 0 dans « 007 » : elle doit être écrite (common/title.py, un
# test vérifie que les deux motifs sont identiques)
SAISON_ZERO_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:S0{1,2}(?:E\d+)*|(?:Saisons?|Seasons?)[\s._-]*0{1,2})(?![A-Za-z0-9])",
    re.IGNORECASE,
)


@lru_cache(maxsize=1)
def _normalisateur():
    spec = importlib.util.spec_from_file_location(
        "u3d_normalizer_comparaison", Path(__file__).with_name("release_normalizer.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _entier(valeur) -> "int | None":
    try:
        return int(valeur)
    except (TypeError, ValueError, OverflowError):
        return None


def _saison(valeur):
    """Un numéro, ou un tuple pour plusieurs saisons (« S01-S03 »)."""
    if not isinstance(valeur, (list, tuple)):
        return _entier(valeur)
    numeros = tuple(n for n in map(_entier, valeur) if n is not None)
    return numeros[0] if len(numeros) == 1 else (numeros or None)


def _saison_episode(nom: str, lecture) -> tuple:
    """(saison, épisode) écrits dans un nom ; l'épisode peut être une liste."""
    g = _lire(nom, lecture)
    saison = _saison(g.get("season"))
    if saison == 0 and not SAISON_ZERO_RE.search(nom):
        saison = None
    episode = g.get("episode")
    if not isinstance(episode, list):
        episode = _entier(episode)
    return saison, episode


def _episodes(episode) -> frozenset:
    """Numéros d'épisode, sans le 0 des packs."""
    valeurs = episode if isinstance(episode, list) else [episode]
    return frozenset(n for n in map(_entier, valeurs) if n)


def est_integrale(release: dict) -> bool:
    """Série complète : « INTEGRALE » dans le nom, ou saison 0 et épisode 0."""
    nom = _sans_accents(release.get("name")).upper()
    if "INTEGRALE" in nom:
        return _normalisateur().single_season(nom) is None   # « S01.INTEGRALE » : un pack
    return _entier(release.get("season")) == 0 and _entier(release.get("episode")) == 0


def _est_pack(saison, episodes, nom: str, voulue) -> bool:
    """Pack complet de la saison *voulue*. Spéciaux : « S00E01 … COMPLETE » aussi."""
    if voulue is None or saison != voulue:
        return False
    if not episodes:
        return True
    return voulue == 0 and episodes == {1} and bool(
        re.search(r"(?<![A-Z0-9])COMPLETE(?![A-Z0-9])", nom.upper()))


# Pack qui ne contient qu'une partie de la saison
_PARTIE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:PART(?:IE)?S?|PT|VOL(?:UME)?S?)[ ._-]*(\d{1,2}(?:[ ._]*[-&+][ ._]*\d{1,2}(?![A-Za-z0-9]))*)"
    r"(?![A-Za-z0-9])|(?<![A-Za-z0-9])INCOMPLETE?(?![A-Za-z0-9])", re.I)


def _parties(nom: str) -> frozenset:
    """Parties d'un pack de saison (« S01.Part1 »), "?" si incomplet ; vide pour une saison entière."""
    marque = _MARQUE_SERIE_RE.search(_sans_accents(nom))
    if not marque:
        return frozenset()
    trouvees = _PARTIE_RE.finditer(_sans_accents(nom)[marque.end():])
    return frozenset(n for m in trouvees for n in (map(int, re.findall(r"\d+", m.group(1))) if m.group(1) else "?"))


def est_pack_de_saison(release: dict, saison: int) -> bool:
    return not _parties(release.get("name") or "") and _est_pack(_saison(release.get("season")), _episodes(release.get("episode")),
                     release.get("name") or "", saison)


# ── Releases du tracker ──────────────────────────────────────────────────────
# Table CATEGORY de common/trackers/gemini.py
_CATEGORIES = {1: "film", 7: "film", 13: "film", 2: "serie", 6: "serie", 14: "serie", 15: "serie"}


def _categorie(attributs: dict) -> str:
    """"film", "serie", ou "" si la réponse du tracker ne le dit pas."""
    trouvee = _CATEGORIES.get(_entier(attributs.get("category_id")))
    if trouvee:
        return trouvee
    nom = str(attributs.get("category") or "").lower().replace("é", "e")
    if re.search(r"serie|\btv\b|emission", nom):
        return "serie"
    return "film" if re.search(r"film|movie", nom) else ""


def lire_nom(nom: str, lecture=_deviner) -> tuple:
    """(résolution, tag, saison, épisode) écrits dans un nom."""
    saison, episode = _saison_episode(nom, lecture)
    return _resolution_du_nom(nom, _lire(nom, lecture).get("screen_size")), team(nom, lecture), saison, episode


def nombre(valeur) -> float:
    """Taille annoncée par le tracker, 0 si elle est illisible."""
    try:
        n = float(valeur)
    except (TypeError, ValueError, OverflowError):
        return 0
    return n if 0 < n < float("inf") else 0


def lisible(donnee) -> bool:
    """Une release de la réponse du tracker sans nom ne se juge pas."""
    attributs = donnee.get("attributes") if isinstance(donnee, dict) else None
    return isinstance(attributs, dict) and isinstance(attributs.get("name"), str) and bool(attributs["name"])


def release_gemini(tracker_id, attributs: dict, lecture=_deviner) -> dict:
    """Une release lisible de la réponse du tracker."""
    nom = attributs["name"]
    resolution, tag, saison, episode = lire_nom(nom, lecture)
    annoncee = str(attributs.get("resolution") or "").strip()
    if re.fullmatch(r"\d{3,4}[pi]", annoncee, re.I):
        resolution = annoncee
    categorie = _categorie(attributs)
    if categorie == "film":
        saison = episode = None
    elif saison is None and episode is None:
        # Ce qui est écrit dans le nom l'emporte : ces numéros ne servent que s'il n'en dit rien
        saison = _entier(attributs.get("season_number"))
        episode = _entier(attributs.get("episode_number"))
    type_annonce = attributs.get("type")
    return {
        "tracker_id": str(tracker_id or ""),
        "name":       nom,
        "resolution": resolution,
        "type":       type_annonce if isinstance(type_annonce, str) else "",   # « BDRip », « REMUX »…
        "tag":        tag,
        "codec":      codec_du_nom(nom, lecture),
        "size_gb":    round(nombre(attributs.get("size")) / (1024 ** 3), 2),
        "season":     saison,
        "episode":    episode,
        "categorie":  categorie,
        "video":      _seule_video(attributs.get("files")),
    }


# ── Fiches et verdict ────────────────────────────────────────────────────────

_ECART_FILM_PCT = 1.0


class Fiche(NamedTuple):
    nom: str
    genre: str              # "film", "serie" ou "" (inconnu)
    saison: "int | None"
    episodes: frozenset     # vide : pas un épisode
    integrale: bool
    resolution: str
    source: str
    codec: str
    team: str
    taille: "float | None"  # Go
    source_nom: str = ""    # source écrite dans le nom
    video: "tuple | None" = None    # (nom, octets) de l'unique fichier vidéo
    complet: bool = False   # le nom dit sa résolution et sa source
    type: str = ""          # type donné par le tracker
    source_deduite: bool = False    # source supposée d'après « HDLight », pas écrite


class Verdict(NamedTuple):
    niveau: str             # "non", "peut_etre" ou "certain"
    raison: str
    delta: float = 100.0    # écart de taille en %, 100 si une taille manque
    meme_team: bool = False
    seuil: "float | None" = None    # écart maximal qui a décidé, seulement s'il a servi


def fiche(nom: str, *, genre: str = "", saison=None, episode=None, resolution: str = "",
          source: str = "", codec: str = "", taille=None, integrale: bool = False,
          video=None, lecture=_deviner) -> Fiche:
    """Fiche d'une release locale ; ce que l'appelant sait déjà passe avant le nom,
    sauf la saison et l'épisode : lus dans le nom comme ceux du tracker."""
    saison_nom, episode_nom = _saison_episode(nom, lecture)
    saison = _saison(saison) if saison_nom is None else saison_nom
    episodes = _episodes(episode if episode_nom is None else episode_nom)
    if genre == "serie" and saison is None and not episodes:
        integrale = integrale or est_integrale({"name": nom})
    if saison is not None or episodes or integrale:
        genre = "serie"
    g = _lire(nom, lecture)
    source_nom, deduite = _source_du_nom(nom, g)
    return Fiche(
        nom, genre, saison, episodes, integrale,
        _resolution_du_nom(nom, resolution or g.get("screen_size")).strip().lower(),
        groupe_source(source) or source_nom,
        groupe_codec(codec or codec_du_nom(nom, lecture)),
        team(nom, lecture).upper(),
        taille or None,
        source_nom,
        video,
        bool(source_nom and _resolution_du_nom(nom, g.get("screen_size"))),
        source_deduite=deduite,
    )


def fiche_release(release: dict, lecture=_deviner) -> Fiche:
    """Fiche d'une release du tracker (dict de ``release_gemini``)."""
    nom = release.get("name") or ""
    g = _lire(nom, lecture)
    (source_nom, deduite), resolution_nom = _source_du_nom(nom, g), _resolution_du_nom(nom, g.get("screen_size"))
    return Fiche(
        nom, release.get("categorie") or "",
        _saison(release.get("season")), _episodes(release.get("episode")), est_integrale(release),
        str(release.get("resolution") or resolution_nom).strip().lower(),
        groupe_source(release.get("type")) or source_nom,
        groupe_codec(release.get("codec") or codec_du_nom(nom, lecture)),
        team(nom, lecture).upper(),
        release.get("size_gb") or None,
        source_nom,
        tuple(release["video"]) if release.get("video") else None,
        bool(source_nom and resolution_nom),
        release.get("type") or "",
        deduite,
    )


def comparer(locale: Fiche, distante: Fiche, size_th: float, skip_th: float) -> Verdict:
    """La release *distante* fait-elle doublon avec la *locale*, à titre égal ?"""
    delta = 100.0
    if locale.taille and distante.taille:
        delta = round(abs(locale.taille - distante.taille)
                      / max(locale.taille, distante.taille) * 100, 2)
    meme_team = bool(locale.team and locale.team == distante.team)
    # Le même fichier est le même film, quoi que disent les noms
    if locale.video and locale.video == distante.video:
        return Verdict("certain", "meme_fichier", delta, meme_team)
    # Même nom et même taille : la même release, quoi que disent les numéros ou le tracker
    memes_images = not (locale.resolution and distante.resolution
                        and locale.resolution != distante.resolution)
    if memes_images and delta <= _ECART_FILM_PCT and _meme_nom(locale.nom, distante.nom):
        return Verdict("certain", "meme_nom", delta, meme_team, _ECART_FILM_PCT)
    if locale.genre and distante.genre and locale.genre != distante.genre:
        return Verdict("non", "categorie")
    # Film face à une release numérotée, sans catégorie : impossible de trancher
    doute = (locale.genre == "film" and not distante.genre
             and bool(distante.saison or distante.episodes))
    pack = partiel = parties_en_doute = False
    if locale.genre == "serie":
        if locale.integrale or distante.integrale:
            if not (locale.integrale and distante.integrale):
                return Verdict("non", "contenu")
        elif locale.episodes:
            if None not in (locale.saison, distante.saison) and locale.saison != distante.saison:
                return Verdict("non", "contenu")
            pack = _est_pack(distante.saison, distante.episodes, distante.nom, locale.saison)
            # Pack partiel (« E01-E05 ») : seulement les épisodes qu'il contient
            partiel = locale.saison == distante.saison and locale.episodes < distante.episodes
            if not (pack or partiel) and locale.episodes != distante.episodes:
                return Verdict("non", "contenu")
        elif not _est_pack(distante.saison, distante.episodes, distante.nom, locale.saison):
            return Verdict("non", "contenu")
        else:
            ici, la = _parties(locale.nom), _parties(distante.nom)
            parties_en_doute = ici != la
            # Une seule partie face à la saison, ou deux parties sans rien de commun
            if parties_en_doute and "?" not in ici | la and not ici & la and (
                    ici and la or len(ici | la) == 1):
                return Verdict("non", "contenu")

    source_en_doute = False
    for champ in ("resolution", "codec"):
        ici, la = getattr(locale, champ), getattr(distante, champ)
        if ici and la and ici != la:
            return Verdict("non", champ)
    # Même TEAM, même taille : un nom a pu oublier une mention. La taille d'un pack ne se
    # compare pas à celle d'un épisode : la même TEAM suffit au doute.
    oubli = meme_team and (pack or partiel or delta <= _ECART_FILM_PCT)
    # Deux noms qui disent la même source l'emportent sur le type donné par le tracker
    if locale.source and distante.source and locale.source not in (distante.source, distante.source_nom):
        source_en_doute = oubli and (locale.source_deduite or distante.source_deduite)
        if not source_en_doute:
            return Verdict("non", "source")
    langues = _comparer_langues(_langue(locale.nom), _langue(distante.nom))
    if langues == "non":
        return Verdict("non", "langue")
    versions = _comparer_versions(locale, distante, oubli) or ("doute" if source_en_doute else "")
    if versions == "non":
        return Verdict("non", "version")
    if pack:
        # L'épisode n'est ignoré que si le pack est entier et de la même version, sans rien d'inconnu
        inconnu = langues or versions or _parties(distante.nom) or not all(
            getattr(f, champ) for f in (locale, distante) for champ in ("resolution", "codec", "source"))
        return (Verdict("peut_etre", "pack_incertain", delta, meme_team) if inconnu
                else Verdict("certain", "pack_saison", delta, meme_team))
    if partiel:     # à l'utilisateur de voir ; la taille d'un pack ne se compare pas
        return Verdict("peut_etre", "pack_partiel", delta, meme_team)
    # Même TEAM : repérée même si la taille diffère de plus que SIZE_TH
    if not meme_team and delta > size_th:
        return Verdict("non", "taille", delta)
    if doute:
        return Verdict("peut_etre", "categorie", delta, meme_team)
    if langues or versions or parties_en_doute:
        return Verdict("peut_etre", "version", delta, meme_team)
    if locale.genre == "film":
        return _verdict_film(locale, distante, delta, meme_team, size_th, skip_th)
    if meme_team:
        seuil = max(size_th, skip_th)
        if delta <= seuil:
            return Verdict("certain", "meme_team", delta, True, seuil)
        return Verdict("peut_etre", "meme_team_taille", delta, True)
    if delta <= skip_th:
        return Verdict("certain", "taille", delta, False, skip_th)
    return Verdict("peut_etre", "taille", delta, False, size_th)


def _verdict_film(locale, distante, delta: float, meme_team: bool, size_th: float,
                  skip_th: float) -> Verdict:
    """Un film n'est certain que si tout concorde, à 1 % près."""
    ici, la = version(locale.nom, locale.team), version(distante.nom, distante.team)
    # Avant ou après l'année : la même édition
    if ici and la and ici[0] | ici[1] != la[0] | la[1]:
        return Verdict("peut_etre", "version", delta, meme_team)
    proche = delta <= _ECART_FILM_PCT
    complet = bool(ici and la and locale.resolution and distante.resolution
                   and locale.codec and distante.codec)
    if proche and meme_team and complet:
        return Verdict("certain", "meme_team_version", delta, True, _ECART_FILM_PCT)
    # Seuil « certain » réglé par l'utilisateur
    if skip_th and delta <= skip_th:
        return Verdict("certain", "taille", delta, meme_team, skip_th)
    if not meme_team:
        return Verdict("peut_etre", "taille", delta, False, size_th)
    return Verdict("peut_etre", "info_manquante" if proche else "meme_team_taille", delta, True)


def rang(verdict: Verdict) -> tuple:
    """Tri des doublons : le pack qui bloque, puis le plus sûr, la même TEAM, l'écart."""
    return (verdict.raison != "pack_saison", verdict.niveau != "certain",
            not verdict.meme_team, verdict.delta)
