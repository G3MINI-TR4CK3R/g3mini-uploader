# -*- coding: utf-8 -*-
"""Banc de comparaison : le moteur actuel contre lui-même, et contre un moteur faussé exprès."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import comparer_moteurs as comparer  # noqa: E402
import faux_services as banc  # noqa: E402
import test_filet_non_regression as contenus  # noqa: E402
import test_filet_upload as filet  # noqa: E402
from faux_clients import (  # noqa: E402
    FauxRtorrent, FauxTransmission, RtorrentInjoignable, TransmissionInjoignable,
)

A = filet.A
MOTEUR_FAUSSE = Path(__file__).with_name("lanceur_ecart.py")


def _contenu(cas, **plus):
    return {**{c: v for c, v in cas.items() if c != "envois"}, **plus}


def _film(**plus):
    return dict(reperes=(A,), option="-u", **plus)


#: Tous les cas des filets, puis ceux qu'ils ne lancent pas par ce chemin.
SCENARIOS = {
    **filet.SCENARIOS,
    **{f"contenu_{nom}": _contenu(cas) for nom, cas in {**contenus.CAS, **contenus.OPTIONS}.items()},
    **{f"reponse_{mode}": _film(pannes={A: mode}) for mode in (
        "banni", "contenu", "redirection", "maintenance", "maintenance_html", "corrige", "illisible")},
    **{f"{nom}_{mode}": _contenu(contenus.CAS[nom], pannes={"Serie": mode})
       for nom in ("episode", "saison", "integrale") for mode in ("type_id", "500", "illisible")},
    "partage": _film(client={"SHARED_QBIT_PATH": "/srv/partage"}),
    "second_compte": _film(comptes={"cle_autre": "second"}, equipe={
        "TAGS_TEAM": ["AUTRE"], "PID_OTHER": "pid_autre", "APIKEY_OTHER": "cle_autre"}),
    "release_perso": _film(equipe={"TAGS_TEAM": ["BANC"]}),
    # Refusée dès l'accueil, et non au moment d'un envoi (« 401 »)
    "cle_refusee": _film(cle_refusee=True, envoi_attendu=False),
    "journal_impossible": _film(journal="absent/journal.jsonl", envoi_attendu=False),
    **{f"{mode}_lot": dict(reperes=filet.LOT, pannes={filet.B: mode}) for mode in ("429", "429_delai")},
    **{f"{nom}{suffixe}": scenario for nom, client in (
        ("transmission", FauxTransmission), ("rtorrent", FauxRtorrent)) for suffixe, scenario in (
        ("", _film(faux_client=client)),
        ("_saison", _contenu(contenus.CAS["saison"], faux_client=client)))},
    "transmission_injoignable": _film(faux_client=TransmissionInjoignable, envoi_attendu=False),
    "rtorrent_injoignable": _film(faux_client=RtorrentInjoignable, envoi_attendu=False),
}


@pytest.mark.parametrize("nom", list(SCENARIOS))
def test_le_moteur_actuel_contre_lui_meme(tmp_path, nom):
    a, b = (comparer.relever(comparer.lancer(tmp_path / cote, **SCENARIOS[nom]))
            for cote in ("premier", "second"))
    assert comparer.ecarts(a, b) == []


@pytest.fixture(scope="module")
def film(tmp_path_factory):
    return comparer.lancer(tmp_path_factory.mktemp("film"), **_film())


#: Défaut de ``lanceur_ecart.py`` → scénario où il se voit, parties touchées, un des écarts.
DEFAUTS = {
    "champ": ("film", {"formulaire"}, "formulaire.envois[0].champs.mediainfo"),
    "lecture_sans_cle": ("film", {"formulaire"}, "formulaire.lectures[0]"),
    "torrent_public": ("film", {"torrent"}, "torrent.envoyes[0].info.private"),
    "archive_perdue": ("film", {"torrent"}, f"torrent.archives.GEMINI/{banc.nom_release(A)}.mkv.torrent"),
    "mauvais_dossier": ("film", {"seed"}, "seed.presents[0].savepath"),
    "qbit_gere_le_dossier": ("film", {"seed"}, "seed.demandes[0][1].autoTMM"),
    "qbit_efface_tout": ("film", {"seed"}, "seed.demandes[0][0]"),
    "transmission_en_pause": ("transmission", {"seed"}, "seed.demandes[0][1].paused"),
    "rtorrent_dossier_parent": ("rtorrent_saison", {"seed"}, "seed.presents[0].savepath"),
    "evenement_absent": ("film", {"journal"}, "journal.evenements[2].etape"),
    "journal_sans_date": ("film", {"journal"}, "journal.evenements[0].date"),
    "note_apres_envoi": ("film", {"journal"}, "journal.avant_chaque_envoi[0][1]"),
    "code_de_sortie": ("film", {"resultat"}, "resultat.code"),
    "fichier_perdu": ("watcher", {"resultat"}, f"resultat.arrivee.{banc.nom_release(A)}.mkv"),
    # Le second est refusé par le tracker (nom pris) : plusieurs parties changent
    "double_envoi": ("film", None, "formulaire.envois[1]"),
}


@pytest.mark.parametrize("defaut", list(DEFAUTS))
def test_un_ecart_expres_est_vu_dans_sa_partie(tmp_path, film, defaut):
    nom, parties, attendu = DEFAUTS[defaut]
    scenario = _film() if nom == "film" else SCENARIOS[nom]
    juste = film if nom == "film" else comparer.lancer(tmp_path / "juste", **scenario)
    fausse = comparer.lancer(tmp_path / "fausse", MOTEUR_FAUSSE, variables={"BANC_ECART": defaut}, **scenario)
    lignes = comparer.ecarts(comparer.relever(juste), comparer.relever(fausse))
    assert any(ligne.startswith(f"{attendu} : ") for ligne in lignes), lignes
    assert parties is None or comparer.parties_en_ecart(lignes) == parties, lignes


def test_attente_a_quelques_secondes_pres():
    def journal(valeur):
        return {"journal": {"evenements": [{"attendre": valeur}]}}

    assert comparer.ecarts(journal(900), journal(899)) == []
    for autre in (0, 60, None, "900"):
        assert comparer.ecarts(journal(900), journal(autre))


def test_le_releve_parle_bien_de_ce_qui_est_parti(film):
    """Un relevé vide serait toujours « sans écart »."""
    releve = comparer.relever(film)
    nom = banc.nom_release(A)
    assert releve["formulaire"]["envois"][0]["champs"]["name"] == nom
    assert releve["formulaire"]["comptes"] == [banc.CLE_API]
    assert releve["torrent"]["envoyes"][0]["info"]["length"] == len(A) * 8192
    assert releve["torrent"]["envoyes"][0]["announce"] == "<tracker>/announce/pid_bidon"
    assert releve["seed"]["ajouts"] == [f"tracker:{nom}"]
    assert releve["seed"]["presents"][0]["savepath"] == "<base>/medias"
    assert [e["etape"] for e in releve["journal"]["evenements"]] == ["preparee", "envoi", "en_ligne", "fin"]
    assert releve["journal"]["avant_chaque_envoi"] == [["preparee", "envoi"]]
    assert releve["formulaire"]["lectures"] == [f"accueil : {banc.CLE_API}", f"torrent : {banc.CLE_API}"]
    assert releve["resultat"]["code"] == 0 and len(releve["resultat"]["medias"]) == 2


@pytest.mark.parametrize("nom", ["cle_refusee", "journal_impossible", "injoignable",
                                 "transmission_injoignable", "rtorrent_injoignable"])
def test_rien_ne_part(tmp_path, nom):
    releve = comparer.relever(comparer.lancer(tmp_path, **SCENARIOS[nom]))
    assert releve["formulaire"]["envois"] == releve["formulaire"]["comptes"] == []
    assert releve["seed"]["ajouts"] == [] and releve["resultat"]["code"] == 1


@pytest.mark.parametrize("faux_client", [FauxTransmission, FauxRtorrent])
def test_les_autres_clients_recoivent_le_torrent_du_tracker(tmp_path, faux_client):
    releve = comparer.relever(comparer.lancer(tmp_path, **_film(faux_client=faux_client)))
    nom = banc.nom_release(A)
    present, = releve["seed"]["presents"]
    assert (present["empreinte"], present["name"]) == (f"tracker:{nom}", f"{nom}.mkv")
    assert present["savepath"] == "<base>/medias" and releve["resultat"]["code"] == 0


def test_le_torrent_local_ne_passe_pas_pour_celui_du_tracker(film):
    """Les empreintes tirées au hasard sont effacées sans perdre de quel .torrent il s'agit."""
    avant, autre = comparer.relever(film), copy.copy(film)
    autre.qbit = copy.copy(film.qbit)
    release = film.tracker.release(A)
    autre.qbit.torrents = {release["hash_local"]: film.qbit.torrents[release["hash_tracker"]]}
    lignes = comparer.ecarts(avant, comparer.relever(autre))
    assert len(lignes) == 1 and "tracker:" in lignes[0] and "→ 'local:" in lignes[0]


