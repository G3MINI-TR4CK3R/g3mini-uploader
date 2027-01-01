# -*- coding: utf-8 -*-
"""Compare deux moteurs d'envoi sur le même scénario, avec les mêmes faux services.

``relever(run)`` décrit ce qu'un lancement a fait, en cinq parties ; ``ecarts(a, b)``
donne chaque différence sous la forme « partie.chemin : a → b » (aucune : []).

- ``formulaire`` : chaque envoi reçu par le tracker, dans l'ordre (champs, NFO, compte),
  et les clés qui ont servi à lire ;
- ``torrent``    : le .torrent envoyé, en entier, et ceux laissés dans l'archive ;
- ``seed``       : tout ce qui est demandé au client hors lecture, et les torrents présents ;
- ``journal``    : les événements lus par le dashboard, et ceux déjà écrits quand chaque
  envoi arrive au tracker (« envoi » doit y être : c'est lui qui interdit un second envoi) ;
- ``resultat``   : code de sortie, fichiers du dossier média et du dossier d'arrivée.

Ne sont effacés que les ports, le dossier temporaire, les dates, et les empreintes tirées
au hasard par le tracker : elles sont remplacées par « tracker:<nom> » (le .torrent qu'il
sert) ou « local:<nom> » (celui qui lui a été envoyé), les seules qui se distinguent.
L'attente demandée après un 429 est un reste de temps : tolérée à ``MARGE`` secondes près.
La console n'est pas comparée, ni le nombre de lectures faites sur le tracker.
"""
import hashlib
import json
import re
from datetime import datetime

import bencode2

import faux_services as banc

PARTIES = ("formulaire", "torrent", "seed", "journal", "resultat")
JOURNAL = "journal.jsonl"
MARGE = 30


def lancer(base, moteur=banc.LANCEUR, journal=JOURNAL, **scenario):
    """``banc.lancer_cli`` avec le journal des résultats, comme le lance le dashboard."""
    variables = {**(scenario.pop("variables", None) or {}), "U3D_RESULT_FILE": str(base / journal)}
    return banc.lancer_cli(base, scenario.pop("reperes", ()), moteur=moteur, variables=variables,
                           **scenario)


def _empreintes(run) -> dict:
    connues = {}
    for champs, joints in run.tracker.formulaires:
        connues[banc.infohash(joints["torrent"])] = f"local:{champs['name']}"
    for release in run.tracker._toutes():
        connues[release["hash_tracker"]] = f"tracker:{release['nom']}"
    return connues


def _condense(octets: bytes) -> str:
    return f"{len(octets)} octets, {hashlib.sha1(octets).hexdigest()}"


