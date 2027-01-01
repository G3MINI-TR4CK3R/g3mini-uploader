# -*- coding: utf-8 -*-
"""Tronc du nouveau moteur : demande, journal, questions, verrou, lancement et arrêt."""
import errno
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB.parent)]

from moteur.tronc import journal as journaux, processus, verrou as verrous  # noqa: E402
from moteur.tronc.demande import Demande, DemandeInvalide  # noqa: E402
from moteur.tronc.journal import EnvoiInterdit, Journal  # noqa: E402
from moteur.tronc.questions import Questions, SansReponse, reponse  # noqa: E402
from moteur.tronc.verrou import Verrou  # noqa: E402

FACTICE = Path(__file__).with_name("moteur_factice.py")
CHEMIN = os.path.abspath("/films/Été.2020.mkv")


def test_importer_le_tronc_ne_lit_pas_la_configuration(tmp_path):
    code = (f"import sys; sys.path.insert(0, {str(WEB.parent)!r})\n"
            "import moteur.tronc.demande, moteur.tronc.journal, moteur.tronc.questions\n"
            "import moteur.tronc.processus\n"
            "assert not {'common', 'unit3dup'} & set(sys.modules)")
    env = {**os.environ, "UNIT3DUP_CONFIG_ROOT": str(tmp_path / "config"), "HOME": str(tmp_path)}
    subprocess.run([sys.executable, "-c", code], env=env, cwd=tmp_path, check=True, timeout=30)
    assert list(tmp_path.iterdir()) == []


# ── Demande ──────────────────────────────────────────────────────────────────

def _demande(tmp_path, **plus):
    return Demande(**{"chemin": CHEMIN, "journal": str(tmp_path / "j.jsonl"), **plus})


def test_demande_aller_retour(tmp_path):
    demande = _demande(tmp_path, nom="Été.2020", noms={"S01": "Série.S01"}, noms_confirmes=["Été.2020"],
                       tmdb_id=12, tmdb_genre="tv", tmdb_origine="fr", doublons_confirmes=["7"],
                       dossiers_source=["/films"], auto=True, run=2)
    demande.ecrire(tmp_path / "d.json")
    assert Demande.lire(tmp_path / "d.json") == demande
    assert [f.name for f in tmp_path.iterdir()] == ["d.json"]
    if os.name != "nt":
        assert (tmp_path / "d.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("champs", [
    {"auto": "false"}, {"auto": 1}, {"tmdb_id": "12"}, {"tmdb_id": True}, {"tmdb_id": -1},
    {"noms_confirmes": "Nom"}, {"noms_confirmes": [1]}, {"doublons_confirmes": [7]}, {"noms": {"a": 1}},
    {"chemin": ""}, {"chemin": "films/a.mkv"}, {"journal": "j"}, {"tmdb_genre": "film"}, {"categorie": "film"},
    {"auto": True, "confirmer": True},
])
def test_demande_douteuse_refusee(tmp_path, champs):
    with pytest.raises(DemandeInvalide):
        _demande(tmp_path, **champs)


@pytest.mark.parametrize("change", [
    lambda d: d.pop("version"), lambda d: d.update(version=2), lambda d: d.pop("chemin"),
    lambda d: d.update(inconnu=1), lambda d: d.update(auto=None),
])
def test_demande_d_une_autre_version_refusee(tmp_path, change):
    fichier = tmp_path / "d.json"
    _demande(tmp_path).ecrire(fichier)
    donnees = json.loads(fichier.read_text())
    change(donnees)
    fichier.write_text(json.dumps(donnees))
    with pytest.raises(DemandeInvalide):
        Demande.lire(fichier)


@pytest.mark.parametrize("contenu", [b"", b'{"version": 1, "che', b"[]", b"\xff"])
def test_demande_illisible(tmp_path, contenu):
    (tmp_path / "d.json").write_bytes(contenu)
    with pytest.raises(DemandeInvalide):
        Demande.lire(tmp_path / "d.json")


