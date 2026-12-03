from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.announcement_service import (
    Announcement,
    AnnouncementRepository,
    parse_announcement,
)
from app.autopost import AutopostService
from app.bot import Bot
from app.replacement_service import ReplacementRepository
from app.schedule_service import ScheduleRepository
from app.storage import Storage
from app.telegram_api import TelegramAPIError
from tests.test_calendar import config

SAMPLE_HTML = """
<div class="gw-breaking-news">
    <div class="gw-breaking-news__wrapper gw-breaking-news__wrapper_alert">
        <a href="javascript:void(0);" class="gw-breaking-news__link" data-micromodal-trigger="gw-breaking-news--7">
            День открытых дверей
            <span class="gw-icon"><svg><use xlink:href="#arrow"></use></svg></span>
        </a>
    </div>
</div>
<div class="gw-modal js-gw-modal" id="gw-breaking-news--7" aria-hidden="true">
    <div class="gw-modal__overlay">
        <div class="gw-modal__content">
            <div class="gw-modal__header">
                <h3 class="gw-modal__title">День открытых дверей</h3>
            </div>
            <div class="gw-modal__body">
                <div class="gw-last-child-mb0">
                    <p>Приглашаем абитуриентов и родителей 15 мая в 11:00.</p>
                    <p>Подробности на <a href="/abiturientam">странице приёмной комиссии</a>.</p>
                </div>
            </div>
        </div>
    </div>
</div>
"""

IGNORED_HTML = """
<div class="gw-breaking-news">
    <a href="javascript:void(0);" class="gw-breaking-news__link" data-micromodal-trigger="gw-breaking-news--5">
        Знаток расписания
    </a>
</div>
<div class="gw-modal" id="gw-breaking-news--5">
    <div class="gw-modal__header"><h3 class="gw-modal__title">Знаток расписания</h3></div>
    <div class="gw-modal__body"><p>С 1 декабря работает бот расписания.</p></div>
</div>
"""


class FakeAnnouncements(AnnouncementRepository):
    def __init__(self, announcement: Announcement | None = None) -> None:
        super().__init__(url="https://sask64.gosuslugi.ru/")
        self.current = announcement

    def fetch(self) -> Announcement | None:
        return self.current


class RecordingSender:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.failures: dict[int, TelegramAPIError] = {}

    def send_message(
        self,
        chat_id: int,
        text: str,
        thread_id: int | None = None,
        reply_markup: dict | None = None,
        *,
        priority: int = 0,
    ) -> dict:
        if chat_id in self.failures:
            raise self.failures[chat_id]
        message = {
            "chat_id": chat_id,
            "text": text,
            "thread_id": thread_id,
            "reply_markup": reply_markup,
            "priority": priority,
            "message_id": len(self.messages) + 1,
        }
        self.messages.append(message)
        return message

    def edit_message(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        reply_markup: dict | None = None,
    ) -> None:
        self.messages.append(
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "text": text,
                "reply_markup": reply_markup,
            }
        )


