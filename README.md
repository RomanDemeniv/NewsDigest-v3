# NewsDigest v3 — публичный портал NewsDigest

Статический сайт NewsDigest, публикуемый через GitHub Actions и GitHub Pages.
Демонстрационный сайт автономен: для его локальной сборки и просмотра не нужны сервер,
VPN, Telegram, Google Drive, SQLite, OAuth, секреты или платные API. Интеграционный
namespace `/integration/` наполняется ручным workflow из Google Drive PublicExport через
GitHub OIDC/WIF без долгоживущих ключей. Производственный namespace `/production/`
отделён от синтетических данных собственным manifest и историей; до отдельного
утверждения кандидата он публикуется только в явном пустом состоянии.

- **Сайт:** https://romandemeniv.github.io/NewsDigest-v3/
- **Репозиторий:** https://github.com/RomanDemeniv/NewsDigest-v3
- **Workflow демо-сайта:** [.github/workflows/pages-synthetic.yml](.github/workflows/pages-synthetic.yml)
- **Workflow импорта PublicExport:** [.github/workflows/import-public.yml](.github/workflows/import-public.yml)
- **Workflow production:** [.github/workflows/import-production.yml](.github/workflows/import-production.yml)

Демонстрационный корень и `/integration/` сохраняют явную маркировку синтетических
данных. `/production/` такой маркировки не содержит; реальный выпуск публикуется только
после отдельного утверждения конкретного кандидата по SHA-256.

## Что внутри

```text
schema/public-edition.schema.json   PublicEdition v1.0 (JSON Schema 2020-12)
schema/README.md                    таблица полей и правил публичного выпуска
data/editions/                      3 синтетических выпуска (2 даты, r001 и r002)
static/assets/                      CSS, JS и SVG-иллюстрации направлений
newsdigest_public/                  строгий JSON, проверка, рендер, сборка, verify dist,
                                    composite-сборка, импорт Drive и проверка изоляции
tests/test_public_build.py          27 целевых тестов публичного контура
tests/test_cloud_import.py          16 тестов composite и облачного импорта (без сети)
tests/test_production_status.py     5 тестов отсутствия и задержки production-выпуска
build_site.py                       точка входа сборки одного namespace
build_composite.py                  точка входа composite: корень + /integration/ + /production/
requirements.txt                    jsonschema
.github/workflows/                  ручные workflow GitHub Actions → GitHub Pages
```

`dist/` генерируется сборкой и в Git не хранится. Сайт полностью статический:
все ссылки на страницы, стили, скрипты и SVG относительные, поэтому проект работает
и в подкаталоге GitHub Pages.

## Публикация

Workflow запускается **только вручную** через `workflow_dispatch`. Автоматического
расписания нет. Он выполняет на стандартном бесплатном `ubuntu-latest`:

1. checkout и установку Python 3.12;
2. установку `jsonschema` из `requirements.txt`;
3. `python -m unittest discover -s tests -v` — все 48 тестов;
4. получение manifest предыдущей публикации с уже опубликованного сайта;
5. сборку `dist/` и отдельную проверку его состава;
6. загрузку только `dist/` как Pages artifact;
7. deploy в GitHub Pages.

Права ограничены отдельными jobs:

- `build`: `contents: read`, `pages: read`;
- `deploy`: `pages: write`, `id-token: write`.

На верхнем уровне права отключены. Параллельные запуски сериализуются группой
`pages` с `cancel-in-progress: false`. Все используемые actions закреплены по SHA
коммита с комментарием версии:

- `actions/checkout` v4.4.0;
- `actions/setup-python` v5.6.0;
- `actions/configure-pages` v5.0.0;
- `actions/upload-pages-artifact` v3.0.1;
- `actions/deploy-pages` v4.0.5.

Секреты, сервисные аккаунты и дополнительные подписки не требуются. Используется
штатный `GITHUB_TOKEN`.

### Composite-публикация, `/integration/` и `/production/`

GitHub Pages заменяет сайт целиком, поэтому публикуется единый артефакт из трёх
namespace:

