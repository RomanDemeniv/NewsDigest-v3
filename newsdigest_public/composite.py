"""Composite-сборка GitHub Pages: демо-корень + независимый ``/integration/``.

GitHub Pages заменяет опубликованный сайт целиком, поэтому корневой
демонстрационный namespace и интеграционный namespace обязаны собираться в
один артефакт, но с независимыми входными данными, manifest и историей.
``/production/`` зарезервирован и на этом этапе не собирается и не
публикуется.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

from .build import (
    DEFAULT_INPUT as DEFAULT_DEMO_INPUT,
    DEFAULT_SCHEMA,
    DEFAULT_STATIC,
    BuildError,
    build_site,
)
from .verify import (
    INTEGRATION_MOUNT,
    RESERVED_PRODUCTION_MOUNT,
    verify_composite_dist,
)

ROOT_NAMESPACE = ""
RESERVED_NAMESPACES = (RESERVED_PRODUCTION_MOUNT,)
PUBLISHED_NAMESPACES = (ROOT_NAMESPACE, INTEGRATION_MOUNT)


@dataclass(frozen=True)
class CompositeBuildResult:
    output_dir: Path
    root_manifest: dict
    integration_manifest: dict
    file_count: int


def _guard_output(
    output_dir: Path,
    input_dirs: tuple[Path, ...],
    static_dir: Path,
    schema_path: Path,
) -> None:
    output = output_dir.resolve()
    for protected in (*input_dirs, static_dir, schema_path.parent):
        resolved = protected.resolve()
        if output == resolved or output.is_relative_to(resolved) or resolved.is_relative_to(output):
            raise BuildError(
                f"каталог результатов {output_dir} не должен совпадать с исходными данными или содержать их"
            )
    if output.exists() and (output.is_symlink() or not output.is_dir()):
        raise BuildError(f"путь результатов занят не каталогом: {output_dir}")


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


def _manifest_editions(manifest: dict) -> tuple[list[str], list[str]]:
    editions = manifest["editions"]
    return (
        [item["date"] for item in editions],
        [item["active_file"] for item in editions],
    )


def build_composite_site(
    *,
    integration_input_dir: Path,
    output_dir: Path,
    demo_input_dir: Path = DEFAULT_DEMO_INPUT,
    static_dir: Path = DEFAULT_STATIC,
    schema_path: Path = DEFAULT_SCHEMA,
    root_previous_manifest: Path | None = None,
    integration_previous_manifest: Path | None = None,
) -> CompositeBuildResult:
    """Собрать единый сайт: демо-корень и ``integration/`` с независимой историей.

    Обе сборки выполняются в отдельных временных каталогах и проверяются
    независимо; итоговый composite dist заменяет предыдущий только после
    успешной проверки allow-list, манифестов и ссылок.
    """
    integration_input_dir = Path(integration_input_dir)
    output_dir = Path(output_dir)
    demo_input_dir = Path(demo_input_dir)
    static_dir = Path(static_dir)
    schema_path = Path(schema_path)

    if not integration_input_dir.is_dir():
        raise BuildError(f"каталог интеграционных выпусков не найден: {integration_input_dir}")
    _guard_output(output_dir, (demo_input_dir, integration_input_dir), static_dir, schema_path)

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = output_dir.parent / f".{output_dir.name}.composite-staging-{uuid.uuid4().hex}"
    site = staging / "site"
    integration_build = staging / "integration-build"
    try:
        staging.mkdir()
        root_result = build_site(
            input_dir=demo_input_dir,
            output_dir=site,
            static_dir=static_dir,
            schema_path=schema_path,
            previous_manifest=root_previous_manifest,
        )
        integration_result = build_site(
            input_dir=integration_input_dir,
            output_dir=integration_build,
            static_dir=static_dir,
            schema_path=schema_path,
            previous_manifest=integration_previous_manifest,
        )
        if (site / INTEGRATION_MOUNT).exists():
            raise BuildError("корневой namespace уже содержит integration/ — смешивание запрещено")
        integration_build.rename(site / INTEGRATION_MOUNT)

        root_dates, root_files = _manifest_editions(root_result.manifest)
        integration_dates, integration_files = _manifest_editions(integration_result.manifest)
        problems = verify_composite_dist(
            site,
            root_dates=root_dates,
            root_active_files=root_files,
            integration_dates=integration_dates,
            integration_active_files=integration_files,
        )
        if problems:
            raise BuildError(problems)
        file_count = sum(1 for path in site.rglob("*") if path.is_file())
        _swap_into_place(site, output_dir)
        shutil.rmtree(staging, ignore_errors=True)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    return CompositeBuildResult(
        output_dir=output_dir,
        root_manifest=root_result.manifest,
        integration_manifest=integration_result.manifest,
        file_count=file_count,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Сборка composite-сайта NewsDigest v3: демонстрационный корень и "
            "независимый /integration/. /production/ зарезервирован и не собирается."
        )
    )
    parser.add_argument("--demo-input", type=Path, default=DEFAULT_DEMO_INPUT, help="каталог демо-выпусков")
    parser.add_argument("--integration-input", type=Path, required=True, help="каталог интеграционных выпусков")
    parser.add_argument("--output", type=Path, required=True, help="каталог composite результата")
    parser.add_argument("--static", type=Path, default=DEFAULT_STATIC, help="каталог разрешённых ассетов")
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA, help="файл публичной JSON Schema")
    parser.add_argument(
        "--root-previous-manifest",
        type=Path,
        default=None,
        help="доверенный manifest предыдущей публикации корневого namespace",
    )
    parser.add_argument(
        "--integration-previous-manifest",
        type=Path,
        default=None,
        help="доверенный manifest предыдущей публикации /integration/ (только при bootstrap)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = build_composite_site(
            integration_input_dir=args.integration_input,
            output_dir=args.output,
            demo_input_dir=args.demo_input,
            static_dir=args.static,
            schema_path=args.schema,
            root_previous_manifest=args.root_previous_manifest,
            integration_previous_manifest=args.integration_previous_manifest,
        )
    except BuildError as exc:
        print("Composite-сборка отклонена; предыдущая корректная сборка не изменена.", file=sys.stderr)
        for problem in exc.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 2
    root_dates, _ = _manifest_editions(result.root_manifest)
    integration_dates, _ = _manifest_editions(result.integration_manifest)
    print(
        f"Composite-сборка завершена: файлов {result.file_count}, "
        f"демо-дат {len(root_dates)}, интеграционных дат {len(integration_dates)}."
    )
    print(f"Результат: {result.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
