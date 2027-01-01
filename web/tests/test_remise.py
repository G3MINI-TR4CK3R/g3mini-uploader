# -*- coding: utf-8 -*-
"""Remise en seed : la preuve et le client (``-remettre``, ``-reseed``), puis le dashboard."""
import hashlib
import json
import sys
import textwrap
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import faux_services as banc  # noqa: E402
import serveur_fork  # noqa: E402
from banc_dashboard import Dashboard  # noqa: E402

FILM = banc.nom_release("Alpha") + ".mkv"
PACK = "Série.Été.S01.2020.FRENCH.1080p.WEB.H264-BANC"
EPISODES = [f"Série.Été.S01E0{i}.2020.FRENCH.1080p.WEB.H264-BANC.mkv" for i in (1, 2)]
PAS = 16384
_SECRETS = (banc.CLE_API, "cle_autre", "CLEBIDON", "pid_bidon")


def _octets(graine: str, taille: int = 3 * PAS + 100) -> bytes:
    return (graine.encode() * taille)[:taille]


def _info(nom, contenu) -> dict:
    """``contenu`` : des octets (fichier seul) ou {nom de fichier: octets} (pack)."""
    tout = contenu if isinstance(contenu, bytes) else b"".join(contenu.values())
    info = {b"name": nom.encode(), b"piece length": PAS, b"pieces": b"".join(
        hashlib.sha1(tout[i:i + PAS]).digest() for i in range(0, len(tout), PAS))}
    if isinstance(contenu, bytes):
        info[b"length"] = len(contenu)
    else:
        info[b"files"] = [{b"path": n.encode().split(b"/"), b"length": len(o)} for n, o in contenu.items()]
    return info


def _ecrire(racine: Path, nom, contenu):
    if isinstance(contenu, bytes):
        (racine / nom).write_bytes(contenu)
    else:
        (racine / nom).mkdir()
        for fichier, octets in contenu.items():
            (racine / nom / fichier).parent.mkdir(parents=True, exist_ok=True)
            (racine / nom / fichier).write_bytes(octets)


def _image(*dossiers) -> dict:
    return {str(f): f.read_bytes() for d in dossiers for f in sorted(d.rglob("*")) if f.is_file()}


_DU_FILM = (FILM, _octets("film"))


def _sous_partage(base: Path) -> dict:
    """SHARED_QBIT_PATH réglé sur le dossier média, le film un niveau plus bas."""
    return {"sous": "Films", "client": {"SHARED_QBIT_PATH": str(base / "medias")}}
_DU_PACK = (PACK, {n: _octets(n) for n in EPISODES})


def _lancer(base: Path, *, releases=(_DU_FILM,), disque=None, sous="", reseed=False,
            deja=None, aveugle=False, lenteur=2, ignore_arret=False, panne_lecture=None,
            panne_tracker=None, mode_qbit="ok", enveloppe=False, equipe=None, client=None,
            info=None, options=(), faux=None, sans_fichiers=False, tracker_coupe=False):
    """Releases sur le tracker, fichiers sur le disque, puis ``-remettre`` (ou ``-reseed``).

    ``disque`` : {nom: contenu} réellement présent (par défaut, celui des releases).
    ``deja`` : état d'un torrent déjà dans le client. ``info`` : remplace l'info du torrent.
    """
    medias, config = base / "medias", base / "config"
    (medias / sous).mkdir(parents=True)
    for nom, contenu in (dict(releases) if disque is None else disque).items():
        _ecrire(medias / sous, nom, contenu)
    tracker = banc.FauxTracker(panne_tracker)
    tracker.panne_lecture, tracker.enveloppe = panne_lecture, enveloppe
    tracker.sans_fichiers = sans_fichiers
    for nom, contenu in releases:
        titre = nom.removesuffix(".mkv")
        envoye = banc.bencode2.bencode({
            b"announce": f"{tracker.url}/announce/pid_bidon".encode(),
            b"info": (info or (lambda i: i))(_info(nom, contenu))})
        if b"length" in (torrent := banc.bencode2.bdecode(envoye)[b"info"]) or b"files" in torrent:
            tracker.releases.append(tracker._nouvelle(titre, envoye, "1"))
    qbit = (banc.QbitInjoignable() if mode_qbit == "injoignable"
            else banc.FauxQbit(tracker, mode_qbit))
    qbit.aveugle, qbit.lenteur, qbit.ignore_arret = aveugle, lenteur, ignore_arret
    for cle, valeur in (faux or {}).items():
        setattr(qbit, cle, valeur)
    if deja:
        for release in tracker.releases:
            qbit.torrents[release["hash_tracker"]] = {
                "name": release["nom"], "savepath": str(medias), "tags": "", "etat": dict(deja)}
    banc.ecrire_config(config, tracker.url, qbit.port, client=client, equipe=equipe)
    archive = config / "archive" / "GEMINI" / f"{FILM}.torrent"
    archive.parent.mkdir(parents=True)
    archive.write_bytes(b"archive d'origine")
    env = banc.environnement(base)
    env.update(UNIT3DUP_CONFIG_ROOT=str(config), BANC_RACINE=str(banc.RACINE),
               BANC_RAPPORT=str(base / "rapport.json"), BANC_PORTS=f"{tracker.port},{qbit.port}",
               BANC_DELAI=str(banc.DELAI_HTTP), U3D_RESULT_FILE=str(base / "journal.jsonl"))
    if reseed:
        arguments = [banc.LANCEUR, "-scan", medias, "-reseed", *options]
    else:
        fiche = base / "fiche.json"
        fiche.write_text(json.dumps({"tracker_id": 1, "chemins": [], "racines": [str(medias)]}))
        arguments = [banc.LANCEUR, "-remettre", fiche]
    avant = _image(medias, config / "archive")
    if tracker_coupe:
        tracker.fermer()
    try:
        proc = serveur_fork.lancer(arguments, env=env, cwd=base)
    finally:
        tracker.fermer()
        qbit.fermer()
    rapport = json.loads((base / "rapport.json").read_text(encoding="utf-8"))
    banc.exiger(not rapport["sorties_reseau"], f"Sortie réseau : {rapport['sorties_reseau']}")
    journal = (base / "journal.jsonl").read_text(encoding="utf-8")
    evenements = [json.loads(ligne) for ligne in journal.splitlines() if ligne]
    fins = {e["nom"]: e for e in evenements if e["etape"] == "fin"}
    sortie = proc.stdout + proc.stderr
    # Jamais un envoi, jamais un fichier local touché, jamais un secret
    assert tracker.posts == []
    assert _image(medias, config / "archive") == avant, sortie
    assert not [s for s in _SECRETS if s in journal + sortie]
    assert not [f for f in (base / "tmp").rglob("*") if f.is_file()
                and b"pid_bidon" in f.read_bytes()]
    return SimpleNamespace(tracker=tracker, qbit=qbit, code=proc.returncode, sortie=sortie,
                           evenements=evenements, fins=fins, medias=medias,
                           fin=evenements[-1])


