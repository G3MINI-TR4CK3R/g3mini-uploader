# -*- coding: utf-8 -*-
"""Envois incertains : la preuve et la mise en seed (``-verifier``, par le moteur actuel et par
le tronc du nouveau), puis le dashboard."""
import json
import subprocess
import sys
import time
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import faux_services as banc  # noqa: E402
import serveur_fork  # noqa: E402
from banc_dashboard import Dashboard  # noqa: E402

A = "Alpha"
NOM = banc.nom_release(A)
_SECRETS = (banc.CLE_API, "cle_autre", "CLEBIDON", "pid_bidon")


# ═══ La vraie CLI en mode -verifier ══════════════════════════════════════════

MOTEURS = {"actuel": banc.LANCEUR, "tronc": Path(__file__).with_name("lanceur_tronc.py")}


def _verifier(base: Path, moteur, *, envoyeur="banc", cree=None, sur_le_tracker=True, taille=0,
              mode_tracker=None, panne_recherche=None, mode_qbit="ok", disque=None,
              pseudo_regle=None, second_compte=False, anonyme=None):
    """Une release déjà « envoyée » : archive locale, tracker garni, puis ``-verifier``."""
    medias, config = base / "medias", base / "config"
    medias.mkdir(parents=True)
    video = medias / f"{NOM}.mkv"
    video.write_bytes(b"x" * 8192)
    envoye = banc.bencode2.bencode({b"info": {
        b"name": video.name.encode(), b"length": 8192, b"piece length": 16384,
        b"pieces": bytes(range(20))}})
    tracker = banc.FauxTracker({A: mode_tracker} if mode_tracker else None)
    tracker.panne_recherche = panne_recherche
    if sur_le_tracker:
        release = tracker._nouvelle(NOM, envoye, "1", envoyeur)
        release["taille"] += taille
        if isinstance(cree, timedelta):  # âge : calculé au moment du test
            cree = (datetime.now(timezone.utc) - cree).isoformat().replace("+00:00", "Z")
        release["cree"] = cree or release["cree"]
        tracker.releases.append(release)
    qbit = banc.FauxQbit(tracker, mode_qbit)
    reglages = {"Gemini_USERNAME": pseudo_regle}
    equipe = None
    if second_compte:  # le tag BANC n'est pas de l'équipe : compte secondaire
        tracker.comptes = {banc.CLE_API: "principal", "cle_autre": "second"}
        equipe = {"TAGS_TEAM": ["AUTRE"], "PID_OTHER": "pid_bidon", "APIKEY_OTHER": "cle_autre"}
    banc.ecrire_config(config, tracker.url, qbit.port, {"ANON": str(bool(anonyme))},
                       compte=reglages, equipe=equipe)
    archive = config / "archive" / "GEMINI" / f"{video.name}.torrent"
    if disque != "sans_archive":
        archive.parent.mkdir(parents=True)
        archive.write_bytes(envoye)
    if disque == "remplace":    # relance après l'envoi : l'archive n'est plus le .torrent parti
        archive.with_name(f"{archive.name}.{time.time_ns() + 10**12}").write_bytes(envoye)
        archive.write_bytes(b"autre")
    if disque == "modifie":
        video.write_bytes(b"x" * 10)
    fiche = base / "fiche.json"
    fiche.write_text(json.dumps({
        "nom_envoye": NOM, "archive": str(archive), "tracker": "GEMINI", "nom": video.name,
        "chemin": str(video), "envoye_le": datetime.now().astimezone().isoformat(),
        **({} if anonyme is None else {"anonyme": anonyme}),  # None : fiche sans le champ
    }), encoding="utf-8")
    env = banc.environnement(base)
    env.update(UNIT3DUP_CONFIG_ROOT=str(config), BANC_RACINE=str(banc.RACINE),
               BANC_RAPPORT=str(base / "rapport.json"), BANC_PORTS=f"{tracker.port},{qbit.port}",
               BANC_DELAI=str(banc.DELAI_HTTP), U3D_RESULT_FILE=str(base / "journal.jsonl"))
    try:
        proc = serveur_fork.lancer([moteur, "-verifier", fiche], env=env, cwd=base)
    finally:
        tracker.fermer()
        qbit.fermer()
    journal = (base / "journal.jsonl").read_text(encoding="utf-8")
    rapport = json.loads((base / "rapport.json").read_text(encoding="utf-8"))
    banc.exiger(not rapport["sorties_reseau"], f"Sortie réseau : {rapport['sorties_reseau']}")
    fin = json.loads(journal.splitlines()[-1])
    return tracker, qbit, proc, journal, fin


@pytest.fixture(scope="module", params=MOTEURS)
def verification(request, tmp_path_factory):
    faits = {}

    def lancer(nom):
        if nom not in faits:
            faits[nom] = _verifier(tmp_path_factory.mktemp(nom), MOTEURS[request.param], **_CAS[nom][0])
        return faits[nom]

    return lancer


