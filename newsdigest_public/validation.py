"""Проверка PublicEdition v1.0: схема, allow-list и прикладные правила.

Структурная проверка — JSON Schema Draft 2020-12 из
``schema/public-edition.schema.json`` с собственными строгими проверками
форматов и типов. Дополнительно проверяются правила, которые схема не
выражает: суточное окно 06:50–06:50 МСК и московская дата выпуска,
идентификатор и цепочка ревизий, уникальность и разрешимость ссылок, границы
source_ref, пустые строки, а также безопасность URL без вывода их значений
в сообщения об ошибках.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote_plus, urlsplit

from jsonschema import Draft202012Validator, FormatChecker, validators

SUPPORTED_PUBLIC_SCHEMA_VERSION = "1.0"
MOSCOW = dt.timezone(dt.timedelta(hours=3))  # МСК: фиксированный UTC+3
WINDOW_END_MSK = dt.time(6, 50)
DAILY_WINDOW = dt.timedelta(hours=24)
# В отсутствие отдельного поля времени публикации задержка считается после
# закрытия установленного суточного окна 06:50–06:50 МСК.
PUBLICATION_DEADLINE_MSK = WINDOW_END_MSK

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})T(?P<time>\d{2}:\d{2}:\d{2})(?:\.\d+)?(?P<offset>Z|[+-]\d{2}:\d{2})$"
)
_PUBLIC_ID_RE = re.compile(r"^public-(?P<date>\d{4}-\d{2}-\d{2})-r(?P<revision>\d{3})$")
_ABSOLUTE_URL_RE = re.compile(r"^https?://", re.IGNORECASE)

_URL_FIELD_NAMES = frozenset({"url", "source_url"})
# Нормализованные имена параметров (без регистра и разделителей), значения
# которых нельзя публиковать в URL. Значения в сообщения об ошибках не попадают.
_SENSITIVE_URL_PARAMETERS = {
    "token": "token",
    "accesstoken": "access_token",
    "refreshtoken": "refresh_token",
    "idtoken": "id_token",
    "authtoken": "auth_token",
    "bearertoken": "bearer_token",
    "bearer": "bearer",
    "apikey": "api_key",
    "xapikey": "x-api-key",
    "key": "key",
    "password": "password",
    "passwd": "password",
    "pwd": "password",
    "pass": "password",
    "passphrase": "passphrase",
    "secret": "secret",
    "clientsecret": "client_secret",
    "privatekey": "private_key",
    "signature": "signature",
    "sig": "sig",
    "oauthsignature": "oauth_signature",
    "authorization": "authorization",
    "auth": "auth",
    "session": "session",
    "sessionid": "session_id",
    "jwt": "jwt",
    "credential": "credential",
    "credentials": "credentials",
    "samlresponse": "samlresponse",
    "assertion": "assertion",
    "code": "code",
    "ticket": "ticket",
}
# Расширения известных имён: x-amz-signature, auth_token, csrf_token и т. п.
_SENSITIVE_URL_KEYWORDS = (
    ("token", "token"),
    ("secret", "secret"),
    ("password", "password"),
    ("passwd", "password"),
    ("signature", "signature"),
    ("credential", "credential"),
    ("apikey", "api_key"),
    ("accesskey", "access_key"),
    ("privatekey", "private_key"),
)

# Поля, которые не входят в публичный allow-list. Схема и так запрещает
# неизвестные ключи; явный список нужен для понятной ошибки и защиты от
# случайного переноса приватной семантики Data Contract v1.0.
FORBIDDEN_KEYS = frozenset(
    {
        "personal_relevance",
        "personal_profile",
        "reader_profile",
        "reader_interests",
        "personal_notes",
        "provider",
        "doc_id",
        "document_id",
        "drive_doc_id",
        "drive_file_id",
        "folder_id",
        "file_id",
        "private_id",
        "internal_id",
        "db_id",
        "source_document_id",
        "import_id",
        "supports",
        "story_hint",
        "watchpoints",
        "coverage",
        "outside_window_reason",
        "prompt",
        "prompts",
        "system_prompt",
        "selection_rationale",
        "editorial_weights",
        "raw",
        "canonical",
        "sqlite",
        "logs",
        "diagnostics",
        "telegram",
        "telegram_user_id",
        "user_id",
        "oauth",
        "token",
        "access_token",
        "refresh_token",
        "client_secret",
        "secret",
        "credentials",
        "proxy",
        "local_path",
        "windows_path",
        "hostname",
        "username",
    }
)


class PublicSchemaError(RuntimeError):
    """Схема публичного выпуска отсутствует или непригодна."""


@dataclass(frozen=True)
class Problem:
    """Одна проблема валидации: путь в JSON, код, безопасный текст."""

    path: str
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.path or '/'}: {self.message}"


# --------------------------------------------------------------------------- форматы


def parse_date(value: str) -> dt.date:
    if not _DATE_RE.match(value):
        raise ValueError(f"не ISO-дата: {value!r}")
    return dt.date.fromisoformat(value)


def parse_datetime(value: str) -> dt.datetime:
    match = _DATETIME_RE.match(value)
    if not match:
        raise ValueError(f"не RFC 3339 date-time с offset: {value!r}")
    offset = match.group("offset")
    if offset != "Z":
        hours, minutes = int(offset[1:3]), int(offset[4:6])
        if hours > 23 or minutes > 59:
            raise ValueError(f"некорректный offset в date-time: {value!r}")
    iso = value[:-1] + "+00:00" if value.endswith("Z") else value
    return dt.datetime.fromisoformat(iso)


def _safe_check(function) -> bool:
    try:
        function()
    except (ValueError, TypeError):
        return False
    return True


def _check_date(value: object) -> bool:
    return isinstance(value, str) and bool(_DATE_RE.match(value)) and _safe_check(lambda: parse_date(value))


def _check_datetime(value: object) -> bool:
    return isinstance(value, str) and bool(_DATETIME_RE.match(value)) and _safe_check(lambda: parse_datetime(value))


def _sensitive_url_parameters(query_or_fragment: str) -> set[str]:
    names: set[str] = set()
    for part in re.split(r"[&;]", query_or_fragment):
        raw_name = part.split("=", 1)[0]
        decoded = unquote_plus(raw_name).strip().casefold()
        normalized = re.sub(r"[^a-z0-9]", "", decoded)
        canonical = _SENSITIVE_URL_PARAMETERS.get(normalized)
        if canonical is None:
            for keyword, keyword_canonical in _SENSITIVE_URL_KEYWORDS:
                if keyword in normalized:
                    canonical = keyword_canonical
                    break
        if canonical is not None:
            names.add(canonical)
    return names


def _url_safety_issues(value: str) -> list[tuple[str, str]]:
    """Вернуть безопасные причины отказа; значение URL в текст не попадает."""
    if any(ch.isspace() or unicodedata.category(ch) == "Cc" for ch in value):
        return [("url_unsafe_characters", "URL содержит управляющие или пробельные символы")]
    if "\\" in value:
        return [("url_backslash", "URL содержит недопустимый обратный слэш")]
    if not _ABSOLUTE_URL_RE.match(value):
        return [("url_scheme", "URL должен начинаться с http:// или https://")]
    try:
        parts = urlsplit(value)
        _ = parts.port
    except ValueError:
        return [("url_invalid", "URL не разбирается как корректный HTTP(S)-адрес")]
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return [("url_invalid", "URL не является абсолютным HTTP(S)-адресом")]

    issues: list[tuple[str, str]] = []
    if "@" in parts.netloc:
        issues.append(("url_userinfo", "URL не должен содержать userinfo (логин или пароль)"))
    sensitive = _sensitive_url_parameters(parts.query) | _sensitive_url_parameters(parts.fragment)
    if sensitive:
        issues.append(
            (
                "url_sensitive_parameter",
                "URL содержит чувствительные параметры: "
                + ", ".join(sorted(sensitive))
                + " (значения скрыты)",
            )
        )
    return issues


def _check_uri(value: object) -> bool:
    if not isinstance(value, str):
        return False
    return not _url_safety_issues(value)


_CHECKS = dict(FormatChecker.checkers)
_CHECKS["date"] = (_check_date, ())
_CHECKS["date-time"] = (_check_datetime, ())
_CHECKS["uri"] = (_check_uri, ())


class _PublicFormatChecker(FormatChecker):
    checkers = _CHECKS


def _is_strict_integer(_checker, instance: object) -> bool:
    """JSON Schema считает 2.0 целым; для ревизий и индексов это недопустимо."""
    return isinstance(instance, int) and not isinstance(instance, bool)


_StrictValidator = validators.extend(
    Draft202012Validator,
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine("integer", _is_strict_integer),
)


# --------------------------------------------------------------------------- схема


def load_schema(schema_path: Path) -> dict:
    if not schema_path.is_file():
        raise PublicSchemaError(f"не найден файл публичной схемы: {schema_path}")
    try:
        schema = json.loads(schema_path.read_text("utf-8"))
    except json.JSONDecodeError as exc:
        raise PublicSchemaError(f"публичная схема не разбирается как JSON: {exc}") from exc
    try:
        Draft202012Validator.check_schema(schema)
    except Exception as exc:  # jsonschema.SchemaError и его наследники
        raise PublicSchemaError(f"публичная схема не является корректной JSON Schema: {exc}") from exc
    return schema


def public_id_for(date: str, revision: int) -> str:
    return f"public-{date}-r{revision:03d}"


def parse_public_id(value: object) -> tuple[str, int] | None:
    if not isinstance(value, str):
        return None
    match = _PUBLIC_ID_RE.match(value)
    if not match:
        return None
    return match.group("date"), int(match.group("revision"))


# --------------------------------------------------------------------------- находки


def _pointer(*parts: object) -> str:
    return "".join("/" + str(part) for part in parts)


def _is_url_field_path(path: object) -> bool:
    try:
        return bool(path) and path[-1] in _URL_FIELD_NAMES
    except (KeyError, IndexError, TypeError):
        return False


def _structural_findings(schema: dict, data: dict) -> list[Problem]:
    findings: list[Problem] = []
    validator = _StrictValidator(schema, format_checker=_PublicFormatChecker())
    for error in validator.iter_errors(data):
        # Ошибки URL-полей содержат исходное значение. Их формирует отдельная
        # проверка ниже, которая не выводит URL и значения чувствительных
        # параметров в сообщения.
        if _is_url_field_path(error.absolute_path):
            continue
        path = _pointer(*error.absolute_path) if error.absolute_path else ""
        message = error.message if len(error.message) <= 400 else error.message[:397] + "..."
        findings.append(Problem(path, "schema", message))
    return findings


def _forbidden_key_findings(data: object) -> list[Problem]:
    findings: list[Problem] = []

    def walk(value: object, path: str) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                child = f"{path}/{key}"
                if key in FORBIDDEN_KEYS:
                    findings.append(
                        Problem(child, "forbidden_field", "поле не входит в публичный allow-list")
                    )
                walk(item, child)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}/{index}")

    walk(data, "")
    return findings


def _blank_string_findings(data: object) -> list[Problem]:
    findings: list[Problem] = []

    def walk(value: object, path: str) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                walk(item, f"{path}/{key}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}/{index}")
        elif isinstance(value, str) and not value.strip():
            findings.append(Problem(path, "blank_text", "текстовое поле пустое или состоит только из пробелов"))

    walk(data, "")
    return findings


def _url_findings(data: object) -> list[Problem]:
    findings: list[Problem] = []

    def walk(value: object, path: tuple[object, ...]) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                child_path = (*path, key)
                if key in _URL_FIELD_NAMES:
                    if not isinstance(item, str):
                        findings.append(
                            Problem(_pointer(*child_path), "url_type", "URL должен быть строкой")
                        )
                    else:
                        for code, message in _url_safety_issues(item):
                            findings.append(Problem(_pointer(*child_path), code, message))
                walk(item, child_path)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, (*path, index))

    walk(data, ())
    return findings


def _check_edition(edition: dict, publication: dict) -> list[Problem]:
    findings: list[Problem] = []
    start_raw, end_raw = edition.get("window_start"), edition.get("window_end")
    start = end = None
    if isinstance(start_raw, str) and isinstance(end_raw, str):
        try:
            start, end = parse_datetime(start_raw), parse_datetime(end_raw)
        except ValueError:
            start = end = None
        if start is not None and end is not None and not start < end:
            findings.append(
                Problem(
                    "/edition/window_start",
                    "window_order",
                    f"window_start {start_raw} не раньше window_end {end_raw}",
                )
            )
        if start is not None and end is not None:
            start_msk = start.astimezone(MOSCOW)
            end_msk = end.astimezone(MOSCOW)
            if (
                end - start != DAILY_WINDOW
                or start_msk.time() != WINDOW_END_MSK
                or end_msk.time() != WINDOW_END_MSK
            ):
                findings.append(
                    Problem(
                        "/edition/window_start",
                        "window_schedule",
                        "окно выпуска должно быть 06:50–06:50 МСК длительностью 24 часа",
                    )
                )
    date = edition.get("date")
    if isinstance(date, str) and end is not None:
        expected = end.astimezone(MOSCOW).date().isoformat()
        if date != expected:
            findings.append(
                Problem(
                    "/edition/date",
                    "edition_date_mismatch",
                    f"edition.date={date} не совпадает с московской датой window_end ({expected})",
                )
            )

    revision = edition.get("revision")
    public_id = edition.get("public_id")
    if isinstance(date, str) and isinstance(revision, int) and not isinstance(revision, bool) and isinstance(public_id, str):
        expected_id = public_id_for(date, revision)
        if public_id != expected_id:
            findings.append(
                Problem(
                    "/edition/public_id",
                    "public_id_mismatch",
                    f"public_id={public_id!r} не соответствует дате и ревизии ({expected_id})",
                )
            )
        supersedes = publication.get("supersedes")
        if revision == 1:
            if supersedes is not None:
                findings.append(
                    Problem(
                        "/publication/supersedes",
                        "revision_chain",
                        "первая ревизия не может заменять предыдущую",
                    )
                )
        else:
            expected_previous = public_id_for(date, revision - 1)
            if supersedes != expected_previous:
                findings.append(
                    Problem(
                        "/publication/supersedes",
                        "revision_chain",
                        f"ревизия {revision} должна заменять {expected_previous}",
                    )
                )

    published_raw = publication.get("published_at")
    published = None
    if isinstance(published_raw, str):
        try:
            published = parse_datetime(published_raw)
        except ValueError:
            published = None
    if published is not None and end is not None and published < end:
        findings.append(
            Problem(
                "/publication/published_at",
                "published_before_window_end",
                "published_at раньше конца отчётного окна",
            )
        )
    return findings


def _event_source_count(event: dict) -> int:
    sources = event.get("sources")
    return len(sources) if isinstance(sources, list) else 0


def _check_events(events: list) -> list[Problem]:
    findings: list[Problem] = []
    seen_ids: set[str] = set()
    duplicate_ids: list[str] = []
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            continue
        event_id = event.get("id")
        if isinstance(event_id, str):
            if event_id in seen_ids and event_id not in duplicate_ids:
                duplicate_ids.append(event_id)
            seen_ids.add(event_id)
        topic = event.get("topic")
        related = event.get("related_topics")
        if isinstance(topic, str) and isinstance(related, list) and topic in related:
            findings.append(
                Problem(
                    _pointer("events", index, "related_topics"),
                    "topic_in_related_topics",
                    f"related_topics содержит собственный topic {topic!r}",
                )
            )
        metrics = event.get("metrics")
        if isinstance(metrics, list):
            count = _event_source_count(event)
            for position, metric in enumerate(metrics):
                if not isinstance(metric, dict):
                    continue
                source_ref = metric.get("source_ref")
                if isinstance(source_ref, bool) or not isinstance(source_ref, int):
                    continue
                if not 0 <= source_ref < count:
                    findings.append(
                        Problem(
                            _pointer("events", index, "metrics", position, "source_ref"),
                            "source_ref_out_of_range",
                            f"source_ref={source_ref} вне границ sources (всего {count})",
                        )
                    )
    if duplicate_ids:
        findings.append(
            Problem(
                "/events",
                "duplicate_event_id",
                f"повторяющиеся публичные id событий: {', '.join(duplicate_ids)}",
            )
        )
    return findings


def _check_references(data: dict, events: list) -> list[Problem]:
    ids = {
        event["id"]
        for event in events
        if isinstance(event, dict) and isinstance(event.get("id"), str)
    }
    findings: list[Problem] = []

    def check(container: object, path: tuple) -> None:
        if not isinstance(container, dict):
            return
        event_ids = container.get("event_ids")
        if not isinstance(event_ids, list):
            return
        for position, event_id in enumerate(event_ids):
            if isinstance(event_id, str) and event_id not in ids:
                findings.append(
                    Problem(
                        _pointer(*path, "event_ids", position),
                        "unresolved_event_id",
                        f"ссылка {event_id!r} не разрешается в событиях выпуска",
                    )
                )

    trends = data.get("trends")
    if isinstance(trends, list):
        for index, trend in enumerate(trends):
            check(trend, ("trends", index))
    calendar = data.get("calendar")
    if isinstance(calendar, list):
        for index, item in enumerate(calendar):
            check(item, ("calendar", index))
    return findings


def validate_edition(schema: dict, data: dict) -> list[Problem]:
    """Вернуть все находки. Пустой список — выпуск пригоден к публикации."""
    findings: list[Problem] = []
    findings.extend(_forbidden_key_findings(data))
    findings.extend(_structural_findings(schema, data))
    findings.extend(_blank_string_findings(data))
    findings.extend(_url_findings(data))
    edition = data.get("edition")
    edition = edition if isinstance(edition, dict) else {}
    publication = data.get("publication")
    publication = publication if isinstance(publication, dict) else {}
    findings.extend(_check_edition(edition, publication))
    events = data.get("events")
    events = events if isinstance(events, list) else []
    findings.extend(_check_events(events))
    findings.extend(_check_references(data, events))
    return findings