class _Releve:
    def __init__(self, run, sans=()):
        self.run, self.sans = run, sans
        self.empreintes = _empreintes(run)
        self.effaces = [(run.tracker.url, "<tracker>"), (f"127.0.0.1:{run.qbit.port}", "<client>"),
                        (str(run.base), "<base>")]

    def neutre(self, valeur):
        """La même valeur sans ce qui change d'un lancement à l'autre."""
        if isinstance(valeur, dict):
            return {self.neutre(c): self.neutre(v) for c, v in valeur.items()}
        if isinstance(valeur, (list, tuple)):
            return [self.neutre(v) for v in valeur]
        if isinstance(valeur, bytes):
            try:
                valeur = valeur.decode()
            except UnicodeDecodeError:
                return _condense(valeur)
        if isinstance(valeur, str):
            for brut, nom in [*self.effaces, *self.empreintes.items()]:
                valeur = valeur.replace(brut, nom)
        return valeur

    def _torrent(self, octets: bytes) -> dict:
        lu = bencode2.bdecode(octets)
        if b"creation date" in lu:
            lu[b"creation date"] = "<date>"
        lu[b"info"][b"pieces"] = _condense(lu[b"info"][b"pieces"])
        return self.neutre(lu)

    def _archive(self, chemin):
        octets = chemin.read_bytes()
        try:
            torrent = bencode2.bdecode(octets)
            empreinte = banc.infohash(octets)
        except Exception:
            return _condense(octets)
        return {"empreinte": self.empreintes.get(empreinte, empreinte),
                "annonce": self.neutre(torrent.get(b"announce", b""))}

    def _fichiers(self, dossier) -> dict:
        return {str(f.relative_to(dossier)): _condense(f.read_bytes()) if f.is_file() else "dossier"
                for f in sorted(dossier.rglob("*"))}

    def formulaire(self):
        tracker = self.run.tracker
        return {"envois": [{"champs": self.neutre(champs),
                            "nfo": self.neutre(joints.get("nfo"))}
                           for champs, joints in tracker.formulaires],
                "parties": [sorted(f"{champ} ({fichier})" if fichier else champ
                                   for champ, fichier in parties) for parties in tracker.parties],
                "comptes": list(tracker.cles_envoi), "adresses": list(tracker.posts),
                "lectures": sorted(f"{genre} : {cle}" for genre, cle in tracker.lectures)}

    def torrent(self):
        archive = self.run.base / "config" / "archive"
        archives: dict = {}
        for f in sorted(archive.rglob("*")):
            if f.is_file():  # remplacée, elle est gardée à côté, avec l'heure dans son nom
                nom = re.sub(r"\.torrent\.\d+$", ".torrent.<heure>", str(f.relative_to(archive)))
                archives.setdefault(nom, []).append(self._archive(f))
        return {"envoyes": [self._torrent(joints["torrent"])
                            for _, joints in self.run.tracker.formulaires],
                "archives": archives}

    def seed(self):
        client = self.run.qbit
        return {"ajouts": [self.neutre(a) for a in client.ajouts],
                "demandes": [self.neutre(demande) for demande in getattr(client, "demandes", ())],
                "presents": [{"empreinte": self.neutre(h),
                              **self.neutre({c: v for c, v in t.items() if c in (
                                  "name", "savepath", "tags", "etat")})}
                             for h, t in client.torrents.items()]}

    def journal(self):
        fichier = self.run.base / JOURNAL
        lignes = fichier.read_text(encoding="utf-8").splitlines() if fichier.exists() else []
        return {"evenements": [self._evenement(ev) for ev in map(json.loads, lignes) if ev.get("etape") not in self.sans],
                "avant_chaque_envoi": [[etape for etape in notes if etape not in self.sans]
                                       for notes in self.run.tracker.notes_avant_envoi]}

    def _evenement(self, evenement) -> dict:
        """Une date absente, illisible ou sans fuseau reste telle quelle : c'est un écart."""
        try:
            if datetime.fromisoformat(evenement["date"]).tzinfo:
                evenement["date"] = "<date>"
        except (KeyError, TypeError, ValueError):
            pass
        return self.neutre(evenement)

    def resultat(self):
        termines = self.run.base / "termines"
        return {"code": self.run.code, "medias": self._fichiers(self.run.medias),
                "arrivee": self._fichiers(termines) if termines.exists() else {}}


def relever(run, sans=()) -> dict:
    """``sans`` : étapes du journal propres au nouveau moteur (avancement, questions)."""
    releve = _Releve(run, sans)
    return {partie: getattr(releve, partie)() for partie in PARTIES}


_ABSENT = type("Absent", (), {"__repr__": lambda self: "(absent)"})()


def ecarts(a, b, chemin="") -> list[str]:
    """Chaque valeur différente entre deux relevés, avec son chemin."""
    if isinstance(a, dict) and isinstance(b, dict):
        paires = [(f"{chemin}.{c}".lstrip("."), a.get(c, _ABSENT), b.get(c, _ABSENT))
                  for c in [*a, *(c for c in b if c not in a)]]
    elif isinstance(a, list) and isinstance(b, list):
        paires = [(f"{chemin}[{i}]", a[i] if i < len(a) else _ABSENT, b[i] if i < len(b) else _ABSENT)
                  for i in range(max(len(a), len(b)))]
    else:
        if chemin.endswith(".attendre") and type(a) is type(b) is int and a and b and abs(a - b) <= MARGE:
            return []
        return [] if type(a) is type(b) and a == b else [f"{chemin} : {a!r} → {b!r}"]
    return [ecart for sous, x, y in paires for ecart in ecarts(x, y, sous)]


def parties_en_ecart(lignes) -> set[str]:
    return {re.match(r"\w+", ligne)[0] for ligne in lignes}
