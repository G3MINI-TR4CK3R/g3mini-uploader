# -*- coding: utf-8 -*-
"""Banc de comparaison : le moteur actuel contre lui-même, contre le tronc du nouveau moteur,
contre le nouveau moteur entier, et contre un moteur faussé exprès."""
import copy
import json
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
AVEC_LE_TRONC = Path(__file__).with_name("lanceur_tronc.py")
NOUVEAU_MOTEUR = Path(__file__).with_name("lanceur_moteur.py")
MOTEUR_FAUSSE = Path(__file__).with_name("lanceur_ecart.py")


def _contenu(cas, **plus):
    return {**{c: v for c, v in cas.items() if c != "envois"}, **plus}


def _film(**plus):
    return dict(reperes=(A,), option="-u", **plus)


_QUEUE = "1080p.WEB.H264-BANC"


def _nomme(source, choisi="", *, confirme="", film=False, auto=False, origine="", **plus):
    """Un fichier au nom donné. ``choisi`` : nom saisi ; ``confirme`` : noms vus par l'utilisateur."""
    def preparer(medias, _config):
        (medias / f"{source}.{_QUEUE}.mkv").write_bytes(b"d" * 40000)
        (medias / f"{source}.{_QUEUE}.nfo").write_text("nfo", encoding="utf-8")

    variables = {"U3D_CUSTOM_RELEASE_NAME": choisi and f"{choisi}.{_QUEUE}",
                 "U3D_NOMS_CONFIRMES": confirme and json.dumps([f"{confirme}.{_QUEUE}"]),
                 "U3D_TMDB_ORIGIN": origine, "U3D_AUTO": "1" if auto else "", "BANC_FILM": "1" if film else ""}
    return dict(option="-u", preparer=preparer, cible=f"{source}.{_QUEUE}.mkv",
                variables={c: v for c, v in variables.items() if v}, **plus)


def _rien(source, *choix, **plus):
    return _nomme(source, *choix, envoi_attendu=False, **plus)


_CONFIRMER = dict(options=("-confirm",))

#: Noms à confirmer : ce qui part, et ce qui reste sur place.
NOMS = {
    "doublage": _rien("Delta.2020.FRENCH"),
    "doublage_choisi": _rien("Delta.2020.FRENCH", "Delta.2020.VFF"),
    "doublage_autre_nom_confirme": _rien("Delta.2020.FRENCH", confirme="Autre"),
    "doublage_confirme": _nomme("Delta.2020.FRENCH", confirme="Delta.2020.VFF"),
    "doublage_auto": _rien("Delta.2020.FRENCH", auto=True),
    "oeuvre_francaise": _nomme("Delta.2020.FRENCH", origine="FR"),
    "oeuvre_canadienne": _nomme("Delta.2020.VFQ", origine="CA"),
    "confirmer_oui": _nomme("Delta.2020.FRENCH", saisie="o\n", **_CONFIRMER),
    "confirmer_non": _rien("Delta.2020.FRENCH", saisie="n\n", **_CONFIRMER),
    "confirmer_sans_reponse": _rien("Delta.2020.VFF", **_CONFIRMER),
    "confirmer_sans_doute": _nomme("Delta.2020.VFF", saisie="o\n", **_CONFIRMER),
    "film_ou_episode": _rien("Naruto.28.VOSTFR", film=True),
    "film_confirme": _nomme("Room.237.VFF", "Room.237.VFF", confirme="Room.237.VFF", film=True),
    "film_confirme_sans_fiche": _rien("Naruto.28.VOSTFR", "Naruto.28.VOSTFR", confirme="Naruto.28.VOSTFR"),
    "film_avec_son_annee": _nomme("Room.237.VFF", "Room.237.2012.VFF", confirme="Room.237.2012.VFF"),
    "a_la_main": _rien("Show.S01E01-S01E02.VFF"),
    "a_la_main_confirmer": _rien("Show.S01E01E02.VFF", saisie="o\n", **_CONFIRMER),
    "episode_choisi": _nomme("Naruto.EP05.VOSTFR", "Naruto.S01E05.VOSTFR"),
    "saison_choisie": _nomme("Show.S01-S03.VFF", "Show.S01.VFF", confirme="Show.S01.VFF"),
    "pack_choisi": _nomme("Show.S02.VFF", "Show.S02.COMPLETE.VFF"),
    "special": _nomme("Show.S00E03.VFF"),
    "deux_supports": _rien("Delta.2020.VFF.BluRay"),
    "sans_support": _rien("Delta.2020.VFF", "Delta.2020.VFF.sans"),
}


