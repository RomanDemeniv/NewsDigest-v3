"""Целевые тесты этапа 3.2: PublicEdition, безопасность и сборка dist/."""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from newsdigest_public.build import BuildError, build_site  # noqa: E402
from newsdigest_public.render import format_number  # noqa: E402
from newsdigest_public.strict_json import canonical_bytes  # noqa: E402
from newsdigest_public.verify import verify_dist  # noqa: E402

SCHEMA_PATH = ROOT / "schema" / "public-edition.schema.json"
STATIC_DIR = ROOT / "static"
PILOT_INPUT = ROOT / "data" / "editions"
TESTS_TMP = ROOT / ".test-tmp"

EXPECTED_STATIC = {
    "assets/css/main.css",
    "assets/css/v3.css",
    "assets/js/site.js",
    "assets/js/v3.js",
}
EXPECTED_DIRECTIONS = {
    "assets/img/directions/oil_gas.svg",
    "assets/img/directions/economy_ru.svg",
    "assets/img/directions/economy_global.svg",
    "assets/img/directions/energy.svg",
    "assets/img/directions/tech.svg",
    "assets/img/directions/gadgets.svg",
    "assets/img/directions/auto.svg",
    "assets/img/directions/gaming.svg",
}


def tree_digest(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            relative = path.relative_to(root).as_posix()
            result[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def source_for(
    *,
    url: str = "https://example.org/news/test",
    publisher: str = "Синтетическая лента",
    role: str = "primary",
    **extra: object,
) -> dict:
    source = {
        "publisher": publisher,
        "url": url,
        "role": role,
        "access": "full",
    }
    source.update(extra)
    return source


def event_for(
    event_id: str,
    *,
    priority: str = "headline",
    topic: str = "energy",
    event_type: str = "fact",
    occurred_at: str = "2027-01-09T18:00:00+03:00",
    **extra: object,
) -> dict:
    event = {
        "id": event_id,
        "priority": priority,
        "topic": topic,
        "type": event_type,
        "occurred_at": occurred_at,
        "title": f"Синтетическое событие {event_id}",
        "fact": "Синтетический факт для проверки сборки.",
        "confidence": "supported",
        "sources": [source_for()],
    }
    if priority in ("headline", "main"):
        event["context"] = "Синтетический контекст для проверки сборки."
        event["impact"] = "Синтетическая отраслевая значимость для проверки сборки."
    event.update(extra)
    return event


def edition_for(
    date: str,
    *,
    revision: int = 1,
    events: list[dict] | None = None,
    **overrides: object,
) -> dict:
    end = dt.datetime.fromisoformat(f"{date}T06:50:00+03:00")
    start = end - dt.timedelta(days=1)
    published = end + dt.timedelta(hours=2 + revision)
    supersedes = None if revision == 1 else f"public-{date}-r{revision - 1:03d}"
    if events is None:
        events = [event_for(f"ev-{date}-01", occurred_at=(start + dt.timedelta(hours=8)).isoformat())]
    data = {
        "public_schema_version": "1.0",
        "edition": {
            "date": date,
            "window_start": start.isoformat(),
            "window_end": end.isoformat(),
            "language": "ru",
            "revision": revision,
            "public_id": f"public-{date}-r{revision:03d}",
        },
        "publication": {
            "published_at": published.isoformat(),
            "supersedes": supersedes,
        },
        "summary": "Синтетическая сводка для проверки сборки.",
        "events": events,
        "trends": [],
        "calendar": [],
        "limitations": ["Синтетический выпуск для тестов."],
    }
    data.update(overrides)
    return data


class PublicBuildTest(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(exist_ok=True)
        self.tmp = TESTS_TMP / f"{self._testMethodName}-{uuid.uuid4().hex}"
        self.tmp.mkdir(mode=0o777)
        self.addCleanup(shutil.rmtree, str(self.tmp), ignore_errors=True)
        self.input = self.tmp / "input"
        self.input.mkdir(mode=0o777)
        self.output = self.tmp / "dist"

    def write_edition(self, data: dict, *, input_dir: Path | None = None, name: str | None = None) -> Path:
        target_dir = input_dir or self.input
        target_dir.mkdir(parents=True, exist_ok=True)
        filename = name or f"{data['edition']['public_id']}.json"
        path = target_dir / filename
        path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return path

    def build(
        self,
        *,
        input_dir: Path | None = None,
        output_dir: Path | None = None,
        static_dir: Path = STATIC_DIR,
        previous_manifest: Path | None = None,
    ):
        return build_site(
            input_dir=input_dir or self.input,
            output_dir=output_dir or self.output,
            static_dir=static_dir,
            schema_path=SCHEMA_PATH,
            previous_manifest=previous_manifest,
        )

    # ------------------------------------------------------------------ валидные данные

    def test_valid_pilot_data_builds_full_site(self) -> None:
        result = build_site(
            input_dir=PILOT_INPUT,
            output_dir=self.output,
            static_dir=STATIC_DIR,
            schema_path=SCHEMA_PATH,
            previous_manifest=None,
        )
        self.assertEqual([edition.date for edition in result.editions], ["2027-01-11", "2027-01-10"])
        self.assertEqual([edition.revision for edition in result.editions], [2, 1])
        for required in (
            "index.html",
            "archive/index.html",
            "editions/2027-01-10/index.html",
            "editions/2027-01-11/index.html",
            "data/manifest.json",
            "data/editions/public-2027-01-10-r001.json",
            "data/editions/public-2027-01-11-r002.json",
            "assets/css/main.css",
            "assets/css/v3.css",
            "assets/js/site.js",
        ):
            self.assertTrue((self.output / required).is_file(), required)
        self.assertFalse((self.output / "data/editions/public-2027-01-11-r001.json").exists())

        home = (self.output / "index.html").read_text("utf-8")
        for text in (
            "Последний доступный выпуск",
            "Выпуск за сегодня",
            'data-latest-date="2027-01-11"',
            'data-deadline="06:50"',
            "Синтетические данные",
            "r2 · заменила r1",
            "Оператор «Северный контур» перевёл 42%",
            "Структурированные метрики события",
            "Отраслевая значимость",
            "Неопределённость",
            "Сущности",
            "Тенденции",
            "Календарь",
            "Ограничения аналитики",
            "https://example.org/news/2027-01-11/northern-contour-ai",
        ):
            self.assertIn(text, home, text)
        self.assertNotIn("перевёл 40%", home)

        archive = (self.output / "archive/index.html").read_text("utf-8")
        self.assertIn("Архив выпусков", archive)
        self.assertIn("../editions/2027-01-11/index.html", archive)
        self.assertIn("../editions/2027-01-10/index.html", archive)
        older = (self.output / "editions/2027-01-10/index.html").read_text("utf-8")
        self.assertIn("Архивный выпуск", older)

        manifest = json.loads((self.output / "data/manifest.json").read_text("utf-8"))
        self.assertEqual(manifest["latest_date"], "2027-01-11")
        self.assertEqual([item["date"] for item in manifest["editions"]], ["2027-01-10", "2027-01-11"])
        second = manifest["editions"][1]
        self.assertEqual(second["active_public_id"], "public-2027-01-11-r002")
        self.assertEqual([item["revision"] for item in second["revisions"]], [1, 2])
        self.assertEqual(second["revisions"][1]["supersedes"], "public-2027-01-11-r001")
        active_bytes = (self.output / "data/editions/public-2027-01-11-r002.json").read_bytes()
        self.assertEqual(hashlib.sha256(active_bytes).hexdigest(), second["active_sha256"])
        self.assertEqual(active_bytes, canonical_bytes(json.loads(active_bytes.decode("utf-8"))))

    def test_generated_valid_edition_with_brief_main_trends_entities(self) -> None:
        headline = event_for(
            "ev-2027-01-10-01",
            related_topics=["tech_ai"],
            metrics=[
                {
                    "name": "Показатель",
                    "value": 12.5,
                    "unit": "%",
                    "period": "2027",
                    "status": "estimate",
                    "previous_value": 10,
                    "source_ref": 0,
                }
            ],
            entities=[{"name": "Синтетическая организация", "type": "organization"}],
            sources=[
                source_for(url="https://example.org/a?x=1&y=2"),
                source_for(url="https://example.org/b", publisher="Второе издание", role="secondary"),
            ],
        )
        main = event_for("ev-2027-01-10-02", priority="main", topic="tech_ai")
        brief = event_for("ev-2027-01-10-03", priority="brief", topic="gaming")
        data = edition_for("2027-01-10", events=[headline, main, brief])
        data["trends"] = [
            {
                "title": "Синтетическая тенденция",
                "analysis": "Синтетический анализ тенденции.",
                "event_ids": ["ev-2027-01-10-01", "ev-2027-01-10-02"],
            }
        ]
        data["calendar"] = [
            {
                "title": "Синтетическая контрольная точка",
                "expected_date": "2027-02",
                "kind": "publication",
                "event_ids": ["ev-2027-01-10-01"],
                "source_url": "https://example.org/calendar",
            }
        ]
        self.write_edition(data)
        self.build()
        home = (self.output / "index.html").read_text("utf-8")
        for text in (
            "Основной блок",
            "Короткие новости",
            "Синтетическая тенденция",
            "Синтетическая контрольная точка",
            "12,5 %",
            "https://example.org/a?x=1&amp;y=2",
            'data-topics="energy tech_ai"',
        ):
            self.assertIn(text, home, text)

    # ------------------------------------------------------------------ невалидный JSON

    def test_invalid_json_rejected_and_previous_dist_preserved(self) -> None:
        self.write_edition(edition_for("2027-01-10"))
        self.build()
        before = tree_digest(self.output)
        (self.input / "public-2027-01-10-r001.json").write_text(
            '{"public_schema_version": "1.0",', encoding="utf-8"
        )
        with self.assertRaises(BuildError) as context:
            self.build()
        self.assertIn("невалидный JSON", str(context.exception))
        self.assertEqual(before, tree_digest(self.output))
        leftovers = [path.name for path in self.tmp.iterdir() if path.name.startswith(".dist.")]
        self.assertEqual(leftovers, [])

    def test_strict_json_rules(self) -> None:
        payloads = (
            '{"a": 1, "a": 2}',
            '{"a": NaN}',
            '{"a": 1} trailing',
            "",
        )
        for payload in payloads:
            with self.subTest(payload=payload):
                case = self.tmp / f"case-{uuid.uuid4().hex}"
                input_dir = case / "input"
                input_dir.mkdir(parents=True)
                (input_dir / "public-2027-01-10-r001.json").write_text(payload, encoding="utf-8")
                with self.assertRaises(BuildError):
                    self.build(input_dir=input_dir, output_dir=case / "dist")
                self.assertFalse((case / "dist").exists())

    def test_bom_is_accepted(self) -> None:
        data = edition_for("2027-01-10")
        self.input.mkdir(parents=True, exist_ok=True)
        path = self.input / "public-2027-01-10-r001.json"
        path.write_bytes(b"\xef\xbb\xbf" + json.dumps(data, ensure_ascii=False).encode("utf-8"))
        self.build()
        self.assertTrue((self.output / "index.html").is_file())

    # ------------------------------------------------------------------ запрещённые поля

    def test_forbidden_fields_rejected(self) -> None:
        data = edition_for("2027-01-10")
        data["provider"] = "chatgpt"
        data["events"][0]["personal_relevance"] = "личный вывод для профиля"
        data["events"][0]["sources"][0]["doc_id"] = "drive-document-id"
        data["events"][0]["sources"][0]["supports"] = ["утверждение"]
        self.write_edition(data)
        with self.assertRaises(BuildError) as context:
            self.build()
        text = str(context.exception)
        for key in ("provider", "personal_relevance", "doc_id", "supports"):
            self.assertIn(key, text)
        self.assertFalse(self.output.exists())

    # ------------------------------------------------------------------ безопасный HTML

    def test_html_escapes_text_and_urls(self) -> None:
        title = '<script>alert("x")</script> & "цитата"'
        fact = '<img src=x onerror=alert(1)> & <b>жирный</b>'
        publisher = 'Издание "Тест" & <script>'
        url = 'https://example.org/news?q="><script>alert(1)</script>'
        data = edition_for(
            "2027-01-10",
            events=[event_for("ev-2027-01-10-01", title=title, fact=fact, sources=[source_for(url=url, publisher=publisher)])],
        )
        self.write_edition(data)
        self.build()
        home = (self.output / "index.html").read_text("utf-8")
        self.assertNotIn("<script>alert", home)
        self.assertNotIn("<img src=x", home)
        self.assertNotIn('"><script', home)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; &quot;цитата&quot;", home)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt; &amp; &lt;b&gt;жирный&lt;/b&gt;", home)
        self.assertIn(
            "https://example.org/news?q=&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;",
            home,
        )
        self.assertIn("Издание &quot;Тест&quot; &amp; &lt;script&gt;", home)

    def test_unsafe_url_scheme_rejected(self) -> None:
        data = edition_for(
            "2027-01-10",
            events=[event_for("ev-2027-01-10-01", sources=[source_for(url="javascript:alert(1)")])],
        )
        self.write_edition(data)
        with self.assertRaises(BuildError):
            self.build()
        self.assertFalse(self.output.exists())

    # ------------------------------------------------------------------ ревизии и повтор

    def test_latest_revision_is_active_and_history_is_kept_in_manifest(self) -> None:
        first = edition_for(
            "2027-01-11",
            revision=1,
            events=[event_for("ev-2027-01-11-01", fact="Факт первой ревизии.")],
        )
        second = edition_for(
            "2027-01-11",
            revision=2,
            events=[event_for("ev-2027-01-11-01", fact="Факт второй ревизии.")],
        )
        self.write_edition(first)
        self.write_edition(second)
        result = self.build()
        self.assertEqual(len(result.editions), 1)
        self.assertEqual(result.editions[0].revision, 2)
        self.assertEqual([item.revision for item in result.editions[0].history], [1, 2])

        home = (self.output / "index.html").read_text("utf-8")
        self.assertIn("Факт второй ревизии.", home)
        self.assertNotIn("Факт первой ревизии.", home)
        self.assertIn("r2 · заменила r1", home)
        manifest = json.loads((self.output / "data/manifest.json").read_text("utf-8"))
        revisions = manifest["editions"][0]["revisions"]
        self.assertEqual([item["revision"] for item in revisions], [1, 2])
        self.assertEqual(revisions[0]["supersedes"], None)
        self.assertEqual(revisions[1]["supersedes"], "public-2027-01-11-r001")
        self.assertTrue((self.output / "data/editions/public-2027-01-11-r002.json").is_file())
        self.assertFalse((self.output / "data/editions/public-2027-01-11-r001.json").exists())

    def test_rebuild_is_deterministic_and_has_no_duplicate_dates(self) -> None:
        self.write_edition(edition_for("2027-01-10"))
        self.write_edition(edition_for("2027-01-11"))
        self.build()
        first = tree_digest(self.output)
        self.build()
        second = tree_digest(self.output)
        self.assertEqual(first, second)
        other = self.tmp / "dist-other"
        self.build(output_dir=other)
        self.assertEqual(first, tree_digest(other))
        manifest = json.loads((self.output / "data/manifest.json").read_text("utf-8"))
        dates = [item["date"] for item in manifest["editions"]]
        self.assertEqual(dates, sorted(set(dates)))
        archive = (self.output / "archive/index.html").read_text("utf-8")
        self.assertEqual(archive.count('class="archive-item"'), len(dates))

    def test_revision_gap_and_chain_errors(self) -> None:
        cases: list[tuple[str, list[dict]]] = [
            ("gap", [edition_for("2027-01-11", revision=2)]),
            (
                "gap-1-3",
                [
                    edition_for("2027-01-11", revision=1),
                    edition_for("2027-01-11", revision=3),
                ],
            ),
        ]
        for name, editions in cases:
            with self.subTest(case=name):
                case = self.tmp / name
                input_dir = case / "input"
                for data in editions:
                    self.write_edition(data, input_dir=input_dir)
                with self.assertRaises(BuildError) as context:
                    self.build(input_dir=input_dir, output_dir=case / "dist")
                self.assertIn("без пропусков", str(context.exception))

        bad_chain = edition_for("2027-01-12", revision=2)
        bad_chain["publication"]["supersedes"] = None
        case = self.tmp / "bad-chain"
        input_dir = case / "input"
        self.write_edition(bad_chain, input_dir=input_dir)
        with self.assertRaises(BuildError) as context:
            self.build(input_dir=input_dir, output_dir=case / "dist")
        self.assertIn("должна заменять", str(context.exception))

        first = edition_for("2027-01-13", revision=1)
        case = self.tmp / "bad-name"
        input_dir = case / "input"
        self.write_edition(
            first,
            input_dir=input_dir,
            name="public-2027-01-13-r002.json",
        )
        with self.assertRaises(BuildError) as context:
            self.build(input_dir=input_dir, output_dir=case / "dist")
        self.assertIn("имя файла", str(context.exception))

    def test_previous_dist_preserved_on_invalid_edition(self) -> None:
        self.write_edition(edition_for("2027-01-10"))
        self.build()
        before = tree_digest(self.output)
        self.write_edition(edition_for("2027-01-11"))
        text = (self.input / "public-2027-01-11-r001.json").read_text("utf-8")
        (self.input / "public-2027-01-11-r001.json").write_text(
            text.replace('"public_schema_version": "1.0"', '"public_schema_version": "2.0"'),
            encoding="utf-8",
        )
        with self.assertRaises(BuildError):
            self.build()
        self.assertEqual(before, tree_digest(self.output))

    # ------------------------------------------------------------------ архив

    def test_archive_multiple_dates_order_status_and_neighbors(self) -> None:
        for date in ("2027-01-10", "2027-01-11", "2027-01-12"):
            self.write_edition(edition_for(date))
        self.build()
        archive = (self.output / "archive/index.html").read_text("utf-8")
        links = re.findall(
            r'<a class="archive-link" href="\.\./editions/(\d{4}-\d{2}-\d{2})/index\.html"',
            archive,
        )
        self.assertEqual(links, ["2027-01-12", "2027-01-11", "2027-01-10"])
        options = re.findall(
            r'<option value="\.\./editions/(\d{4}-\d{2}-\d{2})/index\.html"',
            archive,
        )
        self.assertEqual(options, ["2027-01-12", "2027-01-11", "2027-01-10"])
        self.assertIn("Более ранних выпусков нет", archive)
        self.assertIn("Более новых выпусков нет", archive)
        self.assertIn('class="archive-neighbor"', archive)

        latest = (self.output / "editions/2027-01-12/index.html").read_text("utf-8")
        oldest = (self.output / "editions/2027-01-10/index.html").read_text("utf-8")
        self.assertIn("Последний доступный выпуск", latest)
        self.assertIn("Архивный выпуск", oldest)

    # ------------------------------------------------------------------ allow-list dist

    def test_dist_contains_only_allowlisted_files(self) -> None:
        self.write_edition(edition_for("2027-01-10"))
        self.write_edition(edition_for("2027-01-11"))
        static_copy = self.tmp / "static"
        shutil.copytree(STATIC_DIR, static_copy)
        (static_copy / "secret.txt").write_text("не должно попасть в dist", encoding="utf-8")
        (static_copy / "assets/css/extra.css").write_text("body{}", encoding="utf-8")
        (static_copy / "assets/js/evil.js").write_text("alert(1)", encoding="utf-8")
        self.build(static_dir=static_copy)
        actual = {path.relative_to(self.output).as_posix() for path in self.output.rglob("*") if path.is_file()}
        expected = {
            "index.html",
            "archive/index.html",
            "data/manifest.json",
            "editions/2027-01-10/index.html",
            "editions/2027-01-11/index.html",
            "data/editions/public-2027-01-10-r001.json",
            "data/editions/public-2027-01-11-r001.json",
            *EXPECTED_STATIC,
            *EXPECTED_DIRECTIONS,
        }
        self.assertEqual(actual, expected)

        bad_dist = self.tmp / "bad-dist"
        shutil.copytree(self.output, bad_dist)
        (bad_dist / "extra.txt").write_text("лишний файл", encoding="utf-8")
        problems = verify_dist(
            bad_dist,
            dates=["2027-01-10", "2027-01-11"],
            active_files=["public-2027-01-10-r001.json", "public-2027-01-11-r001.json"],
        )
        self.assertTrue(any("неразрешённый файл" in problem for problem in problems), problems)

    def test_unexpected_input_file_rejected(self) -> None:
        self.write_edition(edition_for("2027-01-10"))
        (self.input / "notes.txt").write_text("лишний файл", encoding="utf-8")
        with self.assertRaises(BuildError) as context:
            self.build()
        self.assertIn("неразрешённый файл", str(context.exception))
        self.assertFalse(self.output.exists())

    # ------------------------------------------------------------------ регрессии 3.2.1

    def test_previous_manifest_blocks_removed_date_and_revision(self) -> None:
        oldest = edition_for("2027-01-10")
        first = edition_for(
            "2027-01-11",
            revision=1,
            events=[event_for("ev-2027-01-11-01", fact="Факт первой ревизии.")],
        )
        second = edition_for(
            "2027-01-11",
            revision=2,
            events=[event_for("ev-2027-01-11-01", fact="Факт второй ревизии.")],
        )
        for data in (oldest, first, second):
            self.write_edition(data)
        self.build()
        before = tree_digest(self.output)

        (self.input / "public-2027-01-11-r002.json").unlink()
        with self.assertRaises(BuildError) as context:
            self.build()
        message = str(context.exception)
        self.assertIn("ранее принятая ревизия public-2027-01-11-r002", message)
        self.assertIn("активная ревизия уменьшилась", message)
        self.assertEqual(before, tree_digest(self.output))
        self.assertEqual([path.name for path in self.tmp.iterdir() if path.name.startswith(".dist.")], [])

        self.write_edition(second)
        (self.input / "public-2027-01-10-r001.json").unlink()
        with self.assertRaises(BuildError) as context:
            self.build()
        self.assertIn("2027-01-10: ранее опубликованная дата", str(context.exception))
        self.assertEqual(before, tree_digest(self.output))

    def test_previous_manifest_blocks_changed_accepted_revision(self) -> None:
        first = edition_for(
            "2027-01-11",
            revision=1,
            events=[event_for("ev-2027-01-11-01", fact="Факт первой ревизии.")],
        )
        second = edition_for(
            "2027-01-11",
            revision=2,
            events=[event_for("ev-2027-01-11-01", fact="Факт второй ревизии.")],
        )
        self.write_edition(first)
        self.write_edition(second)
        self.build()
        before = tree_digest(self.output)

        changed = copy.deepcopy(first)
        changed["events"][0]["fact"] = "Изменённый факт ранее принятой ревизии."
        self.write_edition(changed)
        with self.assertRaises(BuildError) as context:
            self.build()
        self.assertIn(
            "содержимое ранее принятой ревизии public-2027-01-11-r001 изменено",
            str(context.exception),
        )
        self.assertEqual(before, tree_digest(self.output))
        self.assertEqual([path.name for path in self.tmp.iterdir() if path.name.startswith(".dist.")], [])

    def test_previous_manifest_corruption_and_missing_manifest_do_not_reset(self) -> None:
        self.write_edition(edition_for("2027-01-10"))
        self.build()

        missing = self.tmp / "dist-missing"
        shutil.copytree(self.output, missing)
        (missing / "data/manifest.json").unlink()
        missing_before = tree_digest(missing)
        with self.assertRaises(BuildError) as context:
            self.build(output_dir=missing)
        self.assertIn("не содержит data/manifest.json", str(context.exception))
        self.assertEqual(missing_before, tree_digest(missing))

        manifest_path = self.output / "data/manifest.json"
        manifest_path.write_text('{"manifest_schema_version": "1.0",', encoding="utf-8")
        corrupt_before = tree_digest(self.output)
        with self.assertRaises(BuildError) as context:
            self.build()
        self.assertIn("предыдущий manifest повреждён", str(context.exception))
        self.assertEqual(corrupt_before, tree_digest(self.output))

    def test_explicit_previous_manifest_works_without_local_dist(self) -> None:
        oldest = edition_for("2027-01-10")
        self.write_edition(oldest)
        self.write_edition(edition_for("2027-01-11"))
        self.build()
        trusted = self.tmp / "trusted-manifest.json"
        shutil.copyfile(self.output / "data/manifest.json", trusted)

        new_output = self.tmp / "external-dist"
        (self.input / "public-2027-01-10-r001.json").unlink()
        with self.assertRaises(BuildError) as context:
            self.build(output_dir=new_output, previous_manifest=trusted)
        self.assertIn("2027-01-10: ранее опубликованная дата", str(context.exception))
        self.assertFalse(new_output.exists())

        self.write_edition(oldest)
        self.build(output_dir=new_output, previous_manifest=trusted)
        self.assertTrue((new_output / "index.html").is_file())
        self.assertTrue((new_output / "data/manifest.json").is_file())

        with self.assertRaises(BuildError) as context:
            self.build(output_dir=self.tmp / "no-previous", previous_manifest=self.tmp / "missing.json")
        self.assertIn("предыдущий manifest не найден", str(context.exception))

    def test_previous_manifest_allows_new_date_and_revision(self) -> None:
        self.write_edition(
            edition_for(
                "2027-01-10",
                revision=1,
                events=[event_for("ev-2027-01-10-01", fact="Первый вариант.")],
            )
        )
        self.build()
        self.write_edition(
            edition_for(
                "2027-01-10",
                revision=2,
                events=[event_for("ev-2027-01-10-01", fact="Второй вариант.")],
            )
        )
        self.write_edition(edition_for("2027-01-11"))
        self.build()
        manifest = json.loads((self.output / "data/manifest.json").read_text("utf-8"))
        self.assertEqual([item["date"] for item in manifest["editions"]], ["2027-01-10", "2027-01-11"])
        first = manifest["editions"][0]
        self.assertEqual(first["active_revision"], 2)
        self.assertEqual([revision["revision"] for revision in first["revisions"]], [1, 2])

    def test_strict_integer_fields_rejected(self) -> None:
        cases: list[tuple[str, dict, str]] = []
        data = edition_for("2027-01-11", revision=2)
        data["edition"]["revision"] = 2.0
        cases.append(("revision-float", data, "revision"))
        data = edition_for("2027-01-11")
        data["edition"]["revision"] = True
        cases.append(("revision-bool", data, "revision"))
        for reference in (0.0, True):
            metric = {
                "name": "Показатель",
                "value": 1.0,
                "unit": "%",
                "period": "2027",
                "status": "estimate",
                "source_ref": reference,
            }
            data = edition_for(
                "2027-01-11",
                events=[event_for("ev-2027-01-11-01", metrics=[metric])],
            )
            cases.append((f"source-ref-{type(reference).__name__}", data, "source_ref"))

        for name, data, field in cases:
            with self.subTest(case=name):
                case = self.tmp / name
                input_dir = case / "input"
                self.write_edition(data, input_dir=input_dir)
                with self.assertRaises(BuildError) as context:
                    self.build(input_dir=input_dir, output_dir=case / "dist")
                message = str(context.exception)
                self.assertIn(field, message)
                self.assertIn("integer", message)
                self.assertNotIn("Unknown format code", message)
                self.assertFalse((case / "dist").exists())

    def test_empty_events_rejected(self) -> None:
        self.write_edition(edition_for("2027-01-10", events=[]))
        with self.assertRaises(BuildError) as context:
            self.build()
        self.assertIn("events", str(context.exception))
        self.assertFalse(self.output.exists())

    def test_unsafe_urls_rejected_without_leaking_values(self) -> None:
        cases = {
            "userinfo": "https://user:password@example.org/path?token=secret-value",
            "control": "https://example.org/path\nnext?token=secret-value",
            "token": "https://example.org/path?token=secret-value",
            "access-token": "https://example.org/path?access_token=secret-value",
            "api-key": "https://example.org/path?api_key=secret-value",
            "api-key-alias": "https://example.org/path?Api-Key=secret-value",
            "encoded-name": "https://example.org/path?%74oken=secret-value",
            "password": "https://example.org/path?password=secret-value",
            "signature": "https://example.org/path?signature=secret-value",
            "csrf-token": "https://example.org/path?csrf_token=secret-value",
            "aws-signature": "https://example.org/path?X-Amz-Signature=secret-value",
            "fragment": "https://example.org/path#access_token=secret-value",
        }
        for name, url in cases.items():
            with self.subTest(case=name):
                case = self.tmp / f"url-{name}"
                input_dir = case / "input"
                data = edition_for(
                    "2027-01-10",
                    events=[
                        event_for(
                            "ev-2027-01-10-01",
                            sources=[source_for(url=url)],
                        )
                    ],
                )
                self.write_edition(data, input_dir=input_dir)
                with self.assertRaises(BuildError) as context:
                    self.build(input_dir=input_dir, output_dir=case / "dist")
                message = str(context.exception)
                self.assertNotIn(url, message)
                self.assertNotIn("secret-value", message)
                self.assertFalse((case / "dist").exists())

    def test_metric_number_precision_preserved(self) -> None:
        self.assertEqual(format_number(0.000000123), "0,000000123")
        self.assertEqual(format_number(1.123456789), "1,123456789")
        metrics = [
            {
                "name": "Малая величина",
                "value": 0.000000123,
                "unit": "ед.",
                "period": "2027",
                "status": "actual",
                "source_ref": 0,
            },
            {
                "name": "Длинная дробь",
                "value": 1.123456789,
                "unit": "ед.",
                "period": "2027",
                "status": "actual",
                "source_ref": 0,
            },
        ]
        self.write_edition(
            edition_for(
                "2027-01-10",
                events=[event_for("ev-2027-01-10-01", metrics=metrics)],
            )
        )
        self.build()
        home = (self.output / "index.html").read_text("utf-8")
        self.assertIn("0,000000123", home)
        self.assertIn("1,123456789", home)

    def test_duplicate_editorial_content_in_consecutive_revisions_rejected(self) -> None:
        self.write_edition(edition_for("2027-01-11", revision=1))
        self.write_edition(edition_for("2027-01-11", revision=2))
        with self.assertRaises(BuildError) as context:
            self.build()
        self.assertIn("не меняет редакционное содержимое", str(context.exception))
        self.assertFalse(self.output.exists())

    def test_editorial_content_method_return_a_b_a_allowed(self) -> None:
        event_a = event_for("ev-2027-01-11-01", fact="Факт A.")
        event_b = event_for("ev-2027-01-11-01", fact="Факт B.")
        for revision, event in ((1, event_a), (2, event_b), (3, event_a)):
            self.write_edition(
                edition_for("2027-01-11", revision=revision, events=[event])
            )
        result = self.build()
        self.assertEqual(result.editions[0].revision, 3)
        manifest = json.loads((self.output / "data/manifest.json").read_text("utf-8"))
        self.assertEqual([item["revision"] for item in manifest["editions"][0]["revisions"]], [1, 2, 3])

    def test_daily_window_must_be_exact_0650_to_0650_moscow(self) -> None:
        bad_cases = (
            ("wrong-time", "2027-01-10T09:00:00+03:00", "2027-01-11T09:00:00+03:00"),
            ("short", "2027-01-11T04:50:00+03:00", "2027-01-11T06:50:00+03:00"),
            ("seconds", "2027-01-10T06:50:00+03:00", "2027-01-11T06:50:01+03:00"),
        )
        for name, start, end in bad_cases:
            with self.subTest(case=name):
                case = self.tmp / f"window-{name}"
                input_dir = case / "input"
                data = edition_for("2027-01-11")
                data["edition"]["window_start"] = start
                data["edition"]["window_end"] = end
                self.write_edition(data, input_dir=input_dir)
                with self.assertRaises(BuildError) as context:
                    self.build(input_dir=input_dir, output_dir=case / "dist")
                self.assertIn("06:50", str(context.exception))
                self.assertFalse((case / "dist").exists())

        utc_case = self.tmp / "window-utc"
        utc_input = utc_case / "input"
        data = edition_for("2027-01-11")
        data["edition"]["window_start"] = "2027-01-10T03:50:00+00:00"
        data["edition"]["window_end"] = "2027-01-11T03:50:00+00:00"
        self.write_edition(data, input_dir=utc_input)
        self.build(input_dir=utc_input, output_dir=utc_case / "dist")
        self.assertTrue((utc_case / "dist/index.html").is_file())


if __name__ == "__main__":
    unittest.main()