def _feuilles(valeur, chemin=()):
    if isinstance(valeur, (dict, list)) and valeur:
        for cle in (valeur if isinstance(valeur, dict) else range(len(valeur))):
            yield from _feuilles(valeur[cle], (*chemin, cle))
    else:
        yield chemin


def test_chaque_valeur_du_releve_compte(film):
    """Changée ou retirée, n'importe laquelle donne un écart, dans la bonne partie."""
    releve = comparer.relever(film)
    chemins = list(_feuilles(releve))
    assert {c[0] for c in chemins} == set(comparer.PARTIES)
    for chemin in chemins:
        for retirer in (False, True):
            autre = copy.deepcopy(releve)
            parent = autre
            for cle in chemin[:-1]:
                parent = parent[cle]
            if retirer:
                del parent[chemin[-1]]
            else:
                parent[chemin[-1]] = "autre chose"
            assert comparer.parties_en_ecart(comparer.ecarts(releve, autre)) == {chemin[0]}, chemin


def test_ordre_et_genre_des_valeurs():
    assert comparer.ecarts({"journal": [1, 2]}, {"journal": [2, 1]})
    assert comparer.ecarts({"journal": [1]}, {"journal": ["1"]})
    assert comparer.ecarts({"journal": [1]}, {"journal": [True]})
    assert comparer.ecarts({"journal": [None]}, {"journal": []})