_ANONYME = {"envoyeur": "Anonymous", "anonyme": True}
_NON_ANONYME = "notre envoi n'était pas anonyme"
_PAS_PROUVE = "rien ne prouve que l'envoi vient de nous"

# cas → (préparation, résultat, à revérifier, extrait du détail)
_CAS = {
    "a_nous": ({}, "en_seed", None, ""),
    "archive_remplacee": ({"disque": "remplace"}, "en_seed", None, ""),
    "autre_compte": ({"envoyeur": "intrus"}, "incertain", False, "un autre compte"),
    "anonyme_recent": ({**_ANONYME, "cree": timedelta(seconds=60)}, "en_seed", None, ""),
    "inconnu_recent": ({**_ANONYME, "envoyeur": None}, "en_seed", None, ""),
    "anonyme_pas_nous": ({"envoyeur": "Anonymous", "anonyme": False}, "incertain", False,
                         _NON_ANONYME),
    "inconnu_pas_nous": ({"envoyeur": None, "anonyme": False}, "incertain", False, _NON_ANONYME),
    "fiche_sans_anonyme": ({"envoyeur": "Anonymous"}, "incertain", False, _NON_ANONYME),
    "anonyme_demain": ({**_ANONYME, "cree": "2999-01-01T00:00:00Z"}, "en_seed", None, ""),
    "pseudo_espaces": ({"pseudo_regle": "  banc "}, "en_seed", None, ""),
    "pseudo_vide": ({"pseudo_regle": "   "}, "en_seed", None, ""),
    "torrent_429": ({"mode_tracker": "dl429"}, "incertain", True, "429"),
    "anonyme_ancien": ({**_ANONYME, "cree": timedelta(minutes=10)}, "incertain", False, _PAS_PROUVE),
    "date_illisible": ({**_ANONYME, "cree": "hier"}, "incertain", False, _PAS_PROUVE),
    "date_sans_fuseau": ({**_ANONYME, "cree": "2999-01-01T00:00:00"}, "incertain", False,
                         _PAS_PROUVE),
    "contenu_different": ({"mode_tracker": "autre_contenu"}, "incertain", False,
                          "ne correspond pas"),
    "autre_taille": ({"taille": 1}, "incertain", True, "introuvable"),
    "introuvable": ({"sur_le_tracker": False}, "incertain", True, "introuvable"),
    "trop_de_requetes": ({"panne_recherche": (429, [("Retry-After", "120")])}, "incertain", True,
                         "429"),
    "erreur_serveur": ({"panne_recherche": (503, [])}, "incertain", True, "503"),
    "client_en_panne": ({"mode_qbit": "fails"}, "pas_en_seed", None, ""),
    "torrent_indisponible": ({"mode_tracker": "dl500"}, "pas_en_seed", None, "téléchargé"),
    "fichiers_modifies": ({"disque": "modifie"}, "incertain", False, "modifiés"),
    "archive_absente": ({"disque": "sans_archive"}, "incertain", False, "archive .torrent"),
    "pseudo_regle": ({"pseudo_regle": "banc"}, "en_seed", None, ""),
    "second_compte": ({"second_compte": True, "envoyeur": "second",
                       "pseudo_regle": "principal"}, "en_seed", None, ""),
}


@pytest.mark.parametrize("cas", _CAS)
def test_verifier(verification, cas):
    _, resultat, revoir, detail = _CAS[cas]
    tracker, qbit, proc, journal, fin = verification(cas)
    assert (fin["resultat"], fin.get("a_reverifier")) == (resultat, revoir), proc.stdout
    assert detail in fin["detail"]
    assert proc.returncode == (0 if resultat == "en_seed" else 3), proc.stdout
    en_seed = [r["hash_tracker"] for r in tracker.releases] if resultat == "en_seed" else []
    assert list(qbit.torrents) == en_seed
    assert fin["tracker_id"] == ("" if resultat == "incertain" else "1")
    # Jamais un envoi, jamais une clé
    assert tracker.posts == [] and '"envoi"' not in journal
    assert not [s for s in _SECRETS if s in journal + proc.stdout + proc.stderr]


def test_verifier_429_respecte_retry_after(verification):
    assert verification("trop_de_requetes")[4]["attendre"] == 120


def test_retry_after_aberrant_ou_illisible(monkeypatch, tmp_path):
    code = textwrap.dedent("""
        from types import SimpleNamespace as N
        from common.trackers.data import TropDeRequetes as T
        print([T(N(headers=h)).attendre for h in (
            {"Retry-After": "120"}, {"Retry-After": "999999999"}, {"Retry-After": "-5"},
            {"Retry-After": "Wed, 21 Oct"}, {})])
    """)
    base = tmp_path / "config"
    banc.ecrire_config(base, "http://127.0.0.1:9", 9, {})
    monkeypatch.setenv("UNIT3DUP_CONFIG_ROOT", str(base))
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                          cwd=Path(__file__).resolve().parents[2])
    assert proc.stdout.strip().endswith("[120, 86400, 1, 60, 60]"), proc.stderr


