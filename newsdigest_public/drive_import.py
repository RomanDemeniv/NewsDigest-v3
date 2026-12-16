"""Импорт публичных выпусков из Google Drive PublicExport без долгоживущих ключей.

Поток аутентификации (всё только в памяти процесса, токены не логируются):

1. GitHub Actions OIDC token (audience провайдера);
2. Google STS token exchange (Workload Identity Federation);
3. IAM Credentials ``generateAccessToken`` для отдельного service account
   с единственной областью ``drive.readonly``.

Перед скачиванием выполняется полный листинг папки PublicExport с защитой от
незавершённых и повторяющихся страниц. Скачиваются только файлы
``public-YYYY-MM-DD-rNNN.json``; проверяются MIME, размер и SHA-256.
Содержимое не печатается; схема и семантика проверяются существующим
публичным валидатором при сборке.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

DRIVE_READONLY_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
STS_TOKEN_URL = "https://sts.googleapis.com/v1/token"
IAM_CREDENTIALS_URL = "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/{account}:generateAccessToken"
DRIVE_FILES_URL = "https://www.googleapis.com/drive/v3/files"

FILE_NAME_RE = re.compile(r"^public-\d{4}-\d{2}-\d{2}-r\d{3}\.json$")
DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# Apps Script создаёт public-*.json как текстовый файл; Drive может вернуть
# text/plain или application/json. Другие MIME-типы запрещены.
ALLOWED_MIME_TYPES = frozenset({"application/json", "text/plain"})
FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
MAX_FILES = 200
MAX_PAGES = 50


class DriveImportError(RuntimeError):
    """Импорт отклонён; токены и содержимое файлов не включаются в сообщение."""


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes


class Transport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        data: bytes | None = None,
        timeout: int = 30,
    ) -> HttpResponse: ...


class UrlLibTransport:
    """Минимальный HTTP-транспорт на стандартной библиотеке."""

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        data: bytes | None = None,
        timeout: int = 30,
    ) -> HttpResponse:
        request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return HttpResponse(response.status, dict(response.headers.items()), response.read())
        except urllib.error.HTTPError as exc:
            body = b""
            try:
                body = exc.read()
            except OSError:
                pass
            return HttpResponse(exc.code, dict(exc.headers.items()) if exc.headers else {}, body)
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise DriveImportError(
                f"сетевая ошибка при обращении к {_safe_url(url)}: {exc.__class__.__name__}"
            ) from exc


@dataclass(frozen=True)
class DriveFile:
    id: str
    name: str
    mime_type: str
    size: int
    sha256: str


@dataclass(frozen=True)
class DownloadedEdition:
    name: str
    size: int
    sha256: str


def _safe_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def _env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise DriveImportError(f"не задана переменная окружения {name}")
    return value


def _parse_json(response: HttpResponse, what: str) -> dict[str, Any]:
    try:
        value = json.loads(response.body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise DriveImportError(f"{what}: ответ не является JSON (HTTP {response.status})") from exc
    if not isinstance(value, dict):
        raise DriveImportError(f"{what}: ожидался JSON-объект (HTTP {response.status})")
    return value


def request_github_oidc_token(
    transport: Transport,
    *,
    actions_id_token_url: str,
    actions_id_token_request_token: str,
    oidc_audience: str,
) -> str:
    separator = "&" if "?" in actions_id_token_url else "?"
    url = actions_id_token_url + separator + urllib.parse.urlencode({"audience": oidc_audience})
    response = transport.request(
        "GET",
        url,
        headers={
            "Authorization": "Bearer " + actions_id_token_request_token,
            "Accept": "application/json",
        },
    )
    if response.status != 200:
        raise DriveImportError(f"GitHub OIDC token request отклонён (HTTP {response.status})")
    data = _parse_json(response, "GitHub OIDC token")
    token = data.get("value")
    if not isinstance(token, str) or not token:
        raise DriveImportError("GitHub OIDC token отсутствует в ответе")
    return token


def exchange_oidc_for_federated_token(
    transport: Transport,
    *,
    oidc_token: str,
    workload_identity_provider: str,
) -> str:
    payload = {
        "audience": "//iam.googleapis.com/" + workload_identity_provider,
        "grantType": "urn:ietf:params:oauth:grant-type:token-exchange",
        "requestedTokenType": "urn:ietf:params:oauth:token-type:access_token",
        "scope": CLOUD_PLATFORM_SCOPE,
        "subjectTokenType": "urn:ietf:params:oauth:token-type:jwt",
        "subjectToken": oidc_token,
    }
    response = transport.request(
        "POST",
        STS_TOKEN_URL,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        data=json.dumps(payload).encode("utf-8"),
    )
    if response.status != 200:
        raise DriveImportError(f"Google STS token exchange отклонён (HTTP {response.status})")
    data = _parse_json(response, "Google STS")
    token = data.get("access_token")
    if not isinstance(token, str) or not token:
        raise DriveImportError("Google STS не вернул access_token")
    return token


def generate_drive_access_token(
    transport: Transport,
    *,
    federated_token: str,
    service_account: str,
    lifetime_seconds: int = 600,
) -> str:
    url = IAM_CREDENTIALS_URL.format(account=urllib.parse.quote(service_account, safe=""))
    payload = {"scope": [DRIVE_READONLY_SCOPE], "lifetime": f"{lifetime_seconds}s"}
    response = transport.request(
        "POST",
        url,
        headers={
            "Authorization": "Bearer " + federated_token,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        data=json.dumps(payload).encode("utf-8"),
    )
    if response.status != 200:
        raise DriveImportError(
            f"IAM Credentials generateAccessToken отклонён (HTTP {response.status})"
        )
    data = _parse_json(response, "IAM Credentials")
    token = data.get("accessToken")
    if not isinstance(token, str) or not token:
        raise DriveImportError("IAM Credentials не вернул accessToken")
    return token


def acquire_drive_access_token(transport: Transport | None = None) -> str:
    """Получить короткоживущий (по умолчанию 600 с) токен service account с drive.readonly."""
    transport = transport or UrlLibTransport()
    actions_url = _env("ACTIONS_ID_TOKEN_REQUEST_URL")
    actions_token = _env("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    provider = _env("GCP_WORKLOAD_IDENTITY_PROVIDER")
    service_account = _env("GCP_SERVICE_ACCOUNT")
    oidc_audience = _env("OIDC_AUDIENCE")
    oidc_token = request_github_oidc_token(
        transport,
        actions_id_token_url=actions_url,
        actions_id_token_request_token=actions_token,
        oidc_audience=oidc_audience,
    )
    federated = exchange_oidc_for_federated_token(
        transport, oidc_token=oidc_token, workload_identity_provider=provider
    )
    return generate_drive_access_token(
        transport, federated_token=federated, service_account=service_account
    )


def list_public_export(
    transport: Transport,
    *,
    access_token: str,
    folder_id: str,
    max_pages: int = MAX_PAGES,
) -> list[dict[str, Any]]:
    """Полный листинг папки с пагинацией и защитой от повторов/неполноты."""
    if not DRIVE_ID_RE.match(folder_id):
        raise DriveImportError("некорректный идентификатор папки PublicExport")
    files: list[dict[str, Any]] = []
    seen_tokens: set[str] = set()
    page_token: str | None = None
    for _ in range(max_pages):
        params = {
            "q": f"'{folder_id}' in parents and trashed = false",
            "pageSize": "100",
            "fields": "nextPageToken,incompleteSearch,files(id,name,mimeType,size,sha256Checksum,parents,trashed)",
        }
        if page_token is not None:
            params["pageToken"] = page_token
        url = DRIVE_FILES_URL + "?" + urllib.parse.urlencode(params)
        response = transport.request(
            "GET", url, headers={"Authorization": "Bearer " + access_token, "Accept": "application/json"}
        )
        if response.status in (401, 403, 404):
            raise DriveImportError(
                f"PublicExport недоступен для чтения (HTTP {response.status}); публикация запрещена"
            )
        if response.status != 200:
            raise DriveImportError(f"листинг PublicExport отклонён (HTTP {response.status})")
        data = _parse_json(response, "Drive files.list")
        if data.get("incompleteSearch") is True:
            raise DriveImportError("листинг PublicExport неполный (incompleteSearch=true)")
        page_files = data.get("files")
        if not isinstance(page_files, list):
            raise DriveImportError("листинг PublicExport не содержит массив files")
        files.extend(item for item in page_files if isinstance(item, dict))
        next_token = data.get("nextPageToken")
        if next_token is None or next_token == "":
            return files
        if not isinstance(next_token, str) or next_token in seen_tokens or next_token == page_token:
            raise DriveImportError("листинг PublicExport вернул повторяющийся или некорректный pageToken")
        seen_tokens.add(next_token)
        page_token = next_token
    raise DriveImportError(f"листинг PublicExport превысил лимит страниц ({max_pages})")


def validate_listing(
    files: list[dict[str, Any]], folder_id: str, *, allow_empty: bool = False
) -> list[DriveFile]:
    """Строго проверить состав PublicExport до скачивания.

    Пустой production PublicExport разрешён только явным флагом allow_empty;
    для integration и demo-путей поведение остаётся строгим.
    """
    if not files:
        if allow_empty:
            return []
        raise DriveImportError("PublicExport пуст: публичных выпусков нет")
    if len(files) > MAX_FILES:
        raise DriveImportError(f"в PublicExport слишком много файлов (>{MAX_FILES})")
    result: list[DriveFile] = []
    names: set[str] = set()
    total_size = 0
    for item in files:
        name = item.get("name")
        mime_type = item.get("mimeType")
        file_id = item.get("id")
        if item.get("trashed") is True:
            raise DriveImportError("в PublicExport обнаружен файл в корзине")
        if mime_type == FOLDER_MIME_TYPE:
            raise DriveImportError("в PublicExport обнаружена вложенная папка — запрещено")
        if not isinstance(name, str) or FILE_NAME_RE.match(name) is None:
            raise DriveImportError("в PublicExport обнаружен неразрешённый файл (допустимы только public-YYYY-MM-DD-rNNN.json)")
        if mime_type not in ALLOWED_MIME_TYPES:
            raise DriveImportError(f"{name}: неразрешённый MIME-тип {mime_type!r}")
        parents = item.get("parents")
        if parents != [folder_id]:
            raise DriveImportError(f"{name}: файл не принадлежит непосредственно PublicExport")
        if name in names:
            raise DriveImportError(f"{name}: дублирующееся имя файла в листинге")
        names.add(name)
        if not isinstance(file_id, str) or not DRIVE_ID_RE.match(file_id):
            raise DriveImportError(f"{name}: некорректный Drive ID")
        raw_size = item.get("size")
        if not isinstance(raw_size, str) or not raw_size.isdigit():
            raise DriveImportError(f"{name}: размер файла отсутствует или некорректен")
        size = int(raw_size)
        if size <= 0 or size > MAX_FILE_BYTES:
            raise DriveImportError(f"{name}: размер файла вне допустимого диапазона")
        total_size += size
        if total_size > MAX_TOTAL_BYTES:
            raise DriveImportError("суммарный размер файлов PublicExport превышает лимит")
        sha256 = item.get("sha256Checksum")
        if not isinstance(sha256, str) or not SHA256_RE.match(sha256):
            raise DriveImportError(f"{name}: SHA-256 файла отсутствует или некорректен")
        result.append(
            DriveFile(id=file_id, name=name, mime_type=mime_type, size=size, sha256=sha256)
        )
    return sorted(result, key=lambda item: item.name)


def _prepare_output_dir(output_dir: Path) -> None:
    if output_dir.is_symlink():
        raise DriveImportError(f"каталог вывода не должен быть символической ссылкой: {output_dir}")
    if output_dir.exists():
        if not output_dir.is_dir():
            raise DriveImportError(f"путь вывода занят не каталогом: {output_dir}")
        if any(output_dir.iterdir()):
            raise DriveImportError(f"каталог вывода должен быть пустым: {output_dir}")
    else:
        output_dir.mkdir(parents=True)


def download_editions(
    transport: Transport,
    *,
    access_token: str,
    files: list[DriveFile],
    output_dir: Path,
    expected_sha256: str = "",
    allow_empty: bool = False,
) -> list[DownloadedEdition]:
    if expected_sha256 and not SHA256_RE.match(expected_sha256):
        raise DriveImportError("expected_sha256 должен быть 64 hex-символами в нижнем регистре")
    if not files:
        if not allow_empty:
            raise DriveImportError("нет файлов для скачивания")
        if expected_sha256:
            raise DriveImportError("expected_sha256 задан, но публичных файлов нет")
        output_dir = Path(output_dir)
        _prepare_output_dir(output_dir)
        return []
    output_dir = Path(output_dir)
    _prepare_output_dir(output_dir)
    downloaded: list[DownloadedEdition] = []
    for item in files:
        url = f"{DRIVE_FILES_URL}/{urllib.parse.quote(item.id, safe='')}?alt=media"
        response = transport.request(
            "GET",
            url,
            headers={"Authorization": "Bearer " + access_token},
        )
        if response.status != 200:
            raise DriveImportError(f"{item.name}: скачивание отклонено (HTTP {response.status})")
        body = response.body
        if len(body) > MAX_FILE_BYTES:
            raise DriveImportError(f"{item.name}: размер скачанного файла превышает лимит")
        if len(body) != item.size:
            raise DriveImportError(
                f"{item.name}: размер скачанного файла не совпадает с метаданными Drive"
            )
        actual_sha = hashlib.sha256(body).hexdigest()
        if actual_sha != item.sha256:
            raise DriveImportError(f"{item.name}: SHA-256 скачанного файла не совпадает с метаданными Drive")
        target = output_dir / item.name
        if target.exists() or target.is_symlink():
            raise DriveImportError(f"{item.name}: файл уже существует в каталоге вывода")
        target.write_bytes(body)
        downloaded.append(DownloadedEdition(name=item.name, size=len(body), sha256=actual_sha))
    if expected_sha256:
        matches = [item for item in downloaded if item.sha256 == expected_sha256]
        if not matches:
            raise DriveImportError("ни один скачанный public-*.json не совпал с expected_sha256")
    return downloaded


def run_import(
    *,
    folder_id: str,
    output_dir: Path,
    expected_sha256: str = "",
    drop_file: str = "",
    allow_empty: bool = False,
    transport: Transport | None = None,
) -> list[DownloadedEdition]:
    if not DRIVE_ID_RE.match(folder_id):
        raise DriveImportError("некорректный идентификатор папки PublicExport")
    if drop_file and FILE_NAME_RE.match(drop_file) is None:
        raise DriveImportError("drop_file должен иметь имя public-YYYY-MM-DD-rNNN.json")
    transport = transport or UrlLibTransport()
    token = acquire_drive_access_token(transport)
    raw_files = list_public_export(transport, access_token=token, folder_id=folder_id)
    files = validate_listing(raw_files, folder_id, allow_empty=allow_empty)
    if drop_file:
        if not any(item.name == drop_file for item in files):
            raise DriveImportError(f"диагностический drop_file не найден в листинге: {drop_file}")
        files = [item for item in files if item.name != drop_file]
        if not files:
            raise DriveImportError("после диагностического исключения не осталось файлов PublicExport")
    return download_editions(
        transport,
        access_token=token,
        files=files,
        output_dir=output_dir,
        expected_sha256=expected_sha256,
        allow_empty=allow_empty,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Скачать public-*.json из Google Drive PublicExport через GitHub OIDC/WIF; "
            "токены остаются только в памяти процесса."
        )
    )
    parser.add_argument("--folder-id", default=os.environ.get("DRIVE_FOLDER_ID", ""))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expected-sha256", default="")
    parser.add_argument("--drop-file", default="")
    parser.add_argument(
        "--allow-empty",
        action="store_true",
        help="разрешить пустой production PublicExport (до первого выпуска)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        downloaded = run_import(
            folder_id=args.folder_id,
            output_dir=args.output,
            expected_sha256=args.expected_sha256,
            drop_file=args.drop_file,
            allow_empty=args.allow_empty,
        )
    except DriveImportError as exc:
        print(f"Импорт PublicExport отклонён; публикация не выполняется. {exc}", file=sys.stderr)
        return 2
    print(f"Импорт PublicExport выполнен: файлов {len(downloaded)}.")
    for item in downloaded:
        print(f"  - {item.name}: {item.size} байт, SHA-256 {item.sha256}")
    if args.expected_sha256:
        print("Ожидаемый SHA-256 подтверждён.")
    if args.drop_file:
        print(f"Диагностический режим: файл {args.drop_file} локально исключён из набора.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
