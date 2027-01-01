# -*- coding: utf-8 -*-
"""Journal des résultats : les mêmes événements que ``common/journal.py``, sous Windows aussi.

Le dashboard le relit avec ``web/core/resultats.py``, sans changement. Étapes d'une
release : « preparee », « envoi » (écrite AVANT de partir), « en_ligne », « progres »,
« fin » ; et « question » (voir ``questions.py``).

Le journal garde la règle « jamais deux envois » : ``Release.envoi()`` refuse une release
déjà partie, ou qui a pu partir, même dans un lancement précédent du même job.
"""
import importlib.util
import json
import os
import re
from datetime import datetime
from pathlib import Path

from moteur.tronc.verrou import identite

VERSION = 1
RESULTATS = frozenset({"en_seed", "pas_en_seed", "refuse", "doublon", "ignore", "erreur",
                       "incertain", "a_confirmer"})
_LIENS_RE = re.compile(r"https?://[^\s'\"<>)]+")
_BINAIRE = getattr(os, "O_BINARY", 0)  # Windows : sans lui, « \n » deviendrait « \r\n »


class EnvoiInterdit(RuntimeError):
    """Cet envoi ne doit pas partir ; le message dit pourquoi."""


class DejaPartie(EnvoiInterdit):
    """Un envoi précédent est parti, ou a pu partir : c'est lui qui compte."""


