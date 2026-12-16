"""Проверка собранного dist/: allow-list путей, id и внутренние ссылки.

Проверка выполняется до замены предыдущей корректной сборки. Любая
неожиданная файловая запись, дублирующийся HTML id или битая локальная
ссылка останавливает сборку.

Для composite-сайта дополнительно проверяется, что каждый namespace
(корневой демонстрационный и ``/integration/``) имеет собственный manifest,
а локальные ссылки не выходят за пределы своего namespace.
"""

from __future__ import annotations

import hashlib
import os
import re
from html.parser import HTMLParser
from pathlib import Path

from .render import TOPICS
from .strict_json import StrictJSONError, parse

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

INTEGRATION_MOUNT = "integration"
PRODUCTION_MOUNT = "production"
COMPOSITE_MOUNTS = ("", f"{INTEGRATION_MOUNT}/", f"{PRODUCTION_MOUNT}/")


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


def _collect_actual(dist_dir: Path) -> tuple[set[str], list[str]]:
    problems: list[str] = []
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
    return actual, problems


def _mount_of(relative: str, mounts: tuple[str, ...]) -> str:
    """Вернуть корневой mount (с завершающим ``/`` или пустой), к которому относится путь."""
    best = ""
    for mount in mounts:
        if mount == "":
            continue
        if relative == mount.rstrip("/") or relative.startswith(mount):
            if len(mount) > len(best):
                best = mount
    return best


def _verify_html(
    dist_dir: Path,
    actual: set[str],
    namespace_mounts: tuple[str, ...] | None = None,
) -> list[str]:
    problems: list[str] = []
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
        owner_mount = _mount_of(relative, namespace_mounts) if namespace_mounts is not None else None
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
            if namespace_mounts is not None and _mount_of(target, namespace_mounts) != owner_mount:
                problems.append(
                    f"{relative}: ссылка выходит за пределы своего namespace: {value!r}"
                )
                continue
            if fragment and target.endswith(".html"):
                target_ids = ids_by_file.get(target)
                if target_ids is not None and fragment not in target_ids:
                    problems.append(f"{relative}: якорь {value!r} не найден в {target}")

    return problems


def verify_dist(dist_dir: Path, *, dates: list[str], active_files: list[str]) -> list[str]:
    problems: list[str] = []
    if not dist_dir.is_dir():
        return [f"dist не является каталогом: {dist_dir}"]

    allowed = _allowed_files(dates, active_files)
    actual, collect_problems = _collect_actual(dist_dir)
    problems.extend(collect_problems)

    extra = sorted(actual - allowed)
    missing = sorted(allowed - actual)
    for path in extra:
        problems.append(f"неразрешённый файл в dist: {path}")
    for path in missing:
        problems.append(f"обязательный файл отсутствует в dist: {path}")

    problems.extend(_verify_html(dist_dir, actual))
    return problems


