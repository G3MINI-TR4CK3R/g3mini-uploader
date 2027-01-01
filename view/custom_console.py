# -*- coding: utf-8 -*-
from rich.align import Align
from rich.console import Console
from rich.panel import Panel
from rich.text import Text
from rich.table import Table

from common import config_settings
from common.resultat import ArretUtilisateur, masquer, sans_question

class CustomConsole(Console):
    def __init__(self):
        super().__init__(log_path=False)

    def welcome_message(self):
        title_panel = Panel(
            Text(f"G3MINI Uploader\n{config_settings.console_options.WELCOME_MESSAGE}",
                 style=config_settings.console_options.WELCOME_MESSAGE_COLOR, justify="center"),
            border_style=config_settings.console_options.WELCOME_MESSAGE_BORDER_COLOR,
            title_align="center",
        )
        self.print(title_panel)

    def panel_message(self, message: str):
        title_panel = Panel(
            Text(message, style=config_settings.console_options.PANEL_MESSAGE_COLOR, justify="center"),
            border_style=config_settings.console_options.PANEL_MESSAGE_BORDER_COLOR,
            title_align="center",
            expand=False,
        )
        self.print(title_panel, justify="center")

    def bot_log(self, message: str):
        self.log(masquer(message), style=config_settings.console_options.NORMAL_COLOR)

    def bot_error_log(self, message: str):
        self.log(masquer(message), style=config_settings.console_options.ERROR_COLOR)

    def bot_warning_log(self, message: str):
        self.log(masquer(message), style=config_settings.console_options.QUESTION_MESSAGE_COLOR)

    def bot_input_log(self, message: str):
        self.print(f"{message} ", end="", style=config_settings.console_options.NORMAL_COLOR)

    def bot_question_log(self, message: str):
        self.print(masquer(message), end="", style=config_settings.console_options.QUESTION_MESSAGE_COLOR)

    def bot_counter_log(self, message: str):
        self.print(message, end="\r", style=config_settings.console_options.QUESTION_MESSAGE_COLOR)

    def bot_process_table_log(self, content: list):

        table = Table(
            title="Here is your files list" if content else "There are no files here",
            border_style="bold blue",
            header_style="red blue",
        )

        table.add_column("Torrent Pack", style="dim")
        table.add_column("Media", justify="left", style="bold green")
        table.add_column("Path", justify="left", style="bold green")

        for item in content:
            pack = "Yes" if item.torrent_pack else "No"
            table.add_row(
                pack,
                item.category,
                item.torrent_path,
            )

        self.print(Align.center(table))

    def wait_for_user_confirmation(self, message: str):
        sans_question("confirmation demandée (réglages ou service externe)")
        # Wait for user confirmation in case of validation failure
        try:
            self.bot_error_log(message=message)
            input("> ")
        except KeyboardInterrupt:
            self.bot_error_log("\nOperation cancelled.Please update your config file")
            raise ArretUtilisateur() from None

    def user_input(self,message: str)-> int:
        sans_question("numéro TMDB demandé")
        try:
            while True:
                self.bot_input_log(message=message)
                user_tmdb_id = input()
                if user_tmdb_id.isdigit():
                    user_tmdb_id = int(user_tmdb_id)
                    return user_tmdb_id if user_tmdb_id < 9999999 else 0
        except KeyboardInterrupt:
            self.bot_error_log("\nOperation cancelled. Bye !")
            raise ArretUtilisateur() from None

    def user_input_str(self,message: str)-> str:
        sans_question("identifiant YouTube demandé")
        try:
            while True:
                self.bot_input_log(message=message)
                user_ = input()
                return user_ if user_ else '0'
        except KeyboardInterrupt:
            self.bot_error_log("\nOperation cancelled. Bye !")
            raise ArretUtilisateur() from None
