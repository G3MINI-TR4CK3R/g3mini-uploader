# -*- coding: utf-8 -*-
"""Résultat fiable : journal de la CLI, ce que le dashboard en conclut, historique."""
import json
import shutil
import signal
import stat
import subprocess
import sys
import textwrap
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import faux_services as banc  # noqa: E402
import banc_envoi  # noqa: E402
from banc_dashboard import Dashboard  # noqa: E402

A = "Alpha"
_SECRETS = (banc.CLE_API, "CLEBIDON", "pid_bidon")
_ICI = Path(__file__).parent


@pytest.fixture()
def tableau(tmp_path):
    crees = []

    def creer(reglages=None, nom="d"):
        d = Dashboard(tmp_path / nom, reglages)
        crees.append(d)
        return d

    yield creer
    for d in crees:
        d.nettoyer()


def _plan(resultat=None, *etapes, code=0, **release):
    champs = {k: release.pop(k) for k in ("attente", "sigterm_ignore", "texte") if k in release}
    return {"releases": [{"resultat": resultat, "etapes": list(etapes), **release}],
            "code": code, **champs}


_LANCER = """
job = lancer(creer())
finir()
"""


# ═══ Journal de la CLI ═══════════════════════════════════════════════════════

@pytest.fixture()
def journal_tmp(tmp_path, monkeypatch):
    from core import conf, resultats

    dossier = tmp_path / "resultats"
    dossier.mkdir()
    monkeypatch.setattr(conf, "RESULTATS_DIR", dossier)
    return resultats


def _ligne(etape, release=1, run=0, **champs):
    return json.dumps({"etape": etape, "release": release, "run": run, **champs}) + "\n"


@pytest.mark.parametrize("lignes, outcome, envoi", [
    ([_ligne("preparee")], "erreur", False),
    ([_ligne("preparee"), _ligne("envoi")], "incertain", True),
    ([_ligne("envoi"), _ligne("en_ligne", tracker_id="7")], "pas_en_seed", True),
    ([_ligne("envoi"), _ligne("fin", resultat="en_seed")], "en_seed", True),
    # La CLI sait que rien n'est parti ; un résultat incertain reste un envoi possible
    ([_ligne("envoi"), _ligne("fin", resultat="erreur", envoi_parti=False)], "erreur", False),
    ([_ligne("envoi"), _ligne("fin", resultat="refuse", envoi_parti=False)], "refuse", False),
    ([_ligne("envoi"), _ligne("fin", resultat="incertain", envoi_parti=False)], "incertain", True),
    # Dernière ligne tronquée : ignorée
    ([_ligne("envoi"), _ligne("fin", resultat="en_seed")[:25]], "incertain", True),
])
def test_lecture_des_etapes(journal_tmp, lignes, outcome, envoi):
    journal_tmp.chemin("j").write_text("".join(lignes), encoding="utf-8")
    releases = journal_tmp.lire("j")
    assert journal_tmp.bilan(releases)[0] == outcome
    assert journal_tmp.a_envoye(releases) is envoi


def test_priorite_entre_releases(journal_tmp):
    ordre = ["incertain", "pas_en_seed", "erreur", "refuse", "en_seed", "doublon", "ignore"]
    for rang, attendu in enumerate(ordre):
        journal_tmp.chemin("j").write_text("".join(
            _ligne("fin", release=n, resultat=r) for n, r in enumerate(ordre[rang:], 1)
        ), encoding="utf-8")
        assert journal_tmp.bilan(journal_tmp.lire("j"))[0] == attendu
    assert journal_tmp.bilan([]) == ("inconnu", "")


def test_journal_illisible_vaut_envoi_incertain(journal_tmp):
    journal_tmp.chemin("j").mkdir()
    assert journal_tmp.lire("j") is None
    assert journal_tmp.a_envoye(None) and journal_tmp.bilan(None)[0] == "incertain"


@pytest.mark.parametrize("identifiant", ["../../x", "/etc/passwd", "a\0b", "\udce9"])
def test_identifiant_hostile_jamais_dans_le_chemin(journal_tmp, identifiant):
    from core import conf

    chemin = journal_tmp.chemin(identifiant)
    assert chemin.parent == conf.RESULTATS_DIR
    assert len(chemin.stem) == 64 and set(chemin.stem) <= set("0123456789abcdef")


def test_ligne_tronquee_puis_ecriture(tmp_path, monkeypatch):
    sys.path.insert(0, str(banc.RACINE))
    from common import journal

    fichier = tmp_path / "r.jsonl"
    fichier.write_text('{"etape": "envoi", "rel', encoding="utf-8")
    monkeypatch.setenv("U3D_RESULT_FILE", str(fichier))
    assert journal._ecrire({"etape": "preparee", "release": 1})
    assert json.loads(fichier.read_text().splitlines()[-1])["etape"] == "preparee"


def test_purge_garde_les_jobs_en_file(journal_tmp):
    import os

    for identifiant in ("orphelin", "en-file", "recent"):
        journal_tmp.chemin(identifiant).write_text("x", encoding="utf-8")
    for identifiant in ("orphelin", "en-file"):
        os.utime(journal_tmp.chemin(identifiant), (1, 1))
    journal_tmp.purger(30, ["en-file"])
    assert not journal_tmp.chemin("orphelin").exists()
    assert journal_tmp.chemin("en-file").exists() and journal_tmp.chemin("recent").exists()


# ═══ La vraie CLI écrit le journal ═══════════════════════════════════════════

_CAS_CLI = {
    "en_seed":     (dict(), "en_seed", 0, True),
    "pas_en_seed": (dict(mode_qbit="fails"), "pas_en_seed", 3, True),
    "noseed":      (dict(options=("-noseed",)), "pas_en_seed", 0, True),
    "refuse":      (dict(pannes={A: "type_id"}), "refuse", 1, False),
    "doublon":     (dict(pannes={A: "nom_pris"}), "doublon", 4, False),
    "429":         (dict(pannes={A: "429"}), "erreur", 1, False),
    "incertain":   (dict(pannes={A: "500_invisible"}), "incertain", 3, True),
    "noup":        (dict(options=("-noup",)), "ignore", 0, False),
    "avant_tout":  (dict(mode_qbit="injoignable"), "erreur", 1, False),
}


@pytest.mark.parametrize("cas", _CAS_CLI)
def test_vraie_cli_ecrit_le_resultat(tmp_path, journal_tmp, cas):
    options, outcome, code, envoi = _CAS_CLI[cas]
    fichier = journal_tmp.chemin("j")
    run = banc.lancer_cli(tmp_path / "cli", [A], option="-u",
                          variables={"U3D_RESULT_FILE": str(fichier), "U3D_RESULT_RUN": "2"},
                          **options)
    releases = journal_tmp.lire("j")
    assert (run.code, journal_tmp.bilan(releases)[0]) == (code, outcome)
    assert journal_tmp.a_envoye(releases) is envoi
    texte = fichier.read_text(encoding="utf-8")
    assert not [s for s in _SECRETS if s in texte] and "http" not in texte
    assert stat.S_IMODE(fichier.stat().st_mode) == 0o600
    lignes = [json.loads(ligne) for ligne in texte.splitlines()]
    assert {(ligne["version"], ligne["run"]) for ligne in lignes} == {(1, 2)}
    if cas == "en_seed":
        assert [ligne["etape"] for ligne in lignes] == ["preparee", "envoi", "en_ligne", "fin"]
        release = releases[0]
        assert release["tracker_id"] == str(run.tracker.release(A)["id"])
        assert release["path"] == str(run.medias / f"{banc.nom_release(A)}.mkv")
        assert release["tmdb_id"] == 1 and release["display_name"]