# ── Journal ──────────────────────────────────────────────────────────────────

@pytest.fixture
def journal(tmp_path):
    return Journal(tmp_path / "j.jsonl", run=1)


@pytest.fixture
def lire(tmp_path, monkeypatch):
    """Le journal, relu par le dashboard d'aujourd'hui."""
    pytest.importorskip("flask")
    from core import conf, resultats

    monkeypatch.setattr(conf, "RESULTATS_DIR", tmp_path)

    def _lire():
        resultats.chemin("job").write_bytes((tmp_path / "j.jsonl").read_bytes())
        return resultats.lire("job")

    return _lire


def test_le_dashboard_lit_le_journal_sans_changement(journal, lire):
    release = journal.release("Été", CHEMIN, display_name="Été (2020)", tmdb_id=3)
    Questions(journal, io.StringIO(reponse(1, "oui"))).poser(release, "doublage", ["oui", "non"])
    release.envoi("Ete.2020", "GEMINI", archive="/a/x.torrent")
    assert lire()[0]["outcome"] == "incertain"      # arrêté là, l'envoi a pu partir
    release.en_ligne("12", nom_enregistre="Ete.2020.X", corrections=["x"])
    assert lire()[0]["outcome"] == "pas_en_seed"
    release.fin("en_seed")
    lue, = lire()
    assert (lue["outcome"], lue["tracker_id"], lue["tmdb_id"], lue["path"], lue["envoi"], lue["run"]) == (
        "en_seed", "12", 3, CHEMIN, True, 1)
    assert lue["nom_enregistre"] == "Ete.2020.X" and lue["display_name"] == "Été (2020)"
    assert lue["fiche"]["nom_envoye"] == "Ete.2020" and lue["fiche"]["archive"] == os.path.abspath("/a/x.torrent")


def test_memes_evenements_que_le_moteur_actuel(tmp_path):
    """Champ par champ, sur un vrai envoi contre le faux tracker."""
    sys.path.insert(0, str(Path(__file__).parent))
    import comparer_moteurs as comparer
    import faux_services as banc

    run = comparer.lancer(tmp_path / "cli", reperes=("Alpha",), option="-u")
    actuels = [json.loads(ligne) for ligne in (run.base / comparer.JOURNAL).read_text().splitlines()]
    neuf = Journal(tmp_path / "j.jsonl")
    depart, parti = actuels[0], actuels[1]
    release = neuf.release(depart["nom"], depart["chemin"], display_name=depart["display_name"],
                           tmdb_id=depart["tmdb_id"])
    release.tmdb_id = parti["tmdb_id"]  # trouvé entre les deux
    release.envoi(parti["nom_envoye"], parti["tracker"], archive=parti["archive"])
    release.en_ligne(actuels[2]["tracker_id"])
    release.fin("en_seed", actuels[3]["detail"])
    assert [{**e, "date": ""} for e in neuf.evenements()] == [{**e, "date": ""} for e in actuels]
    assert banc.nom_release("Alpha") == parti["nom_envoye"]


def test_rien_ne_part_si_l_envoi_ne_peut_pas_etre_note(tmp_path):
    release = Journal(tmp_path / "absent" / "j.jsonl").release("A", CHEMIN)
    with pytest.raises(EnvoiInterdit):
        release.envoi("A", "GEMINI")
    assert release.envoi_parti is False


def test_jamais_deux_envois_dans_le_meme_journal(tmp_path, journal):
    release = journal.release("A", CHEMIN)
    release.envoi("A", "GEMINI")
    with pytest.raises(EnvoiInterdit):
        release.envoi("A", "GEMINI")
    # Moteur tué, relancé deux fois : le second refus n'efface pas le premier envoi
    for _ in range(2):
        relance = Journal(journal.fichier, run=1).release("A", CHEMIN)
        with pytest.raises(EnvoiInterdit):
            relance.envoi("A", "GEMINI")
        relance.fin("erreur", "déjà envoyée")
    assert len([e for e in journal.evenements() if e["etape"] == "envoi"]) == 1