def test_verifier_cle_du_compte_de_l_envoi(verification):
    acces = verification("second_compte")[0].acces
    assert {genre for genre, _ in acces} == {"recherche", "compte", "torrent"}
    assert {cle for _, cle in acces} == {"cle_autre"}
    # Le pseudo réglé vaut pour le compte principal : pas d'appel à /api/user
    assert "compte" not in {genre for genre, _ in verification("pseudo_regle")[0].acces}


def test_verifier_429_au_telechargement_un_seul_essai(verification):
    tracker, *_, fin = verification("torrent_429")
    assert len(tracker.telechargements) == 1 and fin["attendre"] == 120


def test_verifier_pseudo_regle_vide_ou_entoure_d_espaces(verification):
    assert "compte" in {genre for genre, _ in verification("pseudo_vide")[0].acces}
    assert "compte" not in {genre for genre, _ in verification("pseudo_espaces")[0].acces}


def test_verifier_fichiers_modifies_sans_recherche(verification):
    assert verification("fichiers_modifies")[0].noms_cherches == []


# ═══ Le dashboard (fausse CLI) ═══════════════════════════════════════════════

@pytest.fixture()
def tableau(tmp_path):
    crees = []

    def creer(plan=None, revues=None, nom="d"):
        d = Dashboard(tmp_path / nom, {"webhook_url": "http://hook.invalid/x"})
        crees.append(d)
        d.plan(plan or _INCERTAIN)
        if revues:
            (d.base / "revues.json").write_text(json.dumps(revues), encoding="utf-8")
        return d

    yield creer
    for d in crees:
        d.nettoyer()


def _commande(resultat, *etapes, code=3, **release):
    attente = release.pop("attente", 0)
    return {"releases": [{"resultat": resultat, "etapes": list(etapes), **release}],
            "code": code, "attente": attente}


_INCERTAIN = _commande("incertain", "envoi")
_TROUVEE = _commande("en_seed", "en_ligne", code=0, tracker_id="42")

_DEBUT = """
from core import verifications as v
job = lancer(creer())
finir()
chemin = job.item["path"]
def ligne():
    lignes = db.db_verifications()
    return lignes[0] if lignes else None
def revues():
    fichier = base / "revues"
    return len(fichier.read_text().splitlines()) if fichier.exists() else 0
def passer():
    "La prochaine échéance, sans attendre."
    quand = ligne()["prochaine"]
    assert v.executer_une(quand)
    return quand
def etats():
    return [e[1] for e in evenements if e[0] == "job_status"]
"""


def _scenario(d, code):
    return d.executer(_DEBUT + textwrap.dedent(code))


def test_echeances_puis_abandon(tableau):
    d = tableau()
    bilan = _scenario(d, """
    bilan["premiere"] = round((ligne()["prochaine"] - time.time()) / 60)
    bilan["trop_tot"] = v.executer_une()
    bilan["ecarts"] = []
    for _ in range(6):
        quand = passer()
        suite = ligne()["prochaine"]
        bilan["ecarts"].append(suite and round((suite - quand) / 60))
    bilan["apres"] = v.executer_une(time.time() + 1e7)
    bilan["etat"] = v.etats_du_job(job.id)
    bilan["nb"] = revues()
    # À la demande, après la fin : le compte et la fin ne bougent pas
    db.db_verification_maj(chemin, job.id, derniere=1.0)
    bilan["demande"] = v.demander(chemin)
    attendre(lambda: ligne()["derniere"] > 1.0)
    bilan["a_la_demande"] = [ligne()["tentatives"], ligne()["prochaine"]]
    bilan["trop_vite"] = v.demander(chemin)
    """)
    assert bilan["premiere"] == 7 and bilan["trop_tot"] is False
    assert bilan["ecarts"] == [15, 30, 60, 180, 720, None]
    assert bilan["apres"] is False and bilan["nb"] == 6
    assert bilan["etat"][0]["prochaine"] is None
    assert bilan["a_la_demande"] == [6, None]
    assert (bilan["demande"], bilan["trop_vite"]) == (None, "trop_tot")
    ligne = bilan["historique"][str(d.base / "Alpha.mkv")]
    assert (ligne["outcome"], ligne["status"]) == ("incertain", "error")
    assert ligne["detail"] == "pas retrouvée après 6 vérifications : regarde sur le tracker"
    # Le webhook du job, puis un seul pour l'abandon
    assert [w["outcome"] for w in bilan["webhooks"]] == ["incertain", "incertain"]
    assert len(bilan["lancements"]) == 1  # jamais renvoyée


