"""Тесты composite-публикации и облачного импорта PublicExport (без сети)."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import sys
import unittest
import uuid
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from newsdigest_public.build import BuildError, build_site  # noqa: E402
from newsdigest_public.composite import build_composite_site  # noqa: E402
from newsdigest_public.drive_import import (  # noqa: E402
    DriveImportError,
    HttpResponse,
    acquire_drive_access_token,
    download_editions,
    list_public_export,
    validate_listing,
)
from newsdigest_public.drive_isolation import run_isolation_checks  # noqa: E402
from newsdigest_public.verify import (  # noqa: E402
    verify_composite_dist,
    verify_dist,
)
from test_public_build import (  # noqa: E402
    PILOT_INPUT,
    SCHEMA_PATH,
    STATIC_DIR,
    TESTS_TMP,
    edition_for,
    event_for,
    tree_digest,
)

FOLDER_ID = "folderid1234567890"
FILE_ID = "fileid1234567890"
SA_EMAIL = "reader@example-project.iam.gserviceaccount.com"


def _json_response(status: int, data: object) -> HttpResponse:
    return HttpResponse(status, {"content-type": "application/json"}, json.dumps(data).encode("utf-8"))


class FakeTransport:
    def __init__(self, handler):
        self.handler = handler
        self.requests: list[dict] = []

    def request(self, method, url, *, headers=None, data=None, timeout=30):
        self.requests.append(
            {"method": method, "url": url, "headers": dict(headers or {}), "data": data}
        )
        return self.handler(method, url, headers or {}, data)


def drive_file(name: str = "public-2026-12-14-r001.json", content: bytes = b'{"x": 1}\n') -> dict:
    return {
        "id": FILE_ID,
        "name": name,
        "mimeType": "application/json",
        "size": str(len(content)),
        "sha256Checksum": hashlib.sha256(content).hexdigest(),
        "parents": [FOLDER_ID],
        "trashed": False,
    }


def auth_handler(responses):
    def handler(method, url, headers, data):
        if "oidc.example" in url:
            return _json_response(200, {"value": "github-oidc-token"})
        if url.startswith("https://sts.googleapis.com/"):
            return _json_response(200, {"access_token": "federated-token"})
        if ":generateAccessToken" in url:
            return _json_response(200, {"accessToken": "drive-token"})
        for predicate, response in responses:
            if predicate(method, url):
                return response
        raise AssertionError(f"unexpected request: {method} {url}")

    return handler


AUTH_ENV = {
    "ACTIONS_ID_TOKEN_REQUEST_URL": "https://oidc.example/token?api-version=2.0",
    "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "request-token",
    "GCP_WORKLOAD_IDENTITY_PROVIDER": "projects/123/locations/global/workloadIdentityPools/p/providers/github-import",
    "GCP_SERVICE_ACCOUNT": SA_EMAIL,
    "OIDC_AUDIENCE": "https://github.com/Owner",
}


class CompositeBuildTest(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(exist_ok=True)
        self.tmp = TESTS_TMP / f"{self._testMethodName}-{uuid.uuid4().hex}"
        self.tmp.mkdir(mode=0o777)
        self.addCleanup(shutil.rmtree, str(self.tmp), ignore_errors=True)
        self.integration_input = self.tmp / "integration-input"
        self.integration_input.mkdir(mode=0o777)
        self.integration_date = "2026-12-14"
        self.write_integration(edition_for(self.integration_date, revision=1))
        self.production_input = self.tmp / "production-input"
        self.production_input.mkdir(mode=0o777)
        self.production_date = "2026-12-16"
        self.composite = self.tmp / "dist"
        self.standalone = self.tmp / "standalone"

    def write_integration(self, data: dict) -> Path:
        target = self.integration_input / f"{data['edition']['public_id']}.json"
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return target

    def write_production(self, data: dict) -> Path:
        target = self.production_input / f"{data['edition']['public_id']}.json"
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return target

    def build_composite(self, **kwargs):
        return build_composite_site(
            demo_input_dir=PILOT_INPUT,
            integration_input_dir=self.integration_input,
            production_input_dir=self.production_input,
            output_dir=self.composite,
            static_dir=STATIC_DIR,
            schema_path=SCHEMA_PATH,
            **kwargs,
        )

    def manifests(self) -> tuple[dict, dict, dict]:
        root = json.loads((self.composite / "data/manifest.json").read_text("utf-8"))
        integration = json.loads((self.composite / "integration/data/manifest.json").read_text("utf-8"))
        production = json.loads((self.composite / "production/data/manifest.json").read_text("utf-8"))
        return root, integration, production

    def test_composite_keeps_demo_bytes_and_independent_manifests(self) -> None:
        build_site(
            input_dir=PILOT_INPUT,
            output_dir=self.standalone,
            static_dir=STATIC_DIR,
            schema_path=SCHEMA_PATH,
        )
        result = self.build_composite()
        self.assertEqual(result.output_dir, self.composite)

        root_standalone = tree_digest(self.standalone)
        composite_tree = tree_digest(self.composite)
        root_in_composite = {
            name: digest
            for name, digest in composite_tree.items()
            if not name.startswith(("integration/", "production/"))
        }
        self.assertEqual(root_in_composite, root_standalone)
        self.assertTrue(
            all(
                name.startswith(("integration/", "production/"))
                for name in composite_tree
                if name not in root_in_composite
            )
        )
        self.assertIn("integration/index.html", composite_tree)
        self.assertIn("production/index.html", composite_tree)

        root_manifest, integration_manifest, production_manifest = self.manifests()
        self.assertEqual(
            [item["date"] for item in root_manifest["editions"]],
            ["2027-01-10", "2027-01-11"],
        )
        self.assertEqual(
            [item["date"] for item in integration_manifest["editions"]],
            [self.integration_date],
        )
        self.assertEqual(production_manifest["editions"], [])
        self.assertIsNone(production_manifest["latest_date"])
        self.assertEqual(production_manifest["namespace"], "production")
        self.assertNotIn(self.integration_date, [item["date"] for item in root_manifest["editions"]])
        self.assertNotIn("2027-01-10", [item["date"] for item in integration_manifest["editions"]])

        problems = verify_composite_dist(
            self.composite,
            root_dates=[item["date"] for item in root_manifest["editions"]],
            root_active_files=[item["active_file"] for item in root_manifest["editions"]],
            integration_dates=[item["date"] for item in integration_manifest["editions"]],
            integration_active_files=[item["active_file"] for item in integration_manifest["editions"]],
            production_dates=[item["date"] for item in production_manifest["editions"]],
            production_active_files=[item["active_file"] for item in production_manifest["editions"]],
        )
        self.assertEqual(problems, [])
        # Synthetic marking remains on both synthetic namespaces and is absent in production.
        self.assertIn("Синтетические данные", (self.composite / "index.html").read_text("utf-8"))
        self.assertIn(
            "Синтетические данные",
            (self.composite / "integration/index.html").read_text("utf-8"),
        )
        production_html = (self.composite / "production/index.html").read_text("utf-8")
        self.assertIn("Первый выпуск ещё не опубликован", production_html)
        self.assertNotIn("Синтетические данные", production_html)
        self.assertNotIn("Демонстрационный прототип", production_html)
        self.assertIn('data-dataset="production"', production_html)

    def test_root_manifest_cannot_be_used_as_integration_history(self) -> None:
        build_site(
            input_dir=PILOT_INPUT,
            output_dir=self.standalone,
            static_dir=STATIC_DIR,
            schema_path=SCHEMA_PATH,
        )
        with self.assertRaises(BuildError) as context:
            self.build_composite(
                integration_previous_manifest=self.standalone / "data/manifest.json"
            )
        self.assertTrue(any("исчезла" in problem for problem in context.exception.problems))
        self.assertFalse(self.composite.exists())

    def test_integration_history_blocks_removed_revision_and_keeps_previous_dist(self) -> None:
        self.build_composite()
        root_before, integration_before, production_before = self.manifests()
        self.assertEqual([item["active_revision"] for item in integration_before["editions"]], [1])

        # Add r002 to integration input and rebuild using previously published manifests.
        r002 = edition_for(
            self.integration_date,
            revision=2,
            events=[event_for("ev-2026-12-14-02", occurred_at="2026-12-13T18:00:00+03:00")],
        )
        self.write_integration(r002)
        self.build_composite(
            root_previous_manifest=self.composite / "data/manifest.json",
            integration_previous_manifest=self.composite / "integration/data/manifest.json",
            production_previous_manifest=self.composite / "production/data/manifest.json",
        )
        root_after, integration_after, production_after = self.manifests()
        self.assertEqual(root_after, root_before)
        self.assertEqual(production_after, production_before)
        self.assertEqual([item["active_revision"] for item in integration_after["editions"]], [2])
        self.assertIn(self.integration_date, [item["date"] for item in integration_after["editions"]])

        # Remove the active r002 file: integration history must refuse shrinking.
        (self.integration_input / "public-2026-12-14-r002.json").unlink()
        tree_after_success = tree_digest(self.composite)
        with self.assertRaises(BuildError):
            self.build_composite(
                root_previous_manifest=self.composite / "data/manifest.json",
                integration_previous_manifest=self.composite / "integration/data/manifest.json",
                production_previous_manifest=self.composite / "production/data/manifest.json",
            )
        # The earlier successful composite is preserved byte-for-byte.
        self.assertEqual(tree_digest(self.composite), tree_after_success)

    def test_extra_files_and_tampered_production_empty_manifest_rejected(self) -> None:
        self.build_composite()
        root_manifest, integration_manifest, production_manifest = self.manifests()
        kwargs = {
            "root_dates": [item["date"] for item in root_manifest["editions"]],
            "root_active_files": [item["active_file"] for item in root_manifest["editions"]],
            "integration_dates": [item["date"] for item in integration_manifest["editions"]],
            "integration_active_files": [item["active_file"] for item in integration_manifest["editions"]],
            "production_dates": [item["date"] for item in production_manifest["editions"]],
            "production_active_files": [item["active_file"] for item in production_manifest["editions"]],
        }
        extra = self.composite / "extra.txt"
        extra.write_text("x", encoding="utf-8")
        self.assertTrue(any("неразрешённый файл" in item for item in verify_composite_dist(self.composite, **kwargs)))
        extra.unlink()

        production_manifest_path = self.composite / "production/data/manifest.json"
        before = production_manifest_path.read_bytes()
        tampered = json.loads(before.decode("utf-8"))
        tampered["latest_date"] = "2026-12-16"
        production_manifest_path.write_text(json.dumps(tampered), encoding="utf-8")
        problems = verify_composite_dist(self.composite, **kwargs)
        self.assertTrue(any("latest_date" in item for item in problems))
        production_manifest_path.write_bytes(before)
        self.assertEqual(verify_composite_dist(self.composite, **kwargs), [])

    def test_production_namespace_renders_real_mode_and_history_is_independent(self) -> None:
        self.build_composite()
        self.build_composite(
            production_previous_manifest=self.composite / "production/data/manifest.json"
        )
        production_manifest = json.loads(
            (self.composite / "production/data/manifest.json").read_text("utf-8")
        )
        self.assertEqual(production_manifest["editions"], [])

        self.write_production(edition_for(self.production_date, revision=1))
        self.build_composite(
            production_previous_manifest=self.composite / "production/data/manifest.json"
        )
        root_manifest, integration_manifest, production_manifest = self.manifests()
        self.assertEqual(
            [item["date"] for item in production_manifest["editions"]],
            [self.production_date],
        )
        self.assertNotIn(self.production_date, [item["date"] for item in root_manifest["editions"]])
        self.assertNotIn(
            self.production_date,
            [item["date"] for item in integration_manifest["editions"]],
        )
        production_html = (self.composite / "production/index.html").read_text("utf-8")
        self.assertNotIn("Синтетические данные", production_html)
        self.assertNotIn("Демонстрационный прототип", production_html)
        self.assertIn("data-window-end=\"06:50\"", production_html)
        self.assertIn("data-release-ready=\"09:00\"", production_html)
        self.assertIn("Ожидаемое время готовности", production_html)
        production_js = (self.composite / "production/assets/js/v3.js").read_text("utf-8")
        self.assertIn("data-release-ready", production_js)
        self.assertNotIn("синтетического", production_js)
        production_css = (self.composite / "production/assets/css/v3.css").read_text("utf-8")
        self.assertNotIn("синтетического", production_css)
        for asset in (self.composite / "production/assets").rglob("*"):
            if asset.is_file() and asset.suffix in (".js", ".css"):
                self.assertNotIn("синтет", asset.read_text("utf-8").lower(), msg=str(asset))
        problems = verify_composite_dist(
            self.composite,
            root_dates=[item["date"] for item in root_manifest["editions"]],
            root_active_files=[item["active_file"] for item in root_manifest["editions"]],
            integration_dates=[item["date"] for item in integration_manifest["editions"]],
            integration_active_files=[item["active_file"] for item in integration_manifest["editions"]],
            production_dates=[item["date"] for item in production_manifest["editions"]],
            production_active_files=[item["active_file"] for item in production_manifest["editions"]],
        )
        self.assertEqual(problems, [])

        # A production manifest cannot be used as root/integration history.
        with self.assertRaises(BuildError):
            self.build_composite(
                root_previous_manifest=self.composite / "production/data/manifest.json"
            )
        tree_before = tree_digest(self.composite)
        production_file = self.production_input / f"public-{self.production_date}-r001.json"
        production_file.unlink()
        with self.assertRaises(BuildError):
            self.build_composite(
                production_previous_manifest=self.composite / "production/data/manifest.json"
            )
        self.assertEqual(tree_digest(self.composite), tree_before)

    def test_production_release_ready_time_is_configurable_and_validated(self) -> None:
        self.write_production(edition_for(self.production_date, revision=1))
        self.build_composite(production_release_ready_msk="10:15")
        production_html = (self.composite / "production/index.html").read_text("utf-8")
        self.assertIn("data-release-ready=\"10:15\"", production_html)
        self.assertNotIn("Синтетические данные", production_html)
        with self.assertRaises(BuildError):
            self.build_composite(production_release_ready_msk="06:00")
        with self.assertRaises(BuildError):
            self.build_composite(production_release_ready_msk="25:00")

    def test_cross_namespace_link_and_tampered_manifest_detected(self) -> None:
        self.build_composite()
        root_manifest, integration_manifest, production_manifest = self.manifests()
        kwargs = {
            "root_dates": [item["date"] for item in root_manifest["editions"]],
            "root_active_files": [item["active_file"] for item in root_manifest["editions"]],
            "integration_dates": [item["date"] for item in integration_manifest["editions"]],
            "integration_active_files": [item["active_file"] for item in integration_manifest["editions"]],
            "production_dates": [item["date"] for item in production_manifest["editions"]],
            "production_active_files": [item["active_file"] for item in production_manifest["editions"]],
        }
        root_index = self.composite / "index.html"
        original = root_index.read_text("utf-8")
        root_index.write_text(
            original.replace("</body>", '<a href="integration/index.html">x</a></body>'),
            encoding="utf-8",
        )
        problems = verify_composite_dist(self.composite, **kwargs)
        self.assertTrue(any("namespace" in item for item in problems))
        root_index.write_text(original, encoding="utf-8")

        integration_manifest_path = self.composite / "integration/data/manifest.json"
        manifest_before = integration_manifest_path.read_bytes()
        tampered = json.loads(manifest_before.decode("utf-8"))
        tampered["editions"][0]["active_sha256"] = "0" * 64
        integration_manifest_path.write_text(json.dumps(tampered), encoding="utf-8")
        problems = verify_composite_dist(self.composite, **kwargs)
        self.assertTrue(any("SHA-256" in item for item in problems))
        integration_manifest_path.write_bytes(manifest_before)
        self.assertEqual(verify_composite_dist(self.composite, **kwargs), [])
        # Standalone verify remains namespace-agnostic and still works on the root build.
        build_site(
            input_dir=PILOT_INPUT,
            output_dir=self.standalone,
            static_dir=STATIC_DIR,
            schema_path=SCHEMA_PATH,
        )
        self.assertEqual(
            verify_dist(
                self.standalone,
                dates=[item["date"] for item in root_manifest["editions"]],
                active_files=[item["active_file"] for item in root_manifest["editions"]],
            ),
            [],
        )


class DriveImportTest(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(exist_ok=True)
        self.tmp = TESTS_TMP / f"{self._testMethodName}-{uuid.uuid4().hex}"
        self.tmp.mkdir(mode=0o777)
        self.addCleanup(shutil.rmtree, str(self.tmp), ignore_errors=True)

    def test_list_paginates_and_rejects_repeated_token_or_incomplete_search(self) -> None:
        item = drive_file()

        def two_pages(method, url, headers, data):
            query = parse_qs(urlsplit(url).query)
            if "pageToken" not in query:
                return _json_response(200, {"files": [], "nextPageToken": "p2", "incompleteSearch": False})
            return _json_response(200, {"files": [item], "incompleteSearch": False})

        transport = FakeTransport(two_pages)
        files = list_public_export(transport, access_token="t", folder_id=FOLDER_ID)
        self.assertEqual(files, [item])
        self.assertEqual(len(transport.requests), 2)
        self.assertIn("pageToken=p2", transport.requests[1]["url"])

        def repeated(method, url, headers, data):
            return _json_response(200, {"files": [], "nextPageToken": "p2", "incompleteSearch": False})

        with self.assertRaises(DriveImportError):
            list_public_export(FakeTransport(repeated), access_token="t", folder_id=FOLDER_ID)

        def incomplete(method, url, headers, data):
            return _json_response(200, {"files": [], "incompleteSearch": True})

        with self.assertRaises(DriveImportError):
            list_public_export(FakeTransport(incomplete), access_token="t", folder_id=FOLDER_ID)

        def denied(method, url, headers, data):
            return _json_response(404, {"error": {"message": "not found"}})

        with self.assertRaises(DriveImportError):
            list_public_export(FakeTransport(denied), access_token="t", folder_id=FOLDER_ID)

    def test_validate_listing_rejects_extra_items_and_bad_metadata(self) -> None:
        valid = drive_file()
        self.assertEqual(len(validate_listing([valid], FOLDER_ID)), 1)
        with self.assertRaises(DriveImportError):
            validate_listing([], FOLDER_ID)

        variants = []
        folder_item = dict(valid, name="nested", mimeType="application/vnd.google-apps.folder")
        variants.append(folder_item)
        variants.append(dict(valid, name="private-2026-12-14.json"))
        variants.append(dict(valid, name="candidate-public-2026-12-14-r001.json"))
        variants.append(dict(valid, mimeType="application/octet-stream"))
        variants.append({key: value for key, value in valid.items() if key != "sha256Checksum"})
        variants.append(dict(valid, sha256Checksum="xyz"))
        variants.append(dict(valid, parents=["otherfolder123456"]))
        variants.append(dict(valid, trashed=True))
        variants.append(dict(valid, size="0"))
        variants.append(dict(valid, size=str(3 * 1024 * 1024)))
        for variant in variants:
            with self.assertRaises(DriveImportError, msg=str(variant.get("name"))):
                validate_listing([variant], FOLDER_ID)

    def test_empty_production_export_is_allowed_only_explicitly(self) -> None:
        with self.assertRaises(DriveImportError):
            validate_listing([], FOLDER_ID)
        self.assertEqual(validate_listing([], FOLDER_ID, allow_empty=True), [])
        output = self.tmp / "out-empty"
        self.assertEqual(
            download_editions(
                FakeTransport(lambda *args: _json_response(500, {})),
                access_token="t",
                files=[],
                output_dir=output,
                allow_empty=True,
            ),
            [],
        )
        self.assertTrue(output.is_dir())
        with self.assertRaises(DriveImportError):
            download_editions(
                FakeTransport(lambda *args: _json_response(500, {})),
                access_token="t",
                files=[],
                output_dir=self.tmp / "out-empty-expected",
                expected_sha256="0" * 64,
                allow_empty=True,
            )

    def test_download_checks_size_sha_and_expected_sha(self) -> None:
        content = b'{"synthetic": true}\n'
        item_data = drive_file(content=content)
        item = validate_listing([item_data], FOLDER_ID)[0]

        def ok(method, url, headers, data):
            return HttpResponse(200, {}, content)

        output = self.tmp / "out-ok"
        downloaded = download_editions(FakeTransport(ok), access_token="t", files=[item], output_dir=output)
        self.assertEqual(len(downloaded), 1)
        self.assertEqual((output / item.name).read_bytes(), content)
        self.assertEqual(downloaded[0].sha256, item.sha256)

        with self.assertRaises(DriveImportError):
            download_editions(
                FakeTransport(ok),
                access_token="t",
                files=[item],
                output_dir=self.tmp / "out-expected",
                expected_sha256="0" * 64,
            )

        def tampered(method, url, headers, data):
            return HttpResponse(200, {}, content + b"x")

        with self.assertRaises(DriveImportError):
            download_editions(
                FakeTransport(tampered),
                access_token="t",
                files=[item],
                output_dir=self.tmp / "out-tampered",
            )
        self.assertFalse((self.tmp / "out-tampered" / item.name).exists())

    def test_token_exchange_uses_oidc_sts_and_drive_readonly_impersonation(self) -> None:
        transport = FakeTransport(auth_handler([]))
        with mock.patch.dict(os.environ, AUTH_ENV, clear=False):
            token = acquire_drive_access_token(transport)
        self.assertEqual(token, "drive-token")
        self.assertEqual(len(transport.requests), 3)
        oidc = transport.requests[0]
        self.assertIn("audience=https%3A%2F%2Fgithub.com%2FOwner", oidc["url"])
        self.assertEqual(oidc["headers"]["Authorization"], "Bearer request-token")
        sts_payload = json.loads(transport.requests[1]["data"].decode("utf-8"))
        self.assertEqual(
            sts_payload["audience"],
            "//iam.googleapis.com/projects/123/locations/global/workloadIdentityPools/p/providers/github-import",
        )
        self.assertEqual(sts_payload["subjectToken"], "github-oidc-token")
        iam_payload = json.loads(transport.requests[2]["data"].decode("utf-8"))
        self.assertEqual(iam_payload["scope"], ["https://www.googleapis.com/auth/drive.readonly"])
        self.assertEqual(iam_payload["lifetime"], "600s")
        self.assertEqual(
            transport.requests[2]["headers"]["Authorization"], "Bearer federated-token"
        )
        self.assertIn(":generateAccessToken", transport.requests[2]["url"])


def _acl(entries):
    return {"permissions": [{"id": f"p{i}", **entry} for i, entry in enumerate(entries)]}


def _folder(method, url):
    return method == "GET" and f"/files/{FOLDER_ID}?" in url


def _folder_permissions(method, url):
    return method == "GET" and f"/files/{FOLDER_ID}/permissions" in url


def _list(method, url):
    return method == "GET" and "/drive/v3/files?" in url


def _file_metadata(method, url):
    return method == "GET" and f"/files/{FILE_ID}?" in url


def _file_permissions(method, url):
    return method == "GET" and f"/files/{FILE_ID}/permissions" in url


def _patch_file(method, url):
    return method == "PATCH" and f"/files/{FILE_ID}" in url


def _patch_folder(method, url):
    return method == "PATCH" and f"/files/{FOLDER_ID}" in url


def isolation_handler(overrides=None):
    overrides = overrides or {}
    file_item = drive_file(content=b'{"x": 1}\n')
    valid = [
        (_folder, _json_response(200, {
            "id": FOLDER_ID,
            "name": "NewsDigest_Pilot_PublicExport",
            "mimeType": "application/vnd.google-apps.folder",
            "trashed": False,
            "capabilities": {
                "canEdit": False, "canShare": False, "canTrash": False,
                "canAddChildren": False, "canListChildren": True,
                "canRemoveChildren": False, "canDownload": True,
            },
        })),
        (_folder_permissions, _json_response(200, _acl([
            {"type": "user", "role": "owner", "emailAddress": "owner@example.org"},
            {"type": "user", "role": "reader", "emailAddress": SA_EMAIL},
        ]))),
        (_list, _json_response(200, {"files": [file_item], "incompleteSearch": False})),
        (_file_metadata, _json_response(200, {
            "id": FILE_ID,
            "name": file_item["name"],
            "mimeType": "application/json",
            "trashed": False,
            "capabilities": {
                "canEdit": False, "canShare": False, "canTrash": False,
                "canAddChildren": False, "canDownload": True,
            },
        })),
        (_file_permissions, _json_response(200, _acl([
            {"type": "user", "role": "owner", "emailAddress": "owner@example.org"},
            {"type": "user", "role": "reader", "emailAddress": SA_EMAIL},
        ]))),
        (_patch_folder, _json_response(403, {"error": {"message": "forbidden"}})),
        (_patch_file, _json_response(403, {"error": {"message": "forbidden"}})),
    ]
    for key, value in overrides.items():
        valid = [(pred, value if pred.__name__ == key else response) for pred, response in valid]

    def handler(method, url, headers, data):
        if "oidc.example" in url:
            return _json_response(200, {"value": "github-oidc-token"})
        if url.startswith("https://sts.googleapis.com/"):
            return _json_response(200, {"access_token": "federated-token"})
        if ":generateAccessToken" in url:
            return _json_response(200, {"accessToken": "drive-token"})
        for pred, response in valid:
            if pred(method, url):
                return response(method, url, headers, data) if callable(response) else response
        raise AssertionError(f"unexpected request: {method} {url}")

    return handler


class DriveIsolationTest(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(exist_ok=True)
        self.forbidden = {"incoming_folder": "incomingfolder123456", "review_folder": "reviewfolder123456"}

    def _handler(self, overrides=None):
        base = isolation_handler(overrides)
        def handler(method, url, headers, data):
            if any(urlsplit(url).path.endswith("/" + fid) for fid in self.forbidden.values()):
                return _json_response(404, {"error": {"message": "not found"}})
            return base(method, url, headers, data)
        return handler

    def test_isolation_passes_with_reader_acl_and_denied_private_resources(self) -> None:
        transport = FakeTransport(self._handler())
        with mock.patch.dict(os.environ, AUTH_ENV, clear=False):
            report = run_isolation_checks(folder_id=FOLDER_ID, forbidden=self.forbidden, transport=transport)
        self.assertEqual(report.problems, [])
        self.assertEqual(report.public_file_count, 1)
        self.assertTrue(all(check["denied"] for check in report.forbidden_checks))
        self.assertTrue(all(probe["denied"] for probe in report.write_probes))
        self.assertFalse(report.folder_capabilities["canEdit"])

    def test_isolation_accepts_empty_production_export_only_with_flag(self) -> None:
        empty = _json_response(200, {"files": [], "incompleteSearch": False})
        handler = self._handler({"_list": empty})
        with mock.patch.dict(os.environ, AUTH_ENV, clear=False):
            with self.assertRaises(DriveImportError):
                run_isolation_checks(
                    folder_id=FOLDER_ID,
                    forbidden=self.forbidden,
                    transport=FakeTransport(handler),
                )
        with mock.patch.dict(os.environ, AUTH_ENV, clear=False):
            report = run_isolation_checks(
                folder_id=FOLDER_ID,
                forbidden=self.forbidden,
                allow_empty=True,
                transport=FakeTransport(handler),
            )
        self.assertEqual(report.problems, [])
        self.assertEqual(report.public_file_count, 0)
        self.assertTrue(all(check["denied"] for check in report.forbidden_checks))
        self.assertTrue(all(probe["denied"] for probe in report.write_probes))

    def test_isolation_tolerates_acl_listing_403_for_reader(self) -> None:
        def forbidden_acl(method, url, headers, data):
            return _json_response(403, {"error": {"message": "forbidden"}})

        handler = self._handler({"_folder_permissions": forbidden_acl, "_file_permissions": forbidden_acl})
        with mock.patch.dict(os.environ, AUTH_ENV, clear=False):
            report = run_isolation_checks(folder_id=FOLDER_ID, forbidden=self.forbidden, transport=FakeTransport(handler))
        self.assertEqual(report.problems, [])
        self.assertFalse(report.folder_acl_readable)
        self.assertEqual(report.folder_permissions, [])
        self.assertEqual(report.folder_capabilities["canEdit"], False)

    def test_isolation_fails_on_extra_acl_edit_right_and_write(self) -> None:
        file_item = drive_file(content=b'{"x": 1}\n')

        def extra_acl(method, url, headers, data):
            return _json_response(200, _acl([
                {"type": "user", "role": "owner", "emailAddress": "owner@example.org"},
                {"type": "user", "role": "reader", "emailAddress": SA_EMAIL},
                {"type": "anyone", "role": "reader"},
            ]))

        handler = self._handler({"_folder_permissions": extra_acl})
        with mock.patch.dict(os.environ, AUTH_ENV, clear=False):
            report = run_isolation_checks(folder_id=FOLDER_ID, forbidden=self.forbidden, transport=FakeTransport(handler))
        self.assertTrue(any("ACL" in problem for problem in report.problems))

        def editable(method, url, headers, data):
            return _json_response(200, {
                "id": FOLDER_ID,
                "name": "NewsDigest_Pilot_PublicExport",
                "mimeType": "application/vnd.google-apps.folder",
                "trashed": False,
                "capabilities": {
                    "canEdit": True, "canShare": False, "canTrash": False,
                    "canAddChildren": False, "canListChildren": True,
                    "canRemoveChildren": False, "canDownload": True,
                },
            })

        handler = self._handler({"_folder": editable})
        with mock.patch.dict(os.environ, AUTH_ENV, clear=False):
            report = run_isolation_checks(folder_id=FOLDER_ID, forbidden=self.forbidden, transport=FakeTransport(handler))
        self.assertTrue(any("canEdit" in problem for problem in report.problems))

        def write_allowed(method, url, headers, data):
            return _json_response(200, {"id": FOLDER_ID})

        handler = self._handler({"_patch_folder": write_allowed})
        with mock.patch.dict(os.environ, AUTH_ENV, clear=False):
            report = run_isolation_checks(folder_id=FOLDER_ID, forbidden=self.forbidden, transport=FakeTransport(handler))
        self.assertTrue(any("изменение папки" in problem for problem in report.problems))


if __name__ == "__main__":
    unittest.main()