def test_un_envoi_dont_rien_n_est_parti_peut_etre_refait(journal):
    release = journal.release("A", CHEMIN)
    release.envoi("A", "GEMINI")
    release.fin("erreur", "connexion refusée", rien_parti=True)
    suivante = journal.release("A", CHEMIN)
    suivante.envoi("A", "GEMINI")
    with pytest.raises(EnvoiInterdit):
        release.envoi("A", "GEMINI")      # celle-ci a déjà rendu son résultat


def test_ligne_tronquee(journal):
    journal.fichier.write_bytes(b'{"etape": "envoi", "che')
    journal.release("A", CHEMIN)
    octets = journal.fichier.read_bytes()
    assert octets.count(b"\n") == 2 and [e["etape"] for e in journal.evenements()] == ["preparee"]


def test_journal_illisible_rien_ne_part(journal, monkeypatch):
    release = journal.release("A", CHEMIN)
    monkeypatch.setattr(journaux.Path, "read_bytes", lambda _: (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(EnvoiInterdit):
        release.envoi("A", "GEMINI")


def test_une_lecture_ratee_au_lancement_n_efface_pas_l_envoi(journal, monkeypatch):
    """Son numéro repris, « rien n'est parti » aurait effacé l'envoi du premier lancement."""
    journal.release("A", CHEMIN).envoi("A", "GEMINI")
    avant = journal.fichier.read_bytes()
    with monkeypatch.context() as m:
        m.setattr(journaux.Path, "read_bytes", lambda _: (_ for _ in ()).throw(PermissionError()))
        with pytest.raises(EnvoiInterdit):
            Journal(journal.fichier, run=1).release("A", CHEMIN)
    assert journal.fichier.read_bytes() == avant and journal.partie(CHEMIN)


@pytest.mark.parametrize("resultat", ["incertain", "en_seed", "pas_en_seed"])
def test_un_envoi_possible_ne_peut_pas_etre_dit_non_parti(journal, resultat):
    release = journal.release("A", CHEMIN)
    release.envoi("A", "GEMINI")
    with pytest.raises(ValueError):
        release.fin(resultat, rien_parti=True)
    assert journal.partie(CHEMIN)


def test_acceptee_par_le_tracker_jamais_dite_non_partie(journal):
    release = journal.release("A", CHEMIN)
    release.envoi("A", "GEMINI")
    release.en_ligne("12")
    with pytest.raises(ValueError):
        release.fin("refuse", rien_parti=True)
    assert journal.partie(CHEMIN)


def test_meme_release_par_un_lien_un_seul_envoi(journal, tmp_path):
    (tmp_path / "vrai").mkdir()
    (tmp_path / "lien").symlink_to(tmp_path / "vrai")
    journal.release("A", str(tmp_path / "lien" / "a.mkv")).envoi("A", "GEMINI")
    with pytest.raises(EnvoiInterdit):
        journal.release("A", str(tmp_path / "vrai" / "a.mkv")).envoi("A", "GEMINI")
    journal.release("B", str(tmp_path / "vrai" / "b.mkv")).envoi("B", "GEMINI")


def test_journal_supprime_apres_l_envoi(journal):
    release = journal.release("A", CHEMIN)
    release.envoi("A", "GEMINI")
    journal.fichier.unlink()
    with pytest.raises(EnvoiInterdit):
        release.envoi("A", "GEMINI")


def test_ni_cle_ni_lien_dans_le_journal(journal):
    secret = "https://t.invalid/a?api_token=SECRET api_key=SECRET"
    release = journal.release("A", CHEMIN)
    release.envoi("A", secret)
    release.en_ligne("12", corrections=[secret])
    release.fin("erreur", secret, existants=[{"nom": secret, "id": 3}])
    assert journal.evenements()[-1]["existants"][0]["id"] == 3
    texte = journal.fichier.read_text()
    assert "SECRET" not in texte and "https" not in texte


def test_un_seul_resultat_et_connu(journal):
    release = journal.release("A", CHEMIN)
    with pytest.raises(ValueError):
        release.fin("parti")
    release.fin("doublon")
    with pytest.raises(RuntimeError):
        release.fin("en_seed")


# ── Questions ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("recu", [
    "", "oui\n", "null\n", '{"question": 2, "reponse": "oui"}\n', '{"question": 1, "reponse": "peut-être"}\n',
    '{"question": 1, "reponse": true}\n',
])
def test_sans_reponse_claire_pas_d_accord(journal, recu):
    release = journal.release("A", CHEMIN)
    with pytest.raises(SansReponse):
        Questions(journal, io.StringIO(recu)).poser(release, "doublage", ["oui", "non"])
    assert journal.evenements()[-1]["code"] == "doublage"