def test_retrouvee_met_a_jour_historique_job_et_webhook(tableau):
    d = tableau(revues=[_TROUVEE])
    (d.base / "eventlet").touch()
    bilan = _scenario(d, """
    bilan["avant"] = [job.status, etats()[-1]["verifications"][0]["numero"]]
    passer()
    bilan["reste"] = db.db_verifications()
    bilan["dernier"] = etats()[-1]
    bilan["fiche"] = (base / "fiche-0.json").read_text()
    """)
    assert bilan["avant"] == ["error", 1] and bilan["reste"] == []
    job = bilan["jobs"]["banc-0001"]
    assert (job["statut"], job["outcome"], job["releases"][0]["tracker_id"]) == (
        "done", "en_seed", "42")
    assert job["dict"]["verifications"] == []
    assert bilan["dernier"]["status"] == "done" and bilan["dernier"]["verification"] is True
    ligne = bilan["historique"][str(d.base / "Alpha.mkv")]
    assert (ligne["outcome"], ligne["status"], ligne["tracker_id"]) == ("en_seed", "done", "42")
    assert [(w["outcome"], w["status"]) for w in bilan["webhooks"]] == [
        ("incertain", "error"), ("en_seed", "done")]
    assert set(json.loads(bilan["fiche"])) == {
        "nom_envoye", "archive", "tracker", "nom", "envoye_le", "anonyme", "chemin",
        "display_name", "tmdb_id"}
    assert bilan["fichiers_resultats"] == []


def test_429_reporte_sans_compter_mais_pas_sans_fin(tableau):
    d = tableau(revues=[_commande("incertain", attendre=900, detail="429")])
    bilan = _scenario(d, """
    bilan["suite"] = []
    for _ in range(7):
        quand = passer()
        bilan["suite"].append([ligne()["tentatives"], round((ligne()["prochaine"] - quand) / 60)])
    """)
    assert bilan["suite"] == [[0, 15]] * 6 + [[1, 15]]


def test_pas_prouvee_on_ne_verifie_plus(tableau):
    raison = "sur le tracker, mais envoyée par un autre compte"
    d = tableau(revues=[_commande("incertain", a_reverifier=False, detail=raison)])
    bilan = _scenario(d, """
    passer()
    bilan["ligne"] = [ligne()["prochaine"], ligne()["tentatives"]]
    db.db_verification_maj(chemin, job.id, derniere=1.0)
    v.demander(chemin)  # même réponse : pas de second webhook
    attendre(lambda: ligne()["derniere"] > 1.0)
    """)
    assert bilan["ligne"] == [None, 0]
    assert bilan["historique"][str(d.base / "Alpha.mkv")]["detail"] == raison
    assert len(bilan["webhooks"]) == 2


def test_pas_prouvee_des_le_lot_bouton_seulement(tableau):
    d = tableau(_commande("incertain", "envoi", a_reverifier=False))
    assert _scenario(d, "bilan['ligne'] = ligne()['prochaine']")["ligne"] is None


def test_job_en_cours_sur_le_chemin_et_historique_efface(tableau):
    bilan = _scenario(tableau(), """
    autre = creer("banc-0002")
    shared._jobs[autre.id] = autre  # en attente, hors file
    bilan["refus"] = v.demander(chemin)
    quand = passer()
    bilan["report"] = [ligne()["prochaine"] - quand, ligne()["tentatives"], revues()]
    del shared._jobs[autre.id]
    db.db_delete_history_path(chemin)
    bilan["reste"] = db.db_verifications()
    bilan["demande"] = v.demander(chemin)
    bilan["run"] = v.executer_une(quand + 1e6)
    """)
    assert bilan["refus"] == "job" and bilan["report"] == [60, 0, 0]
    assert bilan["reste"] == [] and bilan["demande"] == "absente" and bilan["run"] is False
    assert len(bilan["webhooks"]) == 1


def test_vider_l_historique_efface_les_verifications(tableau):
    bilan = _scenario(tableau(), """
    db.db_save_history({})
    bilan["reste"] = db.db_verifications()
    """)
    assert bilan["reste"] == []


@pytest.mark.parametrize("colonne, valeur", [
    ("outcome", "en_seed"), ("source", "gemini_inventory"),
], ids=["en_seed", "inventaire"])
def test_resultat_plus_sur_jamais_ecrase(tableau, colonne, valeur):
    d = tableau(revues=[_commande("pas_en_seed", "en_ligne", detail="client en panne")])
    bilan = _scenario(d, f"""
    conn = db._connect(write=True)
    conn.execute("UPDATE history SET {colonne}=?", ({valeur!r},))
    conn.commit()
    conn.close()
    passer()
    bilan["reste"] = db.db_verifications()
    """)
    ligne = bilan["historique"][str(d.base / "Alpha.mkv")]
    assert ligne["outcome"] == ("en_seed" if colonne == "outcome" else "incertain")
    assert bilan["reste"] == []


def test_redemarrage_dates_en_base_et_un_seul_retard(tableau):
    d = tableau()
    d.executer("""
    job = lancer(creer())
    finir()
    db.db_verification_maj(job.item["path"], job.id, prochaine=time.time() + 3600)
    """)
    bilan = d.executer("""
    from core import verifications as v
    avant = db.db_verifications()[0]
    bilan["gardee"] = round((avant["prochaine"] - time.time()) / 60)
    db.db_verification_maj(avant["path"], avant["job_id"], prochaine=1.0)  # très en retard
    v._reveil.set()
    attendre(lambda: db.db_verifications()[0]["tentatives"] == 1)
    bilan["seconde"] = v.executer_une()
    bilan["suite"] = round((db.db_verifications()[0]["prochaine"] - time.time()) / 60)
    """)
    assert bilan["gardee"] == 60 and bilan["seconde"] is False and bilan["suite"] == 15
    assert bilan["jobs"] == {}  # le job n'est plus en mémoire : l'historique suffit


