# -*- coding: utf-8 -*-
"""« Tout remettre en seed » : aperçu, lot, priorité, arrêt (fausse CLI, faux client)."""
import json
import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import faux_services as banc  # noqa: E402
from banc_dashboard import Dashboard  # noqa: E402

# Numéro → nom sur le tracker
_INVENTAIRE = {
    1: "Titre Tracker Un",           # connu de l'historique sous un autre nom
    2: "Deux Film 2024 WEB-BANC",    # même nom, points au lieu d'espaces, extension
    3: "Trois.S01.WEB-BANC",         # dossier, chez un favori, au troisième niveau
    4: "Absent.2024.WEB-BANC",       # nulle part
    5: "Deja.La.2024.WEB-BANC",      # déjà dans le client
    6: "Trop.Profond.WEB-BANC",      # quatrième niveau : la CLI n'y va pas
}

_DEBUT = """
import json
from flask import Flask
from core import remises, torrent, verifications
from core.gemini_inventory import _save_state
from routes.inventory_bp import bp
remises.PAUSE_LOT, remises.PERIODE = 0.05, 0.1
app = Flask("banc")
app.register_blueprint(bp)
web = app.test_client()
QBIT, PANNE = {}, []
vrai_client = torrent.get_qbit_gemini_etats
torrent.get_qbit_gemini_etats = lambda url: (dict(QBIT), PANNE[0] if PANNE else None)

def inventaire(noms):
    _save_state({"torrents_list": [{"tracker_id": str(n), "name": nom} for n, nom in noms.items()]})

def reponse(r):
    return [r.status_code, r.get_json()]

def apercu():
    return reponse(web.get("/api/inventory/tout-remettre"))

def lancer_lot(identifiant=None):
    identifiant = identifiant or apercu()[1]["apercu"]
    return reponse(web.post("/api/inventory/tout-remettre", json={"apercu": identifiant}))

def arreter():
    return reponse(web.delete("/api/inventory/tout-remettre"))

def demander(n):
    return reponse(web.post("/api/inventory/remettre", json={"tracker_id": n}))

def etat():
    return web.get("/api/inventory/remises").get_json()

def lot():
    return etat()["lot"]

def fini():
    attendre(lambda: not lot()["actif"] and not etat()["actif"], quoi="le lot")

def lancees():
    f = base / "remises"
    return f.read_text().split() if f.exists() else []
"""


@pytest.fixture()
def tableau(tmp_path):
    crees = []

    def creer(*plan, client=None):
        d = Dashboard(tmp_path / "d", {"source_folder": str(tmp_path / "src"),
                                       "source_folder_bookmarks": [str(tmp_path / "fav"), "/"]})
        crees.append(d)
        banc.ecrire_config(d.base / "config", "http://127.0.0.1:9", 9, client=client)
        if plan:
            (d.base / "remises.json").write_text(json.dumps(plan), encoding="utf-8")
        return d

    yield creer
    for d in crees:
        d.nettoyer()


def _disque(tmp_path) -> dict:
    """Les fichiers des releases 1, 2, 3 et 6 ; rend {numéro: chemin}."""
    chemins = {
        1: tmp_path / "ailleurs" / "nom.local.un.mkv",
        2: tmp_path / "src" / "Films" / "Deux.Film.2024.WEB-BANC.mkv",
        3: tmp_path / "fav" / "a" / "b" / "Trois.S01.WEB-BANC",
        6: tmp_path / "src" / "a" / "b" / "c" / "Trop.Profond.WEB-BANC.mkv",
    }
    for numero, chemin in chemins.items():
        if numero == 3:
            chemin.mkdir(parents=True)
            (chemin / "e01.mkv").write_bytes(b"x")
        else:
            chemin.parent.mkdir(parents=True, exist_ok=True)
            chemin.write_bytes(b"x")
    return {n: str(c) for n, c in chemins.items()}