- `/` — существующий демонстрационный сайт (`data/editions/`, manifest
  `data/manifest.json`). Его данные и разметка не изменены; демонстрационная часть
  composite-сборки побайтно совпадает с отдельной сборкой `build_site.py`.
- `/integration/` — интеграционный namespace с синтетическим выпуском из Google Drive
  PublicExport, собственным manifest `integration/data/manifest.json` и явной
  маркировкой синтетических данных.
- `/production/` — производственный namespace с независимым manifest
  `production/data/manifest.json` и собственной историей. Он не содержит
  демонстрационной маркировки. Пустой каталог production-выпусков допустим только до
  первого выпуска: тогда manifest имеет `namespace: "production"`, `editions: []`,
  `latest_date: null`, а страница показывает ожидание первого выпуска.

Ручной workflow [import-public.yml](.github/workflows/import-public.yml):

1. проходит тесты;
2. получает доверенные manifest корня, `/integration/` и `/production/` с
   опубликованного сайта (`data/manifest.json` и
   `integration/data/manifest.json` обязаны быть доступны; отсутствие
   `integration/data/manifest.json` допускается только при явном
   `bootstrap_integration=true` и только по HTTP 404; production manifest должен
   существовать, первичный пустой `/production/` публикуется отдельным workflow);
3. получает короткоживущий токен service account через GitHub OIDC → Google STS →
   IAM Credentials с единственной областью `drive.readonly` (600 с, только в памяти
   job; долгоживущие ключи и OAuth-токен владельца не используются);
4. полностью листингует PublicExport и ProductionPublicExport с пагинацией, отклоняя
   вложенные папки, лишние файлы, неверный MIME/размер/SHA-256, неполный листинг и
   повторяющиеся страницы; пустой production-источник допускается только при
   сохранённом пустом manifest;
5. скачивает только `public-YYYY-MM-DD-rNNN.json` и сверяет размер и SHA-256;
6. проверяет фактическую изоляцию обоих public namespace: чтение разрешено, запись и
   изменение запрещены, чтение Incoming/ProductionReview и других закрытых ресурсов
   запрещено (HTTP 403/404);
7. собирает composite с независимой историей каждого namespace и проверяет allow-list,
   manifest, SHA-256 данных и ссылки; при любой ошибке deploy не выполняется и
   предыдущий сайт сохраняется;
8. загружает только `dist/` и публикует через штатный GitHub Pages deploy.

Workflow использует общие права jobs (`contents: read`, `pages: read`, `id-token:
write` для сборки; `pages: write`, `id-token: write` для deploy), закреплённые по SHA
actions и общую с demo-workflow группу `concurrency: pages` с `cancel-in-progress:
false`. Несекретные идентификаторы заданы переменными репозитория:
`GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_SERVICE_ACCOUNT`, `PUBLIC_EXPORT_FOLDER_ID`,
`PRODUCTION_PUBLIC_EXPORT_FOLDER_ID`, `OIDC_AUDIENCE`, `FORBIDDEN_DRIVE_IDS`,
`PRODUCTION_FORBIDDEN_DRIVE_IDS`, `PRODUCTION_RELEASE_READY_MSK`.
`PRODUCTION_RELEASE_READY_MSK` задаёт ожидаемое время готовности production-выпуска
(по умолчанию `09:00` МСК); окончание редакционного окна остаётся `06:50` МСК.

Параметры ручного запуска:

- `bootstrap_integration` — первая публикация `/integration/` при подтверждённом HTTP 404;
  при уже существующем manifest запуск с `true` отклоняется;
- `dry_run` — сборка и проверка без artifact/deploy (безопасная диагностика);
- `expected_sha256` — необязательное требование совпадения SHA-256 одного из скачанных
  файлов с ранее подтверждённым значением;
- `diagnostic_source_folder_id` и `diagnostic_drop_file` — только при `dry_run=true`:
  проверка отказа при недоступном/неполном источнике без изменения PublicExport.

