# -*- coding: utf-8 -*-
from common.mediainfo_string import MediaInfo


class MediaInfoManager:

    def __init__(self, media_info_output: dict):

        self.languages = 'n/a'

        if media_info_output.get('media_info'):
            self.parser = MediaInfo(media_info=media_info_output['media_info'])
            self.audio = self.parser.get_audio_formats()
            audio_languages = [audio.language.lower() for audio in self.audio if audio.language] if self.audio else []
            self.languages = ','.join(set(audio_languages)) if audio_languages else 'n/a'
