"""Статический HTML-рендер публичного выпуска без шаблонизатора и сети.

Весь динамический текст и URL экранируются. HTML собирается только из
проверенных полей PublicEdition; исходный HTML из данных не используется.
Визуальные классы и статические ассеты переиспользуют интерфейс v1.
"""

from __future__ import annotations

import html
import re
from decimal import Decimal

from .validation import MOSCOW, PUBLICATION_DEADLINE_MSK, parse_date, parse_datetime

TOPICS = (
    ("oil_gas", "Нефть и газ", "oil_gas.svg"),
    ("russia_economy", "Экономика России", "economy_ru.svg"),
    ("global_economy", "Мировая экономика", "economy_global.svg"),
    ("energy", "Энергетика", "energy.svg"),
    ("tech_ai", "Технологии и ИИ", "tech.svg"),
    ("gadgets", "Потребительская электроника", "gadgets.svg"),
    ("automotive", "Автомобили и автотехнологии", "auto.svg"),
    ("gaming", "Игровая индустрия и устройства", "gaming.svg"),
)
TOPIC_LABELS = {code: label for code, label, _ in TOPICS}
TYPE_LABELS = {
    "fact": "Факт",
    "announcement": "Анонс",
    "forecast": "Прогноз",
    "claim": "Заявление",
    "research": "Исследование",
    "rumor": "Неподтверждённая информация",
}
CONFIDENCE_LABELS = {
    "confirmed": "Подтверждено",
    "supported": "Подкреплено источниками",
    "unverified": "Не подтверждено",
}
ACCESS_LABELS = {
    "full": "полный текст",
    "excerpt": "фрагмент",
    "metadata": "метаданные",
}
ROLE_LABELS = {"primary": "основной источник", "secondary": "дополнительный источник"}
METRIC_STATUS_LABELS = {
    "actual": "фактическое значение",
    "estimate": "оценка",
    "forecast": "прогноз",
    "planned": "план",
}
ENTITY_TYPE_LABELS = {
    "company": "компания",
    "project": "проект",
    "product": "продукт",
    "technology": "технология",
    "country": "страна",
    "organization": "организация",
    "person": "публичное лицо",
    "market": "рынок",
}
KIND_LABELS = {
    "publication": "публикация",
    "decision": "решение",
    "release": "релиз",
    "project_milestone": "веха проекта",
    "other": "другое",
}
PRIORITY_CLASS = {"headline": "lead", "main": "main", "brief": "brief"}

DATASET_SYNTHETIC = "synthetic"
DATASET_PRODUCTION = "production"
DATASETS = (DATASET_SYNTHETIC, DATASET_PRODUCTION)

_DATASET_BADGE = (
    '    <span class="dataset-badge" title="Демонстрационный набор данных">'
    "Синтетические данные</span>\n"
)
_PRODUCTION_FOOTER_TEXT = (
    "NewsDigest — ежедневная аналитическая сводка важных мировых событий. "
    "Публичные выпуски проходят редакционную проверку."
)

_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_QUARTER_RE = re.compile(r"^(?P<year>\d{4})-Q(?P<quarter>[1-4])$")
_MONTH_RE = re.compile(r"^(?P<year>\d{4})-(?P<month>0[1-9]|1[0-2])$")
_QUARTERS = {1: "I", 2: "II", 3: "III", 4: "IV"}
_MONTHS = {
    1: "январь",
    2: "февраль",
    3: "март",
    4: "апрель",
    5: "май",
    6: "июнь",
    7: "июль",
    8: "август",
    9: "сентябрь",
    10: "октябрь",
    11: "ноябрь",
    12: "декабрь",
}

_THEME_SCRIPT = """  <script>
    /* Тема выставляется до первой отрисовки: выбор хранится, по умолчанию — тёмная. */
    (function () {
      var theme = "dark";
      try {
        var saved = window.localStorage.getItem("newsdigest-theme");
        if (saved === "light" || saved === "dark") theme = saved;
      } catch (error) {
        /* Хранилище недоступно: остаётся тёмная тема. */
      }
      document.documentElement.setAttribute("data-theme", theme);
    })();
  </script>"""

_MASTHEAD_TEMPLATE = """<header class="masthead">
  <div class="wrap masthead-inner">
    <a class="brand" href="{root}index.html">News<span>Digest</span></a>
    <span class="dataset-badge" title="Демонстрационный набор данных">Синтетические данные</span>
    <p class="masthead-tagline">Ежедневная аналитическая сводка важных мировых событий</p>
    <div class="masthead-tools">
      <a class="masthead-link" href="{root}archive/index.html">Архив</a>
      <button class="theme-toggle" type="button" data-theme-toggle aria-pressed="false" aria-label="Переключить на светлую тему">
        <svg class="icon-sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true" focusable="false">
          <circle cx="12" cy="12" r="4.2"></circle>
          <path d="M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5 5l1.6 1.6M17.4 17.4L19 19M19 5l-1.6 1.6M6.6 17.4L5 19"></path>
        </svg>
        <svg class="icon-moon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">
          <path d="M20.5 14.6A8.6 8.6 0 0 1 9.4 3.5a8.6 8.6 0 1 0 11.1 11.1z"></path>
        </svg>
        <span class="visually-hidden" data-theme-label>Светлая тема</span>
      </button>
    </div>
  </div>
</header>"""