def _doublon(*, auto=False, confirmes="", numero="", envoi=True, deja=(A,), skip="false", **plus):
    variables = {"U3D_DOUBLONS_CONFIRMES": confirmes, "U3D_AUTO": "1" if auto else "", "U3D_TMDB_ID": numero}
    return _film(deja=deja, preferences={"DUPLICATE_ON": "true", "SKIP_DUPLICATE": skip}, envoi_attendu=envoi,
                 variables={c: v for c, v in variables.items() if v}, **plus)


#: Une release déjà en ligne (numéro 1) : question, réponse, ou déjà acceptée dans le tableau.
DOUBLONS = {
    "continuer": _doublon(saisie="c\n"), "ignorer": _doublon(saisie="s\n", envoi=False),
    "sans_reponse": _doublon(envoi=False), "auto": _doublon(auto=True, envoi=False),
    "confirme": _doublon(confirmes="1"), "confirme_auto": _doublon(confirmes="1", auto=True),
    "autre_confirme": _doublon(confirmes="7,12", saisie="s\n", envoi=False),
    "confirme_ignores": _doublon(confirmes="1", skip="true"),
    "aucun": _doublon(deja=()),
    # Autre titre en ligne : la même œuvre seulement si le numéro TMDB le dit
    "autre_titre": _doublon(deja=(f"{A}.Autre.Titre",)),
    "autre_titre_meme_numero": _doublon(deja=(f"{A}.Autre.Titre",), numero="1", envoi=False, skip="true"),
}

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
    **{f"nom_{nom}": scenario for nom, scenario in NOMS.items()},
    **{f"doublon_{nom}": scenario for nom, scenario in DOUBLONS.items()},
    "transmission_injoignable": _film(faux_client=TransmissionInjoignable, envoi_attendu=False),
    "rtorrent_injoignable": _film(faux_client=RtorrentInjoignable, envoi_attendu=False),
}


#: Option de la ligne de commande que le dashboard ne donne jamais : non reprise.
SANS_TRONC = {"noseed"}
#: Ce que le nouveau moteur ne fait pas, ou pas encore.
SANS_MODULE = {
    **dict.fromkeys(("noseed", "noup", "contenu_multi_tracker"), "option jamais donnée par le dashboard"),
    **dict.fromkeys(("igdb_quitter", "igdb_hors_ligne"), "jeux : pas de module"),
    **dict.fromkeys(("watcher", "watcher_erreur"), "dossier surveillé : pas encore branché"),
}
#: Entrée fermée sans réponse : ignorée, et non en erreur. Rien ne part des deux côtés.
SANS_REPONSE = {"nom_confirmer_sans_reponse", "doublon_sans_reponse"}
#: Étapes du journal que le moteur actuel n'écrit pas.
EN_PLUS = ("progres", "question")


@pytest.mark.parametrize("nom", list(SCENARIOS))
def test_aucun_ecart(tmp_path, nom):
    """Avec lui-même (le banc est stable), avec le tronc du nouveau moteur, puis avec celui-ci entier."""
    def lancer(cote, *moteur):
        return comparer.lancer(tmp_path / cote, *moteur, **SCENARIOS[nom])

    actuel, second = (comparer.relever(lancer(cote)) for cote in ("premier", "second"))
    assert comparer.ecarts(actuel, second) == []
    if nom not in SANS_TRONC:
        assert comparer.ecarts(actuel, comparer.relever(lancer("tronc", AVEC_LE_TRONC))) == []
    if nom not in SANS_MODULE:
        lignes = comparer.ecarts(actuel, comparer.relever(lancer("nouveau", NOUVEAU_MOTEUR), EN_PLUS))
        if nom in SANS_REPONSE:
            assert actuel["formulaire"]["envois"] == []
            assert [ligne.split(" : ")[0] for ligne in lignes] == [
                "journal.evenements[1].resultat", "journal.evenements[1].detail", "resultat.code"]
        else:
            assert lignes == []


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