def test_en_automatique_aucune_question(journal):
    release = journal.release("A", CHEMIN)
    with pytest.raises(SansReponse):
        Questions(journal, io.StringIO(reponse(1, "oui")), auto=True).poser(release, "doublage", ["oui"])
    assert [e["etape"] for e in journal.evenements()] == ["preparee"]


# ── Verrou ───────────────────────────────────────────────────────────────────

class _FauxMsvcrt:
    """Verrous de Windows, par fichier et par position ; refus en ``EACCES`` comme le vrai."""
    LK_NBLCK, LK_UNLCK = 2, 0

    def __init__(self):
        self.pris = {}

    def locking(self, fd, mode, nombre):
        cle = (os.fstat(fd).st_ino, os.lseek(fd, 0, os.SEEK_CUR), nombre)
        if mode == self.LK_UNLCK:
            assert self.pris.pop(cle) == fd
        elif cle in self.pris:
            raise OSError(errno.EACCES, "Permission denied")
        else:
            self.pris[cle] = fd


@pytest.fixture(params=["systeme", "msvcrt"])
def systeme(request, monkeypatch):
    if request.param == "msvcrt":
        monkeypatch.setattr(verrous, "fcntl", None)
        monkeypatch.setattr(verrous, "msvcrt", _FauxMsvcrt(), raising=False)


def test_verrou_un_seul_titulaire(tmp_path, systeme):
    a, b = (Verrou(tmp_path / "x" / "r.verrou") for _ in range(2))
    assert not b.pris()
    assert a.prendre() and b.pris() and not b.prendre(attente=0.05)
    assert b.titulaire() == os.getpid()
    a.rendre()
    assert b.titulaire() == 0
    assert not b.pris() and b.prendre()
    b.rendre()


def test_verrou_de_job(tmp_path):
    un, autre = (Verrou.de_job(tmp_path, j) for j in ("../a", "b"))
    assert un.fichier.parent == tmp_path and un.fichier != autre.fichier
    assert un.prendre() and autre.prendre() and not Verrou.de_job(tmp_path, "../a").prendre(0)
    un.rendre()
    autre.rendre()


def test_verrou_meme_release_par_un_lien(tmp_path):
    (tmp_path / "vrai").mkdir()
    (tmp_path / "lien").symlink_to(tmp_path / "vrai")
    un, autre = (Verrou.de_release(tmp_path, tmp_path / d / "a.mkv").fichier for d in ("vrai", "lien"))
    assert un == autre != Verrou.de_release(tmp_path, tmp_path / "vrai" / "b.mkv").fichier