def _charger_masquer():
    """Par son chemin : ``import common`` lirait la configuration."""
    chemin = Path(__file__).resolve().parents[2] / "common" / "resultat.py"
    spec = importlib.util.spec_from_file_location("_moteur_resultat", chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.masquer


_masquer = _charger_masquer()


def propre(texte) -> str:
    """Ni clé, ni lien, dans ce qui est gardé ou montré."""
    return _LIENS_RE.sub("<lien>", _masquer(texte or ""))


def propres(valeur):
    """``propre()`` sur tous les textes d'une précision (liste ou dictionnaire compris)."""
    if isinstance(valeur, str):
        return propre(valeur)
    if isinstance(valeur, dict):
        return {cle: propres(v) for cle, v in valeur.items()}
    if isinstance(valeur, (list, tuple)):
        return [propres(v) for v in valeur]
    return valeur


class Journal:
    def __init__(self, fichier: "str | Path", run: int = 0):
        self.fichier, self.run = Path(fichier), run
        self._numero = None

    def ecrire(self, etape: str, **champs) -> bool:
        """Ajoute une ligne et la force sur le disque. Faux si c'est impossible."""
        evenement = {"version": VERSION, "date": datetime.now().astimezone().isoformat(),
                     "run": self.run, "etape": etape, **champs}
        try:
            ligne = (json.dumps(evenement) + "\n").encode("ascii")
            fd = os.open(self.fichier, os.O_RDWR | os.O_APPEND | os.O_CREAT | _BINAIRE, 0o600)
            try:
                # Une ligne précédente tronquée ne doit pas avaler celle-ci
                if os.lseek(fd, 0, os.SEEK_END):
                    os.lseek(fd, -1, os.SEEK_END)
                    if os.read(fd, 1) != b"\n":
                        ligne = b"\n" + ligne
                while ligne:
                    ligne = ligne[os.write(fd, ligne):]
                os.fsync(fd)
            finally:
                os.close(fd)
        except (OSError, TypeError, ValueError):
            return False
        return True

    def evenements(self) -> "list[dict] | None":
        """Tout ce qui est écrit, lignes tronquées sautées. ``None`` : illisible."""
        try:
            octets = self.fichier.read_bytes()
        except FileNotFoundError:
            return []
        except OSError:
            return None
        lus = []
        for ligne in octets.split(b"\n"):
            try:
                evenement = json.loads(ligne)
            except ValueError:
                continue
            if isinstance(evenement, dict):
                lus.append(evenement)
        return lus

    def partie(self, chemin: str) -> bool:
        """Cette release est partie, ou a pu partir, d'après ce journal. Illisible : oui.

        Comparée comme par le verrou : un lien vers le même fichier est la même release.
        """
        evenements = self.evenements()
        if evenements is None:
            return True
        parties, memes = set(), {chemin, identite(chemin)}
        for ev in evenements:
            cle = (ev.get("run"), ev.get("release"))
            if ev.get("etape") in ("envoi", "en_ligne"):
                note = str(ev.get("chemin") or "")
                if note in memes or identite(note) in memes:
                    parties.add(cle)
            elif ev.get("etape") == "fin" and ev.get("envoi_parti") is False:
                parties.discard(cle)  # le moteur sait que rien n'est parti
        return bool(parties)

    def release(self, nom: str, chemin: str, **champs) -> "Release":
        """Numérote une release et la note (« preparee »). ``EnvoiInterdit`` : journal illisible."""
        if self._numero is None:
            # Après ceux d'un lancement précédent : un numéro repris effacerait son envoi
            evenements = self.evenements()
            if evenements is None:
                raise EnvoiInterdit("journal illisible")
            numeros = [ev.get("release") for ev in evenements if ev.get("run") == self.run]
            self._numero = max([n for n in numeros if type(n) is int], default=0)
        self._numero += 1
        release = Release(self, self._numero, nom, chemin, **champs)
        release._noter("preparee")
        return release

    def echec_avant_release(self, code) -> None:
        """Le moteur s'arrête avant la moindre release : rien n'a pu être envoyé."""
        if self._numero is None:
            self.ecrire("fin", release=0, nom="", chemin="", resultat="erreur",
                        detail=propre(f"arrêt avant tout envoi (code {code})"))


class Release:
    """Une release suivie dans le journal, de sa préparation à son résultat."""

    def __init__(self, journal: Journal, numero: int, nom: str, chemin: str,
                 display_name: str = "", tmdb_id: int = 0):
        self._journal, self.numero = journal, numero
        self.nom, self.chemin = nom, os.path.abspath(chemin) if chemin else ""
        self.display_name, self.tmdb_id, self.tracker_id = display_name, tmdb_id, ""
        self.envoi_parti = self.acceptee = False    # parti, ou peut-être ; acceptée par le tracker
        self.resultat = None

    def _noter(self, etape: str, **champs) -> bool:
        return self._journal.ecrire(
            etape, release=self.numero, nom=self.nom, chemin=self.chemin,
            display_name=self.display_name, tmdb_id=self.tmdb_id, tracker_id=self.tracker_id,
            **champs)

    def envoi(self, nom_envoye: str, tracker: str, *, anonyme: bool = False, archive: str = "") -> None:
        """À appeler juste avant d'envoyer. ``EnvoiInterdit`` : ne rien envoyer."""
        if self.resultat is not None:
            raise EnvoiInterdit("résultat déjà rendu")
        if self.envoi_parti or self._journal.partie(self.chemin):
            raise DejaPartie("déjà envoyée, ou peut-être : à vérifier sur le tracker")
        if not self._noter("envoi", nom_envoye=nom_envoye, tracker=propre(tracker), anonyme=anonyme,
                           archive=os.path.abspath(archive) if archive else ""):
            raise EnvoiInterdit("envoi impossible à noter dans le journal")
        self.envoi_parti = True

    def en_ligne(self, tracker_id: str, **precisions) -> None:
        """Acceptée par le tracker. ``precisions`` : nom_enregistre, corrections."""
        self.envoi_parti = self.acceptee = True
        self.tracker_id = str(tracker_id or "")
        self._noter("en_ligne", **{c: propres(v) for c, v in precisions.items() if v})

    def progres(self, phase: str, pourcent: int) -> None:
        self._noter("progres", phase=phase, pourcent=pourcent)

    def fin(self, resultat: str, detail: str = "", *, rien_parti: bool = False, **precisions) -> None:
        """Le résultat, une seule fois. ``rien_parti`` : le tracker prouve qu'il n'a rien créé.

        ``precisions`` : motif, existants, attendre, a_reverifier, deja, panne_tracker.
        """
        if resultat not in RESULTATS:
            raise ValueError(f"résultat inconnu : {resultat}")
        if self.resultat is not None:
            raise RuntimeError("résultat déjà rendu")
        if rien_parti and (self.acceptee or resultat in ("incertain", "en_seed", "pas_en_seed")):
            raise ValueError(f"« {resultat} » veut dire qu'un envoi est parti, ou a pu partir")
        self.resultat = resultat
        if rien_parti:
            self.envoi_parti = False
        if resultat == "incertain":
            precisions = {"a_reverifier": True, "attendre": 0, **precisions}
        self._noter("fin", resultat=resultat, detail=propre(detail), envoi_parti=self.envoi_parti,
                    **{c: propres(v) for c, v in precisions.items() if v or c in ("a_reverifier", "attendre")})
