"""Детерминированная сборка публичного сайта в dist/ из allow-list файлов.

Перед записью нового manifest он сравнивается с предыдущим корректным
manifest: ранее опубликованные даты и ревизии нельзя удалить или незаметно
изменить. Для среды без локального dist/ предыдущий manifest передаётся явно.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from .render import (
    DATASET_PRODUCTION,
    DATASET_SYNTHETIC,
    DATASETS,
    render_archive_page,
    render_edition_page,
    render_home,
)
from .strict_json import StrictJSONError, canonical_bytes, parse
from .validation import (
    PUBLICATION_DEADLINE_MSK,
    PublicSchemaError,
    load_schema,
    parse_date,
    public_id_for,
    validate_edition,
)
from .verify import DIRECTION_FILES, STATIC_FILES, verify_dist

FILE_RE = re.compile(r"^public-(?P<date>\d{4}-\d{2}-\d{2})-r(?P<revision>\d{3})\.json$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_TIME_RE = re.compile(r"^(?P<hours>[01][0-9]|2[0-3]):(?P<minutes>[0-5][0-9])$")
MANIFEST_VERSION = "1.0"
PUBLIC_SCHEMA_VERSION = "1.0"

PILOT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = PILOT_ROOT / "data" / "editions"
DEFAULT_OUTPUT = PILOT_ROOT / "dist"
DEFAULT_STATIC = PILOT_ROOT / "static"
DEFAULT_SCHEMA = PILOT_ROOT / "schema" / "public-edition.schema.json"


class BuildError(RuntimeError):
    """Сборка отклонена. Исходные данные и предыдущий dist не изменены."""

    def __init__(self, problems: str | list[str] | tuple[str, ...]) -> None:
        if isinstance(problems, str):
            problems = [problems]
        self.problems = [str(problem) for problem in problems]
        super().__init__("; ".join(self.problems))


def _validated_release_ready_msk(value: str) -> str:
    match = _TIME_RE.match(value)
    if match is None:
        raise BuildError("время готовности выпуска должно быть в формате HH:MM")
    ready_minutes = int(match.group("hours")) * 60 + int(match.group("minutes"))
    window_minutes = (
        PUBLICATION_DEADLINE_MSK.hour * 60 + PUBLICATION_DEADLINE_MSK.minute
    )
    if ready_minutes < window_minutes:
        raise BuildError("время готовности выпуска не может быть раньше окончания редакционного окна")
    return value


@dataclass(frozen=True)
class EditionFile:
    name: str
    date: str
    revision: int
    public_id: str
    data: dict
    canonical: bytes
    sha256: str
    editorial_sha256: str


@dataclass(frozen=True)
class ActiveEdition:
    date: str
    revision: int
    public_id: str
    data: dict
    canonical: bytes
    sha256: str
    supersedes: str | None
    history: tuple[EditionFile, ...]


@dataclass(frozen=True)
class BuildResult:
    output_dir: Path
    editions: tuple[ActiveEdition, ...]
    manifest: dict
    file_count: int


def _editorial_sha256(data: dict) -> str:
    """Хеш редакционного содержимого без служебных полей ревизии."""
    editorial = copy.deepcopy(data)
    edition = editorial.get("edition")
    if isinstance(edition, dict):
        edition.pop("revision", None)
        edition.pop("public_id", None)
    publication = editorial.get("publication")
    if isinstance(publication, dict):
        publication.pop("published_at", None)
        publication.pop("supersedes", None)
    return hashlib.sha256(canonical_bytes(editorial)).hexdigest()


def _load_edition_file(path: Path, schema: dict) -> EditionFile:
    try:
        document = parse(path.read_bytes())
    except StrictJSONError as exc:
        raise BuildError(f"{path.name}: невалидный JSON ({exc.code}): {exc.message}") from exc
    except OSError as exc:
        raise BuildError(f"{path.name}: файл не читается: {exc}") from exc

    data = document.data
    problems = validate_edition(schema, data)
    if problems:
        raise BuildError([f"{path.name}: {problem}" for problem in problems])

    match = FILE_RE.match(path.name)
    if match is None:
        raise BuildError(f"{path.name}: неразрешённое имя файла публичного выпуска")
    edition = data["edition"]
    date = edition["date"]
    revision = edition["revision"]
    public_id = edition["public_id"]
    if match.group("date") != date or int(match.group("revision")) != revision:
        raise BuildError(
            f"{path.name}: имя файла не соответствует edition.date={date} и revision={revision}"
        )
    if path.stem != public_id:
        raise BuildError(f"{path.name}: имя файла не соответствует public_id={public_id!r}")
    return EditionFile(
        name=path.name,
        date=date,
        revision=revision,
        public_id=public_id,
        data=data,
        canonical=document.canonical,
        sha256=document.canonical_sha256,
        editorial_sha256=_editorial_sha256(data),
    )


def discover_editions(
    input_dir: Path, schema: dict, *, allow_empty: bool = False
) -> list[EditionFile]:
    if not input_dir.is_dir():
        raise BuildError(f"каталог публичных выпусков не найден: {input_dir}")
    entries = sorted(input_dir.iterdir(), key=lambda entry: entry.name)
    if not entries:
        if allow_empty:
            return []
        raise BuildError(f"в каталоге нет публичных выпусков: {input_dir}")
    files: list[EditionFile] = []
    for entry in entries:
        if entry.is_symlink() or not entry.is_file():
            raise BuildError(f"неразрешённый элемент в каталоге выпусков: {entry.name}")
        if FILE_RE.match(entry.name) is None:
            raise BuildError(f"неразрешённый файл в каталоге выпусков: {entry.name}")
        files.append(_load_edition_file(entry, schema))
    return files


def group_editions(
    files: list[EditionFile], *, allow_empty: bool = False
) -> list[ActiveEdition]:
    problems: list[str] = []
    by_date: dict[str, list[EditionFile]] = {}
    for item in files:
        by_date.setdefault(item.date, []).append(item)

    active: list[ActiveEdition] = []
    for date in sorted(by_date):
        revisions = sorted(by_date[date], key=lambda item: item.revision)
        actual = [item.revision for item in revisions]
        expected = list(range(1, len(revisions) + 1))
        if actual != expected:
            problems.append(
                f"{date}: ревизии должны идти без пропусков с r001; получено "
                + ", ".join(f"r{revision:03d}" for revision in actual)
            )
            continue
        previous_editorial: tuple[str, int] | None = None
        for item in revisions:
            if previous_editorial is not None:
                previous_hash, previous_revision = previous_editorial
                if item.editorial_sha256 == previous_hash:
                    problems.append(
                        f"{date}: ревизия r{item.revision:03d} не меняет редакционное "
                        f"содержимое по сравнению с r{previous_revision:03d}"
                    )
            previous_editorial = (item.editorial_sha256, item.revision)
        if revisions[0].data["publication"]["supersedes"] is not None:
            problems.append(f"{date}: r001 не может иметь supersedes")
        for previous, current in zip(revisions, revisions[1:]):
            actual_previous = current.data["publication"]["supersedes"]
            if actual_previous != previous.public_id:
                problems.append(
                    f"{date}: r{current.revision:03d} должен заменять {previous.public_id}, "
                    f"указано {actual_previous!r}"
                )
        newest = revisions[-1]
        active.append(
            ActiveEdition(
                date=date,
                revision=newest.revision,
                public_id=newest.public_id,
                data=newest.data,
                canonical=newest.canonical,
                sha256=newest.sha256,
                supersedes=newest.data["publication"]["supersedes"],
                history=tuple(revisions),
            )
        )

    if problems:
        raise BuildError(problems)
    if not active:
        if allow_empty:
            return []
        raise BuildError("нет активных публичных выпусков")
    return sorted(active, key=lambda item: item.date, reverse=True)


def _guard_output(output_dir: Path, input_dir: Path, static_dir: Path, schema_path: Path) -> None:
    output = output_dir.resolve()
    for protected in (input_dir, static_dir, schema_path.parent):
        resolved = protected.resolve()
        if output == resolved or output.is_relative_to(resolved) or resolved.is_relative_to(output):
            raise BuildError(
                f"каталог результатов {output_dir} не должен совпадать с исходными данными или содержать их"
            )
    if output.exists() and (output.is_symlink() or not output.is_dir()):
        raise BuildError(f"путь результатов занят не каталогом: {output_dir}")


def _copy_static(
    staging: Path, static_dir: Path, *, dataset: str = DATASET_SYNTHETIC
) -> list[str]:
    copied: list[str] = []
    for relative in (*STATIC_FILES, *DIRECTION_FILES):
        source = static_dir / relative
        if source.is_symlink() or not source.is_file():
            raise BuildError(f"отсутствует разрешённый статический файл: {relative}")
        destination = staging / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        copied.append(relative)
    if dataset == DATASET_PRODUCTION:
        for source_relative, target_relative in (
            ("assets/js/v3-production.js", "assets/js/v3.js"),
            ("assets/css/v3-production.css", "assets/css/v3.css"),
        ):
            production_source = static_dir / source_relative
            if production_source.is_symlink() or not production_source.is_file():
                raise BuildError(f"отсутствует production-вариант {source_relative}")
            shutil.copyfile(production_source, staging / target_relative)
    return copied


def _manifest(
    active_desc: list[ActiveEdition],
    *,
    namespace: str | None = None,
    allow_empty: bool = False,
) -> dict:
    editions = []
    for item in sorted(active_desc, key=lambda edition: edition.date):
        editions.append(
            {
                "date": item.date,
                "active_public_id": item.public_id,
                "active_revision": item.revision,
                "active_file": f"{item.public_id}.json",
                "active_sha256": item.sha256,
                "revisions": [
                    {
                        "revision": revision.revision,
                        "public_id": revision.public_id,
                        "file": f"{revision.public_id}.json",
                        "sha256": revision.sha256,
                        "supersedes": revision.data["publication"]["supersedes"],
                    }
                    for revision in item.history
                ],
            }
        )
    if not active_desc and not allow_empty:
        raise BuildError("manifest не может быть пустым")
    manifest = {
        "manifest_schema_version": MANIFEST_VERSION,
        "public_schema_version": PUBLIC_SCHEMA_VERSION,
        "latest_date": active_desc[0].date if active_desc else None,
        "editions": editions,
    }
    if namespace is not None:
        manifest["namespace"] = namespace
    return manifest


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _manifest_problems(
    manifest: dict,
    *,
    allow_empty: bool = False,
    namespace: str | None = None,
) -> list[str]:
    problems: list[str] = []
    if not isinstance(manifest, dict):
        return ["manifest: должен быть объектом"]
    if manifest.get("manifest_schema_version") != MANIFEST_VERSION:
        problems.append("manifest: неподдерживаемая или отсутствующая версия manifest_schema_version")
    if manifest.get("public_schema_version") != PUBLIC_SCHEMA_VERSION:
        problems.append("manifest: неподдерживаемая или отсутствующая версия public_schema_version")

    manifest_namespace = manifest.get("namespace")
    if namespace is None:
        if "namespace" in manifest:
            problems.append("manifest: неожиданное поле namespace для этого namespace")
    elif manifest_namespace != namespace:
        problems.append(f"manifest: namespace должен быть {namespace!r}")

    editions = manifest.get("editions")
    if not isinstance(editions, list):
        problems.append("manifest: editions должен быть массивом")
        editions = []
    elif not editions and not allow_empty:
        problems.append("manifest: editions должен быть непустым массивом")

    dates: list[str] = []
    for index, item in enumerate(editions):
        prefix = f"manifest.editions[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{prefix}: должен быть объектом")
            continue

        date_value = item.get("date")
        date_ok = False
        if isinstance(date_value, str):
            try:
                parse_date(date_value)
                date_ok = True
            except ValueError:
                pass
        if date_ok:
            dates.append(date_value)
        else:
            problems.append(f"{prefix}: некорректная date")
            date_value = None

        active_revision = item.get("active_revision")
        active_revision_ok = _is_strict_int(active_revision) and 1 <= active_revision <= 999
        if not active_revision_ok:
            problems.append(f"{prefix}: active_revision должен быть целым числом 1..999")

        active_public_id = item.get("active_public_id")
        if not isinstance(active_public_id, str) or not active_public_id:
            problems.append(f"{prefix}: отсутствует active_public_id")
        elif date_value is not None and active_revision_ok:
            expected_id = public_id_for(date_value, active_revision)
            if active_public_id != expected_id:
                problems.append(f"{prefix}: active_public_id не соответствует дате и ревизии")
        active_file = item.get("active_file")
        if isinstance(active_public_id, str) and active_file != f"{active_public_id}.json":
            problems.append(f"{prefix}: active_file не соответствует active_public_id")

        active_sha256 = item.get("active_sha256")
        if not isinstance(active_sha256, str) or not _SHA256_RE.match(active_sha256):
            problems.append(f"{prefix}: некорректный active_sha256")

        revisions = item.get("revisions")
        if not isinstance(revisions, list) or not revisions:
            problems.append(f"{prefix}: revisions должен быть непустым массивом")
            revisions = []

        revision_numbers: list[int] = []
        for position, revision in enumerate(revisions):
            revision_prefix = f"{prefix}.revisions[{position}]"
            if not isinstance(revision, dict):
                problems.append(f"{revision_prefix}: должен быть объектом")
                continue
            revision_number = revision.get("revision")
            revision_number_ok = _is_strict_int(revision_number) and 1 <= revision_number <= 999
            if revision_number_ok:
                revision_numbers.append(revision_number)
            else:
                problems.append(f"{revision_prefix}: revision должен быть целым числом 1..999")

            public_id = revision.get("public_id")
            if not isinstance(public_id, str) or not public_id:
                problems.append(f"{revision_prefix}: отсутствует public_id")
            elif date_value is not None and revision_number_ok:
                if public_id != public_id_for(date_value, revision_number):
                    problems.append(f"{revision_prefix}: public_id не соответствует дате и ревизии")
            revision_file = revision.get("file")
            if isinstance(public_id, str) and revision_file != f"{public_id}.json":
                problems.append(f"{revision_prefix}: file не соответствует public_id")

            revision_sha256 = revision.get("sha256")
            if not isinstance(revision_sha256, str) or not _SHA256_RE.match(revision_sha256):
                problems.append(f"{revision_prefix}: некорректный sha256")

            supersedes = revision.get("supersedes")
            if revision_number_ok:
                if revision_number == 1:
                    if supersedes is not None:
                        problems.append(f"{revision_prefix}: r001 не может иметь supersedes")
                elif date_value is not None and supersedes != public_id_for(date_value, revision_number - 1):
                    problems.append(f"{revision_prefix}: supersedes не соответствует цепочке ревизий")

        if revisions:
            if revision_numbers != list(range(1, len(revisions) + 1)):
                problems.append(f"{prefix}: ревизии должны идти подряд с r001")
            if active_revision_ok and active_revision != len(revisions):
                problems.append(f"{prefix}: active_revision не совпадает с последней ревизией")
            last = revisions[-1]
            if isinstance(last, dict):
                if active_public_id != last.get("public_id"):
                    problems.append(f"{prefix}: active_public_id не совпадает с последней ревизией")
                if active_sha256 != last.get("sha256"):
                    problems.append(f"{prefix}: active_sha256 не совпадает с последней ревизией")

    if dates:
        if dates != sorted(dates) or len(dates) != len(set(dates)):
            problems.append("manifest: editions должны иметь уникальные даты по возрастанию")
    latest_date = manifest.get("latest_date")
    if allow_empty and isinstance(manifest.get("editions"), list) and len(manifest.get("editions")) == 0:
        if latest_date is not None:
            problems.append("manifest: пустой manifest должен иметь latest_date=null")
    elif not isinstance(latest_date, str) or not latest_date:
        problems.append("manifest: отсутствует latest_date")
    elif dates and latest_date != max(dates):
        problems.append("manifest: latest_date не совпадает с последней датой")

    return problems


def _load_previous_manifest(
    path: Path, *, allow_empty: bool = False, namespace: str | None = None
) -> dict:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise BuildError(f"предыдущий manifest не читается ({path}): {exc}") from exc
    try:
        document = parse(raw)
    except StrictJSONError as exc:
        raise BuildError(f"предыдущий manifest повреждён ({path}): {exc.message}") from exc
    problems = _manifest_problems(
        document.data, allow_empty=allow_empty, namespace=namespace
    )
    if problems:
        raise BuildError([f"предыдущий manifest повреждён ({path}): {problem}" for problem in problems])
    return document.data


def _previous_manifest_path(output_dir: Path, previous_manifest: Path | None) -> Path | None:
    if previous_manifest is not None:
        path = Path(previous_manifest)
        if path.is_symlink():
            raise BuildError(f"предыдущий manifest не должен быть символической ссылкой: {path}")
        if not path.is_file():
            raise BuildError(f"предыдущий manifest не найден: {path}")
        return path

    candidate = output_dir / "data" / "manifest.json"
    if candidate.is_symlink():
        raise BuildError(f"manifest существующей сборки является символической ссылкой: {candidate}")
    if candidate.exists():
        if not candidate.is_file():
            raise BuildError(f"путь manifest существующей сборки занят не файлом: {candidate}")
        return candidate

    if output_dir.exists():
        try:
            has_content = any(output_dir.iterdir())
        except OSError as exc:
            raise BuildError(f"существующий каталог результатов не читается: {exc}") from exc
        if has_content:
            raise BuildError(
                "существующая сборка не содержит data/manifest.json; "
                "неявная первоначальная сборка запрещена — укажите доверенный предыдущий manifest "
                "(или используйте новый каталог результатов)"
            )
    return None


def _history_problems(previous: dict, current: dict) -> list[str]:
    problems: list[str] = []
    current_by_date = {item["date"]: item for item in current["editions"]}
    for old_edition in previous["editions"]:
        date = old_edition["date"]
        new_edition = current_by_date.get(date)
        if new_edition is None:
            problems.append(f"{date}: ранее опубликованная дата исчезла из публикации")
            continue

        new_revisions = {item["public_id"]: item for item in new_edition["revisions"]}
        for old_revision in old_edition["revisions"]:
            public_id = old_revision["public_id"]
            new_revision = new_revisions.get(public_id)
            if new_revision is None:
                problems.append(f"{date}: ранее принятая ревизия {public_id} исчезла из публикации")
            elif new_revision["sha256"] != old_revision["sha256"]:
                problems.append(f"{date}: содержимое ранее принятой ревизии {public_id} изменено")

        if new_edition["active_revision"] < old_edition["active_revision"]:
            problems.append(
                f"{date}: активная ревизия уменьшилась с r{old_edition['active_revision']:03d} "
                f"до r{new_edition['active_revision']:03d}"
            )
    return problems


def _write_output(
    staging: Path,
    active_desc: list[ActiveEdition],
    static_dir: Path,
    manifest: dict,
    *,
    dataset: str = DATASET_SYNTHETIC,
    release_ready_msk: str = "09:00",
) -> None:
    _copy_static(staging, static_dir, dataset=dataset)
    edition_dicts = [item.data for item in active_desc]
    data_editions = staging / "data" / "editions"
    data_editions.mkdir(parents=True, exist_ok=True)
    for item in active_desc:
        (data_editions / f"{item.public_id}.json").write_bytes(item.canonical)

    (staging / "data" / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    (staging / "index.html").write_text(
        render_home(
            edition_dicts,
            dataset=dataset,
            release_ready_msk=release_ready_msk,
        ),
        encoding="utf-8",
        newline="\n",
    )
    (staging / "archive").mkdir()
    (staging / "archive" / "index.html").write_text(
        render_archive_page(edition_dicts, dataset=dataset), encoding="utf-8", newline="\n"
    )
    for item in active_desc:
        target = staging / "editions" / item.date / "index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            render_edition_page(
                item.data,
                edition_dicts,
                dataset=dataset,
                release_ready_msk=release_ready_msk,
            ),
            encoding="utf-8",
            newline="\n",
        )


def _swap_into_place(staging: Path, output_dir: Path) -> None:
    backup: Path | None = None
    if output_dir.exists():
        backup = output_dir.parent / f".{output_dir.name}.backup-{uuid.uuid4().hex}"
        output_dir.rename(backup)
    try:
        staging.rename(output_dir)
    except OSError as exc:
        if backup is not None and backup.exists() and not output_dir.exists():
            backup.rename(output_dir)
        raise BuildError(f"не удалось заменить предыдущую сборку: {exc}") from exc
    if backup is not None:
        shutil.rmtree(backup)


def build_site(
    *,
    input_dir: Path = DEFAULT_INPUT,
    output_dir: Path = DEFAULT_OUTPUT,
    static_dir: Path = DEFAULT_STATIC,
    schema_path: Path = DEFAULT_SCHEMA,
    previous_manifest: Path | None = None,
    dataset: str = DATASET_SYNTHETIC,
    namespace: str | None = None,
    allow_empty: bool = False,
    release_ready_msk: str = "09:00",
) -> BuildResult:
    input_dir = Path(input_dir)
    output_dir = Path(output_dir)
    static_dir = Path(static_dir)
    schema_path = Path(schema_path)

    if dataset not in DATASETS:
        raise BuildError(f"неизвестный dataset: {dataset}")
    if dataset == DATASET_PRODUCTION:
        if namespace != DATASET_PRODUCTION:
            raise BuildError("production-сборка требует namespace='production'")
    elif namespace is not None:
        raise BuildError("namespace допустим только для production-сборки")
    release_ready_msk = _validated_release_ready_msk(release_ready_msk)

    try:
        schema = load_schema(schema_path)
    except PublicSchemaError as exc:
        raise BuildError(str(exc)) from exc
    _guard_output(output_dir, input_dir, static_dir, schema_path)
    files = discover_editions(input_dir, schema, allow_empty=allow_empty)
    active_desc = group_editions(files, allow_empty=allow_empty)

    manifest = _manifest(active_desc, namespace=namespace, allow_empty=allow_empty)
    previous_path = _previous_manifest_path(
        output_dir, Path(previous_manifest) if previous_manifest is not None else None
    )
    if previous_path is not None:
        previous = _load_previous_manifest(
            previous_path, allow_empty=allow_empty, namespace=namespace
        )
        history_problems = _history_problems(previous, manifest)
        if history_problems:
            raise BuildError(history_problems)

    output_dir.parent.mkdir(parents=True, exist_ok=True)

    staging = output_dir.parent / f".{output_dir.name}.staging-{uuid.uuid4().hex}"
    try:
        staging.mkdir()
        _write_output(
            staging,
            active_desc,
            static_dir,
            manifest,
            dataset=dataset,
            release_ready_msk=release_ready_msk,
        )
        problems = verify_dist(
            staging,
            dates=[item.date for item in active_desc],
            active_files=[f"{item.public_id}.json" for item in active_desc],
        )
        if problems:
            raise BuildError(problems)
        file_count = sum(1 for path in staging.rglob("*") if path.is_file())
        _swap_into_place(staging, output_dir)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    return BuildResult(
        output_dir=output_dir,
        editions=tuple(active_desc),
        manifest=manifest,
        file_count=file_count,
    )