def test_journal_impossible_a_ecrire_aucun_envoi(tmp_path):
    run = banc.lancer_cli(tmp_path / "cli", [A], option="-u", envoi_attendu=False,
                          variables={"U3D_RESULT_FILE": str(tmp_path / "absent" / "r.jsonl")})
    assert run.tracker.envois == [] and run.code == 1
    assert "journal des résultats impossible" in run.proc.stdout


# ═══ Du tracker au dashboard, avec la vraie CLI ══════════════════════════════

_VRAIE = """#!{python}
import os, sys
os.execv({python!r}, [{python!r}, {lanceur!r}, *sys.argv[1:]])
"""


def _vraie_cli(tableau, medias_noms=(A,), *, pannes=None, mode_qbit="ok", preferences=None,
               reglages=None, dossier=None):
    d = tableau(reglages)
    tracker = banc.FauxTracker(pannes)
    qbit = banc.QbitInjoignable() if mode_qbit == "injoignable" else banc.FauxQbit(tracker, mode_qbit)
    medias = d.base / "medias"
    contenu = medias / dossier if dossier else medias
    contenu.mkdir(parents=True)
    for repere in medias_noms:
        fichier = contenu / f"{banc.nom_release(repere)}.mkv"
        fichier.write_bytes(repere.encode() * 8192)
        fichier.with_suffix(".nfo").write_text("nfo factice", encoding="utf-8")
    banc.ecrire_config(d.base / "config", tracker.url, qbit.port, preferences)
    d.binaire.write_text(_VRAIE.format(python=sys.executable, lanceur=str(banc.LANCEUR)),
                         encoding="utf-8")
    d.env.update(BANC_RACINE=str(banc.RACINE), BANC_RAPPORT=str(d.base / "rapport.json"),
                 BANC_PORTS=f"{tracker.port},{qbit.port}", BANC_DELAI=str(banc.DELAI_HTTP),
                 BANC_TMDB_EXIT="", BANC_PANNE="", BANC_UN_CYCLE="")
    return d, tracker, qbit, contenu


def _job_vraie_cli(chemin, **champs):
    return f"""
    job = lancer(creer(path={str(chemin)!r}, name={chemin.name!r}, **{champs!r}))
    finir()
    bilan["json"] = job.result_json()
    """


def _sans_secret(d, bilan):
    octets = b"".join(f.read_bytes() for f in [*d.web.glob("history.db*"),
                                              *(d.web / "logs").rglob("*.json")])
    texte = octets.decode("utf-8", "replace") + json.dumps(bilan["webhooks"])
    assert not [s for s in _SECRETS if s in texte]


@pytest.mark.parametrize("cas, options, outcome, statut", [
    ("en_seed", {}, "en_seed", "done"),
    ("pas_en_seed", {"mode_qbit": "fails"}, "pas_en_seed", "error"),
    ("refuse", {"pannes": {A: "type_id"}}, "refuse", "error"),
    ("doublon", {"pannes": {A: "nom_pris"}}, "doublon", "error"),
    ("erreur", {"pannes": {A: "429"}}, "erreur", "error"),
    ("incertain", {"pannes": {A: "500_invisible"}}, "incertain", "error"),
    ("ignore", {"preferences": {"PREFERRED_LANG": "de"}}, "ignore", "error"),
])
def test_bout_en_bout(tableau, cas, options, outcome, statut):
    d, tracker, qbit, medias = _vraie_cli(tableau, reglages={"webhook_url": "http://hook.invalid/x"},
                                          **options)
    fichier = medias / f"{banc.nom_release(A)}.mkv"
    try:
        bilan = d.executer(_job_vraie_cli(fichier))
    finally:
        tracker.fermer()
        qbit.fermer()
    job = bilan["jobs"]["banc-0001"]
    assert (job["outcome"], job["statut"]) == (outcome, statut), job["sortie"]
    entree = bilan["historique"][str(fichier)]
    assert (entree["outcome"], entree["status"]) == (outcome, statut)
    assert bilan["json"]["releases"][0]["outcome"] == outcome
    assert [r["outcome"] for r in bilan["webhooks"][0]["releases"]] == [outcome]
    assert bilan["fichiers_resultats"] == [] and len(bilan["webhooks"]) == 1
    if outcome == "en_seed":
        numero = str(tracker.release(A)["id"])
        assert entree["tracker_id"] == numero == job["releases"][0]["tracker_id"]
        assert bilan["json"]["parsed"]["tmdb_id"] == 1
        assert bilan["json"]["parsed"]["display_name"]
    _sans_secret(d, bilan)


@pytest.mark.parametrize("options, envois", [
    ({"mode_qbit": "injoignable"}, 0),
    ({"pannes": {A: "429"}}, 2),  # le tracker a refusé de traiter : rien n'est parti
], ids=["client_injoignable", "429"])
def test_bout_en_bout_rien_parti_relance(tableau, options, envois):
    d, tracker, qbit, medias = _vraie_cli(
        tableau, reglages={"auto_retry_on_error": True}, **options)
    try:
        bilan = d.executer(_job_vraie_cli(medias / f"{banc.nom_release(A)}.mkv"))
    finally:
        tracker.fermer()
        qbit.fermer()
    assert [j["outcome"] for j in bilan["jobs"].values()] == ["erreur", "erreur"]
    assert len(tracker.envois) == envois


def test_bout_en_bout_pack_une_entree_par_release(tableau):
    dossier = "Série.S01.2020.VFF.1080p.WEB.H264-BANC"
    reperes = ("Serie.S01E01", "Serie.S01E02")
    d, tracker, qbit, pack = _vraie_cli(tableau, reperes, dossier=dossier)
    episode = pack / f"{banc.nom_release(reperes[0])}.mkv"
    try:
        bilan = d.executer(_job_vraie_cli(pack, type="season", episode_upload=str(episode)))
    finally:
        tracker.fermer()
        qbit.fermer()
    job = bilan["jobs"]["banc-0001"]
    assert (job["outcome"], job["statut"]) == ("en_seed", "done"), job["sortie"]
    assert [r["outcome"] for r in job["releases"]] == ["en_seed", "en_seed"]
    assert len({r["tracker_id"] for r in job["releases"]}) == 2
    assert bilan["historique"][str(pack)]["tracker_id"] == job["releases"][1]["tracker_id"]
    assert bilan["historique"][str(episode)]["tracker_id"] == job["releases"][0]["tracker_id"]


@pytest.mark.parametrize("panne", ["lent"])
def test_bout_en_bout_annulation_pendant_l_envoi(tableau, panne):
    d, tracker, qbit, medias = _vraie_cli(tableau, pannes={A: panne})
    fichier = medias / f"{banc.nom_release(A)}.mkv"
    try:
        bilan = d.executer(f"""
        job = lancer(creer(path={str(fichier)!r}))
        attendre(lambda: any(b'"envoi"' in f.read_bytes() for f in conf.RESULTATS_DIR.glob("*.jsonl")))
        time.sleep(0.6)  # le POST est parti, le tracker lent n'a pas répondu
        job.cancel()
        finir()
        """)
    finally:
        tracker.fermer()
        qbit.fermer()
    job = bilan["jobs"]["banc-0001"]
    assert (job["statut"], job["outcome"]) == ("cancelled", "incertain")
    assert bilan["historique"][str(fichier)]["outcome"] == "incertain"
    assert qbit.ajouts == [] and len(tracker.envois) == 1


