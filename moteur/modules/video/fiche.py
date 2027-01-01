# -*- coding: utf-8 -*-
"""La fiche TMDB. Même recherche et même mémoire que la CLI ; seule la question change."""
from common import config_settings
from common.external_services.imdb import IMDB
from common.external_services.mediaresult import MediaResult
from common.external_services.theMovieDB.core import api
from common.external_services.trailers.api import YtTrailer
from unit3dup.media import Media

NUMERO_MAX = 9_999_999


class Fiche(api.DbOnline):
    """``media_result`` : la fiche. ``demander()`` rend le numéro tapé, 0 pour s'en passer."""

    def __init__(self, media: Media, annee: "int | None", demander):
        self._demander = demander       # avant la recherche, que le parent lance aussitôt
        self.cache = {}                 # le parent y écrit même si la mémoire est coupée
        super().__init__(media=media, category=media.category, no_title="", year=annee)

    def manual_search(self) -> MediaResult:
        while True:
            numero = self._demander(self.query)
            if not numero:
                resultat = MediaResult(video_id=0, imdb_id=IMDB().search(query=self.query),
                                       trailer_key=self.youtube_trailer(), keywords_list="not available")
                break
            trouvee = self.search_id(video_id=numero)
            if trouvee:
                bande_annonce = self.trailer(numero)
                resultat = MediaResult(result=trouvee, video_id=numero, imdb_id=0, trailer_key=bande_annonce,
                                       keywords_list=self.keywords(numero) if bande_annonce else "")
                break
        self.print_results(results=resultat)
        return resultat

    def youtube_trailer(self) -> "str | None":
        """Facultative : ni question, ni envoi arrêté, si YouTube ne répond pas."""
        if "no_key" in config_settings.tracker_config.YOUTUBE_KEY:
            return None
        try:
            trouvees = YtTrailer(self.query).get_trailer_link()
            return trouvees[0].items[0].id.videoId if trouvees else None
        except (Exception, SystemExit):
            return None