def test_retrouvee_apres_redemarrage(tableau):
    """Job interrompu après l'envoi, puis retrouvé quand il n'est plus en mémoire."""
    d = tableau(_commande(None, "envoi", attente=60), revues=[_TROUVEE])
    d.executer("job = lancer(creer())\npret()")
    bilan = d.executer("""
    from core import verifications as v
    finir()
    bilan["prevue"] = db.db_verifications()[0]["prochaine"] > time.time()
    shared._jobs.clear()
    assert v.executer_une(time.time() + 1000)
    """)
    assert bilan["prevue"] and len(bilan["lancements"]) == 1
    ligne = bilan["historique"][str(d.base / "Alpha.mkv")]
    assert (ligne["outcome"], ligne["status"]) == ("en_seed", "done")
    assert [(w["outcome"], w["name"]) for w in bilan["webhooks"]][-1] == ("en_seed", "Alpha")


def test_job_annule_apres_l_envoi(tableau):
    d = tableau(_commande(None, "envoi", attente=60), revues=[_TROUVEE])
    bilan = d.executer("""
    from core import verifications as v
    job = lancer(creer())
    pret()
    job.cancel()
    finir()
    bilan["prevue"] = len(db.db_verifications())
    assert v.executer_une(time.time() + 1000)
    """)
    job = bilan["jobs"]["banc-0001"]
    assert bilan["prevue"] == 1 and (job["statut"], job["outcome"]) == ("cancelled", "en_seed")
    assert bilan["historique"][str(d.base / "Alpha.mkv")]["outcome"] == "en_seed"


def test_verification_trop_longue_arretee(tableau):
    d = tableau(revues=[_commande("incertain", attente=60)])
    bilan = _scenario(d, """
    from core.resultats import heure_de_demarrage
    v.DELAI_MAX = 1.5
    passer()
    bilan["tentatives"] = ligne()["tentatives"]
    bilan["vivant"] = heure_de_demarrage(int((base / "pid-revue-0").read_text())) is not None
    """)
    assert bilan["tentatives"] == 1 and bilan["vivant"] is False


def test_429_date_commune_une_seule_cli_meme_apres_redemarrage(tableau):
    d = tableau(revues=[_commande("incertain", attendre=900, detail="429")])
    bilan = _scenario(d, """
    modele = ligne()
    quand = time.time() + 1000
    db.db_verification_maj(chemin, job.id, prochaine=quand)
    for n in range(7):
        autre = f"{chemin}.{n}"
        db.db_upsert_history_paths([autre], dict(type="file", tag="", processed_at="x",
            status="error", job_id=job.id, source=None, tracker_id=None, outcome="incertain"))
        db.db_verification_ajouter(autre, job.id, modele["data"], quand)
    bilan["tours"] = [v.executer_une(quand) for _ in range(8)]
    bilan["nb"] = revues()
    bilan["refus"] = v.demander(f"{chemin}.3")
    """)
    assert bilan["tours"] == [True] + [False] * 7 and bilan["nb"] == 1
    assert bilan["refus"] == "limite"
    bilan = d.executer("""
    from core import verifications as v
    bilan["apres"] = v.executer_une(time.time() + 1500)
    bilan["refus"] = v.demander(db.db_verifications()[0]["path"])
    bilan["ensuite"] = v.executer_une(time.time() + 3000)
    """)
    assert (bilan["apres"], bilan["refus"], bilan["ensuite"]) == (False, "limite", True)


def test_pendant_l_attente_du_tracker_l_heure_affichee_est_juste(tableau):
    bilan = _scenario(tableau(), """
    limite = time.time() + 5000
    db.db_state_set("verifications_429", {"pas_avant": limite})
    def vu(**champs):
        db.db_verification_maj(chemin, job.id, **champs)
        etat = v.etats_du_job(job.id)[0]
        return [etat["prochaine"] and round(etat["prochaine"] - limite), etat["en_cours"]]
    bilan["vus"] = [vu(demandee=None), vu(demandee=time.time()), vu(demandee=None, prochaine=limite + 100),
                    vu(prochaine=None)]
    db.db_verification_maj(chemin, job.id, tentatives=6, demandee=time.time())
    bilan["numero"] = v.etats_du_job(job.id)[0]["numero"]
    avant = len(etats())
    bilan["tours"] = [v.executer_une(), v.executer_une()]
    bilan["annonces"] = [e["verifications"][0]["en_cours"] for e in etats()[avant:]]
    """)
    assert bilan["vus"] == [[0, False], [0, False], [100, False], [None, False]]
    assert bilan["numero"] == 6
    # Toutes les cartes apprennent l'attente, une seule fois
    assert bilan["tours"] == [False, False] and bilan["annonces"] == [False]