@pytest.mark.parametrize("etape, outcome, envois", [
    ("captures", "erreur", 0), ("hachage", "erreur", 0), ("client", "pas_en_seed", 1),
])
def test_bout_en_bout_annulation_arrete_tout(tableau, etape, outcome, envois):
    """La CLI et ses sous-programmes sont morts, et la release garde son vrai résultat."""
    d, tracker, qbit, medias = _vraie_cli(tableau, reglages={"auto_retry_on_error": True})
    d.env["BANC_PANNE"] = f"bloque:{etape}"
    fichier = medias / f"{banc.nom_release(A)}.mkv"
    try:
        bilan = d.executer(f"""
        import os
        repere = base / "rapport.json.bloque"
        job = lancer(creer(path={str(fichier)!r}))
        attendre(repere.exists)
        groupe = job._proc.pid
        def vivants():
            try:
                os.killpg(groupe, 0)
                return True
            except ProcessLookupError:
                return False
        bilan["avant"] = vivants()
        job.cancel()
        finir()
        attendre(lambda: not vivants())
        bilan["apres"] = vivants()
        """)
    finally:
        tracker.fermer()
        qbit.fermer()
    job = bilan["jobs"]["banc-0001"]
    assert (job["statut"], job["outcome"]) == ("cancelled", outcome)
    assert bilan["avant"] and not bilan["apres"]
    assert len(bilan["jobs"]) == 1 and bilan["file"] == []  # jamais relancé
    assert len(tracker.envois) == envois and qbit.ajouts == []
    assert (str(fichier) in bilan["historique"]) is bool(envois)


# ═══ Ce que le dashboard conclut ═════════════════════════════════════════════

@pytest.mark.parametrize("plan, outcome, statut", [
    # Le texte affiché ne décide plus rien
    (_plan("en_seed", "envoi", "en_ligne", texte="error: invalid required obligatoire"),
     "en_seed", "done"),
    (_plan("en_seed", "envoi", code=4), "en_seed", "done"),
    (_plan("en_seed", "envoi", code=1), "en_seed", "error"),
    (_plan("en_seed", "envoi", code=-9), "en_seed", "error"),
    # Aucun journal : jamais réussi
    ({"texte": "[RESPONSE]-> 'GEMINI'.....TORRENT UPLOADED SUCCESSFULLY.", "code": 0},
     "inconnu", "error"),
])
def test_statut_selon_le_journal_et_le_code(tableau, plan, outcome, statut):
    d = tableau()
    d.plan(plan)
    bilan = d.executer(_LANCER + """
bilan["statuts"] = [e[1] for e in evenements if e[0] == "job_status"]
""")
    job = bilan["jobs"]["banc-0001"]
    assert (job["outcome"], job["statut"]) == (outcome, statut)
    assert bilan["historique"][str(d.base / "Alpha.mkv")]["outcome"] == outcome
    assert bilan["statuts"][-1]["outcome"] == outcome == job["dict"]["outcome"]
    assert bilan["statuts"][-1]["releases"] == job["releases"] == job["dict"]["releases"]
    assert bilan["fichiers_resultats"] == [] and bilan["file"] == []


@pytest.mark.parametrize("plan, relances", [
    (_plan("erreur", code=1), 1),
    (_plan("erreur", "envoi", code=1), 0),
    (_plan("erreur", code=3), 0),
    (_plan("refuse", code=1), 0),
    (_plan("erreur", "envoi", code=1, envoi_parti=False), 1),
    (_plan("refuse", "envoi", code=1, envoi_parti=False), 0),
    (_plan(None, "envoi", code=1), 0),
    ({"code": 1}, 0),
])
def test_relance_automatique(tableau, plan, relances):
    d = tableau({"auto_retry_on_error": True, "auto_retry_max": 1})
    d.plan(plan)
    assert len(d.executer(_LANCER)["lancements"]) == 1 + relances


def test_delai_depasse_pas_de_relance(tableau):
    d = tableau({"auto_retry_on_error": True})
    d.plan(_plan("erreur", code=1, attente=30, sigterm_ignore=True))
    bilan = d.executer("""
    depasser_le_delai()
    job = lancer(creer())
    finir()
    """)
    job = bilan["jobs"]["banc-0001"]
    assert job["statut"] == "error" and "délai" in job["detail"]
    assert len(bilan["lancements"]) == 1


@pytest.mark.parametrize("plan, outcome, en_historique", [
    (_plan(attente=30), "erreur", False),
    (_plan(None, "envoi", attente=30), "incertain", True),
    (_plan(None, "envoi", "en_ligne", attente=30), "pas_en_seed", True),
    (_plan("en_seed", "envoi", "en_ligne", attente=30), "en_seed", True),
    (_plan(None, "envoi", attente=30, sigterm_ignore=True), "incertain", True),
], ids=["avant", "pendant", "accepte", "apres", "sigterm_ignore"])
def test_annulation(tableau, plan, outcome, en_historique):
    d = tableau({"auto_retry_on_error": True, "webhook_url": "http://hook.invalid/x"})
    d.plan(plan)
    bilan = d.executer("""
    job = lancer(creer(type="season", episode_upload=str(base / "Alpha.S01E01.mkv")))
    pret()
    debut = time.monotonic()
    job.cancel()
    job.cancel()
    finir()
    bilan["duree"] = time.monotonic() - debut
    job.cancel()  # déjà conclu : sans effet
    time.sleep(0.2)
    """)
    job = bilan["jobs"]["banc-0001"]
    assert (job["statut"], job["outcome"]) == ("cancelled", outcome)
    assert bool(bilan["historique"]) is en_historique
    assert len(bilan["lancements"]) == 1 and len(bilan["jobs"]) == 1
    assert [w["status"] for w in bilan["webhooks"]] == ["cancelled"]
    assert bilan["file"] == [] and bilan["fichiers_resultats"] == [] and bilan["duree"] < 10


def test_annulation_en_attente(tableau):
    d = tableau({"webhook_url": "http://hook.invalid/x", "max_concurrent_jobs": 1})
    d.plan(_plan(attente=1))
    bilan = d.executer("""
    premier = lancer(creer("un"))
    second = lancer(creer("deux"))
    pret()
    second.cancel()
    finir()
    time.sleep(0.2)
    """)
    assert bilan["jobs"]["deux"]["statut"] == "cancelled"
    assert len(bilan["lancements"]) == 1 and bilan["file"] == []
    assert sorted(w["job_id"] for w in bilan["webhooks"]) == ["deux", "un"]
    assert [e["job_id"] for e in bilan["historique"].values()] == ["un"]


def test_integrale_une_ligne_par_release(tableau):
    d = tableau({"webhook_url": "http://hook.invalid/x"})
    d.plan(_plan("en_seed", "envoi", tracker_id="11"),
           _plan("en_seed", "envoi", tracker_id="12", tmdb_id=42, display_name="Alpha"),
           _plan("refuse", "envoi", code=1, detail="HTTP 404 : type refusé"))
    bilan = d.executer("""
    dossier = base / "Alpha"
    job = lancer(creer(type="integrale", path=str(dossier), seasons=[str(dossier / "S02")],
                       episode_upload=str(dossier / "S01E01.mkv")))
    finir()
    bilan["caches"] = sorted(db.db_history_paths_set())
    bilan["json"] = job.result_json()
    """)
    job = bilan["jobs"]["banc-0001"]
    dossier = str(d.base / "Alpha")
    assert (job["outcome"], job["statut"], job["detail"]) == (
        "refuse", "error", "HTTP 404 : type refusé")
    assert [r["outcome"] for r in job["releases"]] == ["en_seed", "en_seed", "refuse"]
    assert bilan["historique"][dossier]["outcome"] == "en_seed"
    assert bilan["historique"][dossier]["tracker_id"] == "12"
    assert bilan["historique"][dossier + "/S02"]["outcome"] == "refuse"
    # Chaque ligne a son statut : le refus de S02 ne met pas les autres en erreur
    assert {c: h["status"] for c, h in bilan["historique"].items()} == {
        dossier: "done", dossier + "/S01E01.mkv": "done", dossier + "/S02": "error"}
    episode = dossier + "/S01E01.mkv"
    assert bilan["historique"][episode]["type"] == "file"
    assert bilan["historique"][episode]["tracker_id"] == "11"
    assert bilan["caches"] == [dossier, episode]
    assert bilan["json"]["parsed"]["tmdb_id"] == 42
    assert bilan["webhooks"][0]["releases"] == job["releases"]


