# -*- coding: utf-8 -*-
"""Deux noms de release parlent-ils de la même œuvre ? Titres seuls, sans réseau ni configuration.

``lire`` découpe le titre écrit dans un nom, ``comparer_titres`` rend ``meme``, ``doute`` ou
``autre``. Au moindre doute : ``doute``, l'utilisateur tranche. Comme ``comparaison.py``, ce
module est chargé par son chemin par le dashboard : aucun import du projet.
"""
import re
import unicodedata
from functools import lru_cache
from typing import NamedTuple

MEME, DOUTE, AUTRE = "meme", "doute", "autre"


class Titre(NamedTuple):
    ecrit: str              # le titre tel qu'il est écrit, séparateurs en espaces
    entiers: frozenset      # le titre collé (« thelastofus »), avec et sans étiquette de tête
    elements: tuple         # mots (str) et nombres (« 1.11 » : float), sans article de tête ni pays
    article: str
    pays: str               # "US", "UK"… ou ""
    annee: str
    saison: "int | None" = None

    @property
    def mots(self) -> str:
        return " ".join(e for e in self.elements if isinstance(e, str))

    @property
    def nombres(self) -> tuple:
        return tuple(e for e in self.elements if not isinstance(e, str))


@lru_cache(maxsize=20_000)
def _deviner(nom: str) -> dict:
    from guessit import guessit
    return dict(guessit(nom))


# ── Où finit le titre ────────────────────────────────────────────────────────
_AVANT, _APRES = r"(?<![A-Za-z0-9])", r"(?![A-Za-z0-9])"
_ANNEE_RE = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d|[pi]\b|x\d)")
_INTEGRALE = rf"{_AVANT}(?:L\W)?INTEGRALE{_APRES}"
# Dans un film, « Saison 2 » ou « E05 » peuvent être du titre (« Open Season 2 »)
_MARQUE_FILM_RE = re.compile(rf"{_AVANT}S\d\d(?:[ ._-]?E\d+)*{_APRES}|{_INTEGRALE}", re.I)
_MARQUE_RE = re.compile(
    rf"{_AVANT}(?:S\d{{1,2}}(?:[ ._-]?E\d+|{_APRES})|EP?\d{{1,4}}{_APRES}|\d{{1,2}}x\d{{2,3}}{_APRES}"
    rf"|(?:Saisons?|Seasons?)[ ._-]*\d{{1,2}}{_APRES}|(?:19|20)\d\d[ .-]\d\d[ .-]\d\d{_APRES})|{_INTEGRALE}", re.I)
_SAISON_RE = re.compile(rf"{_AVANT}(?:S|(?:Saisons?|Seasons?)[ ._-]*)(\d{{1,2}})(?!\d)", re.I)
# Jamais dans un titre
_TECHNIQUE_RE = re.compile(
    rf"{_AVANT}(?:\d{{3,4}}[pi]|\d{{3,4}}x\d{{3,4}}|[HX][ .]?26[45]|HEVC|AVC|AV1|WEB[ ._-]?(?:DL|RIP)|BLU[ .-]?RAY"
    rf"|(?:B[DR]|DVD|TV|VHS|SAT)RIP|[HPS]DTV|HDCAM|DVDSCR|DVD[59]|MPEG2|XVID|DIVX|FHD|MHD|HDLIGHT|4KLIGHT){_APRES}", re.I)
# Peuvent être des mots du titre : ne comptent que sans année (« Charlotte's Web 2006 »)
_AMBIGU_RE = re.compile(
    rf"{_AVANT}(?:WEB|web|4K|UHD|HDR\w*|DV|DVD|REMUX|NF|AMZN|DSNP|HMAX|ATVP|NTSC|VOD|DVB|PAL(?=[ ._-]+(?:DVD|MPEG))"
    rf"|(?i:MULTI\d*|VOSTFR|TRUEFRENCH|SUBFRENCH|VF[FQI2])){_APRES}")

_EDITION = (
    r"(?:THE[\W_]+)?(?:EXTENDED|DIRECTOR\W?S|FINAL|THEATRICAL|ALTERNATIVE|ULTIMATE|SPECIAL|LIMITED|ANNIVERSARY|UNCENSORED"
    r"|COLLECTOR(?:\W?S)?)[\W_]+(?:CUT|EDITION|VERSION)|EXTENDED|THEATRICAL|UNRATED|UNCUT|UNCENSORED|REMASTER(?:ED|ISEE?)"
    r"|RESTORED|VERSION[\W_]+(?:LONGUE|CINEMA|INTEGRALE|RESTAUREE)|EDITION[\W_]+SPECIALE|OPEN[\W_]+MATTE|IMAX|3D"
    r"|CRITERION|REPACK\d*|PROPER|RERIP|HYBRID|CUSTOM|INTERNAL|COMPLETE|READNFO")