@pytest.fixture(scope="module")
def remise(tmp_path_factory):
    faits = {}

    def lancer(nom):
        if nom not in faits:
            faits[nom] = _lancer(tmp_path_factory.mktemp("r"), **_CAS[nom][0])
        return faits[nom]

    return lancer


def _un_octet(contenu: bytes) -> bytes:
    return contenu[:PAS + 5] + bytes([contenu[PAS + 5] ^ 1]) + contenu[PAS + 6:]


def _bourrage(info):
    info[b"files"][0][b"attr"] = b"p"
    return info


def _v2(info):
    del info[b"pieces"]
    return info


def _remonte(info):
    info[b"files"][0][b"path"] = [b"..", b"x.mkv"]
    return info


def _absolu(info):
    info[b"files"][0][b"path"] = [b"/etc/passwd"]
    return info


# cas → (préparation, résultat, extrait du détail)
_CAS = {
    "film": ({}, "en_seed", ""),
    "pack": ({"releases": (_DU_PACK,), "sous": "Séries/Été", "enveloppe": True}, "en_seed", ""),
    "octet": ({"disque": {FILM: _un_octet(_DU_FILM[1])}}, "pas_en_seed", "contenu différent"),
    "taille": ({"disque": {FILM: _DU_FILM[1] + b"x"}}, "pas_en_seed", "taille différente"),
    "manque": ({"releases": (_DU_PACK,),
                "disque": {PACK: {EPISODES[0]: _DU_PACK[1][EPISODES[0]]}}},
               "pas_en_seed", "incomplets"),
    "introuvable": ({"disque": {}}, "pas_en_seed", "introuvables"),
    "trop_profond": ({"sous": "a/b/c"}, "pas_en_seed", "introuvables"),
    "profond": ({"sous": "a/b"}, "en_seed", ""),
    "aveugle": ({"aveugle": True}, "pas_en_seed", "laissé arrêté"),
    "lent": ({"lenteur": 6}, "en_seed", ""),
    "ajout_non_arrete": ({"ignore_arret": True, "aveugle": True}, "pas_en_seed", "laissé arrêté"),
    "refus_client": ({"mode_qbit": "fails"}, "pas_en_seed", "refusé"),
    "injoignable": ({"mode_qbit": "injoignable"}, "erreur", "injoignable"),
    "autre_client": ({"client": {"TORRENT_CLIENT": "transmission"}}, "erreur", "qBittorrent"),
    "dernier_octet": ({"disque": {FILM: _DU_FILM[1][:-1] + b"?"}}, "pas_en_seed",
                      "contenu différent"),
    "v5": ({"faux": {"v5": True}}, "en_seed", ""),
    "v5_aveugle": ({"faux": {"v5": True}, "aveugle": True}, "pas_en_seed", "laissé arrêté"),
    "hybride": ({"releases": (_DU_PACK,), "info": lambda i: {**i, b"meta version": 2}},
                "erreur", "v2 ou hybride"),
    "autre_equipe": ({"equipe": {"TAGS_TEAM": ["AUTRE"], "PID_OTHER": "pid_bidon",
                                 "APIKEY_OTHER": "cle_autre"}}, "en_seed", ""),
    "lecture_429": ({"panne_lecture": (429, [("Retry-After", "900")])}, "erreur", "429"),
    "torrent_429": ({"panne_tracker": {"Alpha": "dl429"}}, "erreur", "429"),
    "html": ({"panne_tracker": {"Alpha": "html"}}, "erreur", "téléchargé"),
    "inconnu": ({"releases": ()}, "erreur", "introuvable sur le tracker"),
    "bourrage": ({"releases": (_DU_PACK,), "info": _bourrage}, "erreur", "bourrage"),
    "v2": ({"releases": (_DU_PACK,), "info": _v2}, "erreur", "v2"),
    "remonte": ({"releases": (_DU_PACK,), "info": _remonte}, "erreur", "chemin refusé"),
    "absolu": ({"releases": (_DU_PACK,), "info": _absolu}, "erreur", "chemin refusé"),
}