def test_discord_et_url_jamais_journalisee(tableau):
    url = "http://hook.invalid/api/webhooks/JETON-SECRET"
    d = tableau({"webhook_url": url, "webhook_format": "discord"})
    d.plan(_plan("doublon", code=4))
    bilan = d.executer(_LANCER + """
import requests
def panne(url, **k):
    raise requests.ConnectionError("impossible de joindre " + url)
requests.post = panne
jobs._fire_webhook(job)
""")
    champs = {c["name"]: c["value"] for c in bilan["webhooks"][0]["embeds"][0]["fields"]}
    assert champs["Statut"] == "Doublon"
    assert bilan["webhooks"][0]["embeds"][0]["color"] == 8421504
    assert any("Webhook échoué" in m for m in bilan["journaux"])
    assert not [m for m in bilan["journaux"] if "JETON" in m or "hook.invalid" in m]


@pytest.mark.parametrize("plan, refuse", [
    (_plan("pas_en_seed", "envoi", code=3), True),
    (_plan(None, "envoi", code=3), True),
    # Refusée ou 429 : la CLI sait que rien n'est parti
    (_plan("refuse", "envoi", code=1, envoi_parti=False), False),
    (_plan("erreur", "envoi", code=1, envoi_parti=False), False),
    # Envoi parti, ou CLI d'avant sans cette information
    (_plan("erreur", "envoi", code=1), True),
    (_plan("en_seed", "envoi", code=1), True),
    (_plan("erreur", code=1), False),
    (_plan("doublon", code=4), False),
])
def test_relance_manuelle(tableau, plan, refuse):
    d = tableau()
    d.plan(plan)
    bilan = d.executer(_LANCER + """
from flask import Flask
from routes.jobs import bp
from routes.history import bp as historique
import routes.history
routes.history.get_qbit_torrents = lambda: ([], None)
app = Flask("banc")
app.register_blueprint(bp)
app.register_blueprint(historique)
client = app.test_client()
reponse = client.post(f"/api/jobs/{job.id}/retry")
bilan["sans"] = [reponse.status_code, reponse.get_json()]
if reponse.status_code == 409:
    bilan["faux"] = client.post(f"/api/jobs/{job.id}/retry", json={"force": "oui"}).status_code
    bilan["force"] = client.post(f"/api/jobs/{job.id}/retry", json={"force": True}).status_code
finir()
bilan["lignes"] = client.get("/api/history").get_json()["rows"]
""")
    code, reponse = bilan["sans"]
    outcome = bilan["jobs"]["banc-0001"]["outcome"]
    if refuse:
        assert (code, reponse["error"], bilan["faux"], bilan["force"]) == (
            409, "force_requise", 409, 200)
        assert reponse["reason"]
    else:
        assert code == 200
    assert len(bilan["lancements"]) == 2
    ligne = bilan["lignes"][0]
    # Chaque ligne ne porte que son propre résultat, pas les releases du job
    assert ligne["outcome"] == outcome and "releases" not in ligne


_ROUTES = """
from flask import Flask
from routes.jobs import bp
app = Flask("banc")
app.register_blueprint(bp)


def poster(*items, **plus):
    return app.test_client().post("/api/jobs", json={"items": list(items), **plus}).get_json()


def element(nom, **champs):
    return {"id": nom, "name": nom, "path": str(base / f"{nom}.mkv"), "type": "file",
            "status": "pending", **champs}
"""


def test_double_clic_un_seul_job(tableau):
    d = tableau({"max_concurrent_jobs": 2})
    d.plan(_plan("en_seed", "envoi", attente=0.5))
    bilan = d.executer(_ROUTES + """
import threading
reel = db.db_history_en_ligne
db.db_history_en_ligne = lambda chemins: (time.sleep(0.2), reel(chemins))[1]  # élargit la fenêtre
clics = []
fils_clics = [threading.Thread(target=lambda: clics.append(poster(element("meme"))))
              for _ in range(2)]
for f in fils_clics:
    f.start()
for f in fils_clics:
    f.join()
bilan["clics"] = [[len(c["created"]), [a["id"] for a in c["en_cours"]]] for c in clics]
finir()
bilan["apres"] = poster(element("meme"))["a_confirmer"]
bilan["force"] = len(poster(element("meme"), force=True)["created"])
finir()
""")
    assert sorted(bilan["clics"]) == [[0, ["meme"]], [1, []]]
    assert [a["nom"] for a in bilan["apres"]] == ["meme"] and bilan["apres"][0]["raison"]
    # Avec « force » : un second job, sous son propre identifiant (donc son journal)
    assert bilan["force"] == 1 and len(bilan["jobs"]) == 2 and len(bilan["lancements"]) == 2


def test_deja_en_ligne_ou_en_cours(tableau):
    """Création et relance manuelle passent par le même contrôle."""
    d = tableau({"max_concurrent_jobs": 1})
    pack = d.base / "Pack"
    pack.mkdir()
    d.plan(_plan("erreur", code=1), _plan("en_seed", "envoi", attente=0.5))
    bilan = d.executer(_ROUTES + """
pack = base / "Pack"
episode = str(pack / "S01E01.mkv")
entree = dict(type="file", tag="", processed_at="2026-01-01", status="error", job_id=None,
              source=None, tracker_id=None, detail="")
db.db_record_job_history({episode: {**entree, "outcome": "en_seed"},
                          str(base / "Film1.mkv"): {**entree, "outcome": "pas_en_seed"}})
# Un job en erreur sans envoi, puis un autre sur le même chemin
poster(element("a"))
finir()
encore = poster(element("a2", path=str(base / "a.mkv")))
bilan["apres_erreur"] = len(encore["created"])
relance = lambda jid: app.test_client().post(f"/api/jobs/{jid}/retry").status_code
bilan["relance_en_cours"] = relance("a")
# Pack dont l'épisode S01E01, calculé, est déjà en ligne
saison = element("Pack", path=str(pack), type="season", episode_upload=episode)
bilan["pack"] = [a["id"] for a in poster(saison)["a_confirmer"]]
# Collection : seul le film déjà en ligne est retenu
films = [str(base / "Film1.mkv"), str(base / "Film2.mkv")]
numeros = {f: {"id": n, "genre": "movie"} for n, f in enumerate(films, 1)}
collection = poster(element("coll", type="collection", files=films, film_tmdb=numeros))
bilan["collection"] = [[a["id"], a["chemin"]] for a in collection["a_confirmer"]]
bilan["crees"] = [j["name"] for j in collection["created"]]
finir()
# a2 a envoyé : l'ancien « a » ne se relance plus sans confirmation,
# même si la ligne d'historique a été retirée (la liste des jobs le sait)
db.db_delete_history_path(str(base / "a.mkv"))
bilan["relance_apres_envoi"] = relance("a")
""")
    assert bilan["apres_erreur"] == 1
    assert (bilan["relance_en_cours"], bilan["relance_apres_envoi"]) == (409, 409)
    assert bilan["pack"] == ["Pack"]
    assert bilan["collection"] == [["coll", str(d.base / "Film1.mkv")]]
    assert bilan["crees"] == ["Film2.mkv"]


def test_envoi_absent_de_l_historique_demande_confirmation(tableau):
    """Historique impossible à écrire, puis liste vidée : la file le sait encore."""
    d = tableau()
    d.plan(_plan("en_seed", "envoi"))
    bilan = d.executer(_ROUTES + """
def panne(job):
    raise OSError("disque plein")
jobs.add_to_history = panne
poster(element("a"))
finir()
app.test_client().post("/api/jobs/clear")
bilan["apres"] = len(poster(element("a"))["a_confirmer"])
""")
    assert bilan["apres"] == 1 and len(bilan["lancements"]) == 1


