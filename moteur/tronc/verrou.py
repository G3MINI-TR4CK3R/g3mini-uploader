# -*- coding: utf-8 -*-
"""Un verrou par release et par job, tenu par le moteur pendant tout son travail.

Le système libère le verrou quand le moteur s'arrête, même tué : un verrou pris prouve
qu'un envoi est peut-être en cours, et on ne relance pas. Il remplace le numéro de
processus comparé à ``/proc``, qui n'existe pas sous Windows.

Le fichier n'est jamais supprimé : un autre pourrait alors verrouiller un fichier du même
nom et croire la place libre. ``dossier`` est donc un dossier à part, hors de toute purge.
Il contient le numéro du processus qui le tient.
"""
import errno
import hashlib
import os
import time
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

_ZONE = 1 << 30  # Windows verrouille des octets : loin du numéro, qui reste lisible


def identite(chemin: str) -> str:
    """La même pour tous les noms d'un même chemin (lien, casse sous Windows)."""
    return os.path.normcase(os.path.realpath(chemin))


def _verrouiller(fd: int, regarder: bool = False) -> bool:
    """Faux si un autre le tient. Autre erreur : ``OSError``, et rien ne doit partir.

    ``regarder`` : deux regards ne se gênent pas (sous Windows, si, un court instant).
    """
    try:
        if fcntl:
            fcntl.flock(fd, (fcntl.LOCK_SH if regarder else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        else:
            os.lseek(fd, _ZONE, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except OSError as exc:
        if exc.errno in (errno.EWOULDBLOCK, errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return False
        raise
    return True


class Verrou:
    def __init__(self, fichier: "str | Path"):
        self.fichier = Path(fichier)
        self._fd = None

    @classmethod
    def de_release(cls, dossier: "str | Path", chemin: str) -> "Verrou":
        empreinte = hashlib.sha256(identite(chemin).encode("utf-8", "surrogatepass")).hexdigest()
        return cls(Path(dossier) / f"release-{empreinte}.verrou")

    @classmethod
    def de_job(cls, dossier: "str | Path", job_id) -> "Verrou":
        empreinte = hashlib.sha256(str(job_id).encode("utf-8", "surrogatepass")).hexdigest()
        return cls(Path(dossier) / f"job-{empreinte}.verrou")

    def prendre(self, attente: float = 1.0) -> bool:
        """Faux si un autre le tient encore après ``attente`` secondes.

        L'attente couvre un simple ``pris()`` fait au même moment par le dashboard.
        """
        if self._fd is not None:
            raise RuntimeError("verrou déjà pris")
        self.fichier.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.fichier, os.O_RDWR | os.O_CREAT, 0o600)
        fin = time.monotonic() + attente
        try:
            while not _verrouiller(fd):
                if time.monotonic() >= fin:
                    os.close(fd)
                    return False
                time.sleep(0.02)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, b"%-20d\n" % os.getpid())  # longueur fixe : rien ne reste de l'ancien
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        self._fd = fd
        return True

    def rendre(self) -> None:
        if self._fd is not None:
            try:  # ce numéro servira peut-être à un autre programme
                os.lseek(self._fd, 0, os.SEEK_SET)
                os.write(self._fd, b"%-20d\n" % 0)
            except OSError:
                pass
            if fcntl is None:
                os.lseek(self._fd, _ZONE, os.SEEK_SET)
                msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
            os.close(self._fd)
            self._fd = None

    def pris(self) -> bool:
        """Quelqu'un le tient en ce moment (ou on ne peut pas le savoir)."""
        try:
            fd = os.open(self.fichier, os.O_RDWR)
        except FileNotFoundError:
            return False
        except OSError:
            return True
        try:
            libre = _verrouiller(fd, regarder=True)
            if libre and self.titulaire():  # moteur tué : son numéro servira peut-être à un autre
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, b"%-20d\n" % 0)
            if libre and fcntl is None:
                os.lseek(fd, _ZONE, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            return not libre
        except OSError:
            return True
        finally:
            os.close(fd)

    def titulaire(self) -> int:
        """Numéro du processus écrit dans le fichier, 0 si illisible. Vrai tant qu'il est pris."""
        try:
            return int(self.fichier.read_bytes()[:20])
        except (OSError, ValueError):
            return 0