@pytest.mark.parametrize("cas", _CAS)
def test_remettre(remise, cas):
    _, resultat, detail = _CAS[cas]
    r = remise(cas)
    assert (r.fin["resultat"], detail in r.fin["detail"]) == (resultat, True), r.sortie + str(r.fin)
    assert r.code == (0 if resultat == "en_seed" else 1), r.sortie
    etats = [t["etat"]["state"] for t in r.qbit.torrents.values()]
    if resultat == "en_seed":
        assert etats == ["stalledUP"]
    else:  # rien n'est jamais démarré sans 100 %
        assert all(e.startswith(("paused", "stopped")) for e in etats)
        assert not [a for a, _ in getattr(r.qbit, "appels", []) if a in ("torrents/resume", "torrents/start")]


def test_ajoute_arrete_puis_verifie_puis_demarre(remise):
    r = remise("film")
    gestes = [(a, c) for a, c in r.qbit.appels
              if a in ("torrents/add", "torrents/recheck", "torrents/resume", "torrents/start")]
    assert [a for a, _ in gestes][:2] == ["torrents/add", "torrents/recheck"]
    assert len(gestes) == 3
    ajout = gestes[0][1]
    assert (ajout["paused"].lower(), ajout["contentLayout"], ajout["useDownloadPath"].lower(),
            ajout["savepath"]) == ("true", "Original", "false", str(r.medias))


def test_ajout_qui_ignore_l_arret_est_arrete(remise):
    appels = [a for a, _ in remise("ajout_non_arrete").qbit.appels]
    assert appels.index("torrents/pause") < appels.index("torrents/recheck")


def test_progression_au_plus_une_ligne_par_pourcent(tmp_path):
    contenu = _octets("long", 200 * PAS)
    remis = _lancer(tmp_path, releases=((FILM, contenu),))
    lus = [e["pourcent"] for e in remis.evenements
           if e["etape"] == "progres" and e["phase"] == "lecture"]
    assert lus[-1] == 100 and len(lus) == len(set(lus)) > 50


def test_cle_principale_quel_que_soit_le_tag(remise):
    assert {cle for _, cle in remise("autre_equipe").tracker.acces} == {banc.CLE_API}


def test_429_un_seul_essai_et_delai(remise):
    assert remise("lecture_429").fin["attendre"] == 900
    r = remise("torrent_429")
    assert r.fin["attendre"] == 120 and len(r.tracker.telechargements) == 1


@pytest.mark.parametrize("state,attendu", [
    ("uploading", "en_seed"), ("pausedUP", "pas_en_seed"), ("error", "pas_en_seed"),
    ("missingFiles", "pas_en_seed"), ("checkingUP", "pas_en_seed"),
    ("downloading", "pas_en_seed")])
def test_deja_dans_le_client_rien_ne_change(tmp_path, state, attendu):
    r = _lancer(tmp_path, deja={"state": state, "progress": 1})
    assert r.fin["resultat"] == attendu and "déjà dans le client" in r.fin["detail"]
    gestes = {a for a, _ in r.qbit.appels}
    assert not gestes & {"torrents/add", "torrents/recheck", "torrents/resume", "torrents/start",
                         "torrents/pause", "torrents/stop", "torrents/addTags"}
    assert [t["etat"]["state"] for t in r.qbit.torrents.values()] == [state]
    assert not [e for e in r.evenements if e["etape"] == "progres"]  # avant la lecture
    assert r.fin["deja"] is True


