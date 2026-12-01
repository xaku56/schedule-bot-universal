import datetime as dt
import io
import unittest
import zipfile
from xml.sax.saxutils import escape

from app.calendar_service import calendar_events
from app.replacement_service import parse_replacements_all
from app.schedule_calculator import schedule_for_target
from app.schedule_formatter import format_schedule, format_teacher_schedule
from app.schedule_service import ScheduleSnapshot

DAY = dt.date(2026, 12, 1)
WEEK_START = dt.date(2026, 11, 30)
TEACHER = "Иванов И. И."


def docx(rows=(), paragraphs=(), *, signature_table=False):
    def paragraph(value):
        text = escape(value).replace("\t", "</w:t><w:tab/><w:t>")
        text = text.replace("\n", "</w:t><w:br/><w:t>")
        return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"

    table = "".join(
        "<w:tr>"
        + "".join(f"<w:tc>{paragraph(cell)}</w:tc>" for cell in row)
        + "</w:tr>"
        for row in rows
    )
    footer = "".join(map(paragraph, paragraphs))
    if signature_table:
        footer += f"<w:tbl><w:tr><w:tc>{paragraph('Подпись')}</w:tc></w:tr></w:tbl>"
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:tbl>{table}</w:tbl>{footer}</w:body></w:document>",
        )
    return content.getvalue()


def schedule_for_document(target_type, name, document):
    def group(*pairs):
        return {
            "course": 3,
            "days": {
                "вторник": {
                    "числитель": [
                        {
                            "pair": number,
                            "teacher": TEACHER,
                            "subject": "Чертёж",
                            "room": room,
                        }
                        for number, room in pairs
                    ]
                }
            },
        }

    snapshot = ScheduleSnapshot(
        {
            "groups": {
                "32 дк": group((1, "106"), (5, "107")),
                "33 ск": group((6, "408 каб.")),
                "31 с": group((5, "408")),
                "32 иск": group(),
            }
        }
    )
    return schedule_for_target(
        snapshot, target_type, name, DAY, WEEK_START, parse_replacements_all(document)
    )


