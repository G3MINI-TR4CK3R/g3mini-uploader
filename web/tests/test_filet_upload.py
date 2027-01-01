# -*- coding: utf-8 -*-
"""Filet de tests du chemin upload → seed de la CLI (boîte noire).

On n'observe que ce que le faux tracker a reçu, ce que le faux qBittorrent
contient, le code de sortie et la console.

Ce que le filet ne couvre pas :

- la remise en seed d'une release déjà sur le tracker (PR 5) : son interface
  n'existe pas encore ;
- le redémarrage du dashboard et la reprise de la file (PR 3) ;
- les clients Transmission et rTorrent (voir ``test_comparer_moteurs.py``) ;
- le mode ``-reseed``.
"""
import http.client
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import faux_services as banc  # noqa: E402

A, B, C = "Alpha", "Bravo", "Charlie"
LOT = (A, B, C)

_PACK = "Série.Été.S01.2020.VFF.1080p.WEB.H264-BANC"
_PIECES = bytes(20)  # pièces factices : un calcul les remplacerait


def _un_jeu(medias, config):
    jeu = medias / "Jeu.PC-CODEX"
    jeu.mkdir()
    (jeu / "setup.exe").write_bytes(b"jeu" * 4096)


def _ecrire_torrent(chemin, info):
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(banc.bencode2.bencode({
        b"announce": b"http://ancien.invalid/announce/x",
        b"created by": b"Ancien nom",
        b"info": {b"piece length": 16384, b"pieces": _PIECES, **info},
    }))


def _archive(taille=None):
    """Torrent déjà archivé ; ``taille`` : ce qu'il croit du fichier (défaut : vrai)."""
    def preparer(medias, config):
        fichier = medias / f"{banc.nom_release(A)}.mkv"
        _ecrire_torrent(config / "archive" / "GEMINI" / f"{fichier.name}.torrent",
                        {b"name": fichier.name.encode(), b"length": taille or fichier.stat().st_size})
    return preparer


def _torrent_du_pack(ecart=0):
    """.torrent dans le dossier média, listant les vidéos (taille faussée de ``ecart``)."""
    def preparer(medias, config):
        dossier = medias / _PACK
        _ecrire_torrent(dossier / f"{_PACK}.torrent", {
            b"name": _PACK.encode(),
            b"files": [{b"path": [f.name.encode()], b"length": f.stat().st_size + ecart}
                       for f in sorted(dossier.glob("*.mkv"))],
        })
    return preparer


_PID_OUBLIE = b"PIDOUBLIE123"


def _torrent_oublie(chemin):
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(banc.bencode2.bencode({
        b"announce": b"http://ancien.invalid/announce/" + _PID_OUBLIE,
        b"info": {b"name": _PACK.encode(), b"piece length": 16384, b"pieces": _PIECES,
                  b"length": 1},
    }))


def _torrents_oublies(medias, config):
    dossier = medias / _PACK
    _torrent_oublie(dossier / f"{_PACK}.torrent")  # périmé : écarté, puis exclu
    _torrent_oublie(dossier / "Subs" / "vieux.TORRENT")


def _archive_qui_liste_un_torrent(medias, config):
    """Archive d'avant la correction : tailles justes, mais un .torrent dans la liste."""
    dossier = medias / _PACK
    _torrent_oublie(dossier / "ancien.torrent")
    _ecrire_torrent(config / "archive" / "GEMINI" / f"{_PACK}.torrent", {
        b"name": _PACK.encode(),
        b"files": [{b"path": [f.name.encode()], b"length": f.stat().st_size}
                   for f in sorted(dossier.iterdir())],
    })