@pytest.mark.parametrize("preparation,cause", [
    ({"panne_lecture": (401, [])}, "cle"), ({"panne_lecture": (403, [])}, "cle"),
    ({"panne_lecture": (500, [])}, "panne"), ({"panne_lecture": (503, [])}, "panne"),
    ({"panne_lecture": ("html", [])}, "panne"),
    ({"tracker_coupe": True}, "panne"),
    ({"panne_tracker": {"Alpha": "dl401"}}, "cle"), ({"panne_tracker": {"Alpha": "dl403"}}, "cle"),
    ({"panne_tracker": {"Alpha": "dl500"}}, "panne"), ({"panne_tracker": {"Alpha": "html"}}, "panne"),
    ({"panne_lecture": (404, [])}, None), ({"panne_tracker": {"Alpha": "dl404"}}, None),
    ({"disque": {FILM: _un_octet(_DU_FILM[1])}}, None),
    ({"releases": (_DU_PACK,), "info": _v2}, None),
    ({"releases": (_DU_PACK,), "info": _remonte}, None),
], ids=["401", "403", "500", "503", "illisible", "coupe", "dl401", "dl403", "dl500", "dlhtml",
        "404", "dl404", "contenu", "v2", "chemin"])
def test_la_cli_dit_quand_le_tracker_est_en_cause(tmp_path, preparation, cause):
    r = _lancer(tmp_path, **preparation)
    assert r.fin.get("panne_tracker") == cause, r.sortie + str(r.fin)


# ═══ -reseed ═════════════════════════════════════════════════════════════════

_B = banc.nom_release("Bravo") + ".mkv"
_C = banc.nom_release("Charlie") + ".mkv"
_DU_B, _DU_C = (_B, _octets("bravo", 2 * PAS)), (_C, _octets("charlie", 5 * PAS))


def test_reseed_une_erreur_n_arrete_pas_les_autres(tmp_path):
    r = _lancer(tmp_path, releases=(_DU_FILM, _DU_B, _DU_C), reseed=True,
                disque={FILM: _DU_FILM[1], _B: _DU_B[1], _C: _un_octet(_DU_C[1])},
                panne_tracker={"Bravo": "html"})
    fins = {nom.split(".")[0]: (f["resultat"], f["detail"]) for nom, f in r.fins.items()}
    assert fins["Alpha"] == ("en_seed", f"release du tracker : {FILM[:-4]}"), r.sortie
    assert fins["Bravo"][0] == "erreur" and "téléchargé" in fins["Bravo"][1]
    assert fins["Charlie"] == ("ignore", "contenu différent : les pièces ne correspondent pas")
    assert r.code == 1 and len(r.qbit.torrents) == 1
    assert "Press (C)" not in r.sortie


def test_reseed_rien_a_remettre_sort_4(tmp_path):
    r = _lancer(tmp_path, releases=(), disque={FILM: _DU_FILM[1]}, reseed=True)
    assert (r.fin["resultat"], r.code) == ("ignore", 4), r.sortie


def test_reseed_tout_en_seed_et_compte_du_tag(tmp_path):
    r = _lancer(tmp_path, reseed=True,
                equipe={"TAGS_TEAM": ["AUTRE"], "PID_OTHER": "pid_bidon",
                        "APIKEY_OTHER": "cle_autre"})
    assert (r.fin["resultat"], r.code) == ("en_seed", 0), r.sortie
    assert {cle for genre, cle in r.tracker.acces if genre in ("recherche", "torrent")} <= {
        "cle_autre"}
    assert ("torrent", "cle_autre") in r.tracker.acces


def test_reseed_429_les_suivantes_ne_sont_plus_interrogees(tmp_path):
    r = _lancer(tmp_path, releases=(_DU_FILM, _DU_B), reseed=True,
                panne_tracker={"Alpha": "dl429", "Bravo": "dl429"})
    assert [f["resultat"] for f in r.fins.values()] == ["erreur", "erreur"], r.sortie
    assert len(r.tracker.telechargements) == 1
    assert "non interrogée" in r.fin["detail"] and r.code == 1


# ═══ Ce que qBittorrent peut montrer pendant la remise ═════════════════════════

def _e(state, progress):
    return {"state": state, "progress": progress}


_V = _e("checkingDL", 0.5)
_PLEIN, _VIDE = _e("stoppedUP", 1), _e("stoppedDL", 0.4)
_MARCHE = ("torrents/resume", "torrents/start")


def _gestes(r):
    return [a for a, _ in r.qbit.appels
            if a in (*_MARCHE, "torrents/pause", "torrents/stop", "torrents/recheck")]


@pytest.mark.parametrize("etapes,demarre,detail", [
    ([_e("checkingResumeData", 0)] * 40 + [_V, _PLEIN], True, ""),
    ([_e("checkingResumeData", 1)] * 8 + [_V, _VIDE], False, "40%"),
    ([_e("checkingResumeData", 1), _PLEIN, _PLEIN, _V, _VIDE], False, "40%"),
    ([_PLEIN] * 2 + [_e("checkingUP", 0.5), _VIDE], False, "40%"),
    ([_V] * 2 + [_e("stoppedDL", 0.5)] * 20 + [_V, _PLEIN], True, ""),
    ([_PLEIN], True, ""),
    ([_V] * 200 + [_PLEIN], True, ""),
    ([_V, _e("error", 1)], False, "« error »"),
    ([_V, _e("missingFiles", 1)], False, "« missingFiles »"),
    ([_V, _e("moving", 1)], False, "« moving »"),
], ids=["resume_long", "resume_puis_incomplet", "resume_puis_perime", "perime", "creux", "entre_deux",
        "longue", "erreur", "manquants", "deplacement"])