def _verify_namespace_manifest(
    dist_dir: Path,
    manifest_relative: str,
    label: str,
    dates: list[str],
    active_files: list[str],
    *,
    expected_namespace: str | None = None,
    allow_empty: bool = False,
) -> list[str]:
    """Проверить manifest namespace и SHA-256 активных файлов его данных."""
    problems: list[str] = []
    path = dist_dir / manifest_relative
    try:
        document = parse(path.read_bytes())
    except OSError as exc:
        return [f"{label}: manifest не читается: {exc}"]
    except StrictJSONError as exc:
        return [f"{label}: manifest повреждён: {exc.message}"]
    manifest = document.data
    if not isinstance(manifest, dict):
        return [f"{label}: manifest должен быть объектом"]

    manifest_namespace = manifest.get("namespace")
    if expected_namespace is None:
        if "namespace" in manifest:
            problems.append(f"{label}: неожиданное поле namespace в manifest")
    elif manifest_namespace != expected_namespace:
        problems.append(f"{label}: namespace manifest должен быть {expected_namespace!r}")

    editions = manifest.get("editions")
    if not isinstance(editions, list):
        return problems + [f"{label}: manifest не содержит массив editions"]
    if not editions and not allow_empty:
        return problems + [f"{label}: manifest не содержит editions"]
    if not editions and manifest.get("latest_date") is not None:
        problems.append(f"{label}: пустой manifest должен иметь latest_date=null")

    namespace_prefix = manifest_relative[: -len("data/manifest.json")]
    manifest_dates: list[str] = []
    manifest_files: set[str] = set()
    for index, item in enumerate(editions):
        if not isinstance(item, dict):
            problems.append(f"{label}: manifest.editions[{index}] должен быть объектом")
            continue
        date = item.get("date")
        active_file = item.get("active_file")
        active_sha256 = item.get("active_sha256")
        if not isinstance(date, str) or not date:
            problems.append(f"{label}: manifest.editions[{index}].date отсутствует")
            continue
        if not isinstance(active_file, str) or not active_file:
            problems.append(f"{label}: manifest.editions[{index}].active_file отсутствует")
            continue
        if not isinstance(active_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", active_sha256):
            problems.append(f"{label}: manifest.editions[{index}].active_sha256 некорректен")
            continue
        manifest_dates.append(date)
        manifest_files.add(active_file)
        data_path = dist_dir / f"{namespace_prefix}data/editions/{active_file}"
        try:
            actual_sha256 = hashlib.sha256(data_path.read_bytes()).hexdigest()
        except OSError:
            problems.append(f"{label}: файл данных отсутствует: data/editions/{active_file}")
            continue
        if actual_sha256 != active_sha256:
            problems.append(f"{label}: SHA-256 файла data/editions/{active_file} не совпадает с manifest")

    if sorted(manifest_dates) != sorted(dates):
        problems.append(f"{label}: manifest содержит другой набор дат")
    if manifest_files != set(active_files):
        problems.append(f"{label}: manifest содержит другой набор активных файлов")
    return problems


def verify_composite_dist(
    dist_dir: Path,
    *,
    root_dates: list[str],
    root_active_files: list[str],
    integration_dates: list[str],
    integration_active_files: list[str],
    production_dates: list[str] | None = None,
    production_active_files: list[str] | None = None,
) -> list[str]:
    """Проверить composite dist: корень + независимые /integration/ и /production/.

    - допускается только объединение allow-list трёх namespace;
    - manifests namespace независимы и совпадают с ожидаемым составом;
    - production может находиться в явном пустом состоянии (без выпусков);
    - SHA-256 активных данных совпадает с manifest;
    - локальные ссылки не пересекают границу namespace.
    """
    problems: list[str] = []
    if not dist_dir.is_dir():
        return [f"dist не является каталогом: {dist_dir}"]

    production_dates = list(production_dates or [])
    production_active_files = list(production_active_files or [])

    root_allowed = _allowed_files(root_dates, root_active_files)
    integration_allowed = {
        f"{INTEGRATION_MOUNT}/{path}"
        for path in _allowed_files(integration_dates, integration_active_files)
    }
    production_allowed = {
        f"{PRODUCTION_MOUNT}/{path}"
        for path in _allowed_files(production_dates, production_active_files)
    }
    namespaces = (
        ("root", root_allowed),
        ("integration", integration_allowed),
        ("production", production_allowed),
    )
    for index, (name_a, allowed_a) in enumerate(namespaces):
        for name_b, allowed_b in namespaces[index + 1 :]:
            for path in sorted(allowed_a & allowed_b):
                problems.append(
                    f"allow-list namespace пересекается ({name_a}/{name_b}): {path}"
                )
    allowed = root_allowed | integration_allowed | production_allowed

    actual, collect_problems = _collect_actual(dist_dir)
    problems.extend(collect_problems)

    extra = sorted(actual - allowed)
    missing = sorted(allowed - actual)
    for path in extra:
        problems.append(f"неразрешённый файл в composite dist: {path}")
    for path in missing:
        problems.append(f"обязательный файл отсутствует в composite dist: {path}")

    problems.extend(
        _verify_namespace_manifest(
            dist_dir,
            "data/manifest.json",
            "root",
            root_dates,
            root_active_files,
            expected_namespace=None,
            allow_empty=False,
        )
    )
    problems.extend(
        _verify_namespace_manifest(
            dist_dir,
            f"{INTEGRATION_MOUNT}/data/manifest.json",
            "integration",
            integration_dates,
            integration_active_files,
            expected_namespace=None,
            allow_empty=False,
        )
    )
    problems.extend(
        _verify_namespace_manifest(
            dist_dir,
            f"{PRODUCTION_MOUNT}/data/manifest.json",
            "production",
            production_dates,
            production_active_files,
            expected_namespace=PRODUCTION_MOUNT,
            allow_empty=not production_dates,
        )
    )
    problems.extend(_verify_html(dist_dir, actual, COMPOSITE_MOUNTS))
    return problems
