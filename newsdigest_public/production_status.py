"""Контроль актуальности production-выпуска по manifest и времени МСК.

Модуль не публикует данные и не заменяет содержательную проверку. Он различает
окончание редакционного окна (06:50 МСК) и настраиваемое ожидаемое время
готовности выпуска (по умолчанию 09:00 МСК). Отсутствие выпуска за сегодня до
времени готовности считается ожиданием, а не задержкой.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from .strict_json import StrictJSONError, parse
from .validation import MOSCOW, PUBLICATION_DEADLINE_MSK, parse_date

DEFAULT_RELEASE_READY_MSK = "09:00"


def _minutes(value: str, label: str) -> int:
    if len(value) != 5 or value[2] != ":":
        raise ValueError(f"{label} должен быть в формате HH:MM")
    hours = int(value[:2])
    minutes = int(value[3:])
    if hours < 0 or hours > 23 or minutes < 0 or minutes > 59:
        raise ValueError(f"{label} должен быть в формате HH:MM")
    return hours * 60 + minutes


def evaluate_production_status(
    manifest: dict,
    now: dt.datetime,
    *,
    release_ready_msk: str = DEFAULT_RELEASE_READY_MSK,
) -> dict:
    """Вернуть код отсутствия/ожидания/задержки production-выпуска."""
    if now.tzinfo is None:
        raise ValueError("now должен содержать часовой пояс")
    now = now.astimezone(MOSCOW)
    ready_minutes = _minutes(release_ready_msk, "время готовности выпуска")
    window_minutes = (
        PUBLICATION_DEADLINE_MSK.hour * 60 + PUBLICATION_DEADLINE_MSK.minute
    )
    if ready_minutes < window_minutes:
        raise ValueError("время готовности не может быть раньше окончания редакционного окна")
    ready = f"{ready_minutes // 60:02d}:{ready_minutes % 60:02d}"
    window_end = PUBLICATION_DEADLINE_MSK.strftime("%H:%M")
    latest_value = manifest.get("latest_date")
    if latest_value is None:
        return {
            "code": "no_publication",
            "label": "Выпусков нет",
            "latest_date": None,
            "today": now.date().isoformat(),
            "window_end_msk": window_end,
            "release_ready_msk": ready,
            "note": "Производственные выпуски ещё не опубликованы.",
        }
    if not isinstance(latest_value, str):
        raise ValueError("latest_date должен быть строкой даты или null")
    latest_date = parse_date(latest_value)
    today = now.date()
    yesterday = today - dt.timedelta(days=1)
    if latest_date == today:
        code = "ok"
        label = "Опубликован"
        note = f"Выпуск за сегодня опубликован ({latest_date.isoformat()})."
    elif latest_date > today:
        code = "future"
        label = "Дата в будущем"
        note = f"Последний выпуск датирован будущим числом: {latest_date.isoformat()}."
    elif latest_date == yesterday and now.hour * 60 + now.minute < ready_minutes:
        code = "waiting"
        label = "Ожидается"
        note = (
            f"Редакционное окно заканчивается в {window_end} МСК; ожидаемое время готовности — "
            f"{ready} МСК. До него выпуск за сегодня не считается задержкой."
        )
    else:
        code = "delayed"
        label = "Задержка"
        note = (
            f"После {ready} МСК выпуск за сегодня не опубликован. Редакционное окно "
            f"закончилось в {window_end} МСК. Последний доступный выпуск — "
            f"{latest_date.isoformat()}."
        )
    return {
        "code": code,
        "label": label,
        "latest_date": latest_value,
        "today": today.isoformat(),
        "window_end_msk": window_end,
        "release_ready_msk": ready,
        "note": note,
    }


def load_status(
    manifest_path: Path,
    now: dt.datetime | None = None,
    *,
    release_ready_msk: str = DEFAULT_RELEASE_READY_MSK,
) -> dict:
    document = parse(Path(manifest_path).read_bytes())
    if not isinstance(document.data, dict):
        raise ValueError("manifest должен быть объектом")
    return evaluate_production_status(
        document.data,
        now or dt.datetime.now(tz=MOSCOW),
        release_ready_msk=release_ready_msk,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Проверить отсутствие или задержку production-выпуска по manifest."
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--release-ready-msk", default=DEFAULT_RELEASE_READY_MSK)
    parser.add_argument(
        "--now",
        default="",
        help="необязательное время RFC 3339; по умолчанию текущее время МСК",
    )
    parser.add_argument(
        "--fail-on-delayed",
        action="store_true",
        help="вернуть код 2 при задержке (для явного контроля)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        now = dt.datetime.fromisoformat(args.now) if args.now else None
        result = load_status(
            args.manifest,
            now,
            release_ready_msk=args.release_ready_msk,
        )
    except (OSError, StrictJSONError, ValueError) as exc:
        print(f"Проверка production-статуса отклонена: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.fail_on_delayed and result["code"] == "delayed":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