def test_demarrage_seulement_apres_verification(tmp_path, etapes, demarre, detail):
    r = _lancer(tmp_path, faux={"v5": True, "etapes": etapes})
    assert bool(set(_gestes(r)) & set(_MARCHE)) is demarre, r.sortie
    assert r.fin["resultat"] == ("en_seed" if demarre else "pas_en_seed")
    assert detail in r.fin["detail"]
    assert ("Docker" in r.fin["detail"]) is (detail == "40%")


def test_incomplet_nomme_l_etat_du_client(tmp_path):
    r = _lancer(tmp_path, faux={"etapes": [_V, _e("missingFiles", 0)]})
    assert "« missingFiles »" in r.fin["detail"] and "Docker" in r.fin["detail"]


def test_telechargement_pendant_la_verification_est_arrete(tmp_path):
    r = _lancer(tmp_path, faux={"etapes": [_V, _e("downloading", 0.4), _e("pausedDL", 0.4)]})
    assert "torrents/pause" in _gestes(r) and r.fin["resultat"] == "pas_en_seed"


@pytest.mark.parametrize("apres,resultat,detail", [
    ([_e("checkingUP", 0.5)] * 45 + [_e("stalledUP", 1)], "en_seed", ""),
    ([_e("checkingUP", 0.2)] * 45 + [_e("downloading", 0.4)], "pas_en_seed", "allait télécharger"),
    ([_e("downloading", 0.4)], "pas_en_seed", "allait télécharger"),
], ids=["verification_puis_seed", "verification_puis_dl", "telechargement"])
def test_apres_le_demarrage(tmp_path, apres, resultat, detail):
    r = _lancer(tmp_path, faux={"etapes_demarrage": apres})
    assert (r.fin["resultat"], detail in r.fin["detail"]) == (resultat, True), r.fin
    arrete = _gestes(r)[-1] == "torrents/pause"
    assert arrete is (resultat == "pas_en_seed")


def test_erreur_apres_le_demarrage_le_dit(tmp_path):
    r = _lancer(tmp_path, faux={"casse_apres_demarrage": True})
    assert "démarrage demandé" in r.fin["detail"] and "reste arrêté" not in r.fin["detail"]


def test_ajoute_par_un_autre_pendant_la_lecture(tmp_path):
    r = _lancer(tmp_path, faux={"surgit": "stalledUP"})
    assert r.fin["resultat"] == "en_seed" and "déjà dans le client" in r.fin["detail"]
    assert "torrents/add" not in [a for a, _ in r.qbit.appels]


@pytest.mark.parametrize("sous_le_partage", [True, False])
def test_dossier_partage(tmp_path, sous_le_partage):
    partage = tmp_path / "medias" if sous_le_partage else tmp_path / "ailleurs"
    r = _lancer(tmp_path, sous="Films", client={"SHARED_QBIT_PATH": str(partage)},
                aveugle=not sous_le_partage)
    attendu = tmp_path / "medias" / "Films" if sous_le_partage else partage
    ajout = next(c for a, c in r.qbit.appels if a == "torrents/add")
    assert ajout["savepath"] == str(attendu)
    assert r.fin["resultat"] == ("en_seed" if sous_le_partage else "pas_en_seed")


def test_reseed_pack_nomme_l_episode_du_tracker(tmp_path):
    episode = EPISODES[0]
    r = _lancer(tmp_path, releases=((episode, _DU_PACK[1][episode]),),
                disque={PACK: _DU_PACK[1]}, reseed=True)
    fin = r.fins[PACK]
    assert (fin["resultat"], fin["detail"]) == ("en_seed", f"release du tracker : {episode[:-4]}")


def test_reseed_fichiers_identiques_dans_deux_sous_dossiers(tmp_path):
    """Structure Blu-ray : BACKUP répète des fichiers, le total local doit les compter tous."""
    index = _octets("index")
    disque = {"BDMV/index.bdmv": index, "BDMV/BACKUP/index.bdmv": index,
              EPISODES[0]: _octets("video")}
    r = _lancer(tmp_path, releases=((PACK, disque),), reseed=True)
    assert (r.fin["resultat"], r.code) == ("en_seed", 0), r.sortie


_AUTRES = tuple((f"Autre.S01E{i:02d}.2020.FRENCH.1080p.WEB.H264-BANC.mkv", _octets(f"x{i}", 1000))
                for i in range(12))


def test_reseed_sans_telechargement_si_les_fichiers_manquent(tmp_path):
    r = _lancer(tmp_path, releases=_AUTRES, disque={PACK: _DU_PACK[1]}, reseed=True)
    assert r.tracker.telechargements == [] and (r.fin["resultat"], r.code) == ("ignore", 4)