После появления `/integration/` или `/production/` workflow `pages-synthetic.yml` при
публикации проверяет оба manifest и отказывается публиковать demo-only артефакт, чтобы не
удалить composite-namespace. Обновления сайта идут через `import-public.yml` или
`import-production.yml`, которые сохраняют все три namespace.

### Production-workflow и первый реальный выпуск

Workflow [import-production.yml](.github/workflows/import-production.yml) запускается
только вручную. Он использует отдельный OIDC-provider в существующем WIF pool и тот же
service account с правом `drive.readonly`; provider ограничен точным
`workflow_ref` production-workflow, `repository_id`, владельцем, веткой `main` и
событием `workflow_dispatch`. Пилотный provider не изменяется.

Первичная публикация пустого `/production/` выполняется с
`bootstrap_production=true` только при HTTP 404 manifest и пустом
ProductionPublicExport. После появления manifest обход истории запрещён. Реальный
выпуск попадёт в ProductionPublicExport только после отдельного `publish` в закрытом
Apps Script по утверждённому SHA-256 кандидата; затем production-workflow скачивает
файл, сверяет `expected_sha256`, собирает composite и публикует его.

В Production-workflow `expected_sha256` применяется к production PublicExport, а не к
integration. После сборки workflow печатает статус актуальности production-выпуска
(`no_publication`, `ok`, `waiting`, `delayed` или `future`) с учётом отдельных времён
06:50 и `PRODUCTION_RELEASE_READY_MSK`; это не блокирует публикацию уже проверенного
выпуска. Расписание и `auto` пока не включены.

### Первый и повторные запуски

Перед первой публикацией в настройках репозитория включается GitHub Pages с
источником **GitHub Actions**. Первый ручной запуск выполняется с явным
`initial_publication=true`: только в этом случае отсутствие предыдущего manifest
разрешает первоначальную сборку.

При обычном повторном запуске workflow скачивает
`data/manifest.json` с опубликованного сайта и передаёт его сборке как доверенный
предыдущий manifest. Если manifest отсутствует, недоступен или получен не с HTTP 200,
публикация останавливается. Указание `initial_publication=true` при уже опубликованном
manifest также является ошибкой: обойти защиту истории этим флагом нельзя.

### Защита истории

Сборка сравнивает новый manifest с предыдущим и блокирует:

- исчезновение ранее опубликованных дат;
- исчезновение ранее принятых ревизий;
- уменьшение активной ревизии;
- изменение содержимого ранее принятой ревизии с тем же `public_id`.

Добавление новой даты или новой ревизии разрешено. Canonical SHA-256 проверяет
целостность, а отдельный редакционный хеш сравнивает содержимое без служебных полей
ревизии. Возврат редакционного содержимого A → B → A разрешён. При любой ошибке
предыдущий `dist/` не изменяется.

## Локальная проверка

Требуется Python 3.10+ (проверено на 3.12) и `jsonschema` версии 4.x:

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python build_site.py
python -m http.server 8765 --directory dist
```

После запуска сервера сайт доступен по адресу `http://127.0.0.1:8765/`.
Параметры сборки:

```text
--input <каталог JSON>              по умолчанию data/editions
--output <каталог результата>       по умолчанию dist
--static <каталог ассетов>          по умолчанию static
--schema <файл схемы>               по умолчанию schema/public-edition.schema.json
--previous-manifest <файл>          доверенный manifest предыдущей публикации
```

Код возврата `0` означает успех, `2` — сборка отклонена. Сборка не зависит от сети,
времени запуска и случайных значений: одинаковые входные данные дают одинаковые байты.

Composite-сборка запускается только с явными входами всех трёх namespace:

```bash
python build_composite.py \
  --integration-input .import/integration \
  --production-input .import/production \
  --output dist \
  --root-previous-manifest .publication/root-previous-manifest.json \
  --integration-previous-manifest .publication/integration-previous-manifest.json \
  --production-previous-manifest .publication/production-previous-manifest.json \
  --production-release-ready-msk 09:00
```

