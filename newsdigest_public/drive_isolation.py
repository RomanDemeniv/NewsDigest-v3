"""Фактическая проверка минимальных прав service account в Google Drive.

На GitHub runner с токеном service account (``drive.readonly``) проверяются:

- PublicExport доступен только на чтение: capabilities.canEdit/canShare/
  canAddChildren/canTrash = false, canListChildren = true;
- ACL папки и публичных файлов содержит только владельца и service account
  с ролью reader;
- чтение Incoming, Review и других закрытых ресурсов запрещено (HTTP 403/404);
- изменение имени папки/файла запрещено (ожидается HTTP 403).

Приватное содержимое не скачивается и не печатается; выводятся только
статусы, роли и имена публичных файлов.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
from dataclasses import dataclass
from typing import Any

from .drive_import import (
    DRIVE_FILES_URL,
    DRIVE_ID_RE,
    DriveImportError,
    HttpResponse,
    Transport,
    UrlLibTransport,
    _env,
    _parse_json,
    acquire_drive_access_token,
    list_public_export,
    validate_listing,
)

FOLDER_FIELDS = (
    "id,name,mimeType,trashed,"
    "capabilities(canEdit,canShare,canTrash,canAddChildren,canListChildren,canRemoveChildren,canDownload)"
)
FILE_FIELDS = "id,name,mimeType,trashed,capabilities(canEdit,canShare,canTrash,canDownload,canAddChildren)"
PERMISSION_FIELDS = "permissions(id,type,role,emailAddress,domain)"


@dataclass(frozen=True)
class IsolationReport:
    folder_status: int
    folder_capabilities: dict[str, bool]
    folder_acl_readable: bool
    folder_permissions: list[dict[str, str]]
    public_file_count: int
    file_checks: list[dict[str, Any]]
    forbidden_checks: list[dict[str, Any]]
    write_probes: list[dict[str, Any]]
    problems: list[str]


def _json_request(
    transport: Transport,
    method: str,
    url: str,
    *,
    access_token: str,
    body: dict[str, Any] | None = None,
) -> HttpResponse:
    headers = {"Authorization": "Bearer " + access_token, "Accept": "application/json"}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    return transport.request(method, url, headers=headers, data=data)


def _permission_summary(
    permissions: list[dict[str, Any]], service_account: str
) -> tuple[list[dict[str, str]], list[str]]:
    problems: list[str] = []
    summary: list[dict[str, str]] = []
    for permission in permissions:
        if not isinstance(permission, dict):
            problems.append("ACL содержит некорректную запись")
            continue
        permission_type = str(permission.get("type", ""))
        role = str(permission.get("role", ""))
        email = permission.get("emailAddress")
        is_owner = permission_type == "user" and role == "owner" and email != service_account
        is_service_account_reader = (
            permission_type == "user" and role == "reader" and email == service_account
        )
        summary.append(
            {
                "type": permission_type,
                "role": role,
                "is_service_account": "yes" if is_service_account_reader else "no",
                "is_owner": "yes" if is_owner else "no",
            }
        )
        if not (is_owner or is_service_account_reader):
            problems.append("ACL содержит постороннюю или избыточную запись доступа")
    return summary, problems


def _forbidden_ids(raw: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise DriveImportError("forbidden IDs должны иметь вид label=id,label=id")
        label, value = part.split("=", 1)
        label = label.strip()
        value = value.strip()
        if not label or not DRIVE_ID_RE.match(value):
            raise DriveImportError("некорректная запись forbidden IDs")
        if label in result:
            raise DriveImportError(f"повторяющаяся метка forbidden ID: {label}")
        result[label] = value
    if not result:
        raise DriveImportError("список forbidden IDs пуст")
    return result


def run_isolation_checks(
    *,
    folder_id: str,
    forbidden: dict[str, str],
    allow_empty: bool = False,
    transport: Transport | None = None,
) -> IsolationReport:
    if not DRIVE_ID_RE.match(folder_id):
        raise DriveImportError("некорректный идентификатор папки PublicExport")
    transport = transport or UrlLibTransport()
    service_account = _env("GCP_SERVICE_ACCOUNT")
    token = acquire_drive_access_token(transport)
    problems: list[str] = []

    folder_response = _json_request(
        transport,
        "GET",
        f"{DRIVE_FILES_URL}/{urllib.parse.quote(folder_id, safe='')}?fields={urllib.parse.quote(FOLDER_FIELDS)}",
        access_token=token,
    )
    if folder_response.status != 200:
        raise DriveImportError(f"PublicExport недоступен для service account (HTTP {folder_response.status})")
    folder = _parse_json(folder_response, "Drive folder metadata")
    if folder.get("mimeType") != "application/vnd.google-apps.folder":
        problems.append("PublicExport не является папкой Drive")
    if folder.get("trashed") is True:
        problems.append("PublicExport находится в корзине")
    capabilities = folder.get("capabilities")
    capabilities = capabilities if isinstance(capabilities, dict) else {}
    folder_capabilities = {str(key): bool(value) for key, value in capabilities.items()}
    for required_false in ("canEdit", "canShare", "canTrash", "canAddChildren", "canRemoveChildren"):
        if folder_capabilities.get(required_false) is not False:
            problems.append(f"PublicExport: capability {required_false} должна быть false")
    if folder_capabilities.get("canListChildren") is not True:
        problems.append("PublicExport: capability canListChildren должна быть true")

    permissions_response = _json_request(
        transport,
        "GET",
        f"{DRIVE_FILES_URL}/{urllib.parse.quote(folder_id, safe='')}/permissions?fields={urllib.parse.quote(PERMISSION_FIELDS)}",
        access_token=token,
    )
    folder_permissions: list[dict[str, str]] = []
    folder_acl_readable = False
    if permissions_response.status == 200:
        folder_acl_readable = True
        permissions_data = _parse_json(permissions_response, "Drive folder permissions")
        folder_permissions_raw = permissions_data.get("permissions")
        if not isinstance(folder_permissions_raw, list):
            raise DriveImportError("Drive permissions.list не вернул массив permissions")
        folder_permissions, acl_problems = _permission_summary(folder_permissions_raw, service_account)
        problems.extend("PublicExport ACL: " + item for item in acl_problems)
        if not any(
            item["role"] == "reader" and item["is_service_account"] == "yes"
            for item in folder_permissions
        ):
            problems.append("PublicExport ACL: у service account нет роли reader")
        if not any(item["is_owner"] == "yes" for item in folder_permissions):
            problems.append("PublicExport ACL: владелец не найден")
    elif permissions_response.status not in (403, 404):
        raise DriveImportError(
            f"не удалось прочитать ACL PublicExport (HTTP {permissions_response.status})"
        )
    # 403/404 допустимы: Drive не разрешает reader'у перечислять ACL. В этом
    # случае отсутствие прав записи/расшаривания подтверждается capabilities
    # ниже, а сам ACL PublicExport проверяется владельцем при настройке.

    raw_files = list_public_export(transport, access_token=token, folder_id=folder_id)
    public_files = validate_listing(raw_files, folder_id, allow_empty=allow_empty)

    file_checks: list[dict[str, Any]] = []
    for item in public_files:
        metadata_response = _json_request(
            transport,
            "GET",
            f"{DRIVE_FILES_URL}/{urllib.parse.quote(item.id, safe='')}?fields={urllib.parse.quote(FILE_FIELDS)}",
            access_token=token,
        )
        if metadata_response.status != 200:
            raise DriveImportError(
                f"{item.name}: метаданные файла недоступны (HTTP {metadata_response.status})"
            )
        metadata = _parse_json(metadata_response, "Drive file metadata")
        file_capabilities = metadata.get("capabilities")
        file_capabilities = file_capabilities if isinstance(file_capabilities, dict) else {}
        capabilities_out = {str(key): bool(value) for key, value in file_capabilities.items()}
        for required_false in ("canEdit", "canShare", "canTrash", "canAddChildren"):
            if capabilities_out.get(required_false) is not False:
                problems.append(f"{item.name}: capability {required_false} должна быть false")
        if capabilities_out.get("canDownload") is not True:
            problems.append(f"{item.name}: capability canDownload должна быть true")
        file_permissions_response = _json_request(
            transport,
            "GET",
            f"{DRIVE_FILES_URL}/{urllib.parse.quote(item.id, safe='')}/permissions?fields={urllib.parse.quote(PERMISSION_FIELDS)}",
            access_token=token,
        )
        file_permissions: list[dict[str, str]] = []
        if file_permissions_response.status == 200:
            file_permissions_data = _parse_json(file_permissions_response, "Drive file permissions")
            raw_file_permissions = file_permissions_data.get("permissions")
            if isinstance(raw_file_permissions, list):
                file_permissions, file_acl_problems = _permission_summary(
                    raw_file_permissions, service_account
                )
                problems.extend(f"{item.name} ACL: " + problem for problem in file_acl_problems)
        file_checks.append(
            {
                "name": item.name,
                "capabilities": capabilities_out,
                "permissions": file_permissions,
            }
        )

    forbidden_checks: list[dict[str, Any]] = []
    for label, forbidden_id in sorted(forbidden.items()):
        response = _json_request(
            transport,
            "GET",
            f"{DRIVE_FILES_URL}/{urllib.parse.quote(forbidden_id, safe='')}?fields={urllib.parse.quote('id,name,trashed')}",
            access_token=token,
        )
        status = response.status
        allowed = status in (403, 404)
        forbidden_checks.append({"label": label, "status": status, "denied": allowed})
        if not allowed:
            problems.append(f"service account получил доступ к закрытому ресурсу {label} (HTTP {status})")

    write_probes: list[dict[str, Any]] = []
    folder_name = str(folder.get("name", ""))
    folder_patch = _json_request(
        transport,
        "PATCH",
        f"{DRIVE_FILES_URL}/{urllib.parse.quote(folder_id, safe='')}?fields=id",
        access_token=token,
        body={"name": folder_name},
    )
    write_probes.append(
        {"target": "PublicExport folder (same-name update)", "status": folder_patch.status, "denied": folder_patch.status in (403, 404)}
    )
    if folder_patch.status not in (403, 404):
        problems.append(f"изменение папки PublicExport не запрещено (HTTP {folder_patch.status})")
    for item in public_files[:1]:
        file_patch = _json_request(
            transport,
            "PATCH",
            f"{DRIVE_FILES_URL}/{urllib.parse.quote(item.id, safe='')}?fields=id",
            access_token=token,
            body={"name": item.name},
        )
        write_probes.append(
            {"target": f"{item.name} (same-name update)", "status": file_patch.status, "denied": file_patch.status in (403, 404)}
        )
        if file_patch.status not in (403, 404):
            problems.append(f"изменение публичного файла не запрещено (HTTP {file_patch.status})")

    return IsolationReport(
        folder_status=folder_response.status,
        folder_capabilities=folder_capabilities,
        folder_acl_readable=folder_acl_readable,
        folder_permissions=folder_permissions,
        public_file_count=len(public_files),
        file_checks=file_checks,
        forbidden_checks=forbidden_checks,
        write_probes=write_probes,
        problems=problems,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Проверить фактическую изоляцию PublicExport для service account: "
            "чтение разрешено, запись и чтение закрытых ресурсов запрещены."
        )
    )
    parser.add_argument("--folder-id", default=os.environ.get("DRIVE_FOLDER_ID", ""))
    parser.add_argument("--forbidden", default=os.environ.get("FORBIDDEN_DRIVE_IDS", ""))
    parser.add_argument(
        "--allow-empty",
        action="store_true",
        help="разрешить пустой production PublicExport до первого выпуска",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        forbidden = _forbidden_ids(args.forbidden)
        report = run_isolation_checks(
            folder_id=args.folder_id,
            forbidden=forbidden,
            allow_empty=args.allow_empty,
        )
    except DriveImportError as exc:
        print(f"Проверка изоляции Drive отклонена; публикация не выполняется. {exc}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "folder_status": report.folder_status,
                "folder_capabilities": report.folder_capabilities,
                "folder_acl_readable": report.folder_acl_readable,
                "folder_permissions": report.folder_permissions,
                "public_file_count": report.public_file_count,
                "file_checks": report.file_checks,
                "forbidden_checks": report.forbidden_checks,
                "write_probes": report.write_probes,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if report.problems:
        print("Проверка изоляции Drive: ОБНАРУЖЕНЫ ПРОБЛЕМЫ", file=sys.stderr)
        for problem in report.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 2
    print("Проверка изоляции Drive: OK (чтение PublicExport разрешено; запись и закрытые ресурсы запрещены)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