def test_verrou_impossible_ce_n_est_pas_un_accord(tmp_path, monkeypatch):
    """Disque réseau sans verrou : une erreur, jamais « libre »."""
    def refuser(*args):
        raise OSError(errno.ENOLCK, "No locks available")

    monkeypatch.setattr(verrous, "fcntl", SimpleNamespace(flock=refuser, LOCK_SH=1, LOCK_EX=2, LOCK_NB=4))
    (tmp_path / "r").touch()
    with pytest.raises(OSError):
        Verrou(tmp_path / "r").prendre()
    assert Verrou(tmp_path / "r").pris()


def test_deux_regards_ne_se_genent_pas(tmp_path):
    """Sinon l'un croirait le verrou tenu par le numéro resté d'un moteur tué."""
    import fcntl
    verrou = Verrou(tmp_path / "r")
    verrou.fichier.write_text("4242")
    with open(verrou.fichier) as autre:
        fcntl.flock(autre, fcntl.LOCK_SH)
        assert not verrou.pris()
    assert verrou.titulaire() == 0


# ── Lancement et arrêt d'un vrai processus ───────────────────────────────────

class _Banc:
    def __init__(self, base):
        self.base, self.procs = base, []
        self.release = base / "Été.2020.mkv"
        self.envois = base / "envois.txt"
        self.verrou = Verrou.de_release(base / "verrous", self.release)

    def lancer(self, mode="normal", job="a", **champs):
        demande = self.base / f"{job}.json"
        Demande(chemin=str(self.release), journal=str(self.base / f"{job}.jsonl"), **champs).ecrire(demande)
        proc = processus.lancer([sys.executable, FACTICE, demande, self.base / "verrous", self.envois, mode],
                                cwd=self.base)
        self.procs.append(proc)
        return proc

    def nb_envois(self):
        return len(self.envois.read_text(encoding="utf-8").splitlines()) if self.envois.exists() else 0

    def etapes(self, job="a"):
        return [e["etape"] for e in Journal(self.base / f"{job}.jsonl").evenements()]


@pytest.fixture
def banc(tmp_path):
    b = _Banc(tmp_path)
    yield b
    for proc in b.procs:
        processus.arreter(proc, delai=0.2)
        proc.stdout.close()


def _vivant(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] not in ("Z", "X")
    except OSError:
        return False


def _attendre(condition, delai=5):
    fin = time.monotonic() + delai
    while not condition() and time.monotonic() < fin:
        time.sleep(0.02)
    return condition()


def _bloque(banc, mode="bloque", job="a"):
    proc = banc.lancer(mode, job)
    return proc, int(proc.stdout.readline().split()[1])


def test_moteur_normal(banc):
    proc = banc.lancer()
    assert proc.stdout.read() == "fini : été\n" and proc.wait() == 0
    assert banc.etapes() == ["preparee", "envoi", "en_ligne", "fin"] and not banc.verrou.pris()


def test_deux_lancements_simultanes_un_seul_envoi(banc):
    premier, _ = _bloque(banc)
    second = banc.lancer(job="b")
    assert second.stdout.read() == "déjà en cours\n" and second.wait() == 1
    assert banc.nb_envois() == 1 and banc.etapes("b") == []


def test_moteur_tue_en_plein_envoi_puis_relance(banc):
    proc, enfant = _bloque(banc)
    assert banc.verrou.pris()
    proc.kill()
    proc.wait()
    assert not banc.verrou.pris()           # rendu par le système
    relance = banc.lancer()                 # même job, même journal : il sait que c'est parti
    relance.stdout.read()
    assert relance.wait() == 1 and banc.nb_envois() == 1
    processus.arreter(proc, delai=0.1)
    assert _attendre(lambda: not _vivant(enfant))


@pytest.mark.parametrize("mode", ["bloque", "sourd"])
def test_arret_avec_ses_enfants(banc, mode):
    proc, enfant = _bloque(banc, mode)
    debut = time.monotonic()
    assert processus.arreter(proc, delai=0.4) != 0
    assert time.monotonic() - debut < 5
    assert _attendre(lambda: not _vivant(enfant)) and not banc.verrou.pris()