# Scénario → arguments de ``lancer_cli`` ; la panne vise toujours la 2e release.
SCENARIOS = {
    "fichier":  dict(reperes=(A,), option="-u"),
    "lot":      dict(reperes=LOT),
    "lent":     dict(reperes=LOT, pannes={B: "lent"}),
    "500":      dict(reperes=LOT, pannes={B: "500"}),
    "dl500":    dict(reperes=LOT, pannes={B: "dl500"}),
    "html":     dict(reperes=LOT, pannes={B: "html"}),
    "nom_pris": dict(reperes=LOT, pannes={B: "nom_pris"}),
    "type_id":  dict(reperes=LOT, pannes={B: "type_id"}),
    "fails":    dict(reperes=(A,), option="-u", mode_qbit="fails"),
    "perdu":    dict(reperes=(A,), option="-u", mode_qbit="perdu"),
    "arret":    dict(reperes=LOT, tmdb_exit=B),
    "injoignable": dict(reperes=(A,), option="-u", mode_qbit="injoignable"),
    # Arrêts voulus en plein lot, et IGDB en panne (jeux puis vidéos)
    "ctrl_c":   dict(reperes=LOT, panne_cli=f"confirmation:{B}"),
    "igdb_quitter": dict(reperes=(A,), panne_cli="igdb:menu", saisie="q\n",
                         preparer=_un_jeu, envoi_attendu=False),
    "igdb_hors_ligne": dict(reperes=(A,), panne_cli="igdb:hors_ligne", preparer=_un_jeu),
    "trace":    dict(reperes=(A,), option="-u", panne_cli="accueil:", envoi_attendu=False),
    "pause_incomplet": dict(reperes=(A,), option="-u",
                            etat={"state": "pausedDL", "progress": 0.4}),
    "arrete_incomplet": dict(reperes=(A,), option="-u",
                             etat={"state": "stoppedDL", "progress": 0}),
    # .torrent existant
    "torrent_perime": dict(reperes=(A,), option="-u",
                           preparer=_archive(taille=12)),
    "torrent_valide": dict(reperes=(A,), option="-u", preparer=_archive()),
    "torrent_perime_media": dict(reperes=("Été.S01E01", "Été.S01E02"), option="-f",
                                 dossier=_PACK, preparer=_torrent_du_pack(ecart=1)),
    "torrent_valide_media": dict(reperes=("Été.S01E01", "Été.S01E02"), option="-f",
                                 dossier=_PACK, preparer=_torrent_du_pack()),
    # Des .torrent avec PID traînent dans le dossier : jamais partagés
    "torrents_oublies": dict(reperes=("Été.S01E01", "Été.S01E02"), option="-f",
                             dossier=_PACK, preparer=_torrents_oublies),
    "archive_avec_torrent": dict(reperes=("Été.S01E01", "Été.S01E02"), option="-f",
                                 dossier=_PACK, preparer=_archive_qui_liste_un_torrent),
    "arret_au_seed": dict(reperes=LOT, panne_cli=f"seed:{B}"),
    # Envoi
    "ferme":    dict(reperes=(A,), option="-u", ferme=True),
    "401":      dict(reperes=LOT, pannes={B: "401"}),
    "429":      dict(reperes=(A,), option="-u", pannes={A: "429"}),
    "nom_pris_seul": dict(reperes=(A,), option="-u", pannes={A: "nom_pris"}),
    "type_id_seul": dict(reperes=(A,), option="-u", pannes={A: "type_id"}),
    "exception_reponse": dict(reperes=LOT, panne_cli=f"reponse:{B}"),
    "ctrl_c_envoi": dict(reperes=LOT, panne_cli="ctrl_c_envoi:"),
    "invisible": dict(reperes=LOT, pannes={B: "500_invisible"}),
    "anonyme": dict(reperes=(A,), option="-u", pannes={A: "500"}, preferences={"ANON": "True"}),
    "429_recherche": dict(reperes=LOT, pannes={B: "500_429", C: "500"}),
    "dl429": dict(reperes=(A,), option="-u", pannes={A: "dl429"}),
    "exception_apres": dict(reperes=LOT, panne_cli=f"apres_envoi:{B}"),
    # .torrent
    "dl500_une_fois": dict(reperes=(A,), option="-u", pannes={A: "dl500_une_fois"}),
    "autre_contenu": dict(reperes=(A,), option="-u", pannes={A: "autre_contenu"}),
    "archive_html": dict(reperes=(A,), option="-u", archives={A: b"<html>Ratio</html>"}),
    # Client
    "checking": dict(reperes=(A,), option="-u", etat={"state": "checkingUP", "progress": 0.5}),
    "manquants": dict(reperes=(A,), option="-u", etat={"state": "missingFiles", "progress": 0}),
    "incomplet": dict(reperes=(A,), option="-u", etat={"state": "stalledDL", "progress": 0.4}),
    "pause":    dict(reperes=(A,), option="-u", etat={"state": "pausedUP"}),
    "deja_la":  dict(reperes=(A,), option="-u", mode_qbit="deja_la"),
    "conflit":  dict(reperes=(A,), option="-u", mode_qbit="conflit"),
    # Commandes et options
    "saison":   dict(reperes=("Alpha.S01E01", "Alpha.S01E02"), option="-f",
                     dossier="Alpha.S01.2020.VFF.1080p.WEB.H264-BANC"),
    "noseed":   dict(reperes=(A,), option="-u", options=("-noseed",)),
    "noup":     dict(reperes=(A,), option="-u", options=("-noup",)),
    "quitter":  dict(reperes=LOT, deja=(B,), preferences={"DUPLICATE_ON": "true"}, saisie="q\n"),
    "doublon":  dict(reperes=(A,), option="-u", deja=(A,),
                     preferences={"DUPLICATE_ON": "true", "SKIP_DUPLICATE": "true"}),
    # Watcher (un seul cycle)
    "watcher":  dict(reperes=LOT, option="-watcher", pannes={B: "dl500"}),
    "watcher_erreur": dict(reperes=LOT, option="-watcher", panne_cli=f"analyse:{B}"),
}