_LANGUE = (
    r"MULTI\d*(?:[\W_]*SUBS?)?|VOST(?:FR)?|VFSTFR|VF[FQIB2]?|VO[FQ]?|TRUEFRENCH|SUBFRENCH|FRENCH|FR"
    r"|DUBBED|SUBBED|FASTSUB|FANSUB")
_IMAGE_SON = (
    r"4K|UHD|SDR|HDR\w*|DV|DOVI|10BITS?|(?:BD)?REMUX|NF|AMZN|DSNP|HMAX|ATVP"
    r"|(?:AAC|E?AC-?3|DTS|DD[P+]?)(?:[ .]?\d[ .]\d)?")
# Tags ou vrais mots du titre (« Johnny English ») : gardés, mais ils ne séparent pas deux titres
_FLOUS = r"ENGLISH|GERMAN|ITALIAN|SPANISH|NORDIC|JAPANESE|KOREAN|ENG|GER|ITA|ESP|DUAL|REDUX|LIMITED|DOC"
_EDITION_RE = re.compile(rf"{_AVANT}(?:{_EDITION}){_APRES}", re.I)
_FIN_RE = re.compile(rf"[\W_]+(?:{_EDITION}|{_LANGUE}|{_IMAGE_SON})(?:[\W_]+(?:ET|AND))?[\W_]*$", re.I)
_FIN_FLOUE_RE = re.compile(rf"{_FIN_RE.pattern}|[\W_]+(?:{_FLOUS})$", re.I)
# En minuscules, « us » est un mot ; « FR » seul est une langue
_CODES_PAYS = "USA?|UK|GB|AU|CA|NZ|IE|SE|DK|NL|BE|DE|ES|IT|PL|BR|MX|JP|KR"
_MEME_PAYS = {
    "USA": "US", "GB": "UK", "AUSTRALIA": "AU", "CANADA": "CA", "FRANCE": "FR", "ITALIA": "IT", "ITALY": "IT",
    "ESPANA": "ES", "SPAIN": "ES", "GERMANY": "DE", "SWEDEN": "SE", "DENMARK": "DK", "BELGIQUE": "BE",
}
_PAYS_RE = re.compile(
    rf"(?:[\W_]+({_CODES_PAYS}|(?i:{'|'.join(list(_MEME_PAYS)[2:])}))|[\W_]*\(((?i:{_CODES_PAYS}|FR))\))[\W_]*$")

_ARTICLES = frozenset(("the", "a", "an", "le", "la", "les", "l", "un", "une", "des"))
# « {tmdb-27205} », « [tvdbid=1234] », « (imdb tt1375666) »
_IDENTIFIANT_RE = re.compile(r"(?<![A-Za-z0-9])[\[({]?\s*(?:tmdb|tvdb|imdb)(?:id)?[\s._=:-]*(?:tt)?\d+\s*[\])}]?", re.I)
_ETIQUETTE_RE = re.compile(r"^\s*(?:\[[^\]]*\][\s._-]*)+")


def _sans_accents(texte: str) -> str:
    lettres = []
    for c in unicodedata.normalize("NFD", texte or ""):
        # Accents des lettres latines seulement : ailleurs la marque change la lettre
        if not (unicodedata.combining(c) and lettres and lettres[-1].isascii()):
            lettres.append(c)
    return unicodedata.normalize("NFC", "".join(lettres))


def _decouper(texte: str) -> list:
    """Mots du titre ; « & », « and » et « et » entre deux mots ne comptent pas."""
    texte = unicodedata.normalize("NFKC", texte).lower().replace("œ", "oe").replace("æ", "ae").replace("&", " and ")
    mots = re.findall(r"[^\W_]+", texte)
    return [m for i, m in enumerate(mots) if m not in ("and", "et") or i in (0, len(mots) - 1)]


def _a_un_titre(texte: str) -> bool:
    return any(mot not in _ARTICLES for mot in _decouper(texte))


def _premier(motif, nom: str) -> int:
    """Début du premier tag placé après du texte, sinon la fin du nom."""
    return next((m.start() for m in motif.finditer(nom) if re.search(r"[^\W_]", nom[:m.start()])), len(nom))