def test_pas_de_relance_auto_apres_un_jumeau_en_ligne(tableau):
    d = tableau({"max_concurrent_jobs": 2, "auto_retry_on_error": True})
    d.plan(_plan("erreur", code=1, attente=2), _plan("en_seed", "envoi"))
    bilan = d.executer(_ROUTES + """
poster(element("a"))
pret()
poster(element("b", path=str(base / "a.mkv")), force=True)
finir()
time.sleep(0.3)
finir()
""")
    assert sorted(j["outcome"] for j in bilan["jobs"].values()) == ["en_seed", "erreur"]
    assert len(bilan["lancements"]) == 2


def test_identifiant_de_job_hostile(tableau):
    d = tableau()
    d.plan(_plan("en_seed", "envoi", attente=1))
    bilan = d.executer("""
    job = lancer(creer("../../x"))
    pret()
    bilan["pendant"] = sorted(f.name for f in conf.RESULTATS_DIR.iterdir())
    finir()
    """)
    assert bilan["jobs"]["../../x"]["outcome"] == "en_seed"
    assert [len(Path(n).stem) for n in bilan["pendant"]] == [64, 64]
    assert not [f for f in d.base.rglob("x.jsonl")] + [f for f in d.base.rglob("x.pid")]


# ═══ Redémarrage du dashboard ════════════════════════════════════════════════

_PREMIERE_INSTANCE = """
job = lancer(creer())
pret()
"""
_SECONDE_INSTANCE = """
finir()
attendre(lambda: webhooks, quoi="le webhook")
time.sleep(0.2)
"""


def _vivant(d, rang=0):
    from core.resultats import heure_de_demarrage

    return heure_de_demarrage(int((d.base / f"pid-{rang}").read_text())) is not None


def _redemarrer(tableau, plan, avant=_PREMIERE_INSTANCE, entre=None, attendu_vivant=True):
    d = tableau({"webhook_url": "http://hook.invalid/x", "auto_retry_on_error": True})
    d.plan(plan)
    d.executer(avant)
    assert _vivant(d) is attendu_vivant, "l'ancienne CLI devait survivre au dashboard"
    if entre:
        entre(d)
    d.plan(_plan("en_seed", "envoi", "en_ligne"))
    return d, d.executer(_SECONDE_INSTANCE)


@pytest.mark.parametrize("plan", [
    _plan(attente=60),
    _plan(attente=60, sigterm_ignore=True),
    {"attente": 60},  # aucun journal
], ids=["preparee", "sigterm_ignore", "sans_fichier"])
def test_redemarrage_sans_envoi_le_job_repart(tableau, plan):
    d, bilan = _redemarrer(tableau, plan)
    assert not _vivant(d)
    job = bilan["jobs"]["banc-0001"]
    assert (job["statut"], job["outcome"], len(job["releases"])) == ("done", "en_seed", 1)
    assert len(bilan["lancements"]) == 2 and bilan["file"] == []


@pytest.mark.parametrize("plan, outcome", [
    (_plan(None, "envoi", attente=60), "incertain"),
    (_plan(None, "envoi", attente=60, sigterm_ignore=True), "incertain"),
    (_plan(None, "envoi", "en_ligne", attente=60), "pas_en_seed"),
    (_plan("en_seed", "envoi", "en_ligne", attente=60), "en_seed"),
    (_plan("erreur", "envoi", attente=60), "erreur"),
])
def test_redemarrage_apres_envoi_jamais_relance(tableau, plan, outcome):
    d, bilan = _redemarrer(tableau, plan)
    assert not _vivant(d)
    job = bilan["jobs"]["banc-0001"]  # visible dans la liste des jobs
    assert (job["statut"], job["outcome"]) == ("error", outcome)
    assert "interrompu par un redémarrage" in job["detail"]
    assert bilan["historique"][str(d.base / "Alpha.mkv")]["outcome"] == outcome
    assert len(bilan["lancements"]) == 1 and len(bilan["webhooks"]) == 1
    assert bilan["file"] == [] and bilan["fichiers_resultats"] == []


@pytest.mark.parametrize("etapes, lancements", [(["envoi"], 1), ([], 2)])
def test_redemarrage_pid_reutilise_pas_tue(tableau, etapes, lancements):
    autre = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                             start_new_session=True)

    def reutiliser(d):
        fichier, = (d.web / "logs" / "resultats").glob("*.pid")
        ancien = int(fichier.read_text().split()[0])
        import os
        os.kill(ancien, signal.SIGKILL)
        fichier.write_text(f"{autre.pid} 1")

    try:
        _, bilan = _redemarrer(tableau, _plan(None, *etapes, attente=60), entre=reutiliser)
        assert autre.poll() is None
        assert len(bilan["lancements"]) == lancements
    finally:
        autre.kill()
        autre.wait()


@pytest.mark.parametrize("etapes, en_historique", [(["envoi"], True), ([], False)])
def test_redemarrage_d_un_job_annule(tableau, etapes, en_historique):
    avant = _PREMIERE_INSTANCE + """
resultats.DELAI_ARRET = 60  # le dashboard meurt avant le SIGKILL
job.cancel()
"""
    d, bilan = _redemarrer(tableau, _plan(None, *etapes, attente=60, sigterm_ignore=True),
                           avant=avant)
    assert not _vivant(d)
    assert bilan["jobs"]["banc-0001"]["statut"] == "cancelled"
    assert bool(bilan["historique"]) is en_historique
    assert len(bilan["lancements"]) == 1 and bilan["file"] == []


@pytest.mark.parametrize("plan, outcome", [
    (_plan(None, "envoi", attente=60, sigterm_ignore=True), "incertain"),
    (_plan("en_seed", "envoi", attente=60), "en_seed"),
])
def test_sous_eventlet_annulation_delai_et_redemarrage(tableau, plan, outcome):
    """Le dashboard tourne avec eventlet : rien ne doit le bloquer."""
    pytest.importorskip("eventlet")
    scenarios = {
        "annulation": ["""
            job = lancer(creer())
            pret()
            job.cancel()
            finir()
            """],
        "delai": ["""
            depasser_le_delai()
            job = lancer(creer())
            finir()
            """],
        "redemarrage": [_PREMIERE_INSTANCE, _SECONDE_INSTANCE],
    }

    def executer(scenario, d):
        for code in scenarios[scenario]:
            bilan = d.executer(code)
        return bilan

    bancs = []
    for scenario in scenarios:
        d = tableau({"webhook_url": "http://hook.invalid/x"}, nom=scenario)
        (d.base / "eventlet").touch()
        d.plan(plan)
        bancs.append(d)
    # En même temps : chacun a son dossier et son processus
    with ThreadPoolExecutor(len(bancs)) as fils:
        bilans = list(fils.map(executer, scenarios, bancs))
    for scenario, d, bilan in zip(scenarios, bancs, bilans):
        assert bilan["jobs"]["banc-0001"]["outcome"] == outcome, scenario
        assert not _vivant(d), scenario


# ═══ Résultat par chemin ═════════════════════════════════════════════════════

_JAMAIS_PARTIE = "pas envoyée : le job s'est arrêté avant"


def _arbre(d, cas):
    """(champs du job, chemins attendus dans l'historique)."""
    dossier = d.base / "Alpha"
    (dossier / "S02").mkdir(parents=True)
    champs = dict(path=str(dossier), episode_upload=str(dossier / "S01E01.mkv"))
    if cas == "integrale":
        champs.update(type="integrale", seasons=[str(dossier / "S02")])
    else:
        champs.update(type="season", episode_num=1 if cas == "episode_seul" else None)
    return champs, str(dossier), str(dossier / "S02")


def _en_seed(numero, **plus):
    return _plan("en_seed", "envoi", "en_ligne", tracker_id=numero, **plus)