@pytest.fixture(scope="module")
def lancement(tmp_path_factory):
    """``lancement(nom)`` : exécute le scénario une seule fois pour tout le module."""
    faits = {}

    def lancer(nom):
        if nom not in faits:
            try:
                faits[nom] = banc.lancer_cli(tmp_path_factory.mktemp(nom), **SCENARIOS[nom])
            except Exception as exc:
                faits[nom] = exc
        if isinstance(faits[nom], Exception):
            raise banc.BancError(f"Scénario « {nom} » : {faits[nom]}") from faits[nom]
        return faits[nom]

    return lancer


# ── Le banc lui-même ─────────────────────────────────────────────────────────

def test_banc_garde_reseau(tmp_path):
    env = banc.environnement(tmp_path)
    proc = subprocess.run(
        [sys.executable, str(banc.LANCEUR), "--sonde"],
        capture_output=True, text=True, env=env, cwd=tmp_path, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    bilan = json.loads(proc.stdout)
    assert len(bilan) == 14
    assert set(bilan.values()) == {"bloqué"}, bilan


def test_banc_tracker_exige_la_cle():
    tracker = banc.FauxTracker()
    try:
        connexion = http.client.HTTPConnection("127.0.0.1", tracker.port, timeout=5)
        connexion.request("POST", "/api/torrents/upload", body=b"",
                          headers={"Authorization": "Bearer fausse"})
        assert connexion.getresponse().status == 401
        connexion.close()
    finally:
        tracker.fermer()
    assert tracker.envois == []


def test_banc_config_et_home_temporaires(lancement):
    run = lancement("fichier")
    assert Path(run.rapport["config"]).parent == run.base / "config"
    assert Path(run.rapport["home"]) == run.base / "home"
    assert Path(run.rapport["code_source"]).is_relative_to(banc.RACINE)
    assert run.rapport["variables"] == []


# ── Fonctionnement normal ────────────────────────────────────────────────────

def test_fichier_un_seul_envoi_et_sortie_zero(lancement):
    run = lancement("fichier")
    assert len(run.tracker.envois) == 1
    assert run.code == 0, run.proc.stdout


def test_fichier_en_seed_avec_le_torrent_du_tracker(lancement):
    run = lancement("fichier")
    release = run.tracker.release(A)
    assert release["hash_tracker"] != release["hash_local"]
    assert list(run.qbit.torrents) == [release["hash_tracker"]]
    assert run.qbit.torrents[release["hash_tracker"]]["savepath"] == str(run.medias)


def test_lot_chaque_release_envoyee_une_fois(lancement):
    run = lancement("lot")
    assert [run.tracker.nb_envois(r) for r in LOT] == [1, 1, 1]
    assert len(run.tracker.envois) == 3
    assert run.code == 0, run.proc.stdout


def test_lot_entierement_en_seed(lancement):
    run = lancement("lot")
    assert len(run.tracker.releases) == 3
    assert set(run.qbit.torrents) == {r["hash_tracker"] for r in run.tracker.releases}
    assert {t["savepath"] for t in run.qbit.torrents.values()} == {str(run.medias)}


# ── Réponse trop lente après enregistrement ──────────────────────────────────

def test_lent_pas_de_second_envoi(lancement):
    assert lancement("lent").tracker.nb_envois(B) == 1


def test_lent_le_lot_continue(lancement):
    assert lancement("lent").tracker.nb_envois(C) == 1


def test_lent_release_precedente_en_seed(lancement):
    assert lancement("lent").en_seed(A)


def test_lent_release_suivante_en_seed(lancement):
    assert lancement("lent").en_seed(C)


def test_lent_pas_de_sortie_zero_sans_seed(lancement):
    run = lancement("lent")
    assert run.code != 0 or run.en_seed(B)


def test_lent_envoi_incertain_retrouve_et_en_seed(lancement):
    run = lancement("lent")
    assert run.tracker.nb_envois(B) == 1
    assert run.en_seed(B)


# ── Erreur 500 après enregistrement ──────────────────────────────────────────

def test_500_pas_de_second_envoi(lancement):
    assert lancement("500").tracker.nb_envois(B) == 1


def test_500_le_lot_continue_et_est_en_seed(lancement):
    run = lancement("500")
    assert run.tracker.nb_envois(C) == 1
    assert run.en_seed(A) and run.en_seed(C)


def test_500_pas_de_sortie_zero_sans_seed(lancement):
    run = lancement("500")
    assert run.code != 0 or run.en_seed(B)


def test_500_envoi_incertain_retrouve_et_en_seed(lancement):
    run = lancement("500")
    assert run.tracker.nb_envois(B) == 1
    assert run.en_seed(B)


# ── .torrent non téléchargeable après l'envoi ────────────────────────────────

def test_dl500_pas_de_second_envoi(lancement):
    assert lancement("dl500").tracker.nb_envois(B) == 1


def test_dl500_le_reste_du_lot_est_en_seed(lancement):
    run = lancement("dl500")
    assert run.en_seed(A) and run.en_seed(C)


def test_dl500_jamais_le_torrent_local(lancement):
    run = lancement("dl500")
    assert run.tracker.release(B)["hash_local"] not in run.qbit.ajouts


def test_dl500_sortie_non_nulle(lancement):
    assert lancement("dl500").code != 0


# ── Page HTML (code 200) à la place du .torrent ──────────────────────────────

def test_html_pas_de_second_envoi(lancement):
    assert lancement("html").tracker.nb_envois(B) == 1


def test_html_rien_de_faux_dans_le_client(lancement):
    run = lancement("html")
    valides = {r["hash_tracker"] for r in run.tracker.releases if B not in r["nom"]}
    assert set(run.qbit.ajouts) <= valides


def test_html_le_lot_continue(lancement):
    assert lancement("html").tracker.nb_envois(C) == 1


def test_html_release_precedente_en_seed(lancement):
    assert lancement("html").en_seed(A)


def test_html_release_suivante_en_seed(lancement):
    assert lancement("html").en_seed(C)


def test_html_sortie_non_nulle(lancement):
    assert lancement("html").code != 0


# ── Envois refusés par le tracker ────────────────────────────────────────────

@pytest.mark.parametrize("cas", ["nom_pris", "type_id"])
def test_refus_rien_dans_le_client(lancement, cas):
    run = lancement(cas)
    assert run.tracker.nb_envois(B) == 1
    assert run.tracker.release(B) is None
    assert set(run.qbit.ajouts) <= {r["hash_tracker"] for r in run.tracker.releases}


@pytest.mark.parametrize("cas", ["nom_pris", "type_id"])
def test_refus_le_lot_continue_et_est_en_seed(lancement, cas):
    run = lancement(cas)
    assert run.tracker.nb_envois(C) == 1
    assert run.en_seed(A) and run.en_seed(C)


def test_refus_sortie_non_nulle(lancement):
    assert lancement("type_id").code == 3


def test_nom_pris_a_cote_de_reussites_sortie_zero(lancement):
    """Un doublon ne change pas le code d'un lot dont le reste est en seed."""
    run = lancement("nom_pris")
    assert run.code == 0, run.proc.stdout
    assert "déjà présent sur le tracker" in run.proc.stdout


# ── Client torrent en échec ──────────────────────────────────────────────────

def test_client_injoignable_au_depart_aucun_envoi(lancement):
    run = lancement("injoignable")
    assert run.tracker.envois == []
    assert run.code != 0, run.proc.stdout

@pytest.mark.parametrize("cas", ["fails", "perdu"])
def test_client_en_echec_un_seul_envoi(lancement, cas):
    run = lancement(cas)
    assert len(run.tracker.envois) == 1
    assert run.qbit.torrents == {}


def test_client_refuse_sortie_non_nulle(lancement):
    assert lancement("fails").code != 0


def test_client_perdu_sortie_non_nulle(lancement):
    assert lancement("perdu").code != 0


# ── Arrêt du programme au milieu du lot ──────────────────────────────────────

def test_arret_release_precedente_en_seed(lancement):
    assert lancement("arret").en_seed(A)


def test_arret_release_suivante_en_seed(lancement):
    assert lancement("arret").en_seed(C)


def test_arret_sortie_non_nulle(lancement):
    assert lancement("arret").code != 0


# ── Codes de sortie et résultats ─────────────────────────────────────────────

@pytest.mark.parametrize("cas, code", [
    ("saison", 0), ("checking", 0), ("pause", 0), ("deja_la", 0), ("conflit", 0),
    ("dl500_une_fois", 0), ("archive_html", 0), ("noseed", 0), ("noup", 0),
    ("doublon", 4), ("nom_pris_seul", 4),
    ("ferme", 1), ("429", 1), ("type_id_seul", 1),
    ("manquants", 3), ("incomplet", 3), ("autre_contenu", 3), ("401", 3),
    ("exception_reponse", 0), ("exception_apres", 3), ("quitter", 3),
    ("lent", 0), ("500", 0), ("invisible", 3), ("ctrl_c_envoi", 3), ("anonyme", 0),
    ("429_recherche", 3), ("dl429", 3),
])
def test_code_de_sortie(lancement, cas, code):
    run = lancement(cas)
    assert run.code == code, run.proc.stdout + run.proc.stderr


def test_saison_un_pack_en_seed(lancement):
    run = lancement("saison")
    assert len(run.tracker.envois) == 1
    assert list(run.qbit.torrents) == [run.tracker.releases[0]["hash_tracker"]]


def test_connexion_refusee_rien_d_incertain(lancement):
    sortie = lancement("ferme").proc.stdout
    assert "rien envoyé" in sortie and "incertain" not in sortie


@pytest.mark.parametrize("cas, texte", [
    ("401", "Unauthenticated."), ("429", "429"),
    ("type_id_seul", "The selected type id is invalid."),
])
def test_refus_message_affiche(lancement, cas, texte):
    assert texte in lancement(cas).proc.stdout


@pytest.mark.parametrize("cas", ["exception_reponse", "exception_apres"])
def test_exception_apres_envoi_lot_continue_sans_second_envoi(lancement, cas):
    run = lancement(cas)
    assert [run.tracker.nb_envois(r) for r in LOT] == [1, 1, 1]
    assert run.en_seed(A) and run.en_seed(C)
    # Seul l'envoi sans réponse lue se vérifie ; après une réponse, rien n'est incertain
    assert run.en_seed(B) is (cas == "exception_reponse")


def test_introuvable_une_seule_verification_et_le_lot_continue(lancement):
    run = lancement("invisible")
    assert len(run.tracker.noms_cherches) == 1 and len(run.tracker.envois) == 3
    assert run.en_seed(A) and run.en_seed(C) and not run.en_seed(B)
    assert "introuvable sur le tracker" in run.proc.stdout
    assert "envoi incertain" in run.proc.stdout


def test_anonyme_envoi_et_preuve(lancement):
    run = lancement("anonyme")
    assert run.tracker.releases[0]["envoyeur"] == "Anonymous"
    assert run.en_seed(A), run.proc.stdout


def test_429_les_verifications_suivantes_attendent_pas_les_envois(lancement):
    run = lancement("429_recherche")
    assert len(run.tracker.envois) == 3
    assert len(run.tracker.noms_cherches) == 1  # Charlie n'est pas cherchée
    assert "remise à plus tard (HTTP 429)" in run.proc.stdout
    assert run.en_seed(A) and not run.en_seed(B) and not run.en_seed(C)


def test_429_au_telechargement_apres_un_envoi_comme_avant(lancement):
    run = lancement("dl429")
    assert len(run.tracker.telechargements) == 3
    assert "n'a pas pu être téléchargé (3 essais)" in run.proc.stdout


def test_arret_voulu_aucune_verification(lancement):
    run = lancement("ctrl_c_envoi")
    assert run.tracker.noms_cherches == [] and len(run.tracker.envois) == 1
    assert run.qbit.ajouts == []


def test_dl500_une_fois_en_seed_au_deuxieme_essai(lancement):
    run = lancement("dl500_une_fois")
    assert run.en_seed(A)
    assert len(run.tracker.telechargements) == 2


def test_autre_contenu_jamais_ajoute_et_archive_intacte(lancement):
    run = lancement("autre_contenu")
    assert run.qbit.ajouts == []
    archives = list((run.base / "config" / "archive" / "GEMINI").iterdir())
    assert len(archives) == 1
    assert banc.infohash(archives[0].read_bytes()) == run.tracker.release(A)["hash_local"]


def test_cree_par_au_nom_du_projet_sans_toucher_l_empreinte(lancement):
    run = lancement("autre_contenu")
    archive = next((run.base / "config" / "archive" / "GEMINI").iterdir())
    torrent = banc.bencode2.bdecode(archive.read_bytes())
    assert torrent[b"created by"] == b"G3MINI Uploader"
    assert b"created by" not in torrent[b"info"]
    torrent[b"created by"] = b"Ancien nom"
    assert banc.infohash(banc.bencode2.bencode(torrent)) == run.tracker.release(A)["hash_local"]


def test_archive_html_recreee_et_en_seed(lancement):
    run = lancement("archive_html")
    assert run.en_seed(A)
    archive = run.base / "config" / "archive" / "GEMINI" / f"{banc.nom_release(A)}.mkv.torrent"
    assert banc.infohash(archive.read_bytes()) == run.tracker.release(A)["hash_tracker"]


def test_noseed_rien_dans_le_client(lancement):
    run = lancement("noseed")
    assert run.qbit.ajouts == [] and len(run.tracker.envois) == 1


def test_q_arrete_tout_le_lot(lancement):
    run = lancement("quitter")
    assert [run.tracker.nb_envois(r) for r in LOT] == [1, 0, 0]
    assert run.en_seed(A)


def test_recapitulatif_une_ligne_par_release(lancement):
    lignes = [l for l in lancement("dl500").proc.stdout.splitlines() if "[Bilan]" in l]
    assert len(lignes) == 3


# ── Secrets ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("cas", [
    "fichier", "lot", "lent", "500", "dl500", "html", "nom_pris", "type_id", "fails",
    "perdu", "401", "ferme", "autre_contenu", "exception_reponse", "exception_apres",
])
def test_aucune_cle_dans_la_console(lancement, cas):
    run = lancement(cas)
    sortie = run.proc.stdout + run.proc.stderr
    assert "CLEBIDON" not in sortie and banc.CLE_API not in sortie