class DocumentTests(unittest.TestCase):
    def test_group_practice_replaces_whole_day_and_keeps_subgroups(self):
        document = docx(
            rows=[("VI", "32дк", "нет", "Петров П. П. (История)", "408")],
            paragraphs=[
                "УП 32дк  1 подгруппа (I,II,III),2 подгруппа (II,III,IV) в 106 каб.",
                "Зам. директора по учебной работе",
            ],
        )

        schedule = schedule_for_document("group", "32 дк", document)
        message = format_schedule(schedule)

        self.assertIn("Учебная практика · каб. 106", message)
        self.assertIn("1-я подгруппа — I–III пары", message)
        self.assertIn("2-я подгруппа — II–IV пары", message)
        self.assertNotIn("Пар нет", message)
        self.assertNotIn("Чертёж", message)
        self.assertNotIn("История", message)
        self.assertNotIn(TEACHER, message)

    def test_teacher_sees_one_practice_note_for_affected_groups(self):
        document = docx(
            paragraphs=[
                "УП 32дк 1 подгруппа (I,II,III),2 подгруппа (II,III,IV) в 106 каб.",
                "УП 31с (I,II,III) в 408 каб.",
                "УП 32 иск (IV,V,VI) в 506а каб.",
            ]
        )

        schedule = schedule_for_document("teacher", TEACHER, document)
        message = format_teacher_schedule(schedule)

        self.assertEqual([lesson["group"] for lesson in schedule["pairs"]], ["33 ск"])
        self.assertEqual(schedule["changes"], [])
        self.assertEqual(message.count("Учебная практика у групп"), 1)
        self.assertTrue(message.endswith("Учебная практика у групп: 31С, 32ДК"))

    def test_room_move_updates_an_existing_lesson_for_group_and_teacher(self):
        document = docx(
            paragraphs=[
                "VI 33ск из 408 каб. 405 каб.",
                "V 31с из 408каб. в 405 каб.",
                "VII 31с из 408каб. в 999 каб.",
            ],
        )

        for group, pair in [("33 ск", 6), ("31 с", 5)]:
            with self.subTest(group=group):
                schedule = schedule_for_document("group", group, document)
                self.assertEqual(
                    [
                        (row["pair"], row["subject"], row["teacher"], row["room"])
                        for row in schedule["pairs"]
                    ],
                    [(pair, "Чертёж", TEACHER, "405")],
                )
        teacher = schedule_for_document("teacher", TEACHER, document)
        self.assertEqual(
            [
                (row["group"], row["room"])
                for row in teacher["pairs"]
                if row["pair"] >= 5
            ],
            [("31 с", "405"), ("32 дк", "107"), ("33 ск", "405")],
        )

    def test_room_move_uses_final_lesson_and_does_not_restore_cancellation(self):
        document = docx(
            rows=[
                ("V", "31с", f"{TEACHER} (Чертёж)", "Петров П. П. (История)", "408"),
                ("VI", "33ск", f"{TEACHER} (Чертёж)", "нет", "-"),
            ],
            paragraphs=[
                "V 31с из 408 каб. в 405 каб.",
                "VI 33ск из 408 каб. в 405 каб.",
            ],
        )

        moved = schedule_for_document("group", "31 с", document)["pairs"][0]
        self.assertEqual((moved["subject"], moved["room"]), ("История", "405"))
        cancelled = schedule_for_document("group", "33 ск", document)["pairs"][0]
        self.assertEqual(
            (cancelled["status"], cancelled["room"]), ("cancelled", "408 каб.")
        )
        teacher = schedule_for_document("teacher", "Петров П. П.", document)
        self.assertEqual(
            [(row["pair"], row["room"]) for row in teacher["pairs"]], [(5, "405")]
        )

    def test_calendar_keeps_both_practice_subgroups_at_the_same_time(self):
        document = docx(
            paragraphs=[
                "УП 32дк 1 подгруппа (I,II,III),2 подгруппа (II,III,IV) в 106 каб."
            ]
        )

        schedule = schedule_for_document("group", "32 дк", document)
        events = calendar_events("group", "32 дк", schedule, dt.timezone.utc)
        second_pair = [event for event in events if event["summary"].startswith("2. ")]

        self.assertEqual(len(events), 6)
        self.assertEqual(len({event["uid"] for event in events}), 6)
        self.assertEqual(
            [event["summary"] for event in second_pair],
            [
                "2. Учебная практика · 1-я подгруппа",
                "2. Учебная практика · 2-я подгруппа",
            ],
        )
        self.assertEqual({event["location"] for event in events}, {"106"})
        self.assertTrue(
            all("Преподаватель" not in event["description"] for event in events)
        )

    def test_single_practice_uses_group_code_with_whitespace_and_room_suffix(self):
        document = docx(paragraphs=["УП 32 иск (IV,V,VI) в 506а каб."])

        schedule = schedule_for_document("group", "32 иск", document)
        message = format_schedule(schedule)

        self.assertIn("Учебная практика · каб. 506а", message)
        self.assertIn("IV–VI пары", message)
        self.assertNotIn("подгруппа", message)

    def test_signature_table_does_not_hide_practice_after_replacement_table(self):
        document = docx(
            rows=[("I", "32дк", "нет", f"{TEACHER} (История)", "408")],
            paragraphs=["УП 32дк (IV,V,VI) в 106 каб."],
            signature_table=True,
        )

        schedule = schedule_for_document("group", "32 дк", document)
        self.assertIn("Учебная практика · каб. 106", format_schedule(schedule))

    def test_footer_accepts_word_tabs_and_line_breaks(self):
        document = docx(
            paragraphs=["V\t31с из 408каб. в 405 каб.\nУП 32дк (IV,V,VI) в 106 каб."],
        )

        lesson = schedule_for_document("group", "31 с", document)["pairs"][0]
        self.assertEqual(lesson["room"], "405")
        practice = schedule_for_document("group", "32 дк", document)
        self.assertIn("Учебная практика · каб. 106", format_schedule(practice))

    def test_conflicting_practice_rooms_are_reported(self):
        document = docx(
            paragraphs=[
                "УП 32дк (I,II) в 106 каб.",
                "УП 32дк (II,III) в 206 каб.",
            ],
        )

        with self.assertRaisesRegex(ValueError, "кабинеты.*32 дк.*пара 2"):
            schedule_for_document("group", "32 дк", document)