def test_reseed_sans_liste_de_fichiers_cinq_telechargements(tmp_path):
    r = _lancer(tmp_path, releases=_AUTRES, disque={PACK: _DU_PACK[1]}, reseed=True,
                sans_fichiers=True)
    assert len(r.tracker.telechargements) == 5 and r.code == 1
    assert "limite de 5 téléchargements atteinte : 7" in r.fin["detail"]


@pytest.mark.parametrize("client", ["transmission", "rtorrent"])
def test_reseed_reserve_a_qbittorrent_avant_toute_requete(tmp_path, client):
    base = tmp_path
    (base / "medias").mkdir()
    tracker = banc.FauxTracker()
    banc.ecrire_config(base / "config", tracker.url, 9, client={"TORRENT_CLIENT": client})
    env = banc.environnement(base)
    env.update(UNIT3DUP_CONFIG_ROOT=str(base / "config"), BANC_RACINE=str(banc.RACINE),
               BANC_RAPPORT=str(base / "rapport.json"), BANC_PORTS=str(tracker.port),
               BANC_DELAI=str(banc.DELAI_HTTP))
    try:
        proc = serveur_fork.lancer([banc.LANCEUR, "-scan", base / "medias", "-reseed"],
                                   env=env, cwd=base)
    finally:
        tracker.fermer()
    assert proc.returncode == 1 and "réservé à qBittorrent" in proc.stdout, proc.stdout
    assert tracker.recherches == 0 and tracker.acces == []


def test_hybride_message(remise):
    assert remise("hybride").qbit.appels == []


# ═══ Le dashboard (fausse CLI) ═══════════════════════════════════════════════

_DEBUT = """
from flask import Flask
from core import remises, verifications
from core.gemini_inventory import _save_state
from routes.inventory_bp import bp
app = Flask("banc")
app.register_blueprint(bp)
web = app.test_client()
_save_state({"torrents_list": [{"tracker_id": str(n), "name": f"R{n}"} for n in range(1, 40)]})
def demander(n):
    r = web.post("/api/inventory/remettre", json={"tracker_id": n})
    return [r.status_code, r.get_json()]
def etats():
    return web.get("/api/inventory/remises").get_json()
def fini():
    attendre(lambda: not etats()["actif"], quoi="la file")
def lancees():
    f = base / "remises"
    return f.read_text().split() if f.exists() else []
"""


@pytest.fixture()
def tableau(tmp_path):
    crees = []

    def creer(*plan, nom="d"):
        d = Dashboard(tmp_path / nom, {"source_folder": str(tmp_path / "src"),
                                       "source_folder_bookmarks": [str(tmp_path / "fav"), "/"]})
        crees.append(d)
        banc.ecrire_config(d.base / "config", "http://127.0.0.1:9", 9)
        if plan:
            (d.base / "remises.json").write_text(json.dumps(plan), encoding="utf-8")
        return d

    yield creer
    for d in crees:
        d.nettoyer()


def _scenario(d, code):
    return d.executer(_DEBUT + textwrap.dedent(code))


def test_routes_file_double_clic_et_chemins(tableau, tmp_path):
    d = tableau({"resultat": "en_seed", "attente": 1.5, "pourcent": 40}, {"resultat": "pas_en_seed"})
    bilan = _scenario(d, """
    db.db_add_history_entries({"/films/x/Un.mkv": {"name": "Un", "tracker_id": "1",
                               "processed_at": "2026-01-01"}})
    bilan["refus"] = [demander(v)[0] for v in (999, "1", True, None, -1, 1.5)]
    bilan["premier"] = demander(1)
    pret("remise-0")
    attendre(lambda: etats()["demandes"][0].get("pourcent") == 40, quoi="la progression")
    bilan["double"] = [demander(1)[0], demander(2)[0], demander(2)[0]]
    bilan["en_route"] = etats()
    fini()
    bilan["fin"] = etats()
    bilan["lancees"] = lancees()
    bilan["fiche"] = json.loads((base / "remise-0.json").read_text())
    """.replace("json.loads", "__import__('json').loads"))
    assert bilan["refus"] == [404, 400, 400, 400, 400, 400]
    assert bilan["premier"][0] == 202 and bilan["double"] == [202, 202, 202]
    assert [x["etat"] for x in bilan["en_route"]["demandes"]] == ["en_cours", "attente"]
    assert bilan["en_route"]["demandes"][0]["phase"] == "lecture"
    assert bilan["lancees"] == ["1", "2"] and bilan["fin"]["actif"] is False
    assert [x["outcome"] for x in bilan["fin"]["demandes"]] == ["en_seed", "pas_en_seed"]
    assert bilan["fiche"] == {
        "tracker_id": 1, "chemins": ["/films/x/Un.mkv"],
        "racines": [str(tmp_path / "src"), str(tmp_path / "fav"), "/films/x"]}
    assert not [f for f in bilan["fichiers_resultats"] if f.endswith((".fiche", ".jsonl"))]


def test_file_pleine(tableau):
    d = tableau({"resultat": "en_seed", "attente": 30})
    bilan = _scenario(d, """
    demander(1)
    pret("remise-0")
    bilan["codes"] = [demander(n) for n in range(2, 24)]
    """)
    assert [c for c, _ in bilan["codes"]] == [202] * 20 + [409] * 2
    assert bilan["codes"][-1][1] == {"refus": "file_pleine"}