# ── Watcher ──────────────────────────────────────────────────────────────────

def _deplacees(run):
    termines = run.base / "termines"
    return sorted(p.name.split(".")[0] for p in termines.glob("*.mkv"))


def test_watcher_ne_deplace_que_les_releases_en_seed(lancement):
    run = lancement("watcher")
    assert _deplacees(run) == [A, C]
    assert (run.medias / f"{banc.nom_release(B)}.mkv").exists()


def test_watcher_n_envoie_pas_les_nfo(lancement):
    """Chaque vidéo a son « .nfo » à côté, qui partait à son tour comme un film."""
    run = lancement("watcher")
    assert [run.tracker.nb_envois(r) for r in LOT] == [1, 1, 1] and len(run.tracker.envois) == 3
    assert len(list(run.medias.glob("*.nfo"))) == 3


def test_watcher_dit_a_qbittorrent_ou_est_la_release(lancement):
    """La destination réglée, pour les seules releases déplacées, et après le déplacement."""
    run = lancement("watcher")
    ou = {t["name"].split(".")[0]: t["savepath"] for t in run.qbit.torrents.values()}
    assert ou == {A: str(run.base / "termines"), C: str(run.base / "termines")}
    assert (Path(ou[A]) / f"{banc.nom_release(A)}.mkv").is_file()
    assert "n'a pas pris" not in run.proc.stdout