def _debut_episode(nom: str, lecture) -> int:
    """Anime : début du numéro final que guessit lit comme un épisode (« Titre - 05 »)."""
    try:
        g = lecture(nom)
    except Exception:
        return len(nom)
    saison, episode = g.get("season"), g.get("episode")
    episode = episode[0] if isinstance(episode, list) and episode else episode
    if not isinstance(episode, int):
        return len(nom)
    # guessit coupe « 1085 » en saison 10, épisode 85
    ecritures = [str(episode)] + ([f"{saison}{episode:02d}"] if isinstance(saison, int) else [])
    return _premier(re.compile(rf"(?<![^\W_])(?:EP(?:ISODE)?[\W_]*)?0*(?:{'|'.join(ecritures)})(?:v\d)?(?![^\W_])", re.I), nom)


def _couper(nom: str, genre: str, lecture) -> tuple:
    """(titre, année, ce qui suit l'année d'une série) d'un nom sans étiquette."""
    limite = len(nom)
    if genre == "film":
        limite = _premier(_MARQUE_FILM_RE, nom)
    else:
        marque = _MARQUE_RE.search(nom)
        limite = marque.start() if marque else _debut_episode(nom, lecture)
    serie = limite < len(nom)
    nom = nom[:limite]
    technique = _TECHNIQUE_RE.search(nom)
    technique = technique.start() if technique else len(nom)
    annees = [m for m in _ANNEE_RE.finditer(nom) if re.search(r"[^\W_]", nom[:m.start()])]
    if not annees:
        return nom[:min(technique, _premier(_AMBIGU_RE, nom))], "", ""
    # « Akira 1988 Remastered 2019 » : l'année du film précède l'édition
    tags = min(technique, _premier(_EDITION_RE, nom))
    annee = ([m for m in annees if m.start() < tags] or annees)[-1]
    return nom[:min(annee.start(), technique)], annee.group(), nom[annee.end():] if serie else ""


# ── Nombres du titre ─────────────────────────────────────────────────────────
_PREFIXES = frozenset(("part", "pt", "partie", "vol", "volume", "chapter", "chapitre", "episode", "volet"))
_PREFIXE_COLLE_RE = re.compile(rf"(?:{'|'.join(sorted(_PREFIXES, key=len, reverse=True))})(\d{{1,3}})")
_ROMAINS = {r: i for i, r in enumerate(
    "i ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx".split(), 1)}
# Seules, ces lettres sont aussi des mots (« Malcolm X », « Batman v Superman »)
_LETTRES = {"i": 1, "v": 5, "x": 10}
_EN_LETTRES = {"one": 1, "un": 1, "two": 2, "deux": 2, "three": 3, "trois": 3}
_ORDINAUX = {
    "premier": 1, "premiere": 1, "first": 1, "1er": 1, "1ere": 1,
    "deuxieme": 2, "second": 2, "seconde": 2, "2e": 2, "2eme": 2,
    "troisieme": 3, "third": 3, "3e": 3, "3eme": 3,
}


def _elements(mots: list) -> tuple:
    """« chapter 4 », « IV » et « 4 » deviennent le même nombre ; jamais le premier mot seul."""
    trouves, i = [], 0
    while i < len(mots):
        mot, suivant = mots[i], mots[i + 1] if i + 1 < len(mots) else ""
        colle = _PREFIXE_COLLE_RE.fullmatch(mot)
        valeur, pris = None, 1
        if mot in _PREFIXES and suivant:
            valeur = int(suivant) if suivant.isdecimal() else _ROMAINS.get(suivant) or _EN_LETTRES.get(suivant)
            pris = 2 if valeur is not None else 1
        elif mot in _ORDINAUX and suivant in _PREFIXES:
            valeur, pris = _ORDINAUX[mot], 2
        elif colle:
            valeur = int(colle.group(1))
        elif i and mot.isdecimal():
            valeur = int(mot)
            if len(mot) < 3 and suivant.isdecimal() and len(suivant) < 3:   # « Evangelion 1.11 »
                valeur, pris = float(f"{mot}.{suivant}"), 2
        elif i and (mot not in _LETTRES or mot == "v" and not suivant):
            valeur = _ROMAINS.get(mot)
        trouves.append(mot if valeur is None else valeur)
        i += pris
    return tuple(trouves)


def _pays(trouve) -> str:
    pays = (trouve.group(1) or trouve.group(2)).upper() if trouve else ""
    return _MEME_PAYS.get(pays, pays)


def _ecrit(nom: str, mots: list) -> str:
    """Les mots du titre avec les accents du nom."""
    origine = re.findall(r"(?:[^\W_]|[\u0300-\u036f])+|&", nom)     # accents combinants gardés
    nus = [_sans_accents(m) for m in origine]
    debut = next((i for i in range(len(nus)) if nus[i:i + len(mots)] == mots), None)
    return " ".join(mots if debut is None else origine[debut:debut + len(mots)])


