"""Строгий разбор JSON и каноникализация по NewsDigest Data Contract v1.0.

Правила контракта, реализованные здесь:
- UTF-8; BOM и пробельные символы допустимы;
- повторяющиеся ключи объекта отклоняются;
- NaN / Infinity / -Infinity отклоняются;
- непустой текст вне JSON (trailing content) отклоняется;
- корень обязан быть объектом;
- канонический JSON: sort_keys, компактные разделители, UTF-8, без NaN.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass


class StrictJSONError(ValueError):
    """Нарушение правил строгого разбора JSON."""

    def __init__(self, code: str, message: str, *, line: int | None = None, column: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.line = line
        self.column = column

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "line": self.line,
            "column": self.column,
        }


@dataclass(frozen=True)
class Document:
    """Разобранный выпуск вместе с тремя способами его зафиксировать."""

    raw: bytes
    text: str
    data: dict
    raw_sha256: str
    canonical: bytes
    canonical_sha256: str


def sha256_hex(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def canonical_bytes(value: object) -> bytes:
    """Каноническая форма JSON: sort_keys, компактно, UTF-8, без NaN."""
    try:
        text = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        return text.encode("utf-8")
    except ValueError as exc:
        raise StrictJSONError("non_finite_number", "число вне диапазона double в JSON") from exc
    except UnicodeEncodeError as exc:
        raise StrictJSONError("invalid_unicode", "некорректный Unicode surrogate в JSON") from exc


def _reject_duplicates(pairs: list[tuple[str, object]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise StrictJSONError("duplicate_key", f"повторяющийся ключ объекта: {key!r}")
        result[key] = value
    return result


def _reject_constant(token: str) -> None:
    raise StrictJSONError("non_finite_number", f"недопустимое число в JSON: {token}")


def decode_text(raw: bytes) -> str:
    """UTF-8 с необязательным BOM; любая другая кодировка отклоняется."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise StrictJSONError(
            "bad_encoding",
            f"байты не являются корректным UTF-8 (позиция {exc.start}): {exc.reason}",
        ) from exc
    if text.startswith("\ufeff"):
        text = text[1:]
    return text


def _has_surrogate(text: str) -> bool:
    return any(0xD800 <= ord(character) <= 0xDFFF for character in text)


def _validate_tree(value: object, path: str = "") -> None:
    """Отклонить значения, которые нельзя зафиксировать каноническим JSON.

    ``1e999`` разбирается в бесконечность, а escape ``\\ud800`` — в одиночный
    surrogate. Оба случая должны стать контролируемой ошибкой до записи в БД.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            if _has_surrogate(key):
                raise StrictJSONError(
                    "invalid_unicode", f"некорректный Unicode surrogate в ключе объекта {path or '/'}"
                )
            _validate_tree(item, f"{path}/{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _validate_tree(item, f"{path}/{index}")
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise StrictJSONError("non_finite_number", f"число вне диапазона double в {path or '/'}")
    elif isinstance(value, str):
        if _has_surrogate(value):
            raise StrictJSONError("invalid_unicode", f"некорректный Unicode surrogate в {path or '/'}")


def parse(raw: bytes) -> Document:
    """Строгий разбор байтов выпуска."""
    text = decode_text(raw)
    stripped = text.strip()
    if not stripped:
        raise StrictJSONError("empty_document", "документ пуст: JSON отсутствует")
    try:
        data = json.loads(
            stripped,
            object_pairs_hook=_reject_duplicates,
            parse_constant=_reject_constant,
        )
    except json.JSONDecodeError as exc:
        code = "trailing_content" if exc.msg.startswith("Extra data") else "invalid_json"
        raise StrictJSONError(
            code,
            f"некорректный JSON: {exc.msg}",
            line=exc.lineno,
            column=exc.colno,
        ) from exc
    except StrictJSONError:
        raise
    if not isinstance(data, dict):
        raise StrictJSONError(
            "root_not_object",
            f"корень JSON должен быть объектом, получено {type(data).__name__}",
        )
    _validate_tree(data)
    canonical = canonical_bytes(data)
    return Document(
        raw=raw,
        text=text,
        data=data,
        raw_sha256=sha256_hex(raw),
        canonical=canonical,
        canonical_sha256=sha256_hex(canonical),
    )