_FOOTER_TEMPLATE = """<footer class="site-footer">
  <div class="wrap">
    <p>NewsDigest — демонстрационный прототип публичного портала на синтетических данных. Это не реальная новостная публикация.</p>
    <div class="footer-links">
      <a href="{root}index.html">Главная</a>
      <a href="{root}archive/index.html">Архив выпусков</a>
      <a href="{root}data/manifest.json">Публичные данные (manifest)</a>
    </div>
  </div>
</footer>"""


def _masthead_html(root: str, dataset: str) -> str:
    markup = _MASTHEAD_TEMPLATE.replace("{root}", root)
    if dataset == DATASET_PRODUCTION:
        markup = markup.replace(_DATASET_BADGE, "")
    return markup


def _footer_html(root: str, dataset: str) -> str:
    markup = _FOOTER_TEMPLATE.replace("{root}", root)
    if dataset == DATASET_PRODUCTION:
        markup = markup.replace(
            "NewsDigest — демонстрационный прототип публичного портала на синтетических данных. "
            "Это не реальная новостная публикация.",
            _PRODUCTION_FOOTER_TEXT,
        )
    return markup


# --------------------------------------------------------------------------- утилиты


def esc(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def plural(number: int, one: str, few: str, many: str) -> str:
    if number % 10 == 1 and number % 100 != 11:
        return one
    if number % 10 in (2, 3, 4) and number % 100 not in (12, 13, 14):
        return few
    return many


def format_date(value: object) -> str:
    if isinstance(value, str) and _DATE_ONLY_RE.match(value):
        return parse_date(value).strftime("%d.%m.%Y")
    return str(value)


def format_datetime_moscow(value: object) -> str:
    if isinstance(value, str):
        return parse_datetime(value).astimezone(MOSCOW).strftime("%d.%m.%Y %H:%M")
    return str(value)


def format_number(value: object) -> str:
    """Детерминированное представление числа без потери знаков после запятой."""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        # str(float) в Python — кратчайшая запись, точно восстанавливающая double.
        # Decimal(str(value)) переводит её в обычную запись без округления до 6 знаков.
        text = format(Decimal(str(value)), "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        if text in ("", "-0"):
            text = "0"
        return text.replace(".", ",")
    return str(value)


def _timestamp_html(value: object) -> str:
    if value is None:
        return '<span class="source-note">дата не указана</span>'
    if isinstance(value, str) and _DATE_ONLY_RE.match(value):
        display = format_date(value)
    elif isinstance(value, str):
        display = format_datetime_moscow(value)
    else:
        display = str(value)
    return f'<time datetime="{esc(value)}">{esc(display)}</time>'


def _expected_date_html(value: object) -> str:
    if value is None:
        return "дата не определена"
    if isinstance(value, str) and (_DATE_ONLY_RE.match(value) or "T" in value):
        return _timestamp_html(value)
    if isinstance(value, str):
        match = _QUARTER_RE.match(value)
        if match:
            return esc(f"{_QUARTERS[int(match.group('quarter'))]} квартал {match.group('year')}")
        match = _MONTH_RE.match(value)
        if match:
            return esc(f"{_MONTHS[int(match.group('month'))]} {match.group('year')}")
        return esc(value)
    return esc(value)


def _display_timestamp(value: object) -> str:
    if isinstance(value, str) and _DATE_ONLY_RE.match(value):
        return format_date(value)
    if isinstance(value, str):
        return format_datetime_moscow(value)
    return str(value)


def event_topics(event: dict) -> list[str]:
    topics = [event["topic"]]
    for code in event.get("related_topics", []):
        if code not in topics:
            topics.append(code)
    return topics


def unique_source_count(edition: dict) -> int:
    urls = {
        source["url"]
        for event in edition.get("events", [])
        for source in event.get("sources", [])
    }
    return len(urls)


def _description(edition: dict) -> str:
    text = edition.get("summary")
    if not text:
        events = edition.get("events", [])
        lead = next((event for event in events if event["priority"] == "headline"), None)
        text = lead["fact"] if lead else (events[0]["fact"] if events else "Публичный выпуск NewsDigest.")
    compact = " ".join(text.split())
    if len(compact) > 160:
        compact = compact[:157].rstrip() + "..."
    return compact


# --------------------------------------------------------------------------- страница


def _page_shell(
    *,
    root: str,
    title: str,
    description: str,
    body: str,
    dataset: str = DATASET_SYNTHETIC,
) -> str:
    if dataset not in DATASETS:
        raise ValueError(f"неизвестный dataset: {dataset}")
    return (
        "<!DOCTYPE html>\n"
        '<html lang="ru" data-theme="dark">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '  <meta name="color-scheme" content="dark light">\n'
        '  <meta name="theme-color" content="#101318">\n'
        f'  <meta name="newsdigest-dataset" content="{dataset}">\n'
        f'  <meta name="description" content="{esc(description)}">\n'
        f"  <title>{esc(title)}</title>\n"
        f'  <link rel="stylesheet" href="{root}assets/css/main.css">\n'
        f'  <link rel="stylesheet" href="{root}assets/css/v3.css">\n'
        + _THEME_SCRIPT
        + "\n"
        + f'  <script src="{root}assets/js/site.js" defer></script>\n'
        + f'  <script src="{root}assets/js/v3.js" defer></script>\n'
        "</head>\n"
        f'<body data-dataset="{dataset}">\n'
        '<a class="skip-link" href="#main">Перейти к содержанию</a>\n'
        + _masthead_html(root, dataset)
        + '\n<main id="main">\n'
        + body
        + "\n</main>\n"
        + _footer_html(root, dataset)
        + "\n</body>\n</html>\n"
    )


# --------------------------------------------------------------------------- выпуск


def _freshness_section(
    latest_date: str,
    *,
    dataset: str = DATASET_SYNTHETIC,
    release_ready_msk: str = "09:00",
) -> str:
    deadline = PUBLICATION_DEADLINE_MSK.strftime("%H:%M")
    if dataset == DATASET_PRODUCTION:
        return (
            '<section class="freshness" data-freshness '
            f'data-latest-date="{esc(latest_date)}" data-window-end="{esc(deadline)}" '
            f'data-release-ready="{esc(release_ready_msk)}" '
            'aria-labelledby="freshness-title">\n'
            '  <div class="freshness-head">\n'
            '    <h2 id="freshness-title">Выпуск за сегодня</h2>\n'
            '    <span class="pill pill--unknown" data-freshness-state>Проверяется в браузере</span>\n'
            "  </div>\n"
            '  <p class="section-note" data-freshness-note>'
            f'Последний доступный выпуск — {esc(format_date(latest_date))}. '
            f'Ожидаемое время готовности выпуска — {esc(release_ready_msk)} МСК; редакционное окно '
            f'заканчивается в {esc(deadline)} МСК. Задержка определяется после времени готовности. '
            "Статус рассчитывается по текущей дате и времени МСК в браузере; "
            "на детерминированность сборки это не влияет.</p>\n"
            "</section>"
        )
    return (
        '<section class="freshness" data-freshness '
        f'data-latest-date="{esc(latest_date)}" data-deadline="{esc(deadline)}" '
        'aria-labelledby="freshness-title">\n'
        '  <div class="freshness-head">\n'
        '    <h2 id="freshness-title">Выпуск за сегодня</h2>\n'
        '    <span class="pill pill--unknown" data-freshness-state>Проверяется в браузере</span>\n'
        "  </div>\n"
        '  <p class="section-note" data-freshness-note>'
        f'Последний доступный выпуск — {esc(format_date(latest_date))}. '
        "Статус за сегодня определяется по текущей дате и времени МСК в браузере; "
        "на детерминированность сборки это не влияет.</p>\n"
        "</section>"
    )


def _issue_head(
    edition: dict,
    *,
    root: str,
    is_latest: bool,
    permalink_href: str | None,
    dataset: str = DATASET_SYNTHETIC,
) -> str:
    meta = edition["edition"]
    publication = edition["publication"]
    date = meta["date"]
    status = "Последний доступный выпуск" if is_latest else "Архивный выпуск"
    status_class = "pill--ready" if is_latest else "pill--unknown"
    revision = meta["revision"]
    revision_note = f"r{revision}"
    if revision > 1:
        revision_note += f" · заменила r{revision - 1}"
    materials = len(edition.get("events", []))
    sources = unique_source_count(edition)
    back = (
        f'  <a class="issue-back" href="{root}archive/index.html">← Все выпуски</a>\n'
        if permalink_href is None
        else ""
    )
    permalink = (
        f'    <p><a class="more-link" href="{esc(permalink_href)}">Постоянная ссылка '
        '<span aria-hidden="true">→</span></a></p>\n'
        if permalink_href is not None
        else ""
    )
    banner = (
        '  <p class="preview-banner">Демонстрационный прототип на синтетических данных. '
        "Это не реальная новостная публикация.</p>\n"
        if dataset == DATASET_SYNTHETIC
        else ""
    )
    return (
        '<header class="issue-head">\n'
        + back
        + banner
        + f'  <h1 class="issue-title">Выпуск от {esc(format_date(date))}</h1>\n'
        + '  <div class="issue-facts">\n'
        + f'    <p><span class="label">Статус</span><span class="pill {status_class}">{status}</span></p>\n'
        + f'    <p><span class="label">Ревизия</span>{esc(revision_note)}</p>\n'
        + f'    <p><span class="label">Обновлён</span>{_timestamp_html(publication["published_at"])}</p>\n'
        + f'    <p>Материалов: {materials} · Источников: {sources}</p>\n'
        + f'    <p><span class="label">Окно</span>{esc(format_datetime_moscow(meta["window_start"]))} — '
        f'{esc(format_datetime_moscow(meta["window_end"]))} (МСК)</p>\n'
        + permalink
        + "  </div>\n"
        + "</header>"
    )


def _day_picture(edition: dict) -> str:
    summary = edition.get("summary")
    if not summary:
        return ""
    return (
        '<section class="day-picture" aria-labelledby="day-picture-title">\n'
        '  <h2 id="day-picture-title">Сводка выпуска</h2>\n'
        f"  <p>{esc(summary)}</p>\n"
        '  <p class="day-picture-note">Публичная редакционная сводка. '
        "Полный текст выпуска — в материалах и источниках ниже.</p>\n"
        "</section>"
    )


def _topic_filter(events: list[dict]) -> str:
    counts = {code: 0 for code, _, _ in TOPICS}
    for event in events:
        for code in event_topics(event):
            if code in counts:
                counts[code] += 1
    buttons = [
        '<button class="topic-filter-button is-active" type="button" id="topic-all" '
        'data-topic-filter="all" aria-pressed="true" disabled>'
        '<span class="topic-filter-label">Все материалы</span>'
        f'<span class="topic-filter-count">{len(events)}</span>'
        "</button>"
    ]
    for code, label, _ in TOPICS:
        count = counts[code]
        empty = " is-empty" if count == 0 else ""
        buttons.append(
            f'<button class="topic-filter-button{empty}" type="button" id="topic-{code}" '
            f'data-topic-filter="{code}" aria-pressed="false" disabled>'
            f'<span class="topic-filter-label">{esc(label)}</span>'
            f'<span class="topic-filter-count">{count}</span>'
            "</button>"
        )
    return (
        '<section class="section topic-filter-section" id="directions" aria-labelledby="topic-filter-title">\n'
        '  <div class="section-head">\n'
        '    <h2 id="topic-filter-title">Направления выпуска</h2>\n'
        '    <p class="section-note">Показаны все материалы. Выберите направление, чтобы оставить '
        "только его материалы. Материал может входить в несколько направлений.</p>\n"
        "  </div>\n"
        '  <div class="topic-filter" role="group" aria-label="Фильтр материалов по направлениям" '
        "data-topic-filter-group>\n    "
        + "\n    ".join(buttons)
        + "\n  </div>\n"
        + f'  <p class="topic-filter-status" data-topic-status aria-live="polite">Показаны все материалы: {len(events)}.</p>\n'
        + '  <p class="topic-filter-empty" data-topic-empty hidden>В этом выпуске нет материалов '
        "выбранного направления. Другие направления доступны в фильтре.</p>\n"
        + "  <noscript><p class=\"section-note\">Фильтр по направлениям работает с включённым "
        "JavaScript. Сейчас показаны все материалы выпуска.</p></noscript>\n"
        "</section>"
    )


def _primary_source(event: dict) -> dict:
    for source in event["sources"]:
        if source["role"] == "primary":
            return source
    return event["sources"][0]


def _source_inline(source: dict) -> str:
    parts = [
        f'<a href="{esc(source["url"])}" rel="noopener noreferrer" target="_blank">'
        f'{esc(source["publisher"])}</a>'
    ]
    if source.get("published_at") is not None:
        parts.append(_timestamp_html(source["published_at"]))
    parts.append(f'<span class="story-source-access">{esc(ACCESS_LABELS[source["access"]])}</span>')
    return " ".join(parts)


def _sources_section(event: dict) -> str:
    items = []
    for source in event["sources"]:
        items.append(
            "<li>"
            + _source_inline(source)
            + f' <span class="source-domain">{esc(ROLE_LABELS[source["role"]])}</span>'
            + "</li>"
        )
    return (
        '<section class="story-block">\n'
        "  <h4>Источники</h4>\n"
        "  <ul>\n    "
        + "\n    ".join(items)
        + "\n  </ul>\n</section>"
    )


def _metrics_list(event: dict) -> str:
    metrics = event.get("metrics") or []
    if not metrics:
        return ""
    sources = event["sources"]
    items = []
    for metric in metrics:
        source = sources[metric["source_ref"]]
        parts = [
            f'<strong>{esc(metric["name"])}</strong>: '
            f'{esc(format_number(metric["value"]))} {esc(metric["unit"])}',
            f'<span class="source-note">период: {esc(metric["period"])}; '
            f'статус: {esc(METRIC_STATUS_LABELS[metric["status"]])}</span>',
        ]
        if "previous_value" in metric:
            previous = f'предыдущее значение: {format_number(metric["previous_value"])} {metric["unit"]}'
            if metric.get("previous_as_of") is not None:
                previous += f' на {_display_timestamp(metric["previous_as_of"])}'
            parts.append(f'<span class="source-note">{esc(previous)}</span>')
        if metric.get("subject"):
            parts.append(f'<span class="source-note">объект: {esc(metric["subject"])}</span>')
        if metric.get("basis"):
            parts.append(f'<span class="source-note">база расчёта: {esc(metric["basis"])}</span>')
        parts.append(f'<span class="source-note">источник: {esc(source["publisher"])}</span>')
        items.append("<li>" + " ".join(parts) + "</li>")
    return (
        '<ul class="story-figures" aria-label="Структурированные метрики события">\n    '
        + "\n    ".join(items)
        + "\n  </ul>"
    )


def _block(title: str, text: object, *, warning: bool = False) -> str:
    if not text:
        return ""
    css = "story-block story-block--warning" if warning else "story-block"
    return f'<section class="{css}">\n  <h4>{esc(title)}</h4>\n  <p>{esc(text)}</p>\n</section>'


def _entities_section(event: dict) -> str:
    entities = event.get("entities") or []
    if not entities:
        return ""
    items = [
        f'<li>{esc(entity["name"])} <span class="source-note">{esc(ENTITY_TYPE_LABELS[entity["type"]])}</span></li>'
        for entity in entities
    ]
    return (
        '<section class="story-block">\n'
        "  <h4>Сущности</h4>\n"
        "  <ul>\n    " + "\n    ".join(items) + "\n  </ul>\n</section>"
    )


def _meta_footer(event: dict) -> str:
    return (
        '<footer class="story-meta">\n  <dl>\n'
        "    <dt>Дата события</dt>\n"
        f"    <dd>{_timestamp_html(event['occurred_at'])}</dd>\n"
        "    <dt>Подтверждение</dt>\n"
        f"    <dd>{esc(CONFIDENCE_LABELS[event['confidence']])}</dd>\n"
        "  </dl>\n</footer>"
    )


def _kicker(event: dict) -> str:
    parts = []
    for index, code in enumerate(event_topics(event)):
        css = "story-topic" if index == 0 else "story-topic story-topic--extra"
        parts.append(f'<span class="{css}">{esc(TOPIC_LABELS[code])}</span>')
    parts.append(f'<span class="story-type">{esc(TYPE_LABELS[event["type"]])}</span>')
    parts.append(
        f'<span class="badge" title="Степень подтверждения">{esc(CONFIDENCE_LABELS[event["confidence"]])}</span>'
    )
    return " ".join(parts)


def _story(event: dict) -> str:
    priority = event["priority"]
    variant = PRIORITY_CLASS[priority]
    topics = event_topics(event)
    title_tag = "h2" if priority == "headline" else "h3"
    context = _block("Контекст", event.get("context"))
    impact = _block("Отраслевая значимость", event.get("impact"))
    uncertainty = _block("Неопределённость", event.get("uncertainty"), warning=True)
    entities = _entities_section(event)
    sources = _sources_section(event)
    meta = _meta_footer(event)
    metrics = _metrics_list(event)
    primary = _primary_source(event)
    source_line = (
        '<p class="story-source"><span class="label">Основной источник</span> '
        + _source_inline(primary)
        + "</p>"
    )

    if priority == "brief":
        has_extra = bool(
            context
            or impact
            or uncertainty
            or entities
            or len(event["sources"]) > 1
        )
        if has_extra:
            body = (
                '<details class="story-more">\n'
                "  <summary>\n"
                '    <span class="story-more-open">Подробности и источники</span>\n'
                '    <span class="story-more-close">Свернуть</span>\n'
                "  </summary>\n"
                '  <div class="story-detail">\n    '
                + "\n    ".join(part for part in (context, impact, uncertainty, sources, entities, meta) if part)
                + "\n  </div>\n</details>"
            )
            content = metrics + "\n" + source_line + "\n" + body
        else:
            content = metrics + "\n" + source_line
    else:
        content = "\n".join(
            part for part in (metrics, context, impact, uncertainty, source_line, sources, entities, meta) if part
        )

    return (
        f'<article class="story story--{variant}" id="{esc(event["id"])}" '
        f'data-event-id="{esc(event["id"])}" data-topics="{esc(" ".join(topics))}">\n'
        "  <header class=\"story-head\">\n"
        f'    <p class="story-kicker">{_kicker(event)}</p>\n'
        f'    <{title_tag} class="story-title">{esc(event["title"])}</{title_tag}>\n'
        "  </header>\n"
        f'  <p class="story-summary">{esc(event["fact"])}</p>\n'
        + (content + "\n" if content else "")
        + "</article>"
    )


def _main_block(events: list[dict]) -> str:
    lead = next((event for event in events if event["priority"] == "headline"), None)
    mains = [event for event in events if event["priority"] == "main"]
    if not lead and not mains:
        return ""
    inner = []
    if lead:
        inner.append(_story(lead))
    if mains:
        inner.append(
            '<div class="stories stories--after-lead">\n    '
            + "\n    ".join(_story(event) for event in mains)
            + "\n  </div>"
        )
    return (
        '<section class="section" id="main-block" aria-labelledby="main-title">\n'
        '  <div class="section-head">\n'
        '    <h2 id="main-title">Основной блок</h2>\n'
        '    <p class="section-note">Главное событие и основные материалы выпуска.</p>\n'
        "  </div>\n  "
        + "\n  ".join(inner)
        + "\n</section>"
    )


def _brief_block(events: list[dict]) -> str:
    briefs = [event for event in events if event["priority"] == "brief"]
    if not briefs:
        return ""
    count = len(briefs)
    return (
        '<section class="section" id="additional" aria-labelledby="additional-title">\n'
        '  <div class="section-head">\n'
        '    <h2 id="additional-title">Короткие новости</h2>\n'
        f'    <p class="section-note">{count} {plural(count, "материал", "материала", "материалов")} '
        "вне основного блока.</p>\n"
        "  </div>\n"
        '  <div class="stories stories--compact">\n    '
        + "\n    ".join(_story(event) for event in briefs)
        + "\n  </div>\n</section>"
    )


def _trends_section(events: list[dict], trends: list[dict]) -> str:
    if not trends:
        return ""
    titles = {event["id"]: event["title"] for event in events}
    cards = []
    for trend in trends:
        links = []
        for event_id in trend["event_ids"]:
            title = titles.get(event_id)
            if title is not None:
                links.append(f'<a href="#{esc(event_id)}">{esc(title)}</a>')
            else:
                links.append(f'<span class="source-note">{esc(event_id)}</span>')
        cards.append(
            '<div class="notice">\n'
            f'  <h3>{esc(trend["title"])}</h3>\n'
            f'  <p>{esc(trend["analysis"])}</p>\n'
            f'  <p class="section-note">Связанные события: {", ".join(links)}</p>\n'
            "</div>"
        )
    return (
        '<section class="section" id="trends" aria-labelledby="trends-title">\n'
        '  <div class="section-head">\n'
        '    <h2 id="trends-title">Тенденции</h2>\n'
        '    <p class="section-note">Связи между событиями этого выпуска.</p>\n'
        "  </div>\n  "
        + "\n  ".join(cards)
        + "\n</section>"
    )


def _calendar_section(events: list[dict], calendar: list[dict]) -> str:
    if not calendar:
        return ""
    titles = {event["id"]: event["title"] for event in events}
    items = []
    for item in calendar:
        links = []
        for event_id in item["event_ids"]:
            title = titles.get(event_id)
            if title is not None:
                links.append(f'<a href="#{esc(event_id)}">{esc(title)}</a>')
        link_note = f' · события: {", ".join(links)}' if links else ""
        items.append(
            '<li>'
            f'<strong>{esc(item["title"])}</strong> — {_expected_date_html(item["expected_date"])} '
            f'({esc(KIND_LABELS[item["kind"]])}) — '
            f'<a href="{esc(item["source_url"])}" rel="noopener noreferrer" target="_blank">источник</a>'
            + link_note
            + "</li>"
        )
    return (
        '<section class="section" id="calendar" aria-labelledby="calendar-title">\n'
        '  <div class="section-head">\n'
        '    <h2 id="calendar-title">Календарь</h2>\n'
        '    <p class="section-note">Контрольные точки и ожидаемые события.</p>\n'
        "  </div>\n"
        '  <ul class="checkpoints">\n    '
        + "\n    ".join(items)
        + "\n  </ul>\n</section>"
    )


def _limitations_block(limitations: list[str]) -> str:
    items = [f"<li>{esc(item)}</li>" for item in limitations]
    return (
        '<section class="issue-limits" aria-labelledby="limits-title">\n'
        '  <h2 id="limits-title">Ограничения аналитики</h2>\n'
        "  <ul>\n    " + "\n    ".join(items) + "\n  </ul>\n</section>"
    )


# --------------------------------------------------------------------------- архив


def _lead_title(edition: dict) -> str:
    events = edition.get("events", [])
    lead = next((event for event in events if event["priority"] == "headline"), None)
    if lead is None and events:
        lead = events[0]
    return lead["title"] if lead else "Выпуск без материалов"


def _archive_item(
    edition: dict,
    *,
    root: str,
    is_latest: bool,
    older: dict | None = None,
    newer: dict | None = None,
    show_neighbors: bool = False,
) -> str:
    meta = edition["edition"]
    date = meta["date"]
    count = len(edition.get("events", []))
    status = "Последний доступный выпуск" if is_latest else "Архивный выпуск"
    status_class = "pill--ready" if is_latest else "pill--unknown"
    neighbors = ""
    if show_neighbors:
        if older is not None:
            older_date = older["edition"]["date"]
            older_link = (
                f'<a class="archive-neighbor" href="{root}editions/{older_date}/index.html">'
                f'← Предыдущий: <time datetime="{older_date}">{esc(format_date(older_date))}</time></a>'
            )
        else:
            older_link = '<span class="archive-neighbor archive-neighbor--empty">Более ранних выпусков нет</span>'
        if newer is not None:
            newer_date = newer["edition"]["date"]
            newer_link = (
                f'<a class="archive-neighbor" href="{root}editions/{newer_date}/index.html">'
                f'Следующий: <time datetime="{newer_date}">{esc(format_date(newer_date))}</time> →</a>'
            )
        else:
            newer_link = '<span class="archive-neighbor archive-neighbor--empty">Более новых выпусков нет</span>'
        neighbors = f'\n  <div class="archive-neighbors">{older_link}{newer_link}</div>'
    return (
        '<li class="archive-item">\n'
        f'  <a class="archive-link" href="{root}editions/{date}/index.html">\n'
        f'    <time datetime="{date}">{esc(format_date(date))}</time>\n'
        f'    <span class="archive-title">{esc(_lead_title(edition))}</span>\n'
        '    <span class="archive-meta">\n'
        f'      <span class="pill {status_class}">{status}</span>\n'
        f'      <span class="badge">r{meta["revision"]}</span>\n'
        f'      <span class="archive-count">{count} {plural(count, "материал", "материала", "материалов")}</span>\n'
        "    </span>\n"
        "  </a>"
        + neighbors
        + "\n</li>"
    )


def _archive_section(editions: list[dict], *, root: str) -> str:
    count = len(editions)
    items = [
        _archive_item(edition, root=root, is_latest=index == 0)
        for index, edition in enumerate(editions)
    ]
    return (
        '<section class="wrap section" id="archive" aria-labelledby="archive-title">\n'
        '  <div class="section-head">\n'
        '    <h2 id="archive-title">Архив выпусков</h2>\n'
        f'    <p class="section-note">{count} {plural(count, "выпуск", "выпуска", "выпусков")} по датам.</p>\n'
        "  </div>\n"
        '  <ol class="archive">\n    '
        + "\n    ".join(items)
        + "\n  </ol>\n"
        f'  <a class="more-link" href="{root}archive/index.html">Все выпуски в архиве '
        '<span aria-hidden="true">→</span></a>\n'
        "</section>"
    )


def render_issue(
    edition: dict,
    *,
    root: str,
    editions: list[dict],
    permalink_href: str | None = None,
    include_archive: bool = False,
    dataset: str = DATASET_SYNTHETIC,
    release_ready_msk: str = "09:00",
) -> str:
    date = edition["edition"]["date"]
    is_latest = date == editions[0]["edition"]["date"]
    events = edition.get("events", [])
    parts = [
        '<article class="wrap issue">',
        _issue_head(
            edition,
            root=root,
            is_latest=is_latest,
            permalink_href=permalink_href,
            dataset=dataset,
        ),
        _freshness_section(
            date,
            dataset=dataset,
            release_ready_msk=release_ready_msk,
        )
        if is_latest
        else "",
        _day_picture(edition),
        _topic_filter(events),
    ]
    main = _main_block(events)
    briefs = _brief_block(events)
    if main:
        parts.append(main)
    if briefs:
        parts.append(briefs)
    if not events:
        parts.append(
            '<div class="section"><div class="notice notice--accent">'
            "<h2>В выпуске нет материалов</h2>"
            "<p>Опубликованный выпуск не содержит событий. Сводка и ограничения доступны на этой странице.</p>"
            "</div></div>"
        )
    parts.append(_trends_section(events, edition.get("trends", [])))
    parts.append(_calendar_section(events, edition.get("calendar", [])))
    parts.append(_limitations_block(edition.get("limitations", [])))
    parts.append("</article>")
    if include_archive:
        parts.append(_archive_section(editions, root=root))
    return "\n".join(part for part in parts if part)


def _render_empty_production_home() -> str:
    body = (
        '<section class="wrap issue" aria-labelledby="production-empty-title">\n'
        '  <header class="issue-head">\n'
        '    <h1 class="issue-title" id="production-empty-title">Производственные выпуски NewsDigest</h1>\n'
        '    <p class="archive-lead">Первый выпуск ещё не опубликован. '
        "Страница будет обновлена после проверки и публикации первого выпуска.</p>\n"
        "  </header>\n"
        '  <div class="notice notice--accent">\n'
        '    <h2>Ожидание первого выпуска</h2>\n'
        "    <p>Данные ещё не опубликованы.</p>\n"
        "  </div>\n"
        "</section>"
    )
    return _page_shell(
        root="",
        title="NewsDigest — производственные выпуски",
        description="Производственные публичные выпуски NewsDigest. Первый выпуск ещё не опубликован.",
        body=body,
        dataset=DATASET_PRODUCTION,
    )


def render_home(
    editions: list[dict],
    *,
    dataset: str = DATASET_SYNTHETIC,
    release_ready_msk: str = "09:00",
) -> str:
    if not editions:
        if dataset != DATASET_PRODUCTION:
            raise ValueError("пустой публичный набор допустим только для production")
        return _render_empty_production_home()
    latest = editions[0]
    date = latest["edition"]["date"]
    body = render_issue(
        latest,
        root="",
        editions=editions,
        permalink_href=f"editions/{date}/index.html",
        include_archive=True,
        dataset=dataset,
        release_ready_msk=release_ready_msk,
    )
    return _page_shell(
        root="",
        title=f"NewsDigest — выпуск от {format_date(date)}",
        description=_description(latest),
        body=body,
        dataset=dataset,
    )


def render_edition_page(
    edition: dict,
    editions: list[dict],
    *,
    dataset: str = DATASET_SYNTHETIC,
    release_ready_msk: str = "09:00",
) -> str:
    date = edition["edition"]["date"]
    body = render_issue(
        edition,
        root="../../",
        editions=editions,
        permalink_href=None,
        dataset=dataset,
        release_ready_msk=release_ready_msk,
    )
    return _page_shell(
        root="../../",
        title=f"Выпуск от {format_date(date)} — NewsDigest",
        description=_description(edition),
        body=body,
        dataset=dataset,
    )


def render_archive_page(
    editions: list[dict],
    *,
    dataset: str = DATASET_SYNTHETIC,
) -> str:
    root = "../"
    options = "".join(
        f'<option value="{root}editions/{edition["edition"]["date"]}/index.html">'
        f'{esc(format_date(edition["edition"]["date"]))}</option>'
        for edition in editions
    )
    items = []
    for index, edition in enumerate(editions):
        older = editions[index + 1] if index + 1 < len(editions) else None
        newer = editions[index - 1] if index > 0 else None
        items.append(
            _archive_item(
                edition,
                root=root,
                is_latest=index == 0,
                older=older,
                newer=newer,
                show_neighbors=True,
            )
        )
    count = len(editions)
    banner = (
        '    <p class="preview-banner">Демонстрационный прототип на синтетических данных. '
        "Это не реальная новостная публикация.</p>\n"
        if dataset == DATASET_SYNTHETIC
        else ""
    )
    empty_notice = (
        '  <div class="notice notice--accent"><p>Производственные выпуски ещё не опубликованы.</p></div>\n'
        if dataset == DATASET_PRODUCTION and count == 0
        else ""
    )
    body = (
        '<div class="wrap archive-page">\n'
        "  <header class=\"archive-head\">\n"
        f'    <a class="archive-back" href="{root}index.html">← На главную</a>\n'
        + banner
        + "    <h1>Архив выпусков</h1>\n"
        f'    <p class="archive-lead">{count} {plural(count, "выпуск", "выпуска", "выпусков")} по датам. '
        "Новые выпуски сверху. Для каждой даты показана активная ревизия.</p>\n"
        '    <div class="archive-picker">\n'
        '      <label for="archive-date">Выпуск по дате</label>\n'
        '      <select id="archive-date" data-archive-select>\n'
        '        <option value="">Выберите дату</option>\n'
        f"        {options}\n"
        "      </select>\n"
        "      <noscript><span class=\"archive-picker-note\">Выберите выпуск из списка ниже.</span></noscript>\n"
        "    </div>\n"
        "  </header>\n"
        + empty_notice
        + '  <ol class="archive">\n    '
        + "\n    ".join(items)
        + "\n  </ol>\n"
        "</div>"
    )
    return _page_shell(
        root=root,
        title="Архив выпусков — NewsDigest",
        description="Архив публичных выпусков NewsDigest по датам.",
        body=body,
        dataset=dataset,
    )
