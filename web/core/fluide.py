"""Ne pas figer le serveur pendant une analyse, et respecter le rythme des services.

Sans dépendance vers le reste du projet : tout marche aussi sans eventlet.
"""
import sys
import time
from functools import lru_cache


def disque(fonction, *args):
    """Lit le disque dans un vrai fil quand eventlet tourne.

    ``fonction`` doit être pure : ni verrou du projet, ni SQLite, ni socketio,
    ni journal.
    """
    patcher = sys.modules.get("eventlet.patcher")
    if patcher and patcher.is_monkey_patched("thread"):
        from eventlet import tpool
        return tpool.execute(fonction, *args)
    return fonction(*args)


def souffler() -> None:
    """Rend la main aux autres requêtes entre deux calculs."""
    time.sleep(0)


@lru_cache(maxsize=20_000)
def deviner(nom: str) -> dict:
    """guessit d'un nom, une seule fois (~12 ms). Résultat partagé : ne pas le modifier."""
    from guessit import guessit
    return dict(guessit(nom))


_ESPACE_SEC = 0.7     # ≈ 85 requêtes par minute
_ATTENTE_SEC = 60
_ATTENTE_MAX_SEC = 600
# Attente minimale de chaque 429 de suite sans réussite ; au-delà, on renonce
_PLANCHERS = (0, 10, 30, 60, 120)


class Rythme:
    """Allure des requêtes d'une analyse envers un service (tracker ou TMDB)."""

    def __init__(self, annule=None) -> None:
        self.annule = annule   # threading.Event : « Arrêter »
        self.espace = 0.0      # écart entre deux requêtes, après un premier 429
        self.attente = 0       # pause demandée par le dernier 429, 0 sinon
        self.reussites = 0
        self.echecs = 0
        self._prochaine = 0.0
        self._attentes = 0     # 429 attendus de suite, sans réussite entre eux
        self._reussites_vues = 0

    def arrete(self) -> bool:
        return bool(self.annule and self.annule.is_set())

    def passer(self) -> bool:
        """À appeler avant chaque requête. False : analyse arrêtée, ne pas l'envoyer."""
        if self.espace and not self.arrete():
            maintenant = time.monotonic()
            tour = max(maintenant, self._prochaine)
            self._prochaine = tour + self.espace
            time.sleep(max(0, tour - maintenant))
        return not self.arrete()

    def limiter(self, retry_after=None) -> None:
        """Le service a répondu 429."""
        try:
            attente = int(retry_after)
        except (TypeError, ValueError):
            attente = _ATTENTE_SEC
        self.attente = max(self.attente, min(max(attente, 1), _ATTENTE_MAX_SEC))
        self.espace = _ESPACE_SEC

    def prendre_attente(self) -> "int | None":
        """Pause à faire après un 429, None après trop d'attentes sans réussite."""
        if self.reussites > self._reussites_vues:
            self._reussites_vues, self._attentes = self.reussites, 0
        attente, self.attente = self.attente or _ATTENTE_SEC, 0
        if self._attentes >= len(_PLANCHERS):
            return None
        self._attentes += 1
        return max(attente, _PLANCHERS[self._attentes - 1])