Пустой каталог production-выпусков допустим до первого выпуска. После появления
production-данных уменьшение архива, удаление даты или ревизии блокируются отдельной
production-историей.

## Данные

Три выпуска полностью синтетические: вымышленные организации, события и материалы
на `example.org`. Даты — 2027-01-10 и 2027-01-11, окно выпуска — 06:50–06:50 МСК.
У выпуска за 2027-01-11 есть ревизии r001 и r002; активна r002, история отражена в
`data/manifest.json`.

Интеграционный namespace `/integration/` в этом пилоте содержит синтетический выпуск
`public-2026-12-14-r001.json` из пилотной папки PublicExport (6243 байта, SHA-256
`cd7c9b84c9bb5ce83ba68ac5334d6ca30149faae136a8ccc46696aa44344e2c2`) и имеет собственный
manifest `integration/data/manifest.json`. Демонстрационные даты января 2027 года в него
не попадают.

Производственный namespace `/production/` до утверждения первого кандидата не содержит
выпусков. Его manifest пуст (`namespace: "production"`, `editions: []`,
`latest_date: null`), а страница показывает ожидание первого выпуска. Реальный выпуск
`NewsDigest_2026-12-16` обрабатывается отдельно в закрытом Apps Script; его публичный
кандидат и SHA-256 передаются на содержательную приёмку, после чего выполняется
отдельный `publish`. До этого ProductionPublicExport остаётся пустым.

На сайте работает: главная последнего выпуска, главное событие, основные события,
короткие новости, фильтр по восьми направлениям, архив по датам, ссылки на источники,
метрики, сущности, тенденции, календарь, ограничения аналитики, номер ревизии и
переключатель темы. Без JavaScript контент и архив остаются доступны.

Статус «Последний доступный выпуск» отделён от блока «Выпуск за сегодня».
В синтетических namespace дата и время МСК определяются в браузере, задержка
показывается после 06:50 МСК. В `/production/` отдельно различаются окончание
редакционного окна (06:50 МСК) и ожидаемое время готовности выпуска (по умолчанию
09:00 МСК): до времени готовности предыдущий выпуск не считается задержкой. Время
готовности задаётся `PRODUCTION_RELEASE_READY_MSK` и не может быть раньше 06:50.
Клиентский скрипт не обращается к сети и не влияет на детерминированность сборки.

## Происхождение кода

Проект выделен в отдельный репозиторий без истории исходного репозитория и без
приватных материалов.

- `static/assets/css/main.css`, `static/assets/js/site.js` и восемь SVG в
  `static/assets/img/directions/` байт-в-байт совпадают с публичными ассетами v1
  (SHA-256 проверены).
- `newsdigest_public/strict_json.py` байт-в-байт совпадает с модулем v2.
- `validation.py`, `render.py`, `build.py`, `verify.py` и схема PublicEdition v1.0 —
  отдельные модули публичного контура. Они используют семантические правила
  Data Contract v1.0, но не импортируют приватный код и не изменяют приватный контракт.
- Приватный Data Contract, профиль пользователя, промпты, TASK/STATUS/REPORT,
  SQLite, OAuth, Telegram-конфигурации, Google Drive и секреты в репозиторий не входят.

## Ограничения

- Закрытый production-экспортёр Apps Script существует отдельно от публичного
  репозитория; в нём отключены `auto` и триггеры. Структурная проверка, схема и denylist
  не гарантируют отсутствие чувствительного смысла в тексте: перед первым реальным
  выпуском кандидат проходит содержательную приёмку владельцем.
- Защита истории не является криптографической подписью manifest. Доверенность
  определяет источник предыдущего manifest; в облачном workflow это опубликованный
  `dist/`.
- URL-фильтр отклоняет известные чувствительные параметры, но не заменяет проверку
  свободного текста.
- Нет поиска, PWA, накопительной аналитики, страниц старых ревизий и переноса старого
  архива. Автоматическое расписание пока не настроено.
- Рабочий процесс проверен на Linux runner GitHub Actions; результаты конкретных
  запусков доступны на странице Actions репозитория.