class AnnouncementTests(unittest.TestCase):
    def test_parse_modal_announcement_and_links(self) -> None:
        parsed = parse_announcement(SAMPLE_HTML)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.title, "День открытых дверей")
        self.assertIn(
            "Приглашаем абитуриентов и родителей 15 мая в 11:00.", parsed.body
        )
        self.assertIn(
            "странице приёмной комиссии (https://sask64.gosuslugi.ru/abiturientam)",
            parsed.body,
        )
        self.assertEqual(parsed.url, "")

    def test_parse_ignores_default_znatok_banner(self) -> None:
        self.assertIsNone(parse_announcement(IGNORED_HTML))
        unfiltered = parse_announcement(IGNORED_HTML, ignored_titles=())
        self.assertIsNotNone(unfiltered)
        assert unfiltered is not None
        self.assertEqual(unfiltered.title, "Знаток расписания")

    def test_autopost_announcements_sends_once_and_updates_on_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config(tmp)
            storage = Storage(Path(tmp))
            storage.set_binding(100, None, "group", "11 ис")
            storage.set_autopost(100, None, True)
            storage.set_binding(-200, 5, "group", "12 ис")
            storage.set_autopost(-200, 5, True)
            storage.set_binding(300, None, "group", "13 ис")  # autopost disabled

            sender = RecordingSender()
            repo = FakeAnnouncements(
                Announcement("День открытых дверей", "Приходите 15 мая в 11:00.")
            )
            service = AutopostService(
                cfg,
                storage,
                ScheduleRepository(storage, cfg.schedule_url),
                ReplacementRepository(cfg.replacements_url),
                sender,  # type: ignore[arg-type]
                lambda: None,
                announcements=repo,
            )

            service.run_announcements()
            self.assertEqual(len(sender.messages), 2)
            self.assertEqual(sender.messages[0]["chat_id"], 100)
            self.assertIsNone(sender.messages[0]["thread_id"])
            self.assertIn("<b>День открытых дверей</b>", sender.messages[0]["text"])
            self.assertIn("Приходите 15 мая в 11:00.", sender.messages[0]["text"])
            self.assertEqual(sender.messages[1]["chat_id"], -200)
            self.assertEqual(sender.messages[1]["thread_id"], 5)
            self.assertEqual(storage.get_announcement(), repo.current)

            # Same announcement -> no duplicate messages
            service.run_announcements()
            self.assertEqual(len(sender.messages), 2)

            # Updated announcement -> sends again
            repo.current = Announcement("День открытых дверей", "Новое время: 12:00.")
            service.run_announcements()
            self.assertEqual(len(sender.messages), 4)
            self.assertIn("Новое время: 12:00.", sender.messages[2]["text"])

            # Cleared announcement -> removed from storage
            repo.current = None
            service.run_announcements()
            self.assertIsNone(storage.get_announcement())

    def test_autopost_announcements_disables_after_repeated_delivery_error(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config(tmp)
            storage = Storage(Path(tmp))
            storage.set_binding(100, None, "group", "11 ис")
            storage.set_autopost(100, None, True)
            sender = RecordingSender()
            sender.failures[100] = TelegramAPIError(
                "sendMessage", 403, "Forbidden: bot was blocked by the user"
            )
            repo = FakeAnnouncements(Announcement("Важно", "Текст объявления"))
            service = AutopostService(
                cfg,
                storage,
                ScheduleRepository(storage, cfg.schedule_url),
                ReplacementRepository(cfg.replacements_url),
                sender,  # type: ignore[arg-type]
                lambda: None,
                announcements=repo,
            )

            for _ in range(3):
                service.run_announcements()

            binding = storage.get_binding(100, None)
            self.assertIsNotNone(binding)
            assert binding is not None
            self.assertEqual(binding["autopost"], 0)

    def test_menu_includes_active_announcement_full_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bot = Bot(config(tmp))
            self.addCleanup(bot.close)
            sender = RecordingSender()
            bot.handlers.sender = sender  # type: ignore[assignment]
            bot.storage.set_binding(100, None, "group", "11 ис")
            bot.storage.set_announcement(
                Announcement(
                    "День открытых дверей",
                    "Полный текст объявления для студентов и абитуриентов.",
                )
            )

            bot.handlers.menu.open(
                {
                    "chat": {"id": 100},
                    "from": {"id": 100, "is_bot": False},
                }
            )
            self.assertEqual(len(sender.messages), 1)
            menu_text = sender.messages[0]["text"]
            self.assertIn("<b>Главное меню</b>", menu_text)
            self.assertIn("📢 <b>День открытых дверей</b>", menu_text)
            self.assertIn(
                "Полный текст объявления для студентов и абитуриентов.",
                menu_text,
            )


if __name__ == "__main__":
    unittest.main()