def test_watcher_survit_a_une_erreur(lancement):
    assert _deplacees(lancement("watcher_erreur")) == [A, C]


# ── Arrêts voulus, IGDB, traces ──────────────────────────────────────────────

def test_ctrl_c_a_une_confirmation_arrete_tout_le_lot(lancement):
    run = lancement("ctrl_c")
    assert [run.tracker.nb_envois(r) for r in LOT] == [1, 0, 0]
    assert run.en_seed(A) and run.code == 3, run.proc.stdout


def test_q_au_menu_igdb_arrete_tout_le_lot(lancement):
    run = lancement("igdb_quitter")
    assert run.tracker.envois == [] and run.code == 1, run.proc.stdout


def test_igdb_en_panne_jeux_en_erreur_et_videos_envoyees(lancement):
    run = lancement("igdb_hors_ligne")
    assert run.en_seed(A) and len(run.tracker.envois) == 1
    assert "Jeu.PC-CODEX : erreur, rien envoyé — IGDB ne répond pas" in run.proc.stdout
    assert run.code == 3


def test_erreur_non_rattrapee_sans_cle(lancement):
    run = lancement("trace")
    sortie = run.proc.stdout + run.proc.stderr
    assert run.code == 1
    assert "RuntimeError" in sortie and "api_key=***" in sortie
    assert banc.CLE_API not in sortie


