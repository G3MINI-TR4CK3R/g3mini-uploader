# -*- coding: utf-8 -*-
"""Un moteur réduit au tronc : il suit une demande, mais « envoyer » ajoute une ligne à un fichier.

``moteur_factice.py <demande> <dossier des verrous> <fichier des envois> <mode>`` ; modes :
``normal``, ``bloque`` (après l'envoi, avant la réponse, avec un enfant qui ignore SIGTERM),
``sourd`` (idem, et le moteur ignore SIGTERM), ``question``.
"""
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from moteur.tronc.demande import Demande  # noqa: E402
from moteur.tronc.journal import EnvoiInterdit, Journal  # noqa: E402
from moteur.tronc.questions import Questions, SansReponse  # noqa: E402
from moteur.tronc.verrou import Verrou  # noqa: E402

fichier, verrous, envois, mode = sys.argv[1:]
demande = Demande.lire(fichier)
verrou = Verrou.de_release(verrous, demande.chemin)
if not verrou.prendre(attente=0.3):
    print("déjà en cours", flush=True)
    sys.exit(1)
journal = Journal(demande.journal, demande.run)
release = journal.release(demande.nom or "Été", demande.chemin)
if mode == "question":
    try:
        Questions(journal, sys.stdin, auto=demande.auto).poser(release, "doublage", ["oui", "non"])
    except SansReponse:
        release.fin("a_confirmer")
        sys.exit(4)
try:
    release.envoi(release.nom, "GEMINI")
except EnvoiInterdit as exc:
    release.fin("erreur", str(exc))
    sys.exit(1)
with open(envois, "a", encoding="utf-8") as sortie:
    sortie.write(demande.chemin + "\n")
if mode in ("bloque", "sourd"):
    if mode == "sourd":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    enfant = subprocess.Popen([sys.executable, "-c",
                               "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                               "print('prêt', flush=True); time.sleep(60)"], stdout=subprocess.PIPE)
    enfant.stdout.readline()
    print(f"envoyé {enfant.pid}", flush=True)
    time.sleep(60)
release.en_ligne("12")
release.fin("en_seed")
print("fini : été", flush=True)