def test_job_en_cours_les_deux_echeances_reculent(tableau):
    bilan = _scenario(tableau(), """
    quand = time.time() + 1000
    db.db_verification_maj(chemin, job.id, prochaine=quand - 5, demandee=quand - 5)
    shared._jobs["x"] = creer("banc-0002")
    bilan["tours"] = [v.executer_une(quand), v.executer_une(quand)]
    bilan["dates"] = [ligne()["demandee"] - quand, ligne()["prochaine"] - quand]
    db.db_verification_maj(chemin, job.id, prochaine=quand + 5000, demandee=quand + 60)
    v.executer_une(quand + 60)
    bilan["future"] = ligne()["prochaine"] - quand
    """)
    assert bilan["tours"] == [True, False] and bilan["dates"] == [60, 60]
    assert bilan["future"] == 5000 and bilan["lancements"]


def test_a_la_demande_pas_de_nouvelle_recherche_avant_7_minutes(tableau):
    bilan = _scenario(tableau(), """
    db.db_verification_maj(chemin, job.id, prochaine=time.time() + 90)
    v.demander(chemin)
    attendre(lambda: ligne()["derniere"])
    bilan["minutes"] = round((ligne()["prochaine"] - ligne()["derniere"]) / 60)
    """)
    assert bilan["minutes"] == 7


def test_attente_demandee_au_lot_pour_la_premiere_echeance(tableau):
    d = tableau(_commande("incertain", "envoi", attendre=1800))
    bilan = _scenario(d, """
    bilan["minutes"] = round((ligne()["prochaine"] - time.time()) / 60)
    bilan["refus"] = v.demander(chemin)
    """)
    assert bilan["minutes"] == 30 and bilan["refus"] == "limite"


def test_episode_seul_en_dossier_ligne_du_dossier(tableau):
    d = tableau()
    dossier = d.base / "Show.S01E01"
    dossier.mkdir()
    bilan = d.executer(f"""
    lancer(creer(type="season", path={str(dossier)!r}, episode_num=1,
                 episode_upload={str(dossier / "Show.S01E01.mkv")!r}))
    finir()
    bilan["lignes"] = [ligne["path"] for ligne in db.db_verifications()]
    """)
    assert bilan["lignes"] == [str(dossier)]


def test_autre_release_du_meme_chemin_pas_effacee(tableau):
    d = tableau({"releases": [
        {"resultat": "incertain", "etapes": ["envoi"]},
        {"resultat": "erreur", "etapes": []},
    ], "code": 3}, revues=[_TROUVEE])
    bilan = _scenario(d, "passer()")
    assert bilan["historique"][str(d.base / "Alpha.mkv")]["outcome"] == "erreur"


def test_code_de_commande_garde_tant_que_tout_n_est_pas_en_seed(tableau):
    """Deux releases dans la même commande, retrouvées l'une après l'autre."""
    d = tableau(revues=[_TROUVEE])
    bilan = _scenario(d, """
    job.releases.append(dict(job.releases[0], path="/autre"))
    passer()
    bilan["codes"] = list(job._codes)
    job.appliquer_verification(0, "/autre", "en_seed", "", "2")
    bilan["apres"] = [list(job._codes), job.status]
    """)
    assert bilan["codes"] == [3] and bilan["apres"] == [[0], "done"]


def _integrale(d):
    """Intégrale à trois commandes : épisode, dossier, saison."""
    dossier = d.base / "Show"
    (dossier / "S02").mkdir(parents=True)
    return (f'creer(type="integrale", name="Show", path={str(dossier)!r}, '
            f'seasons=[{str(dossier / "S02")!r}], '
            f'episode_upload={str(dossier / "S01E01.mkv")!r})')


def _integrale_incertaine(tableau, *trouvees):
    d = tableau(revues=[_commande(r, "en_ligne", tracker_id=str(n))
                        for n, r in enumerate(trouvees, 1)])
    return d, f"""
    from core import verifications as v
    job = lancer({_integrale(d)})
    finir()
    """


def test_integrale_retrouvee_une_release_a_la_fois(tableau):
    d, debut = _integrale_incertaine(tableau, "en_seed", "en_seed", "en_seed")
    bilan = d.executer(textwrap.dedent(debut) + textwrap.dedent("""
    bilan["etapes"] = []
    for _ in range(3):
        assert v.executer_une(time.time() + 1000)
        bilan["etapes"].append([job.status, job.outcome, sorted(job._codes)])
    """))
    assert bilan["etapes"] == [["error", "incertain", [0, 3, 3]], ["error", "incertain", [0, 0, 3]],
                               ["done", "en_seed", [0, 0, 0]]]


def test_commande_pas_en_seed_garde_son_code(tableau):
    d, debut = _integrale_incertaine(tableau, "pas_en_seed")
    bilan = d.executer(textwrap.dedent(debut) + textwrap.dedent("""
    assert v.executer_une(time.time() + 1000)
    bilan["codes"] = job._codes
    """))
    assert bilan["codes"] == [3, 3, 3]