@pytest.mark.parametrize("cas", ["pause_incomplet", "arrete_incomplet"])
def test_incomplet_en_pause_le_detail_le_dit(lancement, cas):
    run = lancement(cas)
    assert run.code == 3 and "en pause dans qBittorrent et incomplet" in run.proc.stdout


def test_client_perdu_message_clair(lancement):
    sortie = lancement("perdu").proc.stdout
    assert "client torrent injoignable" in sortie and "AttributeError" not in sortie


# ── .torrent existant ────────────────────────────────────────────────────────

def _info_envoyee(run):
    return banc.bencode2.bdecode(run.tracker.formulaires[0][1]["torrent"])[b"info"]


def _liste_envoyee(run):
    return {"/".join(p.decode() for p in f[b"path"]): f[b"length"]
            for f in _info_envoyee(run)[b"files"]}


def _liste_du_pack():
    """Exactement les vidéos et les NFO : « Été.S01E0x » × 8192 et « nfo factice »."""
    return {f"{banc.nom_release(e)}{ext}": taille
            for e in ("Été.S01E01", "Été.S01E02")
            for ext, taille in ((".mkv", len(e.encode()) * 8192), (".nfo", 11))}


@pytest.mark.parametrize("cas", ["torrent_perime", "torrent_perime_media"])
def test_torrent_perime_recree(lancement, cas):
    run = lancement(cas)
    info = _info_envoyee(run)
    if cas == "torrent_perime":  # fichier seul
        video = run.medias / f"{banc.nom_release(A)}.mkv"
        assert (info[b"name"].decode(), info[b"length"]) == (video.name, 40960)
        assert b"files" not in info
    else:
        assert _liste_envoyee(run) == _liste_du_pack()
    assert info[b"pieces"] != _PIECES
    assert list(run.qbit.torrents) == [run.tracker.releases[0]["hash_tracker"]]
    assert run.code == 0, run.proc.stdout