# cas, plan, commande pendant laquelle on coupe, {chemin: (outcome, numéro)}
# « ep » : la release de l'épisode S01E01, qui a sa propre ligne
_COUPURES = {
    "saison_apres_episode": ("saison", [_en_seed("11", attente=60)], 0,
                             {"dossier": ("erreur", None), "ep": ("en_seed", "11")}),
    "integrale_apres_episode": ("integrale", [_en_seed("11", attente=60)], 0,
                                {"dossier": ("erreur", None), "s02": ("erreur", None),
                                 "ep": ("en_seed", "11")}),
    "integrale_apres_dossier": ("integrale", [_en_seed("11"), _en_seed("12", attente=60)], 1,
                                {"dossier": ("en_seed", "12"), "s02": ("erreur", None),
                                 "ep": ("en_seed", "11")}),
    "episode_seul": ("episode_seul", [_en_seed("11", attente=60)], 0,
                     {"dossier": ("en_seed", "11")}),
}


@pytest.mark.parametrize("coupure", ["annulation", "redemarrage"])
@pytest.mark.parametrize("nom", _COUPURES)
def test_un_chemin_n_herite_jamais_d_une_autre_release(tableau, nom, coupure):
    cas, plan, rang, attendu = _COUPURES[nom]
    d = tableau()
    champs, dossier, s02 = _arbre(d, cas)
    chemins = {"dossier": dossier, "s02": s02, "ep": champs["episode_upload"]}
    d.plan(*plan)
    lancer = f"""
    job = lancer(creer(**{champs!r}))
    pret({rang})
    """
    fin = """
    finir()
    from core import autoscan
    bilan["caches"] = sorted(db.db_history_paths_set())
    bilan["proposes"] = [i["path"] for i in autoscan._jamais_tentes(
        [{"path": p, "type": "season"} for p in %r])]
    """ % [chemins[c] for c in attendu]
    if coupure == "annulation":
        bilan = d.executer(textwrap.dedent(lancer) + "job.cancel()\n" + textwrap.dedent(fin))
    else:
        d.executer(lancer)
        bilan = d.executer(fin)
    assert len(bilan["lancements"]) == rang + 1
    lignes = bilan["historique"]
    assert set(lignes) == {chemins[c] for c in attendu}
    for cle, (outcome, numero) in attendu.items():
        ligne = lignes[chemins[cle]]
        assert (ligne["outcome"], ligne.get("tracker_id")) == (outcome, numero), cle
        if outcome == "erreur":
            assert ligne["detail"] == _JAMAIS_PARTIE
        else:
            assert ligne["status"] == "done"
        # Jamais partie : visible dans les scans ; dans tous les cas, pas d'auto-upload
        assert (chemins[cle] in bilan["caches"]) is (outcome == "en_seed")
    assert bilan["proposes"] == []


@pytest.mark.parametrize("cas, commandes", [("integrale", 3), ("saison", 2), ("episode_seul", 1)])
def test_job_complet_chaque_chemin_sa_release(tableau, cas, commandes):
    d = tableau()
    champs, dossier, s02 = _arbre(d, cas)
    d.plan(*[_en_seed(str(n)) for n in (11, 12, 13)])
    bilan = d.executer(f"""
    job = lancer(creer(**{champs!r}))
    finir()
    """)
    numeros = {chemin: ligne["tracker_id"] for chemin, ligne in bilan["historique"].items()}
    ep = champs["episode_upload"]
    attendu = {"integrale": {ep: "11", dossier: "12", s02: "13"},
               "saison": {ep: "11", dossier: "12"},
               "episode_seul": {dossier: "11"}}[cas]
    assert numeros == attendu and len(bilan["lancements"]) == commandes
    assert {ligne["outcome"] for ligne in bilan["historique"].values()} == {"en_seed"}


@pytest.mark.parametrize("code, outcome", [(1, "erreur"), (0, "inconnu"), (3, "incertain")])
def test_commande_sans_aucune_release_jamais_en_seed(tableau, code, outcome):
    d = tableau()
    champs, dossier, _ = _arbre(d, "saison")
    d.plan(_en_seed("11"), {"code": code})
    bilan = d.executer(f"""
    job = lancer(creer(**{champs!r}))
    finir()
    """)
    assert bilan["historique"][dossier]["outcome"] == outcome
    assert "tracker_id" not in bilan["historique"][dossier]


def test_episode_jamais_envoye_pas_de_ligne(tableau):
    d = tableau()
    champs, dossier, _ = _arbre(d, "saison")
    d.plan(_plan("doublon", code=4), _en_seed("12"))
    bilan = d.executer(f"""
    job = lancer(creer(**{champs!r}))
    finir()
    """)
    assert list(bilan["historique"]) == [dossier]


@pytest.mark.parametrize("cas", ["saison", "integrale"])
def test_annule_sans_aucun_envoi_rien_d_ecrit(tableau, cas):
    d = tableau()
    champs, _, _ = _arbre(d, cas)
    d.plan(_plan(attente=60))
    bilan = d.executer(f"""
    job = lancer(creer(**{champs!r}))
    pret()
    job.cancel()
    finir()
    """)
    assert bilan["historique"] == {}


# ═══ Panne imprévue dans le dashboard ════════════════════════════════════════

def _panne(cible):
    return f"""
def panne(*a, **k):
    raise RuntimeError("panne imprévue")
{cible} = panne
"""


@pytest.mark.parametrize("cible, lancements", [
    ("jobs.Job._commands", 0),
    ("jobs.Job._run_pty", 0),
    ("jobs.resultats.bilan", 1),
    ("jobs.Job._annoncer", 1),
])
def test_panne_imprevue_job_conclu_une_fois(tableau, cible, lancements):
    d = tableau({"webhook_url": "http://hook.invalid/x", "auto_retry_on_error": True})
    d.plan(_plan("en_seed", "envoi"))
    bilan = d.executer(_panne(cible) + _LANCER + """
job.cancel()  # déjà conclu : sans effet
""")
    job = bilan["jobs"]["banc-0001"]
    attendu = "done" if cible.endswith("_annoncer") else "error"
    assert job["statut"] == attendu and len(bilan["jobs"]) == 1
    assert len(bilan["lancements"]) == lancements and len(bilan["webhooks"]) == 1
    assert bilan["file"] == []


@pytest.mark.parametrize("cible, en_historique, en_file", [
    ("jobs.save_job_transcript", True, False),
    ("jobs.add_to_history", False, True),
    ("jobs.remove_from_queue_state", True, True),
])
def test_panne_d_ecriture_ni_blocage_ni_relance(tableau, cible, en_historique, en_file):
    d = tableau({"webhook_url": "http://hook.invalid/x", "auto_retry_on_error": True})
    d.plan(_plan("en_seed", "envoi", "en_ligne"))
    bilan = d.executer(_panne(cible) + _LANCER)
    assert bilan["jobs"]["banc-0001"]["statut"] == "done" and len(bilan["webhooks"]) == 1
    assert bool(bilan["historique"]) is en_historique
    assert bool(bilan["file"]) is en_file and bool(bilan["fichiers_resultats"]) is en_file
    # Redémarrage : jamais relancé, et l'entrée manquante est écrite
    bilan = d.executer("finir()\ntime.sleep(0.2)\n")
    assert len(bilan["lancements"]) == 1 and bilan["file"] == []
    assert bilan["historique"][str(d.base / "Alpha.mkv")]["outcome"] == "en_seed"