def _scenario(d, chemins, code, noms=None):
    prepare = f"""
    inventaire({noms or _INVENTAIRE!r})
    db.db_add_history_entries({{{chemins.get(1, "/disparu")!r}: {{"name": "un", "tracker_id": "1"}}}})
    QBIT["5"] = "arrete"
    """
    return d.executer(_DEBUT + textwrap.dedent(prepare) + textwrap.dedent(code))


def test_apercu_puis_lot_sur_ce_qui_est_annonce(tableau, tmp_path):
    chemins, d = _disque(tmp_path), tableau()
    bilan = _scenario(d, chemins, """
    import requests
    appels = []
    requests.get = lambda *a, **k: appels.append(a)
    requests.Session.request = lambda *a, **k: appels.append(a)
    bilan["apercu"] = apercu()
    time.sleep(0.3)
    bilan["avant"] = [lancees(), lot(), len(appels)]
    bilan["faux"] = lancer_lot("inconnu")
    bilan["lance"] = lancer_lot(bilan["apercu"][1]["apercu"])
    fini()
    bilan["fin"] = lot()
    bilan["rejoue"] = lancer_lot(bilan["apercu"][1]["apercu"])
    bilan["lancees"] = lancees()
    bilan["fiches"] = [json.loads((base / f"remise-{i}.json").read_text()) for i in range(3)]
    """)
    code, corps = bilan["apercu"]
    assert (code, corps["a_remettre"], corps["introuvables"]) == (200, 3, 2)
    assert bilan["avant"] == [[], None, 0]  # rien avant l'accord
    assert bilan["faux"] == [409, {"refus": "perime"}] and bilan["rejoue"] == bilan["faux"]
    assert bilan["lance"][0] == 202 and bilan["lancees"] == ["1", "2", "3"]
    assert bilan["fiches"] == [
        {"tracker_id": 1, "chemins": [chemins[1]], "racines": []},
        {"tracker_id": 2, "chemins": [chemins[2]], "racines": []},
        {"tracker_id": 3, "chemins": [chemins[3]], "racines": [chemins[3]]}]
    fin = bilan["fin"]
    assert (fin["total"], fin["fait"], fin["remises"], fin["introuvables"], fin["restantes"]) == (
        3, 3, 3, 2, 0)
    assert fin["actif"] is False and fin["arret"] is False and fin["echecs"] == []


@pytest.mark.parametrize("client,refus", [({"TORRENT_CLIENT": "rtorrent"}, "client_autre"),
                                          (None, "injoignable")])
def test_apercu_refuse_sans_client_lisible(tableau, tmp_path, client, refus):
    d = tableau(client=client)
    d.ports = "9"  # rien n'y écoute
    bilan = _scenario(d, {}, """
    torrent.get_qbit_gemini_etats = vrai_client
    bilan["apercu"] = apercu()
    bilan["lot"] = lot()
    """)
    assert bilan["apercu"] == [409, {"refus": refus}] and bilan["lot"] is None


def test_lecture_incomplete_ne_prouve_aucune_absence(tableau):
    bilan = _scenario(tableau(), {}, """
    PANNE.append("injoignable")
    bilan["apercu"] = apercu()
    """)
    assert bilan["apercu"] == [409, {"refus": "injoignable"}]


def test_echec_au_milieu_bilan_et_second_lot_refuse(tableau, tmp_path):
    chemins = _disque(tmp_path)
    d = tableau({"resultat": "en_seed", "attente": 1.5, "pourcent": 40},
                {"resultat": "pas_en_seed", "detail": "contenu différent"}, {"resultat": "en_seed"})
    bilan = _scenario(d, chemins, """
    identifiant = apercu()[1]["apercu"]
    lancer_lot(identifiant)
    pret("remise-0")
    attendre(lambda: (lot()["en_cours"] or {}).get("pourcent") == 40, quoi="la progression")
    bilan["route"] = lot()
    bilan["refus"] = [apercu(), lancer_lot(identifiant)]
    fini()
    bilan["fin"] = lot()
    bilan["lancees"] = lancees()
    """)
    route = bilan["route"]
    assert (route["actif"], route["fait"], route["total"], route["restantes"]) == (True, 0, 3, 2)
    assert route["en_cours"] == {"tracker_id": "1", "name": _INVENTAIRE[1], "phase": "lecture",
                                 "pourcent": 40}
    assert bilan["refus"] == [[409, {"refus": "lot_en_cours"}]] * 2
    fin = bilan["fin"]
    assert bilan["lancees"] == ["1", "2", "3"]
    assert (fin["remises"], fin["nb_echecs"], fin["fait"], fin["en_cours"]) == (2, 1, 3, None)
    assert fin["echecs"] == [{"name": _INVENTAIRE[2], "detail": "contenu différent"}]