@pytest.mark.parametrize("cas", ["torrent_valide", "torrent_valide_media"])
def test_torrent_valide_reutilise_sans_calcul(lancement, cas):
    run = lancement(cas)
    assert _info_envoyee(run)[b"pieces"] == _PIECES
    assert "Reusing the existing torrent file" in run.proc.stdout
    assert run.code == 0, run.proc.stdout


@pytest.mark.parametrize("cas", ["torrents_oublies", "archive_avec_torrent"])
def test_aucun_torrent_partage(lancement, cas):
    run = lancement(cas)
    assert _liste_envoyee(run) == _liste_du_pack()
    champs, joints = run.tracker.formulaires[0]
    parti = b"".join(joints.values()) + "".join(champs.values()).encode()
    assert _PID_OUBLIE not in parti
    assert list(run.qbit.torrents) == [run.tracker.releases[0]["hash_tracker"]]
    assert run.code == 0, run.proc.stdout


def test_arret_pendant_l_ajout_au_client(lancement):
    run = lancement("arret_au_seed")
    assert [run.tracker.nb_envois(r) for r in LOT] == [1, 1, 0]
    assert run.en_seed(A) and run.code == 3, run.proc.stdout


# ── Unitaires : masquage et codes de sortie au démarrage ─────────────────────

