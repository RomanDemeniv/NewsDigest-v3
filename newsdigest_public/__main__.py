"""CLI сборки: python -m newsdigest_public [--input ...] [--output ...]."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .build import (
    DEFAULT_INPUT,
    DEFAULT_OUTPUT,
    DEFAULT_SCHEMA,
    DEFAULT_STATIC,
    BuildError,
    build_site,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Сборка статического публичного сайта NewsDigest v3 из PublicEdition JSON."
    )
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="каталог публичных выпусков")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="каталог результата (dist)")
    parser.add_argument("--static", type=Path, default=DEFAULT_STATIC, help="каталог разрешённых ассетов")
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA, help="файл публичной JSON Schema")
    parser.add_argument(
        "--previous-manifest",
        type=Path,
        default=None,
        help="доверенный manifest предыдущей публикации; по умолчанию берётся из output/data/manifest.json",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = build_site(
            input_dir=args.input,
            output_dir=args.output,
            static_dir=args.static,
            schema_path=args.schema,
            previous_manifest=args.previous_manifest,
        )
    except BuildError as exc:
        print("Сборка отклонена; предыдущая корректная сборка не изменена.", file=sys.stderr)
        for problem in exc.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 2
    print(f"Сборка завершена: файлов {result.file_count}, активных выпусков {len(result.editions)}.")
    for edition in sorted(result.editions, key=lambda item: item.date):
        print(
            f"  - {edition.date}: r{edition.revision:03d} "
            f"({len(edition.data.get('events', []))} материалов)"
        )
    print(f"Результат: {result.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
