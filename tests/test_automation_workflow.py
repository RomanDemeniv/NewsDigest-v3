"""Контрактные проверки подготовленного автоматического production-workflow.

Тесты не запускают GitHub Actions и не используют PyYAML: проверяется текст
workflow, расписание cron и сохранность ограничений безопасности. Реальный
OIDC/WIF-обмен проверяется отдельным workflow-запуском после слияния ветки.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/import-production.yml"


def _cron_minutes_msk(cron: str) -> set[int]:
    """Минуты от полуночи МСК для cron с одним/несколькими значениями минут и часов."""
    minute_field, hour_field, day, month, weekday = cron.split()
    if (day, month, weekday) != ("*", "*", "*"):
        raise AssertionError(f"неподдерживаемое ограничение cron в тесте: {cron}")

    def _expand(field: str, limit: int) -> list[int]:
        values: list[int] = []
        for part in field.split(","):
            if "-" in part:
                start, end = (int(value) for value in part.split("-", 1))
                values.extend(range(start, end + 1))
            else:
                values.append(int(part))
        if any(value < 0 or value >= limit for value in values):
            raise AssertionError(f"значение вне диапазона в cron: {cron}")
        return sorted(set(values))

    result: set[int] = set()
    for hour in _expand(hour_field, 24):
        for minute in _expand(minute_field, 60):
            utc_minutes = hour * 60 + minute
            result.add((utc_minutes + 3 * 60) % (24 * 60))
    return result


class AutomationWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = WORKFLOW.read_text(encoding="utf-8")
        cls.crons = re.findall(r"^\s*-\s+cron:\s*'([^']+)'", cls.text, flags=re.MULTILINE)

    def test_schedule_covers_the_deadline_and_manual_recovery_remains(self) -> None:
        self.assertGreaterEqual(len(self.crons), 3)
        self.assertIn("workflow_dispatch:", self.text)
        self.assertIn("schedule:", self.text)
        for forbidden in ("pull_request:", "push:", "workflow_run:"):
            self.assertNotIn(forbidden, self.text)

        times: set[int] = set()
        for cron in self.crons:
            times |= _cron_minutes_msk(cron)
        # 06:50 МСК — конец редакционного окна, 09:00 МСК — дедлайн готовности.
        before_deadline = sorted(value for value in times if 6 * 60 + 50 <= value < 9 * 60)
        self.assertGreaterEqual(
            len(before_deadline),
            4,
            "нужно несколько попыток импорта между 06:50 и 09:00 МСК",
        )
        self.assertTrue(
            any(9 * 60 <= value < 10 * 60 for value in times),
            "нужен контрольный запуск после 09:00 МСК",
        )
        self.assertTrue(any(value >= 12 * 60 for value in times), "нужен догоняющий запуск днём")
        self.assertIn("cancel-in-progress: false", self.text)
        self.assertIn("group: pages", self.text)

    def test_retries_and_history_guards_are_preserved(self) -> None:
        self.assertIn("for attempt in 1 2 3; do", self.text)
        self.assertIn('"$@" && return 0', self.text)
        self.assertIn("--retry 2 --retry-delay 3 --retry-connrefused", self.text)
        self.assertIn("id: freshness", self.text)
        self.assertIn("freshness_code: ${{ steps.freshness.outputs.code }}", self.text)
        self.assertIn("if: needs.build.outputs.freshness_code == 'delayed'", self.text)
        self.assertIn("verify_composite_dist", self.text)
        self.assertIn("production-previous-manifest", self.text)
        self.assertIn("Refuse real production data during empty bootstrap", self.text)
        self.assertIn("Verify Drive least-privilege isolation for both public namespaces", self.text)
        self.assertIn("Remove downloaded source and publication state before artifact upload", self.text)

    def test_keepalive_is_schedule_only_and_its_write_permission_is_isolated(self) -> None:
        self.assertIn("keepalive:", self.text)
        self.assertIn("github.event_name == 'schedule'", self.text)
        self.assertIn("contents: write", self.text)
        self.assertIn(".automation/heartbeat.json", self.text)
        # Права build/deploy не расширялись: contents: write встречается только
        # в отдельном keepalive-job, а верхнеуровневые permissions пусты.
        self.assertEqual(self.text.count("contents: write"), 1)
        self.assertIn("permissions: {}", self.text)
        build_block = self.text.split("  build:", 1)[1].split("  deploy:", 1)[0]
        self.assertNotIn("contents: write", build_block)
        deploy_block = self.text.split("  deploy:", 1)[1].split("  keepalive:", 1)[0]
        self.assertNotIn("contents: write", deploy_block)
        self.assertIn("persist-credentials: false", self.text)

        # Keepalive не получает OIDC/Pages и других прав, запускается только
        # по расписанию после успешной сборки, пишет лишь heartbeat.
        keepalive_block = self.text.split("  keepalive:", 1)[1]
        self.assertIn("    permissions:\n      contents: write\n    steps:", keepalive_block)
        self.assertIn(
            "if: ${{ always() && github.event_name == 'schedule' && needs.build.result == 'success' }}",
            keepalive_block,
        )
        self.assertNotIn("id-token", keepalive_block)
        self.assertNotIn("deploy-pages", keepalive_block)
        self.assertNotIn("google-github-actions", keepalive_block)
        self.assertNotIn("drive_import", keepalive_block)
        self.assertIn("persist-credentials: false", keepalive_block)
        self.assertIn("git add .automation/heartbeat.json", keepalive_block)
        self.assertNotIn("git add -A", keepalive_block)
        self.assertIn("push origin HEAD:main; then", keepalive_block)
        self.assertNotIn("--force", keepalive_block)


if __name__ == "__main__":
    unittest.main()