def _masquer():
    spec = importlib.util.spec_from_file_location("resultat", banc.RACINE / "common" / "resultat.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # sans « common », qui chargerait la configuration
    return module.masquer


@pytest.mark.parametrize("texte, attendu", [
    ("url: /v3/search?key=AIzaSECRET&q=x", "url: /v3/search?key=***&q=x"),
    ("/v3/search?q=x&key=AIzaSECRET", "/v3/search?q=x&key=***"),
    ("/oauth2/token?client_secret=SECRET&grant_type=x", "/oauth2/token?client_secret=***&grant_type=x"),
    ("?api_key=SECRET api_token=SECRET", "?api_key=*** api_token=***"),
    ("monkey=banane ?monkey=1&turkey=2", "monkey=banane ?monkey=1&turkey=2"),
])
def test_masquer(texte, attendu):
    assert _masquer()(texte) == attendu


def _python(tmp_path, code):
    env = banc.environnement(tmp_path)
    banc.ecrire_config(tmp_path / "config", "http://127.0.0.1:9", 9)
    env["UNIT3DUP_CONFIG_ROOT"] = str(tmp_path / "config")
    return subprocess.run(
        [sys.executable, "-c", f"import sys; sys.path.insert(0, {str(banc.RACINE)!r})\n{code}"],
        capture_output=True, text=True, env=env, cwd=tmp_path, timeout=30,
    )


@pytest.mark.parametrize("erreur", [
    "ConnectionRefusedError", "AttributeError", "requests.exceptions.HTTPError",
])
def test_rtorrent_injoignable_code_non_nul(tmp_path, erreur):
    proc = _python(tmp_path, f"""
import time, requests
from common import torrent_clients
def panne(**kwargs):
    raise {erreur}()
torrent_clients.RTorrent = panne
time.sleep = lambda secondes: None
torrent_clients.RTorrentClient().connect()
""")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "Traceback" not in proc.stderr


def test_categorie_force_invalide_code_non_nul(tmp_path):
    proc = _python(tmp_path, """
sys.argv = ["unit3dup", "-force", "inconnue"]
from common.command import CommandLine
CommandLine()
""")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "Invalid -force category" in proc.stdout