def test_une_demande_a_l_unite_passe_avant_le_lot(tableau, tmp_path):
    d = tableau({"resultat": "en_seed", "attente": 1.5}, {"resultat": "en_seed"})
    bilan = _scenario(d, _disque(tmp_path), """
    lancer_lot()
    pret("remise-0")
    bilan["codes"] = [demander(1)[0], demander(4)[0]]
    bilan["demandes"] = [x["tracker_id"] for x in etat()["demandes"]]
    fini()
    bilan["lancees"] = lancees()
    """)
    # 1 est la release en cours du lot : pas de seconde remise
    assert bilan["codes"] == [202, 202] and bilan["demandes"] == ["4"]
    assert bilan["lancees"] == ["1", "4", "2", "3"]


def test_429_tout_le_monde_attend_puis_la_release_est_refaite(tableau, tmp_path):
    d = tableau({"resultat": "erreur", "detail": "429", "attendre": 2}, {"resultat": "en_seed"})
    bilan = _scenario(d, _disque(tmp_path), """
    lancer_lot()
    attendre(lambda: etat()["pas_avant"] and lot()["en_cours"] is None, quoi="le 429")
    debut = time.time()
    bilan["unite"] = demander(4)
    bilan["attente"] = [lancees(), lot()["fait"], lot()["restantes"], remises.executer_une()]
    attendre(lambda: len(lancees()) > 1, quoi="la reprise")
    bilan["duree"] = time.time() - debut
    fini()
    bilan["fin"] = lot()
    bilan["lancees"] = lancees()
    """)
    assert bilan["unite"] == [409, {"refus": "limite"}]
    assert bilan["attente"] == [["1"], 0, 3, False] and bilan["duree"] > 1
    assert bilan["lancees"] == ["1", "1", "2", "3"]
    assert (bilan["fin"]["remises"], bilan["fin"]["nb_echecs"]) == (3, 0)


def test_429_repete_la_release_finit_en_echec(tableau, tmp_path):
    refus = {"resultat": "erreur", "detail": "429", "attendre": 1}
    d = tableau(refus, refus, refus, {"resultat": "en_seed"})
    bilan = _scenario(d, _disque(tmp_path), """
    lancer_lot()
    fini()
    bilan["fin"] = lot()
    bilan["lancees"] = lancees()
    """)
    assert bilan["lancees"] == ["1", "1", "1", "2", "3"]
    assert bilan["fin"]["echecs"] == [{"name": _INVENTAIRE[1], "detail": "429"}]


def test_arreter_laisse_finir_la_release_en_cours(tableau, tmp_path):
    d = tableau({"resultat": "en_seed", "attente": 1.5})
    bilan = _scenario(d, _disque(tmp_path), """
    bilan["rien"] = arreter()
    lancer_lot()
    pret("remise-0")
    bilan["arret"] = arreter()
    bilan["pendant"] = lot()
    fini()
    time.sleep(0.5)
    bilan["fin"] = lot()
    bilan["lancees"] = lancees()
    bilan["apres"] = apercu()[0]
    """)
    assert bilan["rien"] == [409, {"refus": "aucun"}] and bilan["arret"][0] == 202
    assert (bilan["pendant"]["actif"], bilan["pendant"]["arret"]) == (True, True)
    assert bilan["pendant"]["en_cours"]["tracker_id"] == "1"
    fin = bilan["fin"]
    assert (fin["remises"], fin["restantes"], fin["arret"], fin["motif"]) == (1, 2, True, None)
    assert bilan["lancees"] == ["1"] and bilan["apres"] == 200  # un autre lot reste possible