def test_identifiant_du_navigateur_de_forme_stricte(tableau):
    d = tableau()
    d.plan(_plan("en_seed", "envoi"))
    bilan = d.executer("""
    from flask import Flask
    from routes.jobs import bp
    app = Flask("banc")
    app.register_blueprint(bp)
    item = {"name": "Alpha", "type": "file", "status": "pending"}
    for n, identifiant in enumerate(("../../x", "a/b", "x" * 65, "ok\\n", 5, ["x"], "Bon_id-1")):
        app.test_client().post("/api/jobs", json={"force": True, "items": [
            {**item, "id": identifiant, "path": str(base / f"Alpha{n}.mkv")}]})
    finir()
    """)
    assert len(bilan["jobs"]) == 7 and "Bon_id-1" in bilan["jobs"]
    assert {len(i) for i in bilan["jobs"] if i != "Bon_id-1"} == {36}
    assert not list(d.base.rglob("x.json"))
    assert len(list((d.web / "logs" / "upload").glob("*.json"))) == 7


# ═══ Auto-upload : jamais en boucle ══════════════════════════════════════════

@pytest.mark.parametrize("plan, proposee", [
    (_plan("refuse", "envoi", code=1), 3), (_plan("erreur", code=1), 3),
    (_plan("ignore", code=4), 3), ({"code": 0}, 1),
], ids=["refuse", "erreur", "ignore", "inconnu"])
def test_auto_upload_sans_boucle(tableau, plan, proposee):
    d = tableau()
    source = d.base / "source"
    source.mkdir()
    (source / f"{banc.nom_release(A)}.mkv").write_bytes(b"v" * 100)
    banc_envoi.activer(d, source)
    d.plan(plan)
    bilan = d.executer("""
    from core import autoscan, duplicate
    autoscan.envoi.vague_due = lambda secondes: True  # hors sujet ici
    autoscan._STABLE_S = autoscan._REPOS_S = 0
    duplicate.apply_duplicate_checks = lambda items: (items, False, [])  # hors sujet ici
    for _ in range(3):
        autoscan._do_scan()
        finir()
        shared._jobs.clear()  # liste vidée ou dashboard redémarré : l'historique suffit
    bilan["proposes"] = [i["status"] for e, d in evenements if e == "auto_scan_done"
                         for i in d["items"]]
    """)
    assert len(bilan["lancements"]) == 1
    # Refusée, en erreur ou ignorée : toujours proposée à l'utilisateur
    assert bilan["proposes"] == ["pending"] * proposee


def test_auto_upload_saute_ce_qui_est_en_file_et_la_suite_passe(tableau):
    d = tableau()
    source = d.base / "source"
    source.mkdir()
    for repere in ("Alpha", "Bravo"):
        (source / f"{banc.nom_release(repere)}.mkv").write_bytes(b"v" * 100)
    banc_envoi.activer(d, source, max_per_run=1)
    d.plan(_plan("refuse", "envoi", code=1, attente=1))
    bilan = d.executer("""
    from core import autoscan, duplicate
    autoscan.envoi.vague_due = lambda secondes: True  # hors sujet ici
    autoscan._STABLE_S = autoscan._REPOS_S = 0
    duplicate.apply_duplicate_checks = lambda items: (items, False, [])  # hors sujet ici
    autoscan._do_scan()
    autoscan._do_scan()
    autoscan._do_scan()
    finir()
    """)
    assert len(bilan["lancements"]) == 2 and len(set(bilan["lancements"])) == 2


def test_auto_upload_ecarte_liste_file_et_episode_en_ligne(tableau):
    d = tableau()
    source = d.base / "source"
    source.mkdir()
    films = [source / f"{banc.nom_release(r)}.mkv" for r in ("Alpha", "Bravo")]
    for film in films:
        film.write_bytes(b"v" * 100)
    pack = source / "Serie.S01.2020.VFF.1080p.WEB.H264-BANC"
    pack.mkdir()
    episode = pack / f"{banc.nom_release('Serie.S01E01')}.mkv"
    for nom in (episode, pack / f"{banc.nom_release('Serie.S01E02')}.mkv"):
        nom.write_bytes(b"v" * 100)
    banc_envoi.activer(d, source)
    d.plan(_plan("en_seed", "envoi"))
    bilan = d.executer(f"""
    from core import autoscan, duplicate
    autoscan.envoi.vague_due = lambda secondes: True  # hors sujet ici
    autoscan._STABLE_S = autoscan._REPOS_S = 0
    duplicate.apply_duplicate_checks = lambda items: (items, False, [])  # hors sujet ici
    # Alpha : terminé dans la liste, sa ligne d'historique retirée à la main
    job = lancer(creer(path={str(films[0])!r}))
    finir()
    db.db_delete_history_path({str(films[0])!r})
    # Bravo : encore en file sans être dans la liste (historique non écrit)
    conf.add_to_queue_state("orphelin", {{"path": {str(films[1])!r}}})
    # Pack : son épisode S01E01 est déjà en ligne
    db.db_record_job_history({{{str(episode)!r}: dict(
        type="file", tag="", processed_at="2026-01-01", status="done", job_id=None, source=None,
        tracker_id="9", outcome="en_seed", detail="")}})
    autoscan._do_scan()
    finir()
    bilan["proposes"] = sorted(i["path"] for e, donnees in evenements if e == "auto_scan_done"
                               for i in donnees["items"] if i["status"] == "pending")
    """)
    assert bilan["proposes"] == sorted(map(str, [*films, pack]))
    assert len(bilan["lancements"]) == 1 and len(bilan["jobs"]) == 1


def test_un_nom_mal_encode_n_arrete_pas_les_autres(tableau):
    d = tableau()
    source = d.base / "source"
    source.mkdir()
    for nom in (b"Aaa\xe9.2020.VFF.1080p.WEB.H264-BANC.mkv", b"Bravo.2020.VFF.1080p.WEB.H264-BANC.mkv"):
        with open(bytes(source) + b"/" + nom, "wb") as fichier:
            fichier.write(b"v" * 100)
    banc_envoi.activer(d, source)
    d.plan(_plan("en_seed", "envoi"))
    bilan = d.executer(_ROUTES + """
from core import autoscan, duplicate
autoscan.envoi.vague_due = lambda secondes: True  # hors sujet ici
autoscan._STABLE_S = autoscan._REPOS_S = 0
duplicate.apply_duplicate_checks = lambda items: (items, False, [])  # hors sujet ici
autoscan._do_scan()
finir()
bilan["auto"] = len(shared._jobs)
shared._jobs.clear()
reponse = poster(element("x", path=str(base / "x\\udce9.mkv")), element("y"))
bilan["page"] = [j["id"] for j in reponse["created"]]
finir()
""")
    assert bilan["auto"] == 2 and bilan["page"] == ["x", "y"]
    assert str(source / "Bravo.2020.VFF.1080p.WEB.H264-BANC.mkv") in bilan["historique"]


# ═══ Lancement et reprise impossibles ════════════════════════════════════════

def test_lancement_et_reprise_impossibles(tableau):
    d = tableau({"webhook_url": "http://hook.invalid/x"})
    bilan = d.executer("""
    reel = jobs.pty.openpty

    def plus_de_pty():
        raise OSError(24, "Too many open files")

    jobs.pty.openpty = plus_de_pty
    lancer(creer("pty"))
    finir()
    jobs.pty.openpty = reel
    (base / ".venv" / "bin" / "unit3dup").unlink()
    popen = lancer(creer("popen", path=str(base / "Bravo.mkv")))
    finir()
    popen._conclure()  # déjà conclu : ni second webhook, ni seconde écriture

    def panne(job_id):
        raise RuntimeError("reprise")

    conf.add_to_queue_state("reprise", {**creer("reprise").item, "path": str(base / "C.mkv")})
    resultats.est_annule = panne
    jobs._restore_queue()
    bilan["en_memoire"] = list(shared._job_queue)
    """)
    for identifiant, chemin in (("pty", "Alpha.mkv"), ("popen", "Bravo.mkv")):
        job = bilan["jobs"][identifiant]
        assert (job["statut"], job["outcome"]) == ("error", "erreur"), identifiant
        assert job["detail"].startswith("commande impossible à lancer"), identifiant
        assert bilan["historique"][str(d.base / chemin)]["outcome"] == "erreur"
    assert "Too many open files" in bilan["jobs"]["pty"]["detail"]
    assert "commande impossible" in bilan["historique"][str(d.base / "Bravo.mkv")]["detail"]
    assert [w["job_id"] for w in bilan["webhooks"]] == ["pty", "popen"]
    reprise = bilan["jobs"]["reprise"]
    assert (reprise["statut"], reprise["outcome"]) == ("error", "incertain")
    assert bilan["en_memoire"] == [] and bilan["file"] == ["reprise"]


