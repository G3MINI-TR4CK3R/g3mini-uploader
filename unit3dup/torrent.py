# -*- coding: utf-8 -*-
import requests

from unit3dup import pvtTracker


class Torrent:
    """Lectures du tracker dont le dashboard et le contrôle des doublons ont besoin."""

    def __init__(self, tracker_name: str):
        self.perPage = 100
        self.tracker = pvtTracker.Unit3d(tracker_name=tracker_name)

    def search(self, keyword: str) -> requests:
        # The user does not always include the '-' (hyphen) in the title
        keyword = keyword.replace("-", " ")
        return self.tracker.get_name(name=keyword, perPage=self.perPage)

    def get_by_uploader(self, username: str) -> requests:
        return self.tracker.get_uploader(uploader=username, perPage=self.perPage)