def test_release_apparue_entre_temps_dans_le_client(tableau, tmp_path):
    bilan = _scenario(tableau(), _disque(tmp_path), """
    identifiant = apercu()[1]["apercu"]
    QBIT["2"] = "en_seed"
    lancer_lot(identifiant)
    fini()
    bilan["fin"] = lot()
    bilan["lancees"] = lancees()
    """)
    assert bilan["lancees"] == ["1", "3"]
    assert (bilan["fin"]["deja"], bilan["fin"]["remises"], bilan["fin"]["fait"]) == (1, 2, 3)


def test_client_perdu_pendant_le_lot_rien_ne_part(tableau, tmp_path):
    bilan = _scenario(tableau(), _disque(tmp_path), """
    identifiant = apercu()[1]["apercu"]
    PANNE.append("injoignable")
    lancer_lot(identifiant)
    fini()
    bilan["fin"] = lot()
    bilan["lancees"] = lancees()
    """)
    fin = bilan["fin"]
    assert bilan["lancees"] == []
    assert (fin["motif"], fin["restantes"], fin["nb_echecs"]) == ("injoignable", 3, 0)


def test_pause_d_au_moins_deux_secondes(tableau, tmp_path):
    bilan = _scenario(tableau(), _disque(tmp_path), """
    remises.PAUSE_LOT, remises.PERIODE = 2, 10
    dates, lancer = [], verifications.lancer_cli
    def noter(*a, **k):
        debut = time.monotonic()
        try:
            return lancer(*a, **k)
        finally:
            dates.append((debut, time.monotonic()))
    verifications.lancer_cli = noter
    lancer_lot()
    fini()
    bilan["pauses"] = [b[0] - a[1] for a, b in zip(dates, dates[1:])]
    """)
    assert len(bilan["pauses"]) == 2 and all(2 <= p < 6 for p in bilan["pauses"]), bilan["pauses"]


def test_disque_lent_le_dashboard_repond(tableau, tmp_path):
    chemins, d = _disque(tmp_path), tableau()
    (d.base / "eventlet").touch()
    bilan = _scenario(d, chemins, """
    import os, eventlet
    from eventlet import patcher
    dormir = patcher.original("time").sleep  # bloque le fil, comme un disque réseau
    lire = os.scandir
    def lent(dossier):
        dormir(0.3)
        return lire(dossier)
    os.scandir = lent
    tics = []
    def battre():
        while True:
            tics.append(1)
            eventlet.sleep(0.05)
    battement = eventlet.spawn(battre)
    eventlet.sleep(0)
    debut = len(tics)
    bilan["apercu"] = apercu()
    bilan["tics"] = len(tics) - debut
    battement.kill()
    os.scandir = lire
    """)
    assert bilan["apercu"][1]["a_remettre"] == 3 and bilan["tics"] > 10, bilan["tics"]


def _lot_sur(tableau, tmp_path, *plan, nombre=25, code=""):
    """Un lot de ``nombre`` releases présentes sur le disque."""
    noms = {n: f"Film.{n:03d}.WEB-BANC" for n in range(10, 10 + nombre)}
    (tmp_path / "src").mkdir()
    for nom in noms.values():
        (tmp_path / "src" / f"{nom}.mkv").write_bytes(b"x")
    return _scenario(tableau(*plan), {}, textwrap.dedent("""
    remises.PAUSE_LOT = 0
    """) + textwrap.dedent(code) + textwrap.dedent("""
    lancer_lot()
    fini()
    bilan["fin"] = lot()
    bilan["lancees"] = lancees()
    """), noms=noms)


_404 = {"resultat": "erreur", "detail": "release introuvable sur le tracker"}
_DIFFERENT = {"resultat": "pas_en_seed", "detail": "contenu différent"}
_PANNE = {"resultat": "erreur", "detail": "le tracker répond HTTP 500", "panne_tracker": "panne"}


