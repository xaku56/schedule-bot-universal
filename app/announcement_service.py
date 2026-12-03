from __future__ import annotations

import hashlib
import html
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser

from .yandex_disk import _read_url

DEFAULT_ANNOUNCEMENT_URL = "https://sask64.gosuslugi.ru/"
DEFAULT_IGNORED_TITLES = ("знаток расписания",)
MAX_PAGE_BYTES = 2 * 1024 * 1024
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class Announcement:
    title: str
    body: str
    url: str = ""

    @property
    def fingerprint(self) -> str:
        payload = f"{self.title}\n{self.body}\n{self.url}".encode()
        return "announcement:" + hashlib.sha256(payload).hexdigest()


def _normalize_inline(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _normalize_body(text: str) -> str:
    lines = [_normalize_inline(line) for line in text.splitlines()]
    joined = "\n".join(lines)
    joined = re.sub(r"\n{3,}", "\n\n", joined)
    return joined.strip()


def _clean_url(raw_href: str | None, base_url: str) -> str:
    if not raw_href:
        return ""
    href = raw_href.strip()
    if not href or href.startswith("#") or href.casefold().startswith("javascript:"):
        return ""
    resolved = urllib.parse.urljoin(base_url, href)
    parsed = urllib.parse.urlparse(resolved)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return resolved


class _BreakingNewsParser(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.banner_title = ""
        self.banner_url = ""
        self.modal_id = ""
        self.modals: dict[str, dict[str, str]] = {}

        self._in_banner_link = False
        self._banner_parts: list[str] = []
        self._skip_depth = 0

        self._modal_stack: list[tuple[str, int]] = []
        self._depth = 0
        self._in_modal_title = False
        self._modal_title_depth = 0
        self._modal_title_parts: list[str] = []

        self._in_modal_body = False
        self._modal_body_depth = 0
        self._modal_body_parts: list[str] = []

        self._link_href = ""
        self._link_parts: list[str] = []
        self._in_body_link = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._depth += 1
        attr_map = dict(attrs)
        classes = set((attr_map.get("class") or "").split())

        if tag in {"svg", "script", "style"}:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return

        if not self.banner_title and tag == "a" and "gw-breaking-news__link" in classes:
            self._in_banner_link = True
            self._banner_parts = []
            self.modal_id = (attr_map.get("data-micromodal-trigger") or "").strip()
            self.banner_url = _clean_url(attr_map.get("href"), self.base_url)
            return

        if tag == "div" and "gw-modal" in classes and attr_map.get("id"):
            modal_id = attr_map["id"].strip()
            self._modal_stack.append((modal_id, self._depth))
            self.modals.setdefault(modal_id, {"title": "", "body": ""})
            return

        if self._modal_stack:
            if "gw-modal__title" in classes and not self._in_modal_title:
                self._in_modal_title = True
                self._modal_title_depth = self._depth
                self._modal_title_parts = []
                return
            if "gw-modal__body" in classes and not self._in_modal_body:
                self._in_modal_body = True
                self._modal_body_depth = self._depth
                self._modal_body_parts = []
                return

        if self._in_modal_body:
            if tag == "br":
                self._modal_body_parts.append("\n")
            elif tag in {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6"}:
                if self._modal_body_parts and not self._modal_body_parts[-1].endswith(
                    "\n"
                ):
                    self._modal_body_parts.append("\n")
            elif tag == "a" and not self._in_body_link:
                self._in_body_link = True
                self._link_href = _clean_url(attr_map.get("href"), self.base_url)
                self._link_parts = []

    def handle_endtag(self, tag: str) -> None:
        if tag in {"svg", "script", "style"} and self._skip_depth > 0:
            self._skip_depth -= 1
            self._depth -= 1
            return
        if self._skip_depth > 0:
            self._depth -= 1
            return

        if self._in_banner_link and tag == "a":
            self._in_banner_link = False
            self.banner_title = _normalize_inline("".join(self._banner_parts))

        if self._in_body_link and tag == "a":
            self._in_body_link = False
            link_text = _normalize_inline("".join(self._link_parts))
            if link_text and self._link_href and self._link_href not in link_text:
                self._modal_body_parts.append(f"{link_text} ({self._link_href})")
            elif link_text:
                self._modal_body_parts.append(link_text)
            self._link_href = ""
            self._link_parts = []

        if self._in_modal_body and tag in {
            "p",
            "li",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
        }:
            self._modal_body_parts.append("\n\n" if tag == "p" else "\n")

        if self._in_modal_title and self._depth == self._modal_title_depth:
            self._in_modal_title = False
            modal_id = self._modal_stack[-1][0]
            self.modals[modal_id]["title"] = _normalize_inline(
                "".join(self._modal_title_parts)
            )

        if self._in_modal_body and self._depth == self._modal_body_depth:
            self._in_modal_body = False
            modal_id = self._modal_stack[-1][0]
            self.modals[modal_id]["body"] = _normalize_body(
                "".join(self._modal_body_parts)
            )

        if self._modal_stack and self._depth == self._modal_stack[-1][1]:
            self._modal_stack.pop()

        self._depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_banner_link:
            self._banner_parts.append(data)
        elif self._in_modal_title:
            self._modal_title_parts.append(data)
        elif self._in_body_link:
            self._link_parts.append(data)
        elif self._in_modal_body:
            self._modal_body_parts.append(data)


def parse_announcement(
    html_text: str,
    *,
    base_url: str = DEFAULT_ANNOUNCEMENT_URL,
    ignored_titles: tuple[str, ...] = DEFAULT_IGNORED_TITLES,
) -> Announcement | None:
    parser = _BreakingNewsParser(base_url)
    parser.feed(html_text)
    parser.close()

    if not parser.banner_title and not parser.modal_id:
        return None

    modal = parser.modals.get(parser.modal_id, {}) if parser.modal_id else {}
    title = modal.get("title") or parser.banner_title
    body = modal.get("body") or ""
    if not title and not body:
        return None

    ignored = {item.casefold().strip() for item in ignored_titles if item.strip()}
    if title.casefold() in ignored or parser.banner_title.casefold() in ignored:
        return None

    return Announcement(title=title, body=body, url=parser.banner_url)


def format_announcement(
    announcement: Announcement, *, html_format: bool = False
) -> str:
    if html_format:
        parts = [f"📢 <b>{html.escape(announcement.title)}</b>"]
        if announcement.body:
            parts.append(html.escape(announcement.body))
        if announcement.url:
            parts.append(html.escape(announcement.url))
        return "\n\n".join(parts)

    parts = [f"📢 {announcement.title}"]
    if announcement.body:
        parts.append(announcement.body)
    if announcement.url:
        parts.append(announcement.url)
    return "\n".join(parts)


class AnnouncementRepository:
    def __init__(
        self,
        url: str = DEFAULT_ANNOUNCEMENT_URL,
        ignored_titles: tuple[str, ...] = DEFAULT_IGNORED_TITLES,
        timeout: int = 20,
    ) -> None:
        self.url = url.strip()
        self.ignored_titles = ignored_titles
        self.timeout = timeout

    def fetch(self) -> Announcement | None:
        if not self.url:
            return None
        request = urllib.request.Request(
            self.url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "ru-RU,ru;q=0.9",
            },
        )
        raw = _read_url(request, timeout=self.timeout, max_bytes=MAX_PAGE_BYTES)
        html_text = raw.decode("utf-8", errors="replace")
        return parse_announcement(
            html_text,
            base_url=self.url,
            ignored_titles=self.ignored_titles,
        )