def test_webhook_sans_job_en_memoire_dit_la_vraie_situation(tableau):
    d, debut = _integrale_incertaine(tableau, "en_seed", "en_seed", "en_seed")
    bilan = d.executer(textwrap.dedent(debut) + textwrap.dedent("""
    shared._jobs.clear()
    for _ in range(3):
        assert v.executer_une(time.time() + 1000)
    """))
    suites = [(w["outcome"], w["status"], sorted(r["outcome"] for r in w["releases"]))
              for w in bilan["webhooks"][1:]]
    assert suites == [
        ("incertain", "error", ["en_seed", "incertain", "incertain"]),
        ("incertain", "error", ["en_seed", "en_seed", "incertain"]),
        ("en_seed", "done", ["en_seed"] * 3),
    ]


def test_webhook_sans_job_en_memoire_commande_sans_conclusion(tableau):
    bilan = _scenario(tableau(revues=[_TROUVEE]), """
    db.db_upsert_history_paths([chemin + ".2"], dict(type="file", tag="", processed_at="x",
        status="error", job_id=job.id, source=None, tracker_id=None, outcome="inconnu"))
    shared._jobs.clear()
    passer()
    """)
    dernier = bilan["webhooks"][-1]
    assert (dernier["outcome"], dernier["status"]) == ("en_seed", "error")


@pytest.mark.parametrize("en_memoire", (True, False))
def test_delai_depasse_reste_en_erreur_une_fois_en_seed(tableau, en_memoire):
    plan = {**_commande(None, "envoi", attente=60), "code_sur_sigterm": 3}
    d = tableau(plan, revues=[_TROUVEE])
    bilan = d.executer("""
    from core import verifications as v
    depasser_le_delai()
    job = lancer(creer())
    finir()
    assert job._codes == [3]
    """ + ("" if en_memoire else "shared._jobs.clear()") + """
    assert v.executer_une(time.time() + 1000)
    """)
    if en_memoire:
        job = bilan["jobs"]["banc-0001"]
        assert (job["outcome"], job["statut"]) == ("en_seed", "error")
    dernier = bilan["webhooks"][-1]
    assert (dernier["outcome"], dernier["status"]) == ("en_seed", "error")


def test_demarrage_arrete_la_verification_laissee(tableau):
    d = tableau()
    d.executer(_DEBUT + textwrap.dedent("""
    import subprocess, sys
    laisse = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                              start_new_session=True, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    resultats.noter_processus(v._identifiant(chemin), laisse.pid)
    (base / "pid-orphelin").write_text(str(laisse.pid))
    """))
    bilan = d.executer("""
    pid = int((base / "pid-orphelin").read_text())
    bilan["vivant"] = resultats.heure_de_demarrage(pid) is not None
    """)
    assert bilan["vivant"] is False


def test_historique_etat_seulement_sur_la_ligne_qui_attend(tableau):
    bilan = _scenario(tableau(), """
    rows = [{"path": chemin, "job_id": job.id, "outcome": "incertain"}]
    bilan["vues"] = [list(v.etats(r)) == [chemin] for r in (
        rows, [{**rows[0], "job_id": "plus-recent"}], [{**rows[0], "outcome": "en_seed"}])]
    from flask import Flask
    import routes.history as historique
    historique.get_qbit_torrents = lambda: ([], None)  # pas de vrai client
    app = Flask("banc")
    app.register_blueprint(historique.bp)
    conn = db._connect(write=True)
    conn.execute("UPDATE history SET outcome='en_seed'")
    conn.commit()
    conn.close()
    bilan["route"] = app.test_client().get("/api/history").get_json()["rows"][0]["verification"]
    """)
    assert bilan["vues"] == [True, False, False] and bilan["route"] is None


def test_panne_en_route_pas_de_rafale(tableau):
    bilan = _scenario(tableau(), """
    def panne(*a):
        raise RuntimeError("panne du banc")
    v._appliquer = panne
    quand = ligne()["prochaine"]
    try:
        v.executer_une(quand)
    except RuntimeError:
        pass
    bilan["suite"] = [ligne()["prochaine"] - quand, v.executer_une(quand), revues()]
    """)
    assert bilan["suite"] == [7 * 60, False, 1]


def test_route_bouton(tableau):
    d = tableau(revues=[_commande("incertain", attente=1)])
    bilan = _scenario(d, """
    from flask import Flask
    import routes.history as historique
    from routes.history import bp
    historique.get_qbit_torrents = lambda: ([], None)  # pas de vrai client
    app = Flask("banc")
    app.register_blueprint(bp)
    client = app.test_client()
    def poster(corps):
        r = client.post("/api/history/verification", json=corps)
        return [r.status_code, r.get_json()]
    bilan["absente"] = [poster({"path": "/nulle/part"}), poster({"path": ["x"]}), poster(None)]
    bilan["ok"] = poster({"path": chemin})
    bilan["double"] = poster({"path": chemin})
    bilan["pendant"] = etats()[-1]["verifications"][0]["en_cours"]
    bilan["liste"] = client.get("/api/history").get_json()["rows"][0]["verification"]
    attendre(lambda: ligne()["derniere"] and ligne()["demandee"] is None)
    bilan["trop_tot"] = poster({"path": chemin})
    """)
    refus = [409, {"ok": False, "raison": "absente"}]
    assert bilan["absente"] == [refus] * 3
    assert bilan["ok"] == [200, {"ok": True}] and bilan["pendant"] is True
    assert bilan["double"][1]["raison"] == "en_cours"
    assert bilan["liste"]["en_cours"] is True and bilan["liste"]["max"] == 6
    assert bilan["trop_tot"][1]["raison"] == "trop_tot"


