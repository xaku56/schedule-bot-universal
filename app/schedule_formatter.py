from __future__ import annotations

import datetime as dt
import html
from typing import Any

from .pdf_parser import PAIR_TIMES_DISPLAY
from .replacement_service import PRACTICE_SUBJECT, ROMAN_PAIRS
from .teacher_schedule import format_teacher_name

WEEKDAY_ACCUSATIVE = {
    "понедельник": "понедельник",
    "вторник": "вторник",
    "среда": "среду",
    "четверг": "четверг",
    "пятница": "пятницу",
    "суббота": "субботу",
    "воскресенье": "воскресенье",
}
MONTHS = [
    "",
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
]
_ROMAN_LABELS = {number: label for label, number in ROMAN_PAIRS.items()}


def _lesson_detail(lesson: dict[str, Any]) -> str:
    subject = html.escape(str(lesson.get("subject") or lesson.get("raw") or ""))
    teacher = html.escape(format_teacher_name(str(lesson.get("teacher", ""))))
    room = html.escape(str(lesson.get("room", "")))
    status = str(lesson.get("status", ""))
    detail = subject
    if teacher:
        detail += f" ({teacher})"
    if room and room != "-":
        detail += f" — {room}"
    if status in {"replaced", "replacement_only"}:
        detail += " / <b>ЗАМЕНА</b>"
    elif status == "cancelled":
        detail += " / <b>ОТМЕНА</b>"
    if lesson.get("parse_warning"):
        detail += " / ⚠️ <i>проверьте исходный PDF</i>"
    return detail


def _practice_lines(lessons: list[dict[str, Any]]) -> list[str]:
    pairs_by_slot: dict[tuple[str, str], set[int]] = {}
    for lesson in lessons:
        slot = (lesson["subgroup"], lesson["room"])
        pairs_by_slot.setdefault(slot, set()).add(lesson["pair"])

    rooms = {room for _, room in pairs_by_slot}
    shared_room = rooms.pop() if len(rooms) == 1 else ""
    heading = PRACTICE_SUBJECT
    if shared_room:
        heading += f" · каб. {html.escape(shared_room)}"
    lines = ["", f"<b>{heading}</b>"]
    for (subgroup, room), pairs in sorted(
        pairs_by_slot.items(), key=lambda item: int(item[0][0] or 0)
    ):
        numbers = sorted(pairs)
        labels = [_ROMAN_LABELS[number] for number in numbers]
        if len(labels) > 1 and numbers[-1] - numbers[0] + 1 == len(labels):
            labels = [f"{labels[0]}–{labels[-1]}"]
        line = ", ".join(labels) + (" пара" if len(pairs) == 1 else " пары")
        if subgroup:
            line = f"{subgroup}-я подгруппа — {line}"
        if not shared_room:
            line += f" · каб. {html.escape(room)}"
        lines.append(line)
    return lines


def format_schedule(schedule: dict[str, Any], note: str | None = None) -> str:
    target_date = dt.date.fromisoformat(schedule["date"])
    weekday = WEEKDAY_ACCUSATIVE.get(schedule["weekday"], schedule["weekday"])
    lines = [
        f"<b>Расписание на {html.escape(weekday)} {target_date.day} {MONTHS[target_date.month]}</b>",
        f"Группа: <b>{html.escape(str(schedule['group']).upper())}</b> · {html.escape(schedule['week_type'])}",
    ]
    lessons = schedule["pairs"]
    if not lessons:
        lines.extend(["", "Пар нет"])
    elif lessons[0].get("status") == "practice":
        lines.extend(_practice_lines(lessons))
    else:
        for lesson in lessons:
            pair = int(lesson["pair"])
            lines.extend(
                [
                    "",
                    f"<b>{pair}) {PAIR_TIMES_DISPLAY[pair]}</b>",
                    _lesson_detail(lesson),
                ]
            )
    if note:
        lines.extend(["", html.escape(note)])
    return "\n".join(lines)