def test_historique_seule_la_ligne_pas_en_seed_change(tableau):
    d = tableau()
    bilan = _scenario(d, """
    for chemin, outcome, numero in (("/a", "pas_en_seed", "1"), ("/b", "incertain", "1"),
                                    ("/c", "erreur", "1"), ("/d", "pas_en_seed", "2")):
        db.db_add_history_entries({chemin: {"name": chemin, "tracker_id": numero,
                                            "status": "error"}})
        db._ecrire("UPDATE history SET outcome=?, detail='avant' WHERE path=?", (outcome, chemin))
    demander(1)
    fini()
    """)
    lignes = {c: (l["outcome"], l["status"], l["detail"]) for c, l in bilan["historique"].items()}
    assert lignes == {"/a": ("en_seed", "done", ""), "/b": ("incertain", "error", "avant"),
                      "/c": ("erreur", "error", "avant"), "/d": ("pas_en_seed", "error", "avant")}


def test_remise_invalide_l_etat_du_client(tableau):
    d = tableau()
    bilan = _scenario(d, """
    from core import torrent
    torrent._SEEDING_CACHE.update(data={"9": "arrete"}, ts=time.time())
    demander(1)
    fini()
    bilan["cache"] = torrent._SEEDING_CACHE["data"]
    """)
    assert bilan["cache"] is None


def test_429_date_commune(tableau):
    d = tableau({"resultat": "erreur", "detail": "429", "attendre": 900}, {"resultat": "en_seed"})
    bilan = _scenario(d, """
    demander(1)
    demander(2)
    attendre(lambda: etats()["demandes"][0]["etat"] == "fini")
    time.sleep(0.3)
    bilan["refus"] = demander(3)
    bilan["delai"] = verifications.pas_avant() - time.time()
    bilan["etats"] = etats()
    bilan["rien"] = remises.executer_une()
    bilan["lancees"] = lancees()
    """)
    assert bilan["refus"] == [409, {"refus": "limite"}] and 800 < bilan["delai"] <= 900
    assert bilan["etats"]["pas_avant"] and bilan["etats"]["demandes"][1]["etat"] == "attente"
    assert bilan["rien"] is False and bilan["lancees"] == ["1"]


def test_429_d_une_verification_respecte(tableau):
    d = tableau()
    bilan = _scenario(d, """
    verifications.patienter(time.time(), 600)
    bilan["refus"] = demander(1)
    bilan["lancees"] = lancees()
    """)
    assert bilan["refus"] == [409, {"refus": "limite"}] and bilan["lancees"] == []


def test_client_autre_que_qbittorrent(tableau):
    d = tableau()
    banc.ecrire_config(d.base / "config", "http://127.0.0.1:9", 9,
                       client={"TORRENT_CLIENT": "rtorrent"})
    bilan = _scenario(d, """
    bilan["refus"] = demander(1)
    bilan["lancees"] = lancees()
    """)
    assert bilan["refus"] == [409, {"refus": "client_autre"}] and bilan["lancees"] == []


@pytest.mark.parametrize("attente,arret", [({"attente": 60}, True), ({"attente": 2}, False)])
def test_arret_sans_progres_seulement(tableau, attente, arret):
    d = tableau({"resultat": "en_seed", **attente})
    bilan = _scenario(d, f"""
    remises.SANS_PROGRES = {1.5 if arret else 20}
    verifications.DELAI_MAX = 0.1
    demander(1)
    fini()
    bilan["fin"] = etats()["demandes"][0]
    """)
    assert bilan["fin"]["outcome"] == ("erreur" if arret else "en_seed")


def test_redemarrage_arrete_le_processus_laisse(tableau):
    d = tableau()
    bilan = _scenario(d, """
    import os, subprocess, sys
    orphelin = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                preexec_fn=os.setsid)
    resultats.noter_processus(remises.IDENTIFIANT, orphelin.pid)
    remises._fil = None
    remises.demarrer()
    bilan["code"] = orphelin.wait(timeout=10)
    """)
    assert bilan["code"] < 0


# ═══ État du client dans l'Inventaire ════════════════════════════════════════

GEMINI = "http://gemini.invalid"


class _Torrent(dict):
    __getattr__ = dict.__getitem__


class _Client:
    """qbittorrentapi.Client qui compte ses appels."""

    def __init__(self, torrents, commentaire_dans_la_liste):
        self.torrents, self.dans_la_liste = torrents, commentaire_dans_la_liste
        self.appels, self.pannes = [], set()

    def __call__(self, **kwargs):
        return self

    def auth_log_in(self):
        pass

    auth_log_out = auth_log_in

    def torrents_info(self):
        self.appels.append("info")
        return [_Torrent({"hash": h, "state": t["state"], "tracker": "",
                          **({"comment": t["comment"]} if self.dans_la_liste else {})})
                for h, t in self.torrents.items()]

    def torrents_trackers(self, torrent_hash):
        self.appels.append("trackers")
        return [{"url": f"{self.torrents[torrent_hash].get('site', GEMINI)}/announce/pid_bidon"}]

    def torrents_properties(self, torrent_hash):
        self.appels.append("properties")
        if torrent_hash in self.pannes:
            raise RuntimeError("http://admin:mot_bidon@qbit refuse")
        return {"comment": self.torrents[torrent_hash]["comment"]}


