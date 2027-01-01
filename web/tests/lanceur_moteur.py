# -*- coding: utf-8 -*-
"""Lance le nouveau moteur dans le banc, avec les arguments et variables de ``lanceur_cli.py``.

Ils sont traduits en demandes, puis les variables ``U3D_*`` sont effacées : le moteur ne
doit rien y lire. Un fichier ou un dossier passe par le vrai ``main()`` ; un lot (``-scan``)
donne une demande par release, dans le même moteur.
"""
import json
import os
import sys

import lanceur_cli
import lanceur_tronc

#: Réponse tapée dans la console de la CLI → réponse du dashboard, par question.
REPONSES = {"doublon": {"c": "continuer", "s": "ignorer"}, "envoi": {"o": "oui"}}


class Saisie:
    """Répond aux questions du journal avec les lignes prévues pour la CLI."""

    def __init__(self, journal):
        self._journal, self._lignes = journal, sys.stdin

    def readline(self):
        from common.resultat import ArretUtilisateur
        ligne = self._lignes.readline()
        if not ligne:
            return ""
        with open(self._journal, encoding="utf-8") as fichier:
            question = json.loads(fichier.readlines()[-1])
        texte = ligne.strip()
        if question["code"] == "doublon" and texte == "q":
            raise ArretUtilisateur()
        choix = REPONSES.get(question["code"])
        return json.dumps({"question": question["question"],
                           "reponse": choix.get(texte, question["choix"][-1]) if choix else texte}) + "\n"


def demandes(option, cible, options):
    from moteur.tronc.demande import Demande

    def lire(nom, defaut=""):
        return os.environ.pop(f"U3D_{nom}", "") or defaut

    chemins = [os.path.abspath(cible)]
    if option == "-scan":
        from unit3dup.automode import Auto
        chemins = [os.path.abspath(m.torrent_path) for m in Auto(path=chemins[0]).scan()]
    communs = dict(
        journal=lire("RESULT_FILE"), run=int(lire("RESULT_RUN", "0")), nom=lire("CUSTOM_RELEASE_NAME"),
        noms=json.loads(lire("CUSTOM_NAME_MAP", "{}")), noms_confirmes=json.loads(lire("NOMS_CONFIRMES", "[]")),
        tmdb_id=int(lire("TMDB_ID", "0")), tmdb_genre=lire("TMDB_GENRE"), tmdb_origine=lire("TMDB_ORIGIN"),
        doublons_confirmes=[n for n in lire("DOUBLONS_CONFIRMES").split(",") if n],
        dossiers_source=[d for d in lire("SOURCE_FOLDERS").split(os.pathsep) if d],
        auto=lire("AUTO") == "1", confirmer="-confirm" in options)
    assert not [v for v in os.environ if v.startswith("U3D_")]
    return [Demande(chemin=chemin, **communs) for chemin in chemins]


def executer():
    from common.resultat import ArretUtilisateur, code_de_sortie
    from moteur import __main__ as moteur
    from moteur.tronc import livraison
    from moteur.tronc.journal import Journal

    livrer = livraison.Livreur.livrer

    def suivre(livreur, release, preparer):
        lanceur_tronc._NOM[:] = [release.nom]       # pour les pannes qui visent une release
        return livrer(livreur, release, preparer)

    livraison.Livreur.livrer = suivre
    option, cible, *options = sys.argv[1:]
    a_faire = demandes(option, cible, options)
    verrous = os.path.join(os.environ["HOME"], "verrous")
    saisie = Saisie(a_faire[0].journal) if a_faire else None
    if option != "-scan":
        fichier = os.path.join(os.environ["HOME"], "demande.json")
        a_faire[0].ecrire(fichier)
        sys.stdin = saisie
        return moteur.main([fichier, verrous])

    banc, interrompu = moteur.Moteur(saisie), False
    banc.accueil()
    journal = Journal(a_faire[0].journal)
    try:
        for demande in a_faire:
            banc.livrer(demande, journal)
    except (KeyboardInterrupt, ArretUtilisateur):
        interrompu = True
    return code_de_sortie(banc.livreur.bilans, interrompu)


def main():
    poser = lanceur_cli.poser_pannes_cli

    def tout_poser(rapport):
        from unit3dup import __main__ as cli
        poser(rapport)
        lanceur_tronc.poser_pannes(rapport)
        cli.main = executer

    lanceur_cli.poser_pannes_cli = tout_poser
    lanceur_cli.main()


if __name__ == "__main__":
    main()