def format_weekday_schedule(
    group: str,
    weekday: str,
    numerator_pairs: list[dict[str, Any]],
    denominator_pairs: list[dict[str, Any]],
) -> str:
    numerator = {int(lesson["pair"]): lesson for lesson in numerator_pairs}
    denominator = {int(lesson["pair"]): lesson for lesson in denominator_pairs}
    pair_numbers = sorted(numerator.keys() | denominator.keys())
    lines = [
        f"<b>{html.escape(weekday.capitalize())}</b>",
        f"Группа: <b>{html.escape(group.upper())}</b>",
    ]
    if not pair_numbers:
        lines.extend(["", "Пар нет"])
    for pair in pair_numbers:
        numerator_detail = _lesson_detail(numerator[pair]) if pair in numerator else "—"
        denominator_detail = (
            _lesson_detail(denominator[pair]) if pair in denominator else "—"
        )
        lines.extend(["", f"<b>{pair}) {PAIR_TIMES_DISPLAY[pair]}</b>"])
        if numerator_detail == denominator_detail:
            lines.append(numerator_detail)
        else:
            lines.extend([f"Ч: {numerator_detail}", f"З: {denominator_detail}"])
    return "\n".join(lines)


def _teacher_detail(lesson: dict[str, Any]) -> str:
    group = html.escape(str(lesson["group"]).upper())
    subject = html.escape(str(lesson.get("subject") or lesson.get("raw") or ""))
    room = html.escape(str(lesson.get("room", "")))
    detail = f"{group} — {subject}"
    if room and room != "-":
        detail += f" — {room}"
    if lesson.get("status") in {"replaced", "replacement_only"}:
        detail += " / <b>ЗАМЕНА</b>"
    if lesson.get("parse_warning"):
        detail += " / ⚠️ <i>проверьте исходный PDF</i>"
    return detail


def format_teacher_schedule(schedule: dict[str, Any], note: str | None = None) -> str:
    target_date = dt.date.fromisoformat(schedule["date"])
    weekday = WEEKDAY_ACCUSATIVE.get(schedule["weekday"], schedule["weekday"])
    lines = [
        f"<b>Расписание на {html.escape(weekday)} {target_date.day} {MONTHS[target_date.month]}</b>",
        f"Преподаватель: <b>{html.escape(format_teacher_name(schedule['teacher']))}</b> · {html.escape(schedule['week_type'])}",
    ]
    if not schedule["pairs"]:
        lines.extend(["", "Пар нет"])
    for lesson in schedule["pairs"]:
        pair = int(lesson["pair"])
        lines.extend(
            ["", f"<b>{pair}) {PAIR_TIMES_DISPLAY[pair]}</b>", _teacher_detail(lesson)]
        )
    if schedule["changes"]:
        lines.extend(["", "<b>Снятые и отменённые пары</b>"])
        for lesson in schedule["changes"]:
            pair = int(lesson["pair"])
            status = (
                "ОТМЕНА" if lesson["status"] == "cancelled" else "ЗАМЕНА ПРЕПОДАВАТЕЛЯ"
            )
            lines.append(f"{pair}) {_teacher_detail(lesson)} / <b>{status}</b>")
    if schedule.get("practice_groups"):
        groups = ", ".join(
            html.escape(group.replace(" ", "").upper())
            for group in schedule["practice_groups"]
        )
        lines.extend(["", f"Учебная практика у групп: {groups}"])
    if note:
        lines.extend(["", html.escape(note)])
    return "\n".join(lines)


def format_teacher_weekday_schedule(
    teacher: str,
    weekday: str,
    numerator_pairs: list[dict[str, Any]],
    denominator_pairs: list[dict[str, Any]],
) -> str:
    def by_pair(lessons: list[dict[str, Any]]) -> dict[int, list[str]]:
        result: dict[int, list[str]] = {}
        for lesson in lessons:
            result.setdefault(int(lesson["pair"]), []).append(_teacher_detail(lesson))
        return result

    numerator = by_pair(numerator_pairs)
    denominator = by_pair(denominator_pairs)
    lines = [
        f"<b>{html.escape(weekday.capitalize())}</b>",
        f"Преподаватель: <b>{html.escape(format_teacher_name(teacher))}</b>",
    ]
    pair_numbers = sorted(numerator.keys() | denominator.keys())
    if not pair_numbers:
        lines.extend(["", "Пар нет"])
    for pair in pair_numbers:
        first = "; ".join(numerator.get(pair, [])) or "—"
        second = "; ".join(denominator.get(pair, [])) or "—"
        lines.extend(["", f"<b>{pair}) {PAIR_TIMES_DISPLAY[pair]}</b>"])
        if first == second:
            lines.append(first)
        else:
            lines.extend([f"Ч: {first}", f"З: {second}"])
    return "\n".join(lines)