@pytest.fixture()
def qbit(monkeypatch):
    import qbittorrentapi
    from core import torrent

    def creer(torrents, dans_la_liste=False, client="qbittorrent"):
        faux = _Client(torrents, dans_la_liste)
        monkeypatch.setattr(qbittorrentapi, "Client", faux)
        monkeypatch.setattr(torrent, "load_unit3dbot",
                            lambda: {"TORRENT_CLIENT_CONFIG": {"TORRENT_CLIENT": client}})
        torrent._ID_PAR_HASH.clear()
        torrent.invalider_etats_gemini()
        return faux, torrent

    return creer


def _un(numero, state="stalledUP", prefixe=""):
    return {"state": state, "comment": f"{prefixe}{GEMINI}/torrents/{numero}"}


@pytest.mark.parametrize("dans_la_liste,premier", [(False, 1 + 2 * 1650), (True, 1)])
def test_1650_torrents_le_second_chargement_ne_relit_rien(qbit, dans_la_liste, premier):
    faux, torrent = qbit({f"h{n}": _un(n) for n in range(1650)}, dans_la_liste)
    etats, erreur = torrent.get_qbit_gemini_etats(GEMINI)
    assert (len(etats), erreur, len(faux.appels)) == (1650, None, premier)
    torrent.invalider_etats_gemini()
    faux.appels.clear()
    faux.torrents["neuf"] = _un(9999)
    assert len(torrent.get_qbit_gemini_etats(GEMINI)[0]) == 1651
    assert len(faux.appels) == (1 if dans_la_liste else 3)


def test_etats_prefixe_echec_non_retenu_et_erreur_sans_secret(qbit):
    faux, torrent = qbit({
        "a": _un(1), "b": _un(2, "pausedUP"), "c": _un(3, "error", "Merci ! "),
        "d": _un(4, "missingFiles"), "e": _un(5), "f": _un(1, "pausedUP")})
    faux.pannes = {"e"}
    etats, erreur = torrent.get_qbit_gemini_etats(GEMINI)
    assert etats == {"1": "en_seed", "2": "arrete", "3": "erreur", "4": "fichiers_manquants"}
    assert erreur == "injoignable"
    faux.pannes = set()
    torrent.invalider_etats_gemini()
    etats, erreur = torrent.get_qbit_gemini_etats(GEMINI)
    assert (etats["5"], erreur) == ("en_seed", None)


def test_route_seeding(qbit, monkeypatch):
    from flask import Flask
    from routes import inventory_bp

    faux, torrent = qbit({"a": _un(1), "b": _un(2, "stoppedDL")})
    monkeypatch.setattr(inventory_bp, "load_unit3dbot",
                        lambda: {"TRACKER_CONFIG": {"Gemini_URL": GEMINI}})
    app = Flask("banc")
    app.register_blueprint(inventory_bp.bp)
    web = app.test_client()
    assert web.get("/api/inventory/seeding").get_json() == {
        "ids": ["1"], "count": 1, "autres": {"2": "arrete"}, "error": None}

    def casse(**kwargs):
        raise RuntimeError("admin:mot_bidon")

    import qbittorrentapi
    monkeypatch.setattr(qbittorrentapi, "Client", casse)
    torrent.invalider_etats_gemini()
    reponse = web.get("/api/inventory/seeding")
    assert reponse.get_json()["error"] == "injoignable" and b"mot_bidon" not in reponse.data


def test_client_non_qbittorrent(qbit):
    _, torrent = qbit({}, client="rtorrent")
    assert torrent.get_qbit_gemini_etats(GEMINI) == ({}, "client_autre")


@pytest.mark.parametrize("dans_la_liste", [True, False])
def test_commentaire_d_un_torrent_d_un_autre_tracker(qbit, dans_la_liste):
    autre = "https://autre.example"
    _, torrent = qbit({"a": {"state": "stalledUP", "comment": f"{autre}/torrents/55",
                             "site": autre}}, dans_la_liste)
    assert torrent.get_qbit_gemini_etats(GEMINI) == ({}, None)


def test_changement_d_adresse_relit_les_numeros(qbit):
    faux, torrent = qbit({"a": _un(1)})
    assert torrent.get_qbit_gemini_etats(GEMINI)[0] == {"1": "en_seed"}
    nouveau = "http://nouveau.invalid"
    faux.torrents["a"] = {"state": "stalledUP", "comment": f"{nouveau}/torrents/8", "site": nouveau}
    assert torrent.get_qbit_gemini_etats(nouveau)[0] == {"8": "en_seed"}