# ── Lecture ──────────────────────────────────────────────────────────────────
@lru_cache(maxsize=20_000)
def lire(nom: str, genre: str = "", lecture=_deviner) -> Titre:
    """Le titre écrit dans *nom*. *genre* : celui de la release locale (``Fiche.genre``), pour
    les deux noms comparés ; « film » ne cherche ni saison ni épisode."""
    complet = _IDENTIFIANT_RE.sub(" ", nom[:300])
    nom = re.sub(r"\.(mkv|mp4|avi|m2ts|ts)$", "", _sans_accents(complet).strip(), flags=re.I)
    etiquette = _ETIQUETTE_RE.match(nom)
    debut = etiquette.group() if etiquette else ""
    texte, annee, suite = _couper(nom[len(debut):], genre, lecture)
    if debut and not re.search(r"[^\W\d_]", texte):     # « [REC].2007 » : c'est le titre
        debut = ""
        texte, annee, suite = _couper(nom, genre, lecture)

    pays = _pays(_PAYS_RE.search(suite))    # « The.Office.2005.US.S01 »
    while True:
        m = _PAYS_RE.search(texte)
        if m and not pays and _a_un_titre(texte[:m.start()]):
            pays = _pays(m)
        else:
            m = _FIN_RE.search(texte)
            if not (m and _a_un_titre(texte[:m.start()])):
                break
        texte = texte[:m.start()]
    entier = "".join(_decouper(f"{texte} {pays}"))
    mots = _decouper(texte)
    article = mots.pop(0) if len(mots) > 1 and mots[0] in _ARTICLES else ""
    entiers = {entier, "".join(_decouper(debut)) + entier} if entier else ()
    saison = None if genre == "film" else _SAISON_RE.search(nom)
    return Titre(_ecrit(complet, re.findall(r"[^\W_]+|&", texte)), frozenset(entiers), _elements(mots), article, pays, annee,
                 int(saison.group(1)) if saison else None)


def completer(titre: Titre, disque: Titre) -> Titre:
    """Le nom d'envoi peut avoir perdu « Part1 » ou « US » : repris du nom sur le disque."""
    if titre.mots.replace(" ", "") != disque.mots.replace(" ", ""):
        return titre
    base = titre if titre.nombres or not disque.nombres else disque
    pays = titre.pays or disque.pays
    entiers = base.entiers if base.pays or not pays else frozenset(e + pays.lower() for e in base.entiers)
    return titre._replace(entiers=entiers, elements=base.elements, pays=pays)


# ── Comparaison ──────────────────────────────────────────────────────────────
def _aligner(titre: Titre, autre: Titre) -> Titre:
    """« Saw X » face à « Saw 10 » : la lettre seule est un nombre si l'autre nom l'écrit."""
    return titre._replace(elements=tuple(
        _LETTRES[e] if i and e in _LETTRES and _LETTRES[e] in autre.nombres and _LETTRES[e] not in titre.nombres else e
        for i, e in enumerate(titre.elements)))


def _places(titre: Titre) -> dict:
    """{place: nombres} ; la place est le nombre de lettres qui précèdent, ou « fin »."""
    places, lettres, total = {}, 0, len(titre.mots.replace(" ", ""))
    for e in titre.elements:
        if isinstance(e, str):
            lettres += len(e)
        else:
            place = "fin" if lettres == total else lettres
            places[place] = places.get(place, ()) + (e,)
    return places


def _entiers(nombres: tuple) -> list:
    return [int(n) for n in nombres]


def _opposes(a: Titre, b: Titre) -> bool:
    """Des nombres différents à la même place, en même quantité. « 1.0 » et « 1.11 » ne s'opposent
    pas, et « 2049 » ou « 1984 » n'est pas un numéro de suite."""
    ici, la = _places(a), _places(b)
    return any(len(ici[p]) == len(la[p]) and _entiers(ici[p]) != _entiers(la[p]) and max(ici[p] + la[p]) < 1000
               for p in ici.keys() & la.keys())


def _reste(ici: tuple, la: tuple) -> "tuple | None":
    """Nombres écrits d'un seul côté, None si l'un ne contient pas l'autre."""
    court, long = sorted((ici, la), key=len)
    reste = list(long)
    for n in court:
        if n not in reste:
            return None
        reste.remove(n)
    return tuple(reste)


