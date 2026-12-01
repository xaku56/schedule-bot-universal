from __future__ import annotations

import datetime as dt
import re
from typing import Any

from .pdf_parser import PAIR_TIMES_DISPLAY, split_teacher_names
from .replacement_service import (
    Practice,
    Replacement,
    RoomMove,
    _pair_number,
    _replacement_lesson,
    apply_replacements,
)
from .schedule_service import (
    WEEKDAYS_BY_NUMBER,
    ScheduleRepository,
    ScheduleSnapshot,
    week_type_for_date,
)

_ZYBINA_PDF_TYPO = re.compile(r"\bЗыбина\s+О\.\s*Ю\.", re.IGNORECASE)


def correct_teacher_name(value: str) -> str:
    return _ZYBINA_PDF_TYPO.sub("Зыбина О. В.", value)


def format_teacher_name(value: str) -> str:
    return " / ".join(name.strip() for name in correct_teacher_name(value).split("/"))


def teacher_key(value: str) -> str:
    return re.sub(
        r"[\s.,]", "", correct_teacher_name(value).casefold().replace("ё", "е")
    )


def teacher_names(value: str) -> list[str]:
    return [
        correct_teacher_name(name.strip())
        for name in split_teacher_names(value)
        if len(teacher_key(name)) > 1 and name.strip().casefold() != "нет"
    ]


def has_teacher(value: str, teacher: str) -> bool:
    key = teacher_key(teacher)
    return any(teacher_key(name) == key for name in teacher_names(value))


def available_teachers(schedules: ScheduleRepository) -> list[str]:
    names: dict[str, str] = {}
    for group in schedules.cache.get("groups", {}).values():
        for day in group.get("days", {}).values():
            for lessons in day.values():
                for lesson in lessons:
                    for name in teacher_names(str(lesson.get("teacher", ""))):
                        names.setdefault(teacher_key(name), name)
    return sorted(names.values(), key=lambda name: name.casefold())


def schedule_for_teacher(
    schedules: ScheduleRepository | ScheduleSnapshot,
    teacher: str,
    target_date: dt.date,
    numerator_week_start: dt.date,
    replacements_by_group: dict[str, list[Replacement]] | None = None,
) -> dict[str, Any]:
    schedules = schedules.snapshot()
    active: list[dict[str, Any]] = []
    changes: list[dict[str, Any]] = []
    practice_groups: list[str] = []
    for group in schedules.groups():
        base = schedules.schedule_for(group, target_date, numerator_week_start)
        replacements = (replacements_by_group or {}).get(group, [])
        relevant_pairs = {
            int(lesson["pair"])
            for lesson in base["pairs"]
            if has_teacher(str(lesson.get("teacher", "")), teacher)
        }
        if any(isinstance(row, Practice) for row in replacements):
            if relevant_pairs:
                practice_groups.append(group)
            continue
        table_rows = [row for row in replacements if isinstance(row, dict)]
        for replacement in table_rows:
            pair = _pair_number(replacement.get("pair", ""))
            if pair is not None and any(
                has_teacher(_replacement_lesson(replacement.get(field, ""))[0], teacher)
                for field in ("from", "to")
            ):
                relevant_pairs.add(pair)
        if not relevant_pairs:
            continue
        # Keep every row of a relevant pair so its real conflicts still surface.
        table_rows = [
            row
            for row in table_rows
            if _pair_number(row.get("pair", "")) in relevant_pairs
        ]
        room_moves = [
            row
            for row in replacements
            if isinstance(row, RoomMove) and row.pair in relevant_pairs
        ]
        final = (
            apply_replacements(base, [*table_rows, *room_moves])
            if table_rows or room_moves
            else base
        )
        final_by_pair = {int(lesson["pair"]): lesson for lesson in final["pairs"]}
        removed_pairs: set[int] = set()
        for lesson in final["pairs"]:
            if (
                has_teacher(str(lesson.get("teacher", "")), teacher)
                and lesson.get("status") != "cancelled"
            ):
                active.append({**lesson, "group": group})
        for lesson in base["pairs"]:
            pair = int(lesson["pair"])
            if not has_teacher(str(lesson.get("teacher", "")), teacher):
                continue
            updated = final_by_pair.get(pair)
            if (
                updated
                and has_teacher(str(updated.get("teacher", "")), teacher)
                and updated.get("status") != "cancelled"
            ):
                continue
            if updated and updated.get("status") in {"cancelled", "replaced"}:
                changes.append(
                    {
                        **lesson,
                        "group": group,
                        "status": "cancelled"
                        if updated["status"] == "cancelled"
                        else "removed",
                    }
                )
                removed_pairs.add(pair)
        for replacement in table_rows:
            pair = _pair_number(replacement.get("pair", ""))
            if pair is None or pair in removed_pairs:
                continue
            old_teacher, old_subject = _replacement_lesson(replacement.get("from", ""))
            new_teacher, _ = _replacement_lesson(replacement.get("to", ""))
            if has_teacher(old_teacher, teacher) and not has_teacher(
                new_teacher, teacher
            ):
                changes.append(
                    {
                        "pair": pair,
                        "time": PAIR_TIMES_DISPLAY[pair],
                        "group": group,
                        "subject": old_subject,
                        "room": "",
                        "status": "cancelled"
                        if replacement["to"].strip().casefold() == "нет"
                        else "removed",
                    }
                )

    active.sort(key=lambda lesson: (int(lesson["pair"]), str(lesson["group"])))
    changes.sort(key=lambda lesson: (int(lesson["pair"]), str(lesson["group"])))
    return {
        "teacher": correct_teacher_name(teacher),
        "date": target_date.isoformat(),
        "weekday": WEEKDAYS_BY_NUMBER[target_date.weekday()],
        "week_type": week_type_for_date(target_date, numerator_week_start),
        "pairs": active,
        "changes": changes,
        "practice_groups": practice_groups,
    }