@pytest.mark.parametrize("mode", ["bloque", "sourd"])
def test_dashboard_redemarre_ancien_moteur_arrete(banc, mode):
    """Le nouveau dashboard n'a que le verrou : il retrouve le moteur et l'arrête."""
    proc, enfant = _bloque(banc, mode)
    threading.Thread(target=proc.wait, daemon=True).start()     # le système recueille un orphelin
    assert processus.arreter_titulaire(Verrou(banc.verrou.fichier), delai=0.5)
    assert proc.wait(timeout=5) != 0 and not banc.verrou.pris()
    assert _attendre(lambda: not _vivant(enfant))


def test_arret_pendant_une_ecriture_qui_ne_finit_pas():
    """Fermer l'entrée attendrait le fil qui écrit, lui-même bloqué par le moteur."""
    proc = processus.lancer([sys.executable, "-c", "import time; print('prêt'); time.sleep(60)"])
    proc.stdout.readline()

    def remplir():
        try:
            proc.stdin.write("x" * 5_000_000)
            proc.stdin.flush()
        except (OSError, ValueError):
            pass
    threading.Thread(target=remplir, daemon=True).start()
    time.sleep(0.3)
    resultat = []
    fil = threading.Thread(target=lambda: resultat.append(processus.arreter(proc, delai=0.5)), daemon=True)
    fil.start()
    fil.join(10)
    proc.kill()
    proc.stdout.close()
    assert resultat and resultat[0] != 0


def test_verrou_libre_personne_n_est_arrete(banc, monkeypatch):
    """Le numéro écrit dans le fichier peut être celui d'un autre programme depuis."""
    banc.lancer().wait()
    monkeypatch.setattr(processus, "_signaler", lambda *a: pytest.fail("signal envoyé"))
    assert processus.arreter_titulaire(banc.verrou)


def test_moteur_impossible_a_arreter(banc, monkeypatch):
    _bloque(banc)
    monkeypatch.setattr(processus, "_signaler", lambda *a: True)
    assert processus.arreter_titulaire(banc.verrou, delai=0.2) is False


def test_jamais_d_attente_sans_fin(monkeypatch):
    """Rien n'y fait : on le dit au lieu d'attendre toujours."""
    class Immortel:
        pid, stdin = 42, io.StringIO()
        poll = kill = staticmethod(lambda: None)

        @staticmethod
        def wait(timeout):
            raise subprocess.TimeoutExpired("moteur", timeout)

    monkeypatch.setattr(processus, "WINDOWS", True)
    monkeypatch.setattr(processus.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError()))
    assert processus.arreter(Immortel(), delai=0.05) is None


def test_numero_redonne_a_un_autre_programme():
    autre = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE, start_new_session=True)
    try:
        assert not processus._enfants_vivants(autre.pid)
    finally:
        autre.communicate(b"\n", timeout=10)


def test_question_repondue_puis_envoi(banc):
    proc = banc.lancer("question")
    assert _attendre(lambda: "question" in banc.etapes())
    proc.stdin.write(reponse(1, "oui"))
    proc.stdin.flush()
    assert proc.wait(timeout=10) == 0 and banc.nb_envois() == 1


def test_question_dashboard_parti_rien_n_est_envoye(banc):
    proc = banc.lancer("question")
    proc.stdin.close()
    assert proc.wait(timeout=10) == 4 and banc.nb_envois() == 0


def test_windows_arret_par_taskkill(monkeypatch):
    lances = []
    monkeypatch.setattr(processus, "WINDOWS", True)
    monkeypatch.setattr(processus.subprocess, "run", lambda cmd, **k: lances.append(cmd))
    assert processus._signaler(42, force=False) and lances == []
    assert processus._signaler(42, force=True)
    assert lances == [["taskkill", "/PID", "42", "/T", "/F"]]
