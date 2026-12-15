"""Проверка собранного dist/: allow-list путей, id и внутренние ссылки.

Проверка выполняется до замены предыдущей корректной сборки. Любая
неожиданная файловая запись, дублирующийся HTML id или битая локальная
ссылка останавливает сборку.
"""

from __future__ import annotations

import os
import re
from html.parser import HTMLParser
from pathlib import Path

from .render import TOPICS

_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")

STATIC_FILES = (
    "assets/css/main.css",
    "assets/css/v3.css",
    "assets/js/site.js",
    "assets/js/v3.js",
)
# SVG направлений пока не используются в HTML, но разрешены как визуальный
# резерв v1 и копируются только по явному allow-list.
DIRECTION_FILES = tuple(f"assets/img/directions/{filename}" for _, _, filename in TOPICS)


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: list[str] = []
        self.refs: list[tuple[str, str, str]] = []
        self.scripts: list[str | None] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = {name: value for name, value in attrs}
        element_id = data.get("id")
        if element_id:
            self.ids.append(element_id)
        for attribute in ("href", "src"):
            value = data.get(attribute)
            if value is not None:
                self.refs.append((tag, attribute, value))
        if tag == "script":
            self.scripts.append(data.get("src"))


def _allowed_files(dates: list[str], active_files: list[str]) -> set[str]:
    allowed: set[str] = {
        "index.html",
        "archive/index.html",
        "data/manifest.json",
    }
    allowed.update(STATIC_FILES)
    allowed.update(DIRECTION_FILES)
    for date in dates:
        allowed.add(f"editions/{date}/index.html")
    for name in active_files:
        allowed.add(f"data/editions/{name}")
    return allowed


def verify_dist(dist_dir: Path, *, dates: list[str], active_files: list[str]) -> list[str]:
    problems: list[str] = []
    if not dist_dir.is_dir():
        return [f"dist не является каталогом: {dist_dir}"]

    allowed = _allowed_files(dates, active_files)
    actual: set[str] = set()
    for root, dirs, files in os.walk(dist_dir):
        root_path = Path(root)
        for name in dirs + files:
            entry = root_path / name
            if entry.is_symlink():
                problems.append(f"dist содержит символическую ссылку: {entry.relative_to(dist_dir).as_posix()}")
        for name in files:
            relative = (root_path / name).relative_to(dist_dir).as_posix()
            actual.add(relative)

    extra = sorted(actual - allowed)
    missing = sorted(allowed - actual)
    for path in extra:
        problems.append(f"неразрешённый файл в dist: {path}")
    for path in missing:
        problems.append(f"обязательный файл отсутствует в dist: {path}")

    html_files = sorted(path for path in actual if path.endswith(".html"))
    parsed: dict[str, _PageParser] = {}
    ids_by_file: dict[str, set[str]] = {}
    for relative in html_files:
        parser = _PageParser()
        try:
            parser.feed((dist_dir / relative).read_text("utf-8"))
            parser.close()
        except (OSError, UnicodeError) as exc:
            problems.append(f"{relative}: не удалось разобрать HTML: {exc}")
            continue
        seen: set[str] = set()
        for element_id in parser.ids:
            if element_id in seen:
                problems.append(f"{relative}: повторяющийся id {element_id!r}")
            seen.add(element_id)
        parsed[relative] = parser
        ids_by_file[relative] = seen

    for relative, parser in sorted(parsed.items()):
        for tag, attribute, raw_value in parser.refs:
            value = raw_value.strip()
            if not value:
                continue
            if value.startswith("#"):
                fragment = value[1:]
                if fragment and fragment not in ids_by_file[relative]:
                    problems.append(f"{relative}: якорь {value!r} не найден")
                continue
            if _SCHEME_RE.match(value):
                if tag == "a" and value.lower().startswith(("http://", "https://")):
                    continue
                problems.append(f"{relative}: неразрешённая внешняя ссылка в <{tag} {attribute}>: {value[:120]}")
                continue
            path_part, _, fragment = value.partition("#")
            path_part = path_part.split("?", 1)[0]
            if not path_part:
                if fragment and fragment not in ids_by_file[relative]:
                    problems.append(f"{relative}: якорь {value!r} не найден")
                continue
            target = os.path.normpath((Path(relative).parent / path_part).as_posix())
            if target == ".." or target.startswith("../") or os.path.isabs(target):
                problems.append(f"{relative}: ссылка выходит за пределы dist: {value!r}")
                continue
            target = target.replace("\\", "/")
            if target not in actual:
                problems.append(f"{relative}: локальная ссылка ведёт на отсутствующий файл: {value!r}")
                continue
            if fragment and target.endswith(".html"):
                target_ids = ids_by_file.get(target)
                if target_ids is not None and fragment not in target_ids:
                    problems.append(f"{relative}: якорь {value!r} не найден в {target}")

    return problems
