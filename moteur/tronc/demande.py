# -*- coding: utf-8 -*-
"""La demande d'envoi : un fichier JSON écrit par le dashboard, lu par le moteur.

Elle remplace les options de la ligne de commande et les variables ``U3D_*``. Jamais de
clé ni de mot de passe : le moteur les lit dans la configuration. Un champ inconnu ou d'un
autre genre que prévu est refusé : un accord mal lu ne doit pas laisser partir un envoi.
"""
import json
import os
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

VERSION = 1
GENRES = ("", "movie", "tv")
CATEGORIES = ("video", "jeu", "livre")


class DemandeInvalide(ValueError):
    """La demande ne peut pas être suivie : rien ne part."""


@dataclass(frozen=True)
class Demande:
    chemin: str                  # fichier ou dossier à envoyer, en entier
    journal: str                 # journal des résultats du job
    run: int = 0                 # rang de la commande dans le job
    categorie: str = "video"
    nom: str = ""                # nom choisi pour ``chemin``
    noms: dict = field(default_factory=dict)            # {chemin ou nom de dossier: nom choisi}
    noms_confirmes: list = field(default_factory=list)  # seuls ces noms passent malgré un doute
    tmdb_id: int = 0
    tmdb_genre: str = ""
    tmdb_origine: str = ""
    doublons_confirmes: list = field(default_factory=list)  # numéros montrés et acceptés
    dossiers_source: list = field(default_factory=list)     # jamais pris pour un dossier de série
    auto: bool = False           # envoi automatique : personne ne répondra
    confirmer: bool = False      # demander un accord avant chaque envoi

    def __post_init__(self):
        for champ in fields(self):
            valeur = getattr(self, champ.name)
            if type(valeur) is not champ.type:  # exact : True n'est pas un entier
                raise DemandeInvalide(f"{champ.name} : {champ.type.__name__} attendu")
        textes = [*self.noms, *self.noms.values(), *self.noms_confirmes,
                  *self.doublons_confirmes, *self.dossiers_source]
        if not all(isinstance(t, str) for t in textes):
            raise DemandeInvalide("une liste contient autre chose que du texte")
        for nom in ("chemin", "journal"):
            if not os.path.isabs(getattr(self, nom)):
                raise DemandeInvalide(f"{nom} : chemin complet attendu")
        if self.tmdb_genre not in GENRES:
            raise DemandeInvalide("tmdb_genre : movie ou tv attendu")
        if self.categorie not in CATEGORIES:
            raise DemandeInvalide("categorie inconnue")
        if self.run < 0 or self.tmdb_id < 0:
            raise DemandeInvalide("nombre négatif")
        if self.auto and self.confirmer:
            raise DemandeInvalide("un envoi automatique ne peut pas demander d'accord")

    def ecrire(self, fichier: "str | Path") -> None:
        """Écrit d'un coup : le moteur ne lit jamais une demande à moitié écrite."""
        fichier = Path(fichier)
        provisoire = fichier.with_name(f"{fichier.name}.{uuid.uuid4().hex}.tmp")
        try:
            fd = os.open(provisoire, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with open(fd, "w", encoding="ascii") as sortie:
                json.dump({"version": VERSION, **asdict(self)}, sortie)
            os.replace(provisoire, fichier)
        finally:
            provisoire.unlink(missing_ok=True)

    @classmethod
    def lire(cls, fichier: "str | Path") -> "Demande":
        try:
            lu = json.loads(Path(fichier).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise DemandeInvalide(f"demande illisible ({type(exc).__name__})") from None
        if not isinstance(lu, dict) or lu.pop("version", None) != VERSION:
            raise DemandeInvalide("demande écrite par une autre version")
        try:
            return cls(**lu)
        except TypeError:  # champ inconnu ou obligatoire absent
            raise DemandeInvalide("demande incomplète, ou écrite par une autre version") from None
