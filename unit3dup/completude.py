# -*- coding: utf-8 -*-
"""Un pack de saison est-il complet selon TMDB ? Pour l'envoi automatique et le dossier surveillé.

Un pack ne part seul que si ses épisodes sont exactement ceux que TMDB annonce. Au moindre
doute (série ou numérotation incertaine, nombre inconnu, partie de saison), il reste à lancer
à la main. Aucun import du projet hors des modules voisins, lus par leur chemin : le
dashboard charge ce fichier de la même façon. Le réseau est confié à ``demander``.
"""
import importlib.util
import os
import re
import unicodedata
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

# Codes, traduits par la page (``jobs.auto.<code>``)
INCOMPLETE, EN_COURS, A_VERIFIER, PANNE = (
    "saison_incomplete", "saison_en_cours", "saison_a_verifier", "saison_tmdb")
TEXTES = {
    INCOMPLETE: "saison incomplète : {n} épisodes sur {sur}",
    EN_COURS: "saison en cours de diffusion",
    A_VERIFIER: "saison à vérifier : à lancer à la main",
    PANNE: "TMDB indisponible : nouvel essai plus tard",
}
_HOMONYMES_MAX = 5
_DIFFUSION_J = 10       # un épisode suivant peut encore s'ajouter à TMDB


class Absent(Exception):
    """TMDB n'a pas cette fiche (404)."""


class Panne(Exception):
    """Pas de réponse utilisable de TMDB."""


class Pack(NamedTuple):
    nom: str
    videos: tuple           # noms des vidéos, dans l'ordre
    episodes: dict          # saison -> numéros présents
    saisons: "frozenset | None"     # celles que le nom annonce ; None : toutes
    lisible: bool


