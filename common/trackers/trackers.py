# -*- coding: utf-8 -*-

import re
from dataclasses import dataclass
from common.utility import ManageTitles
from . import tracker_list

@dataclass
class TRACKData:
    category: dict[str, int]
    freelech: dict[str, int]
    type_id: dict[str, int]
    resolution: dict[str, int]
    codec: list

    @classmethod
    def load_from_module(cls, tracker_name: str) -> "TRACKData":
        """
        Load tracker data from module
        """
        tracker_data= tracker_list[tracker_name.upper()]

        return cls(
            category=tracker_data.get("CATEGORY"),
            freelech=tracker_data.get("FREELECH"),
            type_id=tracker_data.get("TYPE_ID"),
            resolution=tracker_data.get("RESOLUTION"),
            codec=tracker_data.get("CODEC"),
        )

    # Types prioritaires qui doivent l'emporter sur les sources (bluray, bdrip…)
    # même si celles-ci apparaissent avant dans le nom de fichier.
    _PRIORITY_TYPES = frozenset({
        "remux", "bdremux", "full-disc", "vh", "untouched", "bd-untouched", "vu",
    })

    # Type d'une vidéo d'après ses tags : le premier groupe présent l'emporte
    _VIDEO_TYPES = (
        ("full-disc", {"bdmv"}), ("remux", {"remux", "bdremux", "untouched"}), ("dvdrip", {"dvdrip"}),
        ("tvrip", {"tvrip", "hdtvrip"}), ("vhsrip", {"vhsrip"}), ("dvd", {"dvd", "dvd5", "dvd9"}),
        ("webrip", {"webrip"}), ("hdtv", {"hdtv"}), ("web", {"web", "webdl", "web-dlmux"}),
        ("bluray", {"bluray", "bdrip", "brrip", "hdrip", "mhd", "hdlight", "4klight", "35mm"}),
    )

    # Mots qui ne sont jamais ceux d'un titre
    _SURE_WORD = re.compile(
        r"\d{3,4}[pi]|4k|multi|vff|vfq|vf2|vfb|vof|voq|vob|vostfr|subfrench|truefrench|bluray|bdrip|brrip|bdmv"
        r"|webrip|webdl|hdtv|hdtvrip|hdrip|dvdrip|dvd5|dvd9|tvrip|vhsrip|remux|hdlight|4klight")
    # Sources qui peuvent aussi être un mot du titre : lues seulement devant l'audio ou le codec
    _WEAK_SOURCE = re.compile(r"web|dvd|35mm")
    _AUDIO_OR_CODEC = re.compile(
        r"[hx]26[456]|[hx]|hevc|avc|av1|vc1|xvid|divx|mpeg\d?|(?:e?ac3|aac|ddp?|dts|truehd|flac|opus|lpcm|pcm)\d*")

    # Un nom ne porte qu'un support ; HDLight, 4KLight, mHD et HDRip n'en désignent pas un
    _SUPPORTS = {"BluRay": {"bluray", "bdrip", "brrip", "bdmv"}, "WEB": {"web", "webdl", "web-dlmux", "webrip"},
                 "TV": {"hdtv", "tvrip", "hdtvrip"}, "DVD": {"dvd", "dvd5", "dvd9", "dvdrip"}, "VHS": {"vhsrip"}}

    def video_supports(self, name: str) -> list[str]:
        """Supports écrits dans les tags du nom ; plus d'un, le nom se contredit."""
        tags = set(self._tag_words(name))
        return [support for support, words in self._SUPPORTS.items() if tags & words]

    def _tag_words(self, name: str) -> list[str]:
        """Mots placés après l'année ou SxxEyy, sans la team ni le titre."""
        name = re.sub(r"-(?!(?:dl|rip|ray)$)[A-Za-z0-9@_]+$", "", name, flags=re.IGNORECASE)  # team
        name = re.sub(r"(web|blu)[ .-](dl|rip|ray)(?![a-z])", r"\1\2", name, flags=re.IGNORECASE)
        words = ManageTitles.clean(name).replace("-", " ").lower().split()

        anchor = max((i for i, w in enumerate(words)
                      if i and re.fullmatch(r"(?:19|20)\d\d|s\d{1,2}(?:e\d{1,4})*|integrale", w)), default=0)
        if anchor == len(words) - 1:
            anchor = 0
        start = anchor + 1
        # Sans année, le titre (du film ou de l'épisode) peut suivre : partir du premier tag sûr
        if not anchor or not words[anchor].isdigit():
            start = next((i for i in range(start, len(words)) if self._SURE_WORD.fullmatch(words[i])),
                         next((i for i in range(len(words) - 2, start - 1, -1)
                               if self._WEAK_SOURCE.fullmatch(words[i])
                               and self._AUDIO_OR_CODEC.fullmatch(words[i + 1])), len(words)))
        return words[start:]

    def video_type(self, name: str) -> int | None:
        """Type lu après l'année ou SxxEyy, jamais dans le titre ; None s'il est introuvable."""
        words = self._tag_words(name)
        tags = set(words)
        # Un disque : « BluRay.ISO », « BluRay.FULL » ou « FULL.DISC », jamais un encodage ni un remux
        full = re.search(r"\b(?:bluray full(?! (?:hd|screen|version|uncut))|full disc)\b", " ".join(words))
        if "bluray" in tags and ("iso" in tags or full and not tags & {"x264", "x265", "remux"}):
            tags.add("bdmv")
        for key, aliases in self._VIDEO_TYPES:
            if tags & aliases:
                return self.type_id[key]
        return None

    def filter_type(self, file_name: str) -> int:

        file_name = ManageTitles.clean(file_name)
        file_name = file_name.replace("-", " ")
        word_list = file_name.lower().strip().split(" ")

        # Passe 1 : types prioritaires (remux, full-disc…)
        for word in word_list:
            if word in self._PRIORITY_TYPES and word in self.type_id:
                return self.type_id[word]

        # Passe 2 : tous les autres types
        for word in word_list:
            if word in self.type_id:
                return self.type_id[word]

        # Passe 3 : fallback codec → encode
        for word in word_list:
            if word in self.codec:
                return self.type_id.get("encode", -1)
        return self.type_id.get("altro", -1)
