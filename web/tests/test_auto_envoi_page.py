# -*- coding: utf-8 -*-
"""Envoi automatique dans la page Config : ce que la page envoie, et ce que le serveur refuse.

La page est lue dans son source ; les routes sont les vraies, sans tracker ni watcher lancé.
"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import pytest

ICI = Path(__file__).resolve()
WEB = ICI.parents[1]
sys.path.insert(0, str(ICI.parent))
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(ICI.parents[2]))

pytest.importorskip("pydantic")
pytest.importorskip("flask")

from test_auto_envoi import maison  # noqa: E402,F401  (fixture)

from core import conf, envoi, serie, watcher  # noqa: E402

JS = (WEB / "static/js/settings.js").read_text("utf-8")
HTML = (WEB / "templates/settings.html").read_text("utf-8")
LANGUES = {p.stem: json.loads(p.read_text("utf-8")) for p in (WEB / "static/locales").glob("*.json")}


def _fonction(nom: str) -> str:
    debut = re.search(rf"(async )?function {nom}\(", JS).start()
    return JS[debut:JS.index("\n}\n", debut)]


# ── Page ─────────────────────────────────────────────────────────────────────

def test_interrupteur_et_maximum_eteints_et_grises_au_chargement():
    for ident in ("envoi-actif", "envoi-max"):
        champ = re.search(rf'<input[^>]*id="{ident}"[^>]*>', HTML).group(0)
        assert re.search(r"\sdisabled\s", champ) and "checked" not in champ and "data-path" not in champ
        assert all(a in champ for a in ('data-bwignore="true"', "data-1p-ignore",
                                        'data-lpignore="true"', 'autocomplete="off"'))
    assert 'min="1" max="50" step="1" value="5"' in HTML


def test_sauvegarder_tout_n_envoie_ni_l_interrupteur_ni_le_maximum():
    corps = _fonction("saveSettings")
    assert "auto_upload" not in JS
    assert "envoi-" not in corps and "/api/autoscan/envoi" not in corps


def test_seule_la_route_dediee_active_et_apres_la_fenetre():
    assert JS.count('fetch("/api/autoscan/envoi"') == 1
    activations = re.findall(r"actif: true", JS)
    assert len(activations) == 1
    bouton = JS[JS.index('getElementById("envoi-accepter")'):]
    assert "actif: true, accord" in bouton[:bouton.index("});")]
    # Couper : sans fenêtre
    assert '_envoyerReglageEnvoi({ actif: false }, "config.envoi.coupe")' in JS


def test_la_fenetre_montre_les_reglages_enregistres_sans_html():
    corps = _fonction("_demanderAccord")
    assert "e.prevu" in corps and "innerHTML" not in corps
    assert "getVal(" not in corps and "teamTags" not in corps
    for ident in ("dossier", "sous-dossiers", "frequence", "maximum", "equipes", "premiere"):
        assert f'id="envoi-f-{ident}"' in HTML and f'"envoi-f-{ident}"' in corps
    assert "innerHTML" not in _fonction("_dessinerEnvoi")


def test_etat_illisible_interrupteur_inconnu_et_bloque():
    corps = _fonction("_dessinerEnvoi")
    assert "caseEnvoi.indeterminate = !e" in corps
    assert "caseEnvoi.disabled = !e ||" in corps
    assert "_recevoirEnvoi(null)" in _fonction("updateAutoScanStatus")


def test_le_socket_est_branche_apres_sa_declaration():
    assert JS.index('socket.on("auto_scan_envoi"') > JS.index("const socket =")


def test_tags_de_filtrage_inchanges():
    assert _fonction("addTag").count("validTags") == 2
    assert "_lireEquipes" not in _fonction("addTag")


def test_un_nom_de_release_entier_tient_dans_le_champ_des_equipes():
    champ = re.search(r'<input[^>]*id="new-team-tag-input"[^>]*>', HTML).group(0)
    assert int(re.search(r'maxlength="(\d+)"', champ).group(1)) >= 255


# ── Traductions ──────────────────────────────────────────────────────────────

def _codes_de_refus() -> set:
    source = (WEB / "core/envoi.py").read_text("utf-8")
    codes = set(re.findall(r'return "([a-z_]+)"', source))
    codes |= set(re.findall(r'return "([a-z_]+)"', (WEB / "core/watcher.py").read_text("utf-8").split(
        "def recouvrement_source", 1)[1].split("class WatcherService", 1)[0]))
    route = (WEB / "routes/autoscan_bp.py").read_text("utf-8")
    codes |= set(re.findall(r'"error": "([a-z_]+)"', route))
    # Coupure non écrite : rendus par le moteur sans « return "…" » pour l'un d'eux
    return codes | {"ecriture_impossible", "coupure_non_enregistree"}


def test_tous_les_codes_de_refus_sont_traduits():
    codes = _codes_de_refus()
    assert {"equipes_vides", "accord_different", "watcher_overlaps_source",
            "destination_inside_source", "corps_invalide"} <= codes
    table = JS[JS.index("const _RAISONS_ENVOI"):JS.index("const _phraseEnvoi")]
    for code in codes | {"autre"}:
        cle = f"config.envoi.raison.{code}"
        assert code == "autre" or f'"{cle}"' in table, code
        for langue, textes in LANGUES.items():
            assert textes.get(cle), (langue, cle)


def test_cles_de_la_page_dans_les_cinq_langues():
    cles = set(re.findall(r'"(config\.(?:envoi|team)\.[a-z_.]+)"', JS + HTML))
    cles |= {f"config.envoi.etat.{e}" for e in ("actif", "eteint", "suspendu", "arrete", "inconnu")}
    for langue, textes in LANGUES.items():
        assert not cles - set(textes), langue
    assert "Ne crée pas de jobs" not in LANGUES["fr"]["config.autoscan.hint"] + HTML


# ── Serveur ──────────────────────────────────────────────────────────────────

def test_etat_eteint_dit_ce_qui_manque_et_ce_qui_est_enregistre(maison):
    etat = envoi.etat()
    assert etat["actif"] is False and etat["manque"] is None
    assert etat["prevu"] == {"dossier": str(maison.source), "sous_dossiers": False,
                             "intervalle": 60, "minutes": 60, "equipes": ["BONNE"],
                             "suivies": False, "ajoutees": []}
    # Ce que la page renvoie de ``prevu`` est accepté tel quel
    accord = {c: v for c, v in etat["prevu"].items() if c != "equipes"}
    assert maison.activer({**accord, "max": 5}).status_code == 200
    maison.page.post("/api/autoscan/envoi", json={"actif": False})
    maison.equipes.clear()
    assert envoi.etat()["manque"] == "equipes_vides" and envoi.etat()["raison"] is None


def test_les_dates_disent_leur_fuseau(maison):
    maison.activer()
    maison.etats["envoi_auto"]["derniere"] = "2026-12-28T10:00:00"     # écrite sans fuseau
    etat = envoi.etat()
    for date in (etat["derniere"], etat["prochaine"]):
        assert datetime.fromisoformat(date).tzinfo is not None


def test_changer_le_maximum_garde_le_compte_de_la_derniere_vague(maison):
    maison.activer()
    envoi.noter_vague()
    envoi.noter_envoyes(3)
    assert maison.activer(maison.accord(max=9)).status_code == 200
    assert (envoi.etat()["max"], envoi.etat()["envoyes"]) == (9, 3)


def _watcher(monkeypatch, maison, en_marche: bool, surveille, destination):
    conf.UNIT3DBOT_JSON.write_text(json.dumps({"user_preferences": {
        "WATCHER_PATH": str(surveille), "WATCHER_DESTINATION_PATH": str(destination)}}))
    monkeypatch.setattr(watcher._watcher, "_running", en_marche)
    monkeypatch.setattr(watcher._watcher, "_paths", {
        "watcher_path": str(surveille), "destination_path": str(destination)})


@pytest.mark.parametrize("surveille, destination, code", [
    ("source", "fini", "watcher_overlaps_source"),
    ("surveille", "source/fini", "destination_inside_source"),
])
def test_watcher_en_marche_activation_refusee(maison, monkeypatch, tmp_path,
                                              surveille, destination, code):
    _watcher(monkeypatch, maison, True, tmp_path / surveille, tmp_path / destination)
    reponse = maison.activer()
    assert (reponse.status_code, reponse.get_json()) == (409, {"error": code})
    assert maison.auto()["enabled"] is False


@pytest.mark.parametrize("surveille, destination, code", [
    ("source", "fini", "watcher_overlaps_source"),
    ("surveille", "source/fini", "destination_inside_source"),
])
def test_reglage_change_sans_arreter_le_watcher(maison, monkeypatch, tmp_path,
                                                surveille, destination, code):
    """Le watcher garde les dossiers de son démarrage : ce sont eux qui comptent."""
    _watcher(monkeypatch, maison, True, tmp_path / surveille, tmp_path / destination)
    conf.UNIT3DBOT_JSON.write_text(json.dumps({"user_preferences": {
        "WATCHER_PATH": str(tmp_path / "ailleurs"), "WATCHER_DESTINATION_PATH": str(tmp_path / "fini")}}))
    reponse = maison.activer()
    assert (reponse.status_code, reponse.get_json()) == (409, {"error": code})
    assert maison.auto()["enabled"] is False


@pytest.mark.parametrize("enregistre, minutes", [(0, 1), (3, 3), (90, 90), (None, 60)])
def test_la_fenetre_montre_l_intervalle_applique(enregistre, minutes):
    cfg = {"auto_scan": {"interval_minutes": enregistre}}
    assert envoi._prevu(cfg)["minutes"] == minutes == envoi.intervalle(cfg) // 60


@pytest.mark.parametrize("en_marche, surveille", [(False, "source"), (True, "surveille")])
def test_watcher_arrete_ou_a_part_activation_acceptee(maison, monkeypatch, tmp_path,
                                                      en_marche, surveille):
    _watcher(monkeypatch, maison, en_marche, tmp_path / surveille, tmp_path / "fini")
    assert maison.activer().status_code == 200


def test_le_watcher_demarre_sous_le_verrou_de_l_activation(maison, monkeypatch):
    """Sinon l'activation pourrait se glisser entre son contrôle et son départ."""
    tenu = []

    def refus(*_):
        tenu.append(serie.verrou._is_owned())
        return "watcher_path_missing"

    monkeypatch.setattr(watcher._dossiers(), "refus_watcher", refus)
    assert watcher.WatcherService().start() == (False, "watcher_path_missing")
    assert tenu == [True]
