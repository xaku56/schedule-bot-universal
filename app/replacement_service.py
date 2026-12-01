from __future__ import annotations

import copy
import datetime as dt
import io
import logging
import re
import threading
import zipfile
from collections import OrderedDict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from defusedxml import ElementTree as ET

from .pdf_parser import PAIR_TIMES_DISPLAY, normalize_group, split_teacher_names
from .yandex_disk import download_public_file, file_fingerprint, list_public_files

W_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
_WORD_TAG = f"{{{W_NS['w']}}}"
ROMAN_PAIRS = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7}
PRACTICE_SUBJECT = "Учебная практика"
MAX_DOCX_ENTRIES = 2048
MAX_DOCX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_DOCUMENT_XML_BYTES = 20 * 1024 * 1024
logger = logging.getLogger(__name__)

_GROUP = r"\d{2}\s*[а-яё]+"
_ROOM = r"\d{1,4}(?:\s*[а-яёa-z])?"
_PRACTICE_LINE = re.compile(
    rf"УП\s+(?P<group>{_GROUP})\s*(?P<slots>.+?)\s+в\s*(?P<room>{_ROOM})"
    r"(?:\s*каб\.?)?",
    re.IGNORECASE,
)
_PRACTICE_SLOT = re.compile(
    r"(?:(?P<subgroup>[1-9]\d?)\s*подгруппа\s*)?\((?P<pairs>[^()]+)\)",
    re.IGNORECASE,
)
_ROOM_MOVE_LINE = re.compile(
    rf"(?P<pair>[IVX]+|[1-7])\s+(?P<group>{_GROUP})\s+из\s+"
    rf"{_ROOM}(?:\s*каб\.?)?\s+(?:в\s+)?(?P<room>{_ROOM})(?:\s*каб\.?)?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Practice:
    pairs: tuple[int, ...]
    room: str
    subgroup: str = ""


@dataclass(frozen=True)
class RoomMove:
    pair: int
    room: str


Replacement = dict[str, str] | Practice | RoomMove


def _node_text(node: ET.Element) -> str:
    paragraphs = node.findall(".//w:p", W_NS) or [node]
    return " ".join(
        "".join(item.text or "" for item in paragraph.findall(".//w:t", W_NS)).strip()
        for paragraph in paragraphs
    ).strip()


def _footer_lines(
    root: ET.Element, replacement_tables: set[ET.Element]
) -> Iterator[str]:
    body = root.find("w:body", W_NS)
    if body is None:
        return
    children = list(body)
    last_table = max(
        (index for index, node in enumerate(children) if node in replacement_tables),
        default=-1,
    )
    text_tag = f"{_WORD_TAG}t"
    separators = {
        f"{_WORD_TAG}br": "\n",
        f"{_WORD_TAG}cr": "\n",
        f"{_WORD_TAG}tab": " ",
    }
    for node in children[last_table + 1 :]:
        if node.tag == f"{_WORD_TAG}p":
            text = "".join(
                (token.text or "")
                if token.tag == text_tag
                else separators.get(token.tag, "")
                for token in node.iter()
            )
            yield from (line.strip() for line in text.splitlines())


def _docx_root(content: bytes) -> ET.Element:
    with zipfile.ZipFile(io.BytesIO(content), "r") as archive:
        entries = archive.infolist()
        if len(entries) > MAX_DOCX_ENTRIES:
            raise ValueError("DOCX contains too many archive entries")
        if sum(entry.file_size for entry in entries) > MAX_DOCX_UNCOMPRESSED_BYTES:
            raise ValueError("DOCX is too large after decompression")
        try:
            document = archive.getinfo("word/document.xml")
        except KeyError:
            raise ValueError("DOCX does not contain word/document.xml") from None
        if document.file_size > MAX_DOCUMENT_XML_BYTES:
            raise ValueError("DOCX document.xml is too large")
        xml_content = archive.read(document)
    upper_xml = xml_content.upper()
    if b"<!DOCTYPE" in upper_xml or b"<!ENTITY" in upper_xml:
        raise ValueError("DOCX contains forbidden XML declarations")
    return ET.fromstring(xml_content)


def parse_replacements_all(content: bytes) -> dict[str, list[Replacement]]:
    root = _docx_root(content)
    result: dict[str, list[Replacement]] = {}
    replacement_tables: set[ET.Element] = set()
    for table in root.findall(".//w:tbl", W_NS):
        for row in table.findall("./w:tr", W_NS):
            cells = [_node_text(cell) for cell in row.findall("./w:tc", W_NS)]
            if len(cells) < 5:
                continue
            pair, group, old_value, new_value, room = [
                value.strip() for value in cells[:5]
            ]
            normalized_group = normalize_group(group)
            if not re.match(r"^\d{2}\s*[а-яё]", normalized_group, flags=re.IGNORECASE):
                continue
            replacement_tables.add(table)
            result.setdefault(normalized_group, []).append(
                {
                    "pair": pair,
                    "group": group,
                    "from": old_value,
                    "to": new_value,
                    "room": room,
                }
            )
    for line in _footer_lines(root, replacement_tables):
        if match := _PRACTICE_LINE.fullmatch(line):
            group = normalize_group(match["group"])
            practice = _parse_practice_slots(
                match["slots"], _room_number(match["room"])
            )
            if practice:
                result.setdefault(group, []).extend(practice)
        elif match := _ROOM_MOVE_LINE.fullmatch(line):
            pair = _pair_number(match["pair"])
            if pair is not None:
                group = normalize_group(match["group"])
                result.setdefault(group, []).append(
                    RoomMove(pair, _room_number(match["room"]))
                )
    return result


def _room_number(value: str) -> str:
    return "".join(value.lower().split())


def _parse_practice_slots(value: str, room: str) -> list[Practice]:
    practice = []
    for slot in re.split(r"(?<=\))\s*[,;]\s*", value):
        match = _PRACTICE_SLOT.fullmatch(slot.strip())
        if match is None:
            return []
        pairs = set()
        for token in re.split(r"[,;]", match["pairs"]):
            token = token.strip()
            pair = (
                _pair_number(token) if re.fullmatch(r"[IVXivx]+|[1-7]", token) else None
            )
            if pair is None:
                return []
            pairs.add(pair)
        practice.append(Practice(tuple(sorted(pairs)), room, match["subgroup"] or ""))
    return practice


def _pair_number(value: str) -> int | None:
    compact = re.sub(r"[^IVX0-9]", "", value.upper())
    if compact.isdigit():
        number = int(compact)
        return number if 1 <= number <= 7 else None
    return ROMAN_PAIRS.get(compact)


def _replacement_lesson(value: str) -> tuple[str, str]:
    text = re.sub(r"\s+", " ", value).strip()
    match = re.match(r"^(.*?)\s*\((.+)\)\s*$", text)
    if not match:
        return "", text
    return "/".join(split_teacher_names(match.group(1))), match.group(2).strip()


class ReplacementConflictError(ValueError):
    """Keep ambiguous source rows available instead of choosing one silently."""

    def __init__(self, group: str, pair: int, rows: list[dict[str, str]]):
        self.rows = copy.deepcopy(rows)
        super().__init__(
            f"В файле замен несколько разных записей для группы {group}, пары {pair}. "
            "Проверьте исходный DOCX: однозначно применить замены нельзя."
        )


def _replacements_by_pair(
    replacements: list[dict[str, str]], group: str
) -> dict[int, dict[str, str]]:
    by_pair: dict[int, dict[str, str]] = {}
    for item in replacements:
        pair = _pair_number(item.get("pair", ""))
        if pair is None:
            continue
        previous = by_pair.get(pair)
        if previous is not None and any(
            previous.get(field, "").strip() != item.get(field, "").strip()
            for field in ("from", "to", "room")
        ):
            rows = [
                row for row in replacements if _pair_number(row.get("pair", "")) == pair
            ]
            raise ReplacementConflictError(group, pair, rows)
        by_pair.setdefault(pair, item)
    return by_pair


def apply_replacements(
    schedule: dict[str, Any], replacements: Sequence[Replacement]
) -> dict[str, Any]:
    result = copy.deepcopy(schedule)
    group = str(schedule.get("group", "?"))
    result["replacements_count"] = len(replacements)
    if replacements:
        result["source"] = "pdf+docx"

    practice: dict[tuple[int, str], str] = {}
    for row in replacements:
        if not isinstance(row, Practice):
            continue
        for pair in row.pairs:
            if practice.setdefault((pair, row.subgroup), row.room) != row.room:
                raise ValueError(
                    f"В файле замен указаны разные кабинеты для УП "
                    f"(группа {group}, пара {pair})."
                )
    if practice:
        result["footer_changed"] = True
        result["pairs"] = [
            {
                "pair": pair,
                "time": PAIR_TIMES_DISPLAY[pair],
                "teacher": "",
                "subject": PRACTICE_SUBJECT,
                "room": room,
                "status": "practice",
                "subgroup": subgroup,
            }
            for (pair, subgroup), room in sorted(practice.items())
        ]
        return result

    table_rows = [row for row in replacements if isinstance(row, dict)]
    by_pair = _replacements_by_pair(table_rows, group)
    found: set[int] = set()
    for lesson in result["pairs"]:
        pair = int(lesson["pair"])
        replacement = by_pair.get(pair)
        if not replacement:
            continue
        found.add(pair)
        new_value = replacement["to"].strip()
        lesson["replacement"] = replacement
        if new_value.casefold() == "нет":
            lesson["status"] = "cancelled"
            continue
        teacher, subject = _replacement_lesson(new_value)
        lesson.update(
            {
                "teacher": teacher,
                "subject": subject,
                "room": replacement["room"]
                if replacement["room"] != "-"
                else lesson.get("room", ""),
                "raw": new_value,
                "status": "replaced",
            }
        )
        lesson.pop("parse_warning", None)
    for pair, replacement in by_pair.items():
        if pair in found or replacement["to"].strip().casefold() == "нет":
            continue
        teacher, subject = _replacement_lesson(replacement["to"])
        result["pairs"].append(
            {
                "pair": pair,
                "time": PAIR_TIMES_DISPLAY[pair],
                "teacher": teacher,
                "subject": subject,
                "room": replacement["room"],
                "raw": replacement["to"],
                "status": "replacement_only",
                "replacement": replacement,
            }
        )
    rooms = {row.pair: row.room for row in replacements if isinstance(row, RoomMove)}
    for lesson in result["pairs"]:
        pair = int(lesson["pair"])
        if (
            pair in rooms
            and lesson.get("status") != "cancelled"
            and lesson.get("room") != rooms[pair]
        ):
            lesson["room"] = rooms[pair]
            result["footer_changed"] = True
    result["pairs"].sort(key=lambda item: int(item["pair"]))
    return result


class ReplacementRepository:
    def __init__(self, public_url: str, cache_size: int = 16):
        self.public_url = public_url
        self._files: list[dict[str, Any]] = []
        self._listed_at: dt.datetime | None = None
        self._documents: OrderedDict[str, bytes] = OrderedDict()
        self._parsed_documents: OrderedDict[str, dict[str, list[Replacement]]] = (
            OrderedDict()
        )
        self._cache_size = max(cache_size, 1)
        # ponytail: one lock prevents duplicate downloads; split by file if latency grows.
        self._lock = threading.RLock()

    def _remember(self, cache: OrderedDict[str, Any], key: str, value: Any) -> Any:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > self._cache_size:
            cache.popitem(last=False)
        return value

    def refresh_files(self, max_age_seconds: int = 60) -> list[dict[str, Any]]:
        with self._lock:
            now = dt.datetime.now(dt.timezone.utc)
            if (
                self._listed_at
                and (now - self._listed_at).total_seconds() < max_age_seconds
            ):
                return list(self._files)
            self._files = list_public_files(self.public_url)
            self._listed_at = now
            return list(self._files)

    def find_for_date(self, target_date: dt.date) -> dict[str, Any] | None:
        date_pattern = re.compile(
            rf"(?<!\d)(?:{target_date.day}|{target_date.day:02d})"
            rf"\.(?:{target_date.month}|{target_date.month:02d})"
            rf"\.{target_date.year:04d}(?!\d)"
        )
        matches = [
            item
            for item in self.refresh_files()
            if date_pattern.search(str(item.get("name", "")))
            and str(item.get("name", "")).casefold().endswith(".docx")
        ]
        return max(
            matches, key=lambda item: str(item.get("modified", "")), default=None
        )

    def document(self, item: dict[str, Any]) -> bytes:
        fingerprint = file_fingerprint(item)
        with self._lock:
            existing = self._documents.get(fingerprint)
            if existing is not None:
                self._documents.move_to_end(fingerprint)
                return existing
            content = download_public_file(self.public_url, item)
            return self._remember(self._documents, fingerprint, content)

    def replacements_for_item(
        self, item: dict[str, Any]
    ) -> dict[str, list[Replacement]]:
        fingerprint = file_fingerprint(item)
        with self._lock:
            existing = self._parsed_documents.get(fingerprint)
            if existing is not None:
                self._parsed_documents.move_to_end(fingerprint)
                return existing
            parsed = parse_replacements_all(self.document(item))
            return self._remember(self._parsed_documents, fingerprint, parsed)

    def recent_teachers(self, limit: int = 7) -> list[str]:
        files = sorted(
            (
                item
                for item in self.refresh_files()
                if str(item.get("name", "")).casefold().endswith(".docx")
            ),
            key=lambda item: str(item.get("modified", "")),
            reverse=True,
        )[:limit]
        names: list[str] = []
        for item in files:
            try:
                groups = self.replacements_for_item(item)
            except Exception:
                logger.exception(
                    "Could not inspect replacement teachers in %s", item.get("name")
                )
                continue
            for rows in groups.values():
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    for field in ("from", "to"):
                        teacher, _ = _replacement_lesson(row[field])
                        if teacher:
                            names.append(teacher)
        return names

    def apply_for_date(
        self, schedule: dict[str, Any], target_date: dt.date
    ) -> tuple[dict[str, Any], str | None]:
        item = self.find_for_date(target_date)
        if not item:
            return schedule, None
        replacements = self.replacements_for_item(item).get(
            normalize_group(schedule["group"]), []
        )
        return apply_replacements(schedule, replacements), file_fingerprint(item)
