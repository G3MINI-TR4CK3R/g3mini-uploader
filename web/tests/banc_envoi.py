# -*- coding: utf-8 -*-
"""Envoi automatique en service, pour les tests : accord donné et équipe suivie.

La source des équipes suivies est nommée ici et dans ``Banc`` seulement
(``core.envoi.equipes_suivies``).
"""
import json


def accord(source, *, sous_dossiers=False, **plus) -> dict:
    """``auto_upload`` tel que la route l'enregistre."""
    return {"enabled": True, **plus,
            "accord": {"dossier": str(source), "sous_dossiers": sous_dossiers, "le": "2026-01-01"}}


def reglages(source, *, sous_dossiers=False, **plus) -> dict:
    return {"source_folder": str(source), "recursive_scan": sous_dossiers,
            "auto_scan": {"enabled": True},
            "auto_upload": accord(source, sous_dossiers=sous_dossiers, **plus)}


def regler_equipes(dossier_config, equipes) -> None:
    """Les « Tags de Teams » du bac à sable (dossier temporaire du test)."""
    dossier_config.mkdir(parents=True, exist_ok=True)
    fichier = dossier_config / "Unit3Dbot.json"
    contenu = json.loads(fichier.read_text("utf-8")) if fichier.exists() else {}
    contenu["uploader_tag"] = {"TAGS_TEAM": equipes}
    fichier.write_text(json.dumps(contenu), encoding="utf-8")


def activer(dashboard, source, *, equipes=("BANC",), sous_dossiers=False, **plus) -> None:
    """Pour un ``Dashboard`` de ``banc_dashboard``."""
    dashboard.regler(**reglages(source, sous_dossiers=sous_dossiers, **plus))
    regler_equipes(dashboard.base / "config", list(equipes))
