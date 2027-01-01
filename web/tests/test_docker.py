"""Fichiers Docker : aucune valeur propre à une installation, .env.example utilisable,
PUID/PGID respectés. Docker n'est pas nécessaire : seul le remplacement des variables
est reproduit ici."""
import os
import re
import subprocess
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[2]
COMPOSE = (RACINE / "docker-compose.yml").read_text(encoding="utf-8")
EXEMPLE = RACINE / ".env.example"
_VAR = re.compile(r"\$\{(\w+)(?::([-?])([^}]*))?\}")


def _exemple():
    lignes = EXEMPLE.read_text(encoding="utf-8").splitlines()
    return dict(l.split("=", 1) for l in lignes if l and not l.startswith("#"))


def _rendu(env):
    """Remplace ${VAR}, ${VAR:-défaut} et ${VAR:?message} comme docker compose."""
    def valeur(m):
        nom, forme, reste = m.groups()
        if env.get(nom):
            return env[nom]
        if forme == "?":
            raise ValueError(nom)
        return reste if forme == "-" else ""
    actif = "\n".join(l for l in COMPOSE.splitlines() if not l.lstrip().startswith("#"))
    return _VAR.sub(valeur, actif)


def test_aucune_valeur_propre_a_une_installation():
    """Ports et volumes : seulement des variables ou les dossiers du projet."""
    entrees = [e for e in re.findall(r'^ {6}- "?([^"\n]+)"?$', COMPOSE, re.M) if ":" in e]
    assert len(entrees) == 8
    assert [e for e in entrees if not e.startswith(("./docker-data/", "${"))] == []
    adresses = set(re.findall(r"\d+\.\d+\.\d+\.\d+", COMPOSE))
    assert adresses <= {"0.0.0.0", "127.0.0.1"}


def test_sans_reglage_le_dossier_des_medias_est_reclame():
    with pytest.raises(ValueError, match="MEDIA_DIR"):
        _rendu(_exemple())


def test_exemple_rempli_ecoute_en_local():
    rendu = _rendu({**_exemple(), "MEDIA_DIR": "/srv/medias"})
    assert '- "127.0.0.1:5000:5000"' in rendu
    assert rendu.count('- "/srv/medias:/srv/medias"') == 2
    assert rendu == _rendu({"MEDIA_DIR": "/srv/medias"})  # mêmes valeurs par défaut


def test_exemple_contient_toutes_les_variables():
    assert {m[0] for m in _VAR.findall(COMPOSE)} == set(_exemple())


def test_reglages_transmis():
    rendu = _rendu({"MEDIA_DIR": "/films", "WEB_BIND": "192.0.2.10", "WEB_PORT": "8443", "PUID": "1234",
                    "PGID": "2345", "U3D_CORS_ORIGINS": "https://exemple.invalid"})
    assert '- "192.0.2.10:8443:5000"' in rendu
    assert rendu.count('PUID: "1234"') == rendu.count('PGID: "2345"') == 2
    assert 'U3D_CORS_ORIGINS: "https://exemple.invalid"' in rendu


def test_proxy_seulement_sur_demande():
    assert 'U3D_PROXY: ""' in _rendu({"MEDIA_DIR": "/films"})
    assert _exemple()["U3D_PROXY"] == ""
    assert 'U3D_PROXY: "true"' in _rendu({"MEDIA_DIR": "/films", "U3D_PROXY": "true"})


def test_mot_de_passe_desactive_seulement_sur_demande():
    assert 'U3D_AUTH_DISABLED: ""' in _rendu({"MEDIA_DIR": "/films"})
    assert _exemple()["U3D_AUTH_DISABLED"] == ""
    assert 'U3D_AUTH_DISABLED: "true"' in _rendu({"MEDIA_DIR": "/films", "U3D_AUTH_DISABLED": "true"})


@pytest.mark.parametrize("ids,attendu", [
    ({}, []),
    ({"PUID": "1000", "PGID": "1000"}, []),
    ({"PUID": "1234", "PGID": "2345"}, ["groupmod -o -g 2345 unit3dup", "usermod -o -u 1234 unit3dup"]),
])
def test_demarrage_avec_puid_pgid(tmp_path, ids, attendu):
    """Avant, le compte restait en 1000 alors que les fichiers passaient à PUID."""
    faux, journal = tmp_path / "bin", tmp_path / "journal"
    faux.mkdir()
    for nom in ("groupadd", "useradd", "groupmod", "usermod", "chown", "gosu", "id"):
        corps = "echo 1000" if nom == "id" else f'echo "{nom} $*" >> "{journal}"'
        if nom in ("groupadd", "useradd"):
            corps += "\nexit 9"  # dans l'image, le compte existe déjà
        (faux / nom).write_text(f"#!/bin/sh\n{corps}\n")
        (faux / nom).chmod(0o755)
    script = (RACINE / "docker-entrypoint.sh").read_text(encoding="utf-8")
    script = re.sub(r"(?<![\w/])/(data|config|app|tmp/unit3dup)\b", rf"{tmp_path}/\1", script)
    env = {k: v for k, v in os.environ.items() if k not in ("PUID", "PGID")}
    fini = subprocess.run(["sh", "-c", script, "entree", "python", "x"], capture_output=True, text=True,
                          env={**env, **ids, "PATH": f"{faux}:{os.environ['PATH']}"}, timeout=30)
    assert fini.returncode == 0, fini.stderr
    lignes = journal.read_text().splitlines()
    assert [l for l in lignes if l.startswith(("groupmod", "usermod"))] == attendu
    uid, gid = ids.get("PUID", "1000"), ids.get("PGID", "1000")
    assert any(l.startswith(f"chown -R {uid}:{gid} ") for l in lignes)
    assert lignes[-1] == "gosu unit3dup python x"
