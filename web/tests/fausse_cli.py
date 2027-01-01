# -*- coding: utf-8 -*-
"""Fausse CLI du dashboard : suit un plan et écrit le vrai journal des résultats.

``plan.json`` (dans le dossier du banc) : une entrée par commande lancée, la
dernière se répète. Entrée : ``releases`` (``etapes`` : « envoi », « en_ligne » ;
``resultat`` : absent si la release n'est pas finie ; ``envoi_parti`` : faux si
le tracker a refusé), ``code`` (négatif :
signal), ``attente`` (secondes), ``texte``, ``sigterm_ignore``. Une release peut aussi porter
``motif``, ``existants``, ``nom_enregistre`` et ``corrections``.

``code_sur_sigterm`` : code de sortie rendu si on l'arrête.

``-verifier`` suit ``revues.json`` de la même façon (sans lui : introuvable) et
garde chaque fiche reçue dans ``fiche-<rang>.json``.

``-remettre`` suit ``remises.json`` (sans lui : en seed) : ``resultat``, ``detail``,
``attendre``, ``deja``, ``panne_tracker``, ``pourcent`` (progression notée), ``attente``. Fiches dans
``remise-<rang>.json``.
"""
import json
import os
import signal
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from common import journal  # noqa: E402
from common.resultat import Resultat  # noqa: E402


def _remettre(base: Path, fiche_chemin: str):
    lancements = base / "remises"
    rang = len(lancements.read_text(encoding="utf-8").splitlines()) if lancements.exists() else 0
    fiche = Path(fiche_chemin).read_text(encoding="utf-8")
    (base / f"remise-{rang}.json").write_text(fiche, encoding="utf-8")
    with open(lancements, "a", encoding="utf-8") as fichier:
        fichier.write(f"{json.loads(fiche)['tracker_id']}\n")
    fichier_plan = base / "remises.json"
    plan = (json.loads(fichier_plan.read_text(encoding="utf-8")) if fichier_plan.exists()
            else [{"resultat": "en_seed"}])
    voulue = plan[min(rang, len(plan) - 1)]
    release = SimpleNamespace(
        content=SimpleNamespace(torrent_name="Release", torrent_path="", display_name="",
                                tmdb_id=0),
        numero=0, tracker_id=str(json.loads(fiche)["tracker_id"]), tmdb_id=0, resultat=None,
        detail=voulue.get("detail", ""), envoi_parti=False, attendre=voulue.get("attendre", 0),
        deja=voulue.get("deja", False), panne_tracker=voulue.get("panne_tracker", ""),
    )
    journal.preparee(release)
    if "pourcent" in voulue:
        journal.progres(release, "lecture", voulue["pourcent"])
    (base / f"pid-remise-{rang}").write_text(str(os.getpid()), encoding="utf-8")
    (base / f"pret-remise-{rang}").touch()
    time.sleep(voulue.get("attente", 0))
    if voulue.get("resultat"):
        release.resultat = Resultat[voulue["resultat"].upper()]
        journal.fin(release)
    sys.exit(0)


def main(base: Path):
    arguments = sys.argv[1:]
    if arguments[0] == "-remettre":
        _remettre(base, arguments[1])
    revue = arguments[0] == "-verifier"
    lancements = base / ("revues" if revue else "lancements")
    rang = len(lancements.read_text(encoding="utf-8").splitlines()) if lancements.exists() else 0
    with open(lancements, "a", encoding="utf-8") as fichier:
        fichier.write(" ".join(arguments) + "\n")
    (base / f"confirmes-{rang}").write_text(os.environ.get("U3D_DOUBLONS_CONFIRMES", ""), encoding="utf-8")
    fichier_plan = base / ("revues.json" if revue else "plan.json")
    plan = (json.loads(fichier_plan.read_text(encoding="utf-8")) if fichier_plan.exists()
            else [{"releases": [{"resultat": "incertain", "detail": "introuvable"}], "code": 3}])
    commande = plan[min(rang, len(plan) - 1)]
    if commande.get("sigterm_ignore"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if "code_sur_sigterm" in commande:
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(commande["code_sur_sigterm"]))
    print(commande.get("texte", "..."), flush=True)

    chemin = os.path.abspath(arguments[1])
    if revue:
        fiche = Path(chemin).read_text(encoding="utf-8")
        (base / f"fiche-{rang}.json").write_text(fiche, encoding="utf-8")
        chemin = json.loads(fiche)["chemin"]
    for voulue in commande.get("releases", []):
        release = SimpleNamespace(
            content=SimpleNamespace(torrent_name=os.path.basename(chemin), torrent_path=chemin,
                                    display_name=voulue.get("display_name", ""), tmdb_id=0),
            numero=0, tracker_id=voulue.get("tracker_id", ""), tmdb_id=voulue.get("tmdb_id", 0),
            resultat=None, detail=voulue.get("detail", ""),
            envoi_parti=voulue.get("envoi_parti", revue or "envoi" in voulue.get("etapes", [])),
            nom_envoye=os.path.basename(chemin), tracker="GEMINI", archive_path="archive.torrent",
            a_reverifier=voulue.get("a_reverifier", True), attendre=voulue.get("attendre", 0),
            **{c: voulue.get(c) for c in ("motif", "existants", "nom_enregistre", "corrections")},
        )
        journal.preparee(release)
        for etape in voulue.get("etapes", []):
            getattr(journal, etape)(release)
        if voulue.get("resultat"):
            release.resultat = Resultat[voulue["resultat"].upper()]
            journal.fin(release)

    nom = f"revue-{rang}" if revue else rang
    (base / f"pid-{nom}").write_text(str(os.getpid()), encoding="utf-8")
    (base / f"pret-{nom}").touch()
    time.sleep(commande.get("attente", 0))
    code = commande.get("code", 0)
    if code < 0:
        os.kill(os.getpid(), -code)
    sys.exit(code)