def test_cle_refusee_arrete_le_lot_au_premier(tableau, tmp_path):
    refus = {"resultat": "erreur", "detail": "le tracker répond HTTP 401", "panne_tracker": "cle"}
    bilan = _lot_sur(tableau, tmp_path, {"resultat": "en_seed"}, refus)
    fin = bilan["fin"]
    assert bilan["lancees"] == ["10", "11"]
    assert (fin["motif"], fin["actif"], fin["remises"], fin["nb_echecs"], fin["restantes"]) == (
        "cle", False, 1, 0, 24)


@pytest.mark.parametrize("panne", [_PANNE, {"resultat": "erreur", "detail": "429", "attendre": 1}],
                         ids=["500", "429_epuise"])
def test_panne_repetee_arrete_le_lot(tableau, tmp_path, panne):
    bilan = _lot_sur(tableau, tmp_path, panne, nombre=6, code="remises.ESSAIS_429 = 1")
    fin = bilan["fin"]
    assert bilan["lancees"] == ["10", "11", "12"]
    assert (fin["motif"], fin["nb_echecs"], fin["restantes"]) == ("panne", 2, 4)


def test_les_echecs_propres_aux_releases_n_arretent_rien(tableau, tmp_path):
    bilan = _lot_sur(tableau, tmp_path, _404, _404, _404, _DIFFERENT, _DIFFERENT, _DIFFERENT,
                     {"resultat": "en_seed"}, nombre=7)
    fin = bilan["fin"]
    assert len(bilan["lancees"]) == 7
    assert (fin["motif"], fin["nb_echecs"], fin["remises"], fin["restantes"]) == (None, 6, 1, 0)


@pytest.mark.parametrize("entre", [_404, _DIFFERENT, {"resultat": "en_seed"}],
                         ids=["404", "contenu", "reussite"])
def test_le_compteur_de_pannes_repart_de_zero(tableau, tmp_path, entre):
    bilan = _lot_sur(tableau, tmp_path, _PANNE, _PANNE, entre, _PANNE, _PANNE, entre, nombre=6)
    assert len(bilan["lancees"]) == 6 and bilan["fin"]["motif"] is None


def test_deja_dans_le_client_vu_par_la_cli(tableau, tmp_path):
    bilan = _lot_sur(tableau, tmp_path, {"resultat": "en_seed", "deja": True},
                     {"resultat": "pas_en_seed", "detail": "déjà là", "deja": True},
                     {"resultat": "en_seed"}, nombre=3)
    fin = bilan["fin"]
    assert (fin["deja"], fin["remises"], fin["nb_echecs"], fin["fait"]) == (2, 1, 0, 3)


def test_chemin_disparu_apres_l_apercu_sans_lancer_la_cli(tableau, tmp_path):
    bilan = _lot_sur(tableau, tmp_path, nombre=3, code=f"""
    import os
    identifiant = apercu()[1]["apercu"]
    os.remove({str(tmp_path / "src" / "Film.011.WEB-BANC.mkv")!r})
    apercu = lambda: [200, {{"apercu": identifiant}}]
    """)
    fin = bilan["fin"]
    assert bilan["lancees"] == ["10", "12"] and fin["motif"] is None
    assert fin["echecs"] == [{"name": "Film.011.WEB-BANC",
                              "detail": "fichiers introuvables sur le disque"}]


def test_echecs_non_affiches_ecrits_au_journal(tableau, tmp_path):
    bilan = _lot_sur(tableau, tmp_path, _404, nombre=4, code="remises.ECHECS_MONTRES = 2")
    fin = bilan["fin"]
    assert (fin["nb_echecs"], len(fin["echecs"])) == (4, 2)
    notes = [m for m in bilan["journaux"] if m.startswith("Remise en seed, échec")]
    assert notes == [f"Remise en seed, échec : Film.{n:03d}.WEB-BANC — {_404['detail']}"
                     for n in (12, 13)]