# ═══ Du tracker au dashboard, avec la vraie CLI ══════════════════════════════

_VRAIE = """#!{python}
import os, sys
os.execv({python!r}, [{python!r}, {lanceur!r}, *sys.argv[1:]])
"""


@pytest.mark.parametrize("anon", ["False", "True"])
def test_bout_en_bout_retrouvee_plus_tard_sans_cle_ni_renvoi(tableau, anon):
    """La recherche du lot tombe sur un cache vide ; celle du dashboard trouve."""
    d = tableau()
    tracker = banc.FauxTracker({A: "500_tard"})
    qbit = banc.FauxQbit(tracker)
    medias = d.base / "medias"
    medias.mkdir()
    video = medias / f"{NOM}.mkv"
    video.write_bytes(b"x" * 8192)
    video.with_suffix(".nfo").write_text("nfo factice", encoding="utf-8")
    banc.ecrire_config(d.base / "config", tracker.url, qbit.port, {"ANON": anon})
    d.binaire.write_text(_VRAIE.format(python=sys.executable, lanceur=str(banc.LANCEUR)),
                         encoding="utf-8")
    d.ports = f"{tracker.port},{qbit.port}"
    d.env.update(BANC_RACINE=str(banc.RACINE), BANC_RAPPORT=str(d.base / "rapport.json"),
                 BANC_PORTS=d.ports, BANC_DELAI=str(banc.DELAI_HTTP), BANC_TMDB_EXIT="",
                 BANC_PANNE="", BANC_UN_CYCLE="")
    try:
        bilan = d.executer(f"""
        from core import verifications as v
        job = lancer(creer(path={str(video)!r}, name={video.name!r}))
        finir()
        bilan["avant"] = job.outcome
        assert v.executer_une(time.time() + 1000)
        """)
    finally:
        tracker.fermer()
        qbit.fermer()
    assert bilan["avant"] == "incertain"
    assert bilan["jobs"]["banc-0001"]["outcome"] == "en_seed"
    assert bilan["historique"][str(video)]["outcome"] == "en_seed"
    assert list(qbit.torrents) == [tracker.releases[0]["hash_tracker"]]
    assert tracker.posts == ["/api/torrents/upload"] and len(tracker.noms_cherches) == 2
    octets = b"".join(f.read_bytes() for f in [*d.web.glob("history.db*"),
                                              *(d.web / "logs").rglob("*.json")])
    texte = octets.decode("utf-8", "replace") + json.dumps(
        [bilan["webhooks"], bilan["journaux"], bilan["jobs"]])
    assert not [s for s in _SECRETS if s in texte]


# ═══ Retour arrière ══════════════════════════════════════════════════════════

_ANCIEN_CODE = """
import json, sys
sys.path.insert(0, sys.argv[1])
from core import db
db.db_delete_history_path("/m/b")
db.db_upsert_history_paths(["/m/c"], dict(type="file", tag="", processed_at="2026-01-01",
                                          status="done", job_id="j", source=None, tracker_id=None))
print(json.dumps(sorted(db.db_load_history())))
"""


def test_base_relue_par_la_version_precedente(tmp_path, monkeypatch):
    archive = subprocess.run(["git", "-C", str(banc.RACINE), "archive", "330263c", "web/core"],
                             capture_output=True)
    if archive.returncode:
        pytest.skip("historique git indisponible")
    subprocess.run(["tar", "-x", "-C", str(tmp_path)], input=archive.stdout, check=True)
    from core import db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "web" / "history.db")
    monkeypatch.setattr(db, "_db_existed", True)
    db.init_db()
    ligne = dict(type="file", tag="", processed_at="2026-01-01", status="error", job_id="j",
                 source=None, tracker_id=None, outcome="incertain", detail="")
    db.db_record_job_history({"/m/a": dict(ligne), "/m/b": dict(ligne)})
    db.db_verification_ajouter("/m/a", "j", {}, 1.0)
    env = banc.environnement(tmp_path)
    env["UNIT3DUP_CONFIG_ROOT"] = str(tmp_path / "config")
    proc = subprocess.run([sys.executable, "-c", _ANCIEN_CODE, str(tmp_path / "web")],
                          capture_output=True, text=True, env=env, cwd=tmp_path, timeout=30)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == ["/m/a", "/m/c"]
    assert len(db.db_verifications()) == 1
