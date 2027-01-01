# -*- coding: utf-8 -*-
"""Banc du dashboard : copie isolée de ``web/``, CLI fausse ou vraie."""
import json
import os
import shutil
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import faux_services as banc
import serveur_fork

_ICI = Path(__file__).parent
_FAUSSE = """#!{python}
import sys
from pathlib import Path
sys.path.insert(0, {ici!r})
import fausse_cli
fausse_cli.main(Path({base!r}))
"""


class Dashboard:
    def __init__(self, base: Path, reglages=None):
        self.base, self.web = base, base / "web"
        self.web.mkdir(parents=True)
        for nom in ("shared.py", "extensions.py"):
            shutil.copy(banc.RACINE / "web" / nom, self.web / nom)
        for dossier in ("core", "routes"):
            shutil.copytree(banc.RACINE / "web" / dossier, self.web / dossier,
                            ignore=shutil.ignore_patterns("__pycache__"))
        # Comme dans le dépôt : ``core`` lit le masquage des clés à côté de ``web/``
        (base / "common").mkdir()
        for nom in ("resultat.py", "defauts.py", "stabilite.py"):   # et les valeurs par défaut des réglages
            shutil.copy(banc.RACINE / "common" / nom, base / "common")
        self.regler(**(reglages or {}))
        self.binaire = base / ".venv" / "bin" / "unit3dup"
        self.binaire.parent.mkdir(parents=True)
        self.binaire.write_text(_FAUSSE.format(python=sys.executable, ici=str(_ICI), base=str(base)),
                                encoding="utf-8")
        self.binaire.chmod(0o755)
        self.env = banc.environnement(base)
        self.env["UNIT3DUP_CONFIG_ROOT"] = str(base / "config")
        self.ports = ""
        self._essai = 0

    def regler(self, **reglages):
        (self.web / "web_config.json").write_text(json.dumps(reglages), encoding="utf-8")

    def plan(self, *commandes):
        (self.base / "plan.json").write_text(json.dumps(commandes), encoding="utf-8")

    def executer(self, code: str) -> dict:
        self._essai += 1
        scenario = self.base / f"scenario{self._essai}.py"
        scenario.write_text(textwrap.dedent(code), encoding="utf-8")
        commande = [str(_ICI / "lanceur_resultat.py"), str(self.base), str(scenario), self.ports]
        # Eventlet doit se greffer avant tout import : processus neuf dans ce cas
        if (self.base / "eventlet").exists():
            proc = subprocess.run([sys.executable, *commande], capture_output=True, text=True,
                                  errors="replace", env=self.env, cwd=self.base, timeout=90)
        else:
            proc = serveur_fork.lancer(commande, env=self.env, cwd=self.base, delai=90)
        banc.exiger(proc.returncode == 0 and "@@" in proc.stdout,
                    f"Scénario en échec :\n{proc.stdout}{proc.stderr}")
        bilan = json.loads(proc.stdout.rsplit("@@", 1)[1])
        banc.exiger(not bilan["sorties_reseau"], f"Sortie réseau : {bilan['sorties_reseau']}")
        banc.exiger(Path(bilan["base_sqlite"]) == self.web / "history.db", "Banc non isolé")
        return bilan

    def nettoyer(self):
        """Ne laisse aucune fausse CLI derrière soi."""
        for fichier in self.base.glob("pid-*"):
            try:
                os.kill(int(fichier.read_text()), signal.SIGKILL)
            except (OSError, ValueError):
                pass