# ═══ Affichage ═══════════════════════════════════════════════════════════════

def test_libelle_erreur_et_en_tete_de_carte():
    from core import job

    statique = banc.RACINE / "web" / "static"
    libelles = {lg: json.loads((statique / "locales" / f"{lg}.json").read_text(encoding="utf-8"))
                ["outcome.erreur"] for lg in ("fr", "en", "es", "it", "de")}
    assert libelles == {"fr": "Erreur", "en": "Error", "es": "Error", "it": "Errore", "de": "Fehler"}
    assert job._DISCORD["erreur"][0] == "Erreur"
    css = (statique / "css" / "style.css").read_text(encoding="utf-8")
    assert "flex-wrap: wrap" in css.split(".job-card .card-header {")[1].split("}")[0]


# ═══ Base ════════════════════════════════════════════════════════════════════

@pytest.fixture()
def base_neuve(tmp_path, monkeypatch):
    from core import db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(db, "_db_existed", True)
    db.init_db()
    return db


def _entree(outcome, tracker_id=None, job="j2"):
    return {"type": "file", "tag": "", "processed_at": "2026-01-01", "status": "error",
            "job_id": job, "source": None, "tracker_id": tracker_id, "outcome": outcome,
            "detail": ""}


_NON_EN_LIGNE = ("doublon", "ignore", "refuse", "erreur", "inconnu")


@pytest.mark.parametrize("ancienne", [
    {"outcome": "en_seed"}, {"outcome": "pas_en_seed"}, {"outcome": "incertain"},
    {"outcome": None, "status": "done"},
    {"outcome": None, "status": "done", "source": "gemini_inventory"},
])
@pytest.mark.parametrize("nouveau", _NON_EN_LIGNE)
def test_ligne_en_ligne_jamais_ecrasee(base_neuve, ancienne, nouveau):
    base_neuve.db_record_job_history(
        {"/m/a": {**_entree(None, "5", "j1"), **ancienne}})
    base_neuve.db_record_job_history({"/m/a": _entree(nouveau)})
    ligne = base_neuve.db_load_history()["/m/a"]
    assert (ligne["job_id"], ligne.get("outcome"), ligne["tracker_id"]) == (
        "j1", ancienne["outcome"], "5")


@pytest.mark.parametrize("ancien", _NON_EN_LIGNE + (None,))
def test_ligne_pas_en_ligne_remplacee(base_neuve, ancien):
    base_neuve.db_record_job_history({"/m/a": _entree(ancien, job="j1")})
    base_neuve.db_record_job_history({"/m/a": _entree("en_seed", "9")})
    ligne = base_neuve.db_load_history()["/m/a"]
    assert (ligne["outcome"], ligne["tracker_id"]) == ("en_seed", "9")


@pytest.mark.parametrize("ligne, en_ligne", [
    ({"outcome": "en_seed"}, True), ({"outcome": "pas_en_seed"}, True),
    ({"outcome": "incertain"}, True), ({"outcome": None, "status": "done"}, True),
    ({"outcome": None, "source": "gemini_inventory"}, True),
    *[({"outcome": o}, False) for o in _NON_EN_LIGNE], ({"outcome": None}, False),
])
def test_historique_deja_en_ligne(base_neuve, ligne, en_ligne):
    base_neuve.db_record_job_history({"/m/a": {**_entree(None), **ligne}})
    assert base_neuve.db_history_en_ligne({"/m/a", "/m/b"}) is en_ligne


def test_scans_refus_erreur_ignore_restent_proposes(base_neuve):
    tous = ("en_seed", "pas_en_seed", "incertain", "doublon", "inconnu", None,
            "refuse", "erreur", "ignore")
    base_neuve.db_record_job_history({f"/m/{o}": _entree(o) for o in tous})
    assert base_neuve.db_history_paths_set() == {
        f"/m/{o}" for o in tous if o not in ("refuse", "erreur", "ignore")}
    assert base_neuve.db_history_outcome_paths() == {f"/m/{o}" for o in tous if o}


def test_inventaire_retrouve_une_release_en_erreur(base_neuve):
    base_neuve.db_record_job_history({"/m/a": _entree("erreur")})
    base_neuve.db_update_tracker_id_if_missing("/m/a", "12")
    assert base_neuve.db_history_paths_set() == {"/m/a"}
    assert base_neuve.db_history_paths_by_source("gemini_inventory") == {"/m/a"}


# Dernière version sans les colonnes outcome et detail
_ANCIENNE_VERSION = "c0baa01"

_ANCIEN_CODE = """
import json, sys
sys.path.insert(0, sys.argv[1])
from core import db
ligne = dict(type="file", tag="T", processed_at="2026-01-01", status=sys.argv[3],
             job_id="ancien", source=None, tracker_id=None)
db.db_upsert_history_paths([sys.argv[2]], ligne)
print(json.dumps([db.db_load_history(), db.db_history_query()[0],
                  sorted(db.db_history_paths_set())]))
"""


def test_migration_et_retour_en_arriere(tmp_path):
    archive = subprocess.run(
        ["git", "-C", str(banc.RACINE), "archive", _ANCIENNE_VERSION, "web/core"],
        capture_output=True,
    )
    if archive.returncode:
        pytest.skip("historique git indisponible")
    ancien = tmp_path / "ancien"
    ancien.mkdir()
    subprocess.run(["tar", "-x", "-C", str(ancien)], input=archive.stdout, check=True)

    def executer(racine, chemin, statut):
        env = banc.environnement(tmp_path)
        env["UNIT3DUP_CONFIG_ROOT"] = str(tmp_path / "config")
        proc = subprocess.run(
            [sys.executable, "-c", _ANCIEN_CODE, str(racine), chemin, statut],
            capture_output=True, text=True, env=env, cwd=tmp_path, timeout=30,
        )
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)

    executer(ancien / "web", "/m/ancienne", "done")
    nouveau = tmp_path / "nouveau" / "web"
    shutil.copytree(banc.RACINE / "web" / "core", nouveau / "core",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(ancien / "web" / "history.db", nouveau / "history.db")

    # La nouvelle version migre, lit l'ancienne ligne sans la réécrire
    charge, lignes, caches = executer(nouveau, "/m/autre", "error")
    assert "outcome" not in charge["/m/ancienne"] and caches == ["/m/ancienne", "/m/autre"]
    assert [ligne["outcome"] for ligne in lignes] == [None, None]
    subprocess.run([sys.executable, "-c",
                    "import sys; sys.path.insert(0, sys.argv[1]); from core import db; "
                    "db.db_record_job_history({'/m/neuve': dict(type='file', tag='', "
                    "processed_at='2026-02-01', status='error', job_id='j', source=None, "
                    "tracker_id='3', outcome='refuse', detail='non')})", str(nouveau)],
                   check=True, cwd=tmp_path, env=banc.environnement(tmp_path))

    # L'ancienne version lit et écrit la base migrée
    shutil.copy(nouveau / "history.db", ancien / "web" / "history.db")
    charge, lignes, caches = executer(ancien / "web", "/m/retour", "done")
    assert caches == ["/m/ancienne", "/m/autre", "/m/neuve", "/m/retour"]
    assert charge["/m/neuve"]["status"] == "error" and len(lignes) == 4
