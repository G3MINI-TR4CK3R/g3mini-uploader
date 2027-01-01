"""Au démarrage : retire au groupe et aux autres l'accès aux fichiers à secrets."""
import glob
import logging
import os
import stat
from pathlib import Path

_log = logging.getLogger("core.droits")


def restreindre(chemin: Path) -> None:
    """Enlève les droits du groupe et des autres, sans en ajouter. Ne lève jamais."""
    try:
        infos = os.stat(chemin)
        mode = stat.S_IMODE(infos.st_mode)
        if stat.S_ISREG(infos.st_mode) and mode & 0o077:
            os.chmod(chemin, mode & ~0o077)
    except FileNotFoundError:
        pass
    except OSError as exc:  # système de fichiers sans droits, autre compte
        _log.warning("Droits de %s non restreints : %s", chemin, exc)


def _avec_copies(chemin: Path) -> set[Path]:
    """Le fichier, ses sauvegardes et ses temporaires, côté lien et côté cible."""
    trouves = {chemin}
    try:
        for base in {chemin, chemin.resolve()}:
            nom = glob.escape(base.name)
            for motif in (f"{nom}.corrupt.*.bak", f"{nom}.bak.*", f"{nom}.tmp", f"{nom}.*.tmp"):
                trouves.update(base.parent.glob(motif))
    except (OSError, RuntimeError) as exc:  # RuntimeError : liens en boucle
        _log.warning("Copies de %s non cherchées : %s", chemin, exc)
    return trouves


def corriger_droits() -> None:
    from core import conf, db, rss

    for fichier in (conf.WEB_CONFIG_JSON, conf.UNIT3DBOT_JSON, conf.WEB_DIR / ".secret_key",
                    rss.RSS_FEEDS_JSON, rss.RSS_ITEMS_JSON, db.DB_PATH):
        for chemin in _avec_copies(fichier):
            restreindre(chemin)

    # SQLite pose ses annexes à côté de la cible, pas du lien
    base = os.path.realpath(db.DB_PATH)
    for suffixe in ("-wal", "-shm", "-journal"):
        restreindre(Path(base + suffixe))

    # La seule clé TLS que le dashboard génère ; un lien mène à celle de l'utilisateur
    cle = conf.WEB_DIR / ".ssl" / "key.pem"
    try:
        lien = cle.is_symlink()
    except OSError as exc:  # dossier fermé au compte du dashboard
        _log.warning("Droits de %s non restreints : %s", cle, exc)
        return
    if not lien:
        restreindre(cle)