def _suite_ecrite(a: Titre, b: Titre) -> bool:
    """Un numéro qui finit un seul des deux titres : « Long Night 2 » et « Long Night ».
    Pas le « 1 », souvent omis, ni la saison répétée (« Stranger Things 4 S04 »)."""
    ici, la = _places(a), _places(b)
    if {p for p in ici.keys() | la.keys() if ici.get(p) != la.get(p)} != {"fin"}:
        return False
    ici, la = ici.get("fin", ()), la.get("fin", ())
    if _entiers(ici) == _entiers(la):
        return False
    return not set(_reste(ici, la) or (0,)) <= {1, a.saison, b.saison} - {0}


def _coeur(mots: str) -> str:
    """Les mots du titre sans ceux de la fin qui peuvent être des tags."""
    while m := _FIN_FLOUE_RE.search(mots):
        mots = mots[:m.start()]
    return mots


def _proches(ici: str, la: str) -> bool:
    from thefuzz import fuzz
    return fuzz.ratio(ici, la) > 95


def comparer_titres(a: Titre, b: Titre) -> str:
    """``meme``, ``doute`` ou ``autre`` ; l'ordre des deux titres ne compte pas."""
    if a.annee and b.annee and a.annee != b.annee:
        # « Wonder Woman 1984 » : l'année lue est peut-être la fin du titre
        dans_le_titre = any(x.annee and entier + x.annee in y.entiers for x, y in ((a, b), (b, a)) for entier in x.entiers)
        return DOUTE if dans_le_titre else AUTRE
    if a.entiers & b.entiers:
        return MEME
    if not a.entiers or not b.entiers:
        return DOUTE
    meme_annee = bool(a.annee) and a.annee == b.annee
    a, b = _aligner(a, b), _aligner(b, a)
    ici, la = a.mots.replace(" ", ""), b.mots.replace(" ", "")
    pays = a.pays, b.pays
    doute = False
    if ici != la:
        if ici + a.pays.lower() == la + b.pays.lower():     # « THE LAST OF US » : pas un pays
            pays = "", ""
        elif _coeur(a.mots).replace(" ", "") == _coeur(b.mots).replace(" ", "") or _proches(a.mots, b.mots):
            doute = True
        else:
            return AUTRE
    if all(pays) and pays[0] != pays[1]:
        return AUTRE
    if a.nombres != b.nombres:
        if _opposes(a, b) or not meme_annee and _suite_ecrite(a, b):
            return AUTRE
        doute = True
    if pays[0] != pays[1]:
        doute = True
    if a.article != b.article and (a.article and b.article or not meme_annee):
        doute = True
    return DOUTE if doute else MEME


def mots_seuls(a: Titre, b: Titre) -> bool:
    """Deux titres ``autre`` : est-ce par leurs mots seulement, sans année, pays ni nombre opposé ?"""
    if a.annee and b.annee and a.annee != b.annee or a.pays and b.pays and a.pays != b.pays:
        return False
    a, b = _aligner(a, b), _aligner(b, a)
    # « 21 Jump Street » et « 22 Jump Street » : le premier mot aussi peut être un nombre
    premiers = {str(t.elements[0]) for t in (a, b) if t.elements and str(t.elements[0]).isdecimal()}
    return a.nombres == b.nombres and len(premiers) < 2


def numeros_opposes(a: Titre, b: Titre) -> bool:
    """Même numéro TMDB, mais « Partie 1 » et « Partie 2 » du même titre : deux œuvres."""
    if a.entiers & b.entiers:
        return False
    a, b = _aligner(a, b), _aligner(b, a)
    return a.mots.replace(" ", "") == b.mots.replace(" ", "") and _opposes(a, b)


# ── Recherche ────────────────────────────────────────────────────────────────
def plus_large(devine: str, mots: str) -> bool:
    """Le titre lu par guessit oublie-t-il un mot de *mots* ? (« www site com inception »)"""
    lus = _decouper(_sans_accents(devine))
    return bool(lus) and not set(mots.split()) <= set(lus)


def mots_cherches(titre: Titre) -> tuple:
    """(mots à chercher d'abord, titre tel qu'écrit s'il diffère) ; vide sans titre.

    Les premiers oublient ce qui s'écrit de plusieurs façons : article, « et », numéro, pays."""
    mots = _decouper(titre.ecrit)
    if titre.article:
        mots = mots[1:]
    for large in (titre.mots, _coeur(titre.mots)):
        if sum(c.isalpha() for c in large) >= 4:
            mots = large.split()
    large = " ".join(mots)
    return tuple(filter(None, (large, titre.ecrit if titre.ecrit.lower() != large else "")))