@lru_cache(maxsize=None)
def _voisin(nom: str):
    spec = importlib.util.spec_from_file_location(
        f"u3d_{nom}_completude", Path(__file__).with_name(f"{nom}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── Sur le disque ────────────────────────────────────────────────────────────

_VIDEOS = (".mkv", ".mp4", ".avi", ".m2ts", ".ts", ".m4v")
_AVANT, _APRES = r"(?<![A-Za-z0-9])", r"(?![A-Za-z0-9])"
# « E01E02 », « E01-E03 », « E01-03 », « E01.a.E03 »
_SUITE = r"((?:[ ._]?(?:(?:-|&|\+|a|et|to)[ ._]?)?(?:S\d{1,2}[ ._]?)?EP?\d{1,4}|-\d{2,3})*)(?:v\d)?"
_EPISODE_RE = re.compile(rf"{_AVANT}S(\d{{1,2}})[ ._-]?EP?(\d{{1,4}}){_SUITE}{_APRES}", re.I)
_CROIX_RE = re.compile(rf"{_AVANT}(\d{{1,2}})x(\d{{2,3}})((?:-(?:\d{{1,2}}x)?\d{{2,3}})*){_APRES}", re.I)
_SEUL_RE = re.compile(rf"{_AVANT}(?:E|EP[ ._-]?|EPISODE[ ._-]?)(\d{{1,4}}){_SUITE}{_APRES}", re.I)
_MEMBRE_RE = re.compile(r"(-|\ba\b|to)?[ ._]?(?:S(\d{1,2})[ ._]?|(\d{1,2})x)?(?:EP?)?(\d{1,4})", re.I)
_SAISON_RE = re.compile(rf"{_AVANT}(?:S|(?:Saisons?|Seasons?)[ ._-]*)(\d{{1,2}}){_APRES}", re.I)
_PLAGE_RE = re.compile(
    rf"{_AVANT}(?:S|(?:Saisons?|Seasons?)[ ._-]*)(\d{{1,2}})[ ._]?(?:-|a|to)[ ._]?"
    rf"(?:S|(?:Saisons?|Seasons?)[ ._-]*)?(\d{{1,2}}){_APRES}", re.I)
_INTEGRALE_RE = re.compile(rf"{_AVANT}INTEGRALE{_APRES}|{_AVANT}COMPLETE[ ._]SERIES{_APRES}", re.I)
_COLLEES_RE = re.compile(rf"{_AVANT}(?:S\d{{2}}){{2,}}{_APRES}", re.I)      # « S01S02S03 »
_COMPLETE_RE = re.compile(rf"{_AVANT}COMPLETE{_APRES}", re.I)
# « Saisons 1 et 2 », « S01+02 », « S01.02 » : d'autres saisons après celle qui est lue
_LISTE_RE = re.compile(rf"(?:[ ._,+&-]|et|and|to|a)+\d{{1,2}}{_APRES}", re.I)
# « Open.Season.3 », « Star.Wars.Episode.1.1999 » : des films. « 01 - Titre » : sans doute un épisode, sans saison écrite
_FILM_RE = re.compile(
    rf"{_AVANT}(?:Open[ ._-]Season[ ._-]*\d(?!\d)|Episode[ ._-]?\d{{1,2}}[ ._(-]+(?:19|20)\d\d(?!\d))", re.I)
_NUMERO_RE = re.compile(r"\d{1,3}(?!\d)(?!.*(?<!\d)(?:19|20)\d\d(?!\d))")
_PARTIE_RE = re.compile(rf"{_AVANT}(?:PART|PARTIE|VOL|VOLUME|COUR)[ ._-]?(?:\d{{1,2}}|[IVX]+){_APRES}", re.I)
_EXTRAIT_RE = re.compile(rf"{_AVANT}(?:sample|trailer|teaser){_APRES}", re.I)
_BONUS_RE = re.compile(rf"{_AVANT}(?:extras?|bonus|featurettes?|interviews?|making[ ._]of){_APRES}", re.I)
_ANNEXES = re.compile(
    r"(?:bonus|extra|featurette|makingof|interview|trailer|deletedscene|behindthescene|sample|sub"
    r"|subtitle|soustitre)s?")
_SPECIAUX = re.compile(r"specials?|speciaux|episodesspeciaux|oavs?|ovas?|horsseries?")
_PETIT = 500 * 1024**2
_TMDB_RE = re.compile(r"\{tmdb-(\d+)\}", re.I)


def _simple(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texte) if unicodedata.category(c) != "Mn")


def _lire_suite(saison: int, premier: int, suite: str) -> "set | None":
    """{(saison, numéro)} d'un nom ; ``None`` : illisible (à cheval sur deux saisons…)."""
    lus, dernier = {(saison, premier)}, premier
    for plage, s, croix, numero in _MEMBRE_RE.findall(suite):
        numero = int(numero)
        if int(s or croix or saison) != saison or numero < dernier or numero - dernier > 60:
            return None
        lus |= {(saison, n) for n in range(dernier if plage else numero, numero + 1)}
        dernier = numero
    return lus


def _episodes(nom: str, saison: "int | None") -> "set | None":
    """Les épisodes d'une vidéo ; ensemble vide : aucun numéro, ``None`` : illisible."""
    for motif in (_EPISODE_RE, _CROIX_RE):
        if m := motif.search(nom):
            return _lire_suite(int(m[1]), int(m[2]), m[3])
    if m := _SEUL_RE.search(nom):
        return _lire_suite(saison, int(m[1]), m[2]) if saison is not None else None
    return set()


def _a_ecarter(tige: str, numerotee: bool) -> bool:
    """Extrait ou bonus d'après son nom. « Trailer.Park.Boys.S01E01 » est un épisode."""
    if not numerotee:
        return bool(_EXTRAIT_RE.search(tige) or _BONUS_RE.search(tige))
    marque = _EPISODE_RE.search(tige) or _CROIX_RE.search(tige) or _SEUL_RE.search(tige)
    return bool(_EXTRAIT_RE.search(tige, marque.end()))


def lire_pack(chemin: str) -> "Pack | None":
    """Le pack rangé dans *chemin*, sur le disque seulement ; ``None`` : ce n'en est pas un."""
    racine = os.path.normpath(chemin)
    nom = os.path.basename(racine)
    if not os.path.isdir(racine):
        tige = _simple(os.path.splitext(nom)[0])
        # « Serie.S01.mkv » : toute une saison dans un fichier, rien à compter
        entier = ((_SAISON_RE.search(tige) or _INTEGRALE_RE.search(tige)) and not _FILM_RE.search(tige)
                  and not _EPISODE_RE.search(tige) and not _CROIX_RE.search(tige))
        return Pack(nom, (nom,), {}, None, False) if entier else None

    simple = _simple(nom)
    plage = _PLAGE_RE.search(simple)
    ecrites = {int(n) for n in _SAISON_RE.findall(simple)}
    if plage:
        ecrites |= set(range(int(plage[1]), int(plage[2]) + 1))
    if collees := _COLLEES_RE.search(simple):
        ecrites |= {int(n) for n in re.findall(r"\d{2}", collees.group())}
    # Fin de chaque saison écrite, ou de la plage qui la contient
    fins = [m.end() for m in _SAISON_RE.finditer(simple) if not plage or m.start() >= plage.end()]
    listees = any(_LISTE_RE.match(simple, f) for f in fins + ([plage.end()] if plage else []))
    integrale = bool(_INTEGRALE_RE.search(simple))
    annonces = _episodes(simple, 1)             # « S01E05 » : un épisode dans son dossier

    videos, episodes, lisible = [], {}, True
    sous_saisons, sans_saison = set(), 0        # « Saison 1/… », épisodes sans saison écrite
    films = []                                  # années de « Star.Wars.Episode.1.1999 »
    vus = set()         # liens suivis : jamais deux fois le même dossier
    for dossier, sous, noms in os.walk(racine, followlinks=True):
        reel = os.path.realpath(dossier)
        if reel in vus:
            sous.clear()
            continue
        vus.add(reel)
        colles = {d: re.sub(r"[\s._-]", "", _simple(d).casefold()) for d in sous}
        sous[:] = sorted(d for d, c in colles.items() if not _ANNEXES.fullmatch(c)
                         and (ecrites == {0} or not _SPECIAUX.fullmatch(c)))
        saison_dossier = _SAISON_RE.search(_simple(os.path.basename(dossier)))
        saison = (int(saison_dossier[1]) if saison_dossier and dossier != racine
                  else next(iter(ecrites)) if len(ecrites) == 1 else None)
        for video in sorted(noms):
            tige, fin = os.path.splitext(_simple(video))
            if fin.lower() not in _VIDEOS:
                continue
            taille = os.stat(os.path.join(dossier, video)).st_size
            lus = _episodes(tige, saison)
            if not taille or taille < _PETIT and _a_ecarter(tige, bool(lus)):
                continue
            videos.append(video)
            if saison_dossier and dossier != racine:
                sous_saisons.add(saison)
            if film := not lus and _FILM_RE.search(tige):
                films.append(film.group()[-4:])
            elif not lus and (lus is None or _NUMERO_RE.match(tige)):
                sans_saison += 1
            if not lus:
                lisible = False
                continue
            for s, n in lus:
                episodes.setdefault(s, set()).add(n)

    if len(films) != len(set(films)):           # la même année partout : des épisodes
        sans_saison += len(films)
    distincts = sum(map(len, episodes.values()))
    inconnu = Pack(nom, tuple(videos), episodes, None, False)
    if annonces is None or len(annonces) > 1:
        # « S01E01-E05 » : une partie de saison, sauf un seul fichier qui dit la même chose
        seul = len(videos) == 1 and annonces == {(s, n) for s, e in episodes.items() for n in e}
        return None if seul else inconnu
    if annonces:
        return inconnu if len(videos) > 1 and (distincts > 1 or sans_saison) else None
    if _FILM_RE.search(simple) and len(videos) == 1 and not distincts and not sans_saison:
        return None
    integrale = integrale or not ecrites and bool(episodes and _COMPLETE_RE.search(simple))
    if not (ecrites or integrale or sous_saisons) and distincts < 2:
        return inconnu if len(videos) > 1 and sans_saison else None
    # Épisodes spéciaux : ils ne comptent pas, sauf dans un pack de spéciaux
    if ecrites != {0}:
        ecrites.discard(0)
        episodes = {s: {n for n in e if n} for s, e in episodes.items() if s}
    marque = _SAISON_RE.search(simple)
    if listees or marque and _PARTIE_RE.search(simple, marque.end()):
        lisible = False
    saisons = frozenset(ecrites) if ecrites else None if integrale else frozenset(episodes)
    return Pack(nom, tuple(videos), episodes, saisons, lisible)


# ── Selon TMDB ───────────────────────────────────────────────────────────────

def _a_verifier() -> dict:
    return {"raison": A_VERIFIER}


def _series(pack: Pack, demander, numero: int = 0) -> "tuple[list, str]":
    """Numéros des séries possibles : une seule, ou les homonymes que rien ne départage ; et
    l'année écrite, si ce n'est pas celle de la série : elle doit être celle de la saison."""
    for texte in (pack.nom, *pack.videos):
        if ecrit := _TMDB_RE.search(texte):
            return [int(ecrit[1])], ""
    if numero:
        return [numero], ""
    titres = _voisin("titres")
    # « Serie.S01S02 » : le titre s'arrête à la première saison
    nom = _COLLEES_RE.sub(lambda m: m.group()[:3], pack.nom)
    local = next((lu for lu in map(titres.lire, (nom, *pack.videos[:1])) if lu.ecrit), None)
    if local is None:
        return [], ""
    trouvees: dict = {}
    for langue in ("fr-FR", "en-US"):
        for r in demander("search/tv", {"query": local.ecrit, "language": langue}).get("results") or []:
            serie = trouvees.setdefault(r["id"], {"annee": (r.get("first_air_date") or "")[:4],
                                                  "pays": r.get("origin_country") or [], "titres": set()})
            serie["titres"] |= {r.get("name"), r.get("original_name")} - {None, ""}
    niveaux: dict = {titres.MEME: [], titres.DOUTE: []}
    sans_annee = local._replace(annee="")
    for numero, serie in trouvees.items():
        verdicts = {titres.comparer_titres(sans_annee, titres.lire(f"{t} {serie['annee']}".strip(), "film")
                                           ._replace(annee="")) for t in serie["titres"]}
        for niveau in niveaux:
            if niveau in verdicts:
                niveaux[niveau].append(numero)
                break
    # Un pays écrit rend tout titre « doute » : les deux niveaux sont alors regardés ensemble
    retenues = niveaux[titres.MEME] or niveaux[titres.DOUTE]
    if local.pays:
        voulu = {"UK": "GB"}.get(local.pays, local.pays)
        retenues = [n for n in niveaux[titres.MEME] + niveaux[titres.DOUTE]
                    if voulu in trouvees[n]["pays"]] or retenues
    if not local.annee:
        return retenues, ""
    if meme_annee := [n for n in retenues if trouvees[n]["annee"] == local.annee]:
        return meme_annee, ""
    return retenues, local.annee


def _en_cours(episodes: list, jour: date) -> bool:
    """La saison est peut-être encore diffusée : TMDB n'annonce pas toujours la suite."""
    dernier = max(episodes, key=lambda e: e["episode_number"])
    if dernier.get("episode_type") == "finale":
        return False
    # Même si tout est sorti le même jour : TMDB peut n'avoir encore que le début
    return (dernier.get("air_date") or "9999") >= (jour - timedelta(days=_DIFFUSION_J)).isoformat()


def _juger(pack: Pack, serie: int, annee: str, demander, jour: date) -> "dict | None":
    """Verdict pour cette série ; lève ``Absent`` si elle n'a pas ces saisons."""
    sur_tmdb: dict = {}
    if pack.saisons is None:        # intégrale : toutes les saisons déjà sorties
        for s in demander(f"tv/{serie}", {"language": "fr-FR"}).get("seasons") or []:
            if not s.get("season_number") or not s.get("episode_count"):
                continue
            if not s.get("air_date"):       # sortie ou non ?
                return _a_verifier()
            if s["air_date"] <= jour.isoformat():
                sur_tmdb[s["season_number"]] = s["episode_count"]
        if not sur_tmdb:
            raise Absent
        voulues = set(sur_tmdb)
    else:
        voulues = set(pack.saisons)
    if set(pack.episodes) - voulues:
        return _a_verifier()

    n, sur, annees = 0, 0, set()
    en_cours = False
    for saison in sorted(voulues):
        presents = pack.episodes.get(saison, set())
        if not presents and saison in sur_tmdb:
            sur += sur_tmdb[saison]
            continue
        episodes = [e for e in demander(f"tv/{serie}/season/{saison}", {"language": "fr-FR"})
                    .get("episodes") or [] if e.get("episode_number")]
        if not episodes:
            raise Absent
        attendus = {e["episode_number"] for e in episodes}
        if presents - attendus:     # numérotés autrement
            return _a_verifier()
        dates = {e.get("air_date") or "" for e in episodes}
        if dates == {""}:           # rien ne dit si la saison est finie
            return _a_verifier()
        annees |= {d[:4] for d in dates}
        n, sur = n + len(presents), sur + len(attendus)
        en_cours = en_cours or _en_cours(episodes, jour)
    if annee and annee not in annees:
        raise Absent
    if n < sur:
        return {"raison": INCOMPLETE, "n": n, "sur": sur}
    return {"raison": EN_COURS} if en_cours else None


def verifier(pack: "Pack | None", demander, jour: "date | None" = None, numero: int = 0) -> "dict | None":
    """Pourquoi le pack ne doit pas partir seul ; ``None`` : il peut.

    ``demander(chemin, parametres)`` : la réponse JSON de TMDB ; lève ``Absent`` ou ``Panne``.
    ``numero`` : la série, si elle est déjà connue.
    """
    if pack is None:
        return None
    if not pack.lisible or not pack.episodes:
        return _a_verifier()
    jour = jour or date.today()
    try:
        series, annee = _series(pack, demander, numero)
        if len(series) > _HOMONYMES_MAX:
            return _a_verifier()
        verdicts = []
        for serie in series:
            try:
                verdicts.append(_juger(pack, serie, annee, demander, jour))
            except Absent:
                continue
    except Absent:
        return _a_verifier()
    except Panne:
        return {"raison": PANNE, "panne": True}
    if not verdicts or any(v != verdicts[0] for v in verdicts):
        return _a_verifier()
    return verdicts[0]


def texte(verdict: dict) -> str:
    return TEXTES[verdict["raison"]].format(**verdict)
