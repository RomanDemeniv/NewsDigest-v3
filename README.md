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
tests/test_automation_workflow.py   3 контрактных теста расписания, повторов и keepalive
build_site.py                       точка входа сборки одного namespace
build_composite.py                  точка входа composite: корень + /integration/ + /production/
requirements.txt                    jsonschema
.github/workflows/                  ручные workflow GitHub Actions → GitHub Pages
```

`dist/` генерируется сборкой и в Git не хранится. Сайт полностью статический:
все ссылки на страницы, стили, скрипты и SVG относительные, поэтому проект работает
и в подкаталоге GitHub Pages.

## Публикация

Демонстрационный и интеграционный workflow запускаются вручную через
`workflow_dispatch`. Production-workflow поддерживает и ручной запуск, и
расписание (см. «Автономный режим»). Он выполняет на стандартном бесплатном
`ubuntu-latest`:

1. checkout и установку Python 3.12;
2. установку `jsonschema` из `requirements.txt`;
3. `python -m unittest discover -s tests -v` — все 51 тест;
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

Workflow [import-production.yml](.github/workflows/import-production.yml) можно
запустить вручную через `workflow_dispatch` или автоматически по `schedule`. Он
использует отдельный OIDC-provider в существующем WIF pool и тот же service account
с правом `drive.readonly`; provider по-прежнему ограничен точным `workflow_ref`
production-workflow, `repository_id`, владельцем и веткой `main`, а из событий
разрешены только `workflow_dispatch` и `schedule` (оба — только для точного
workflow в `main`). Пилотный provider не изменяется.

Первичная публикация пустого `/production/` выполняется с
`bootstrap_production=true` только при HTTP 404 manifest и пустом
ProductionPublicExport. После появления manifest обход истории запрещён. Реальный
выпуск попадёт в ProductionPublicExport только после отдельного `publish` в закрытом
Apps Script по утверждённому SHA-256 кандидата; затем production-workflow скачивает
файл, сверяет `expected_sha256`, собирает composite и публикует его.

В Production-workflow `expected_sha256` применяется к production PublicExport, а не к
integration; при запуске по расписанию он пуст. После сборки workflow печатает статус
актуальности production-выпуска (`no_publication`, `ok`, `waiting`, `delayed` или
`future`) с учётом отдельных времён 06:50 и `PRODUCTION_RELEASE_READY_MSK` (по
умолчанию 09:00 МСК), добавляет его в job summary и аннотации. Если после 09:00 МСК
сегодняшний выпуск всё ещё отсутствует (`delayed`), workflow после успешного deploy
завершается ошибкой с понятным сообщением; уже опубликованный последний корректный
выпуск при этом не откатывается. Ошибки сборки и deploy по-прежнему не публикуют
частично собранный сайт.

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

### Автономный режим (этап 3.6, подготовлено, не активировано)

Цепочка полностью облачная и не требует включённого компьютера:

1. Закрытый Apps Script-экспортёр (отдельный проект, не в этом репозитории) в
   `EXPORT_MODE=auto` публикует выпуск в `ProductionPublicExport`. Дата
   определяется по МСК: `TARGET_DATE_MODE=moscow_recent` читает сегодняшнюю дату
   только после конца редакционного окна 06:50 МСК и до двух предыдущих
   московских дней, но **не ранее 17.12.2026 включительно**
   (`AUTO_MIN_PUBLICATION_DATE=2026-12-17`). Поэтому пропущенный выпуск
   восстанавливается автоматически только в пределах двух предыдущих суток и
   только с 17.12.2026: более ранние даты, включая уже опубликованный
   16.12.2026, в автоматическое окно не входят и из Incoming не читаются.
   Фиксированный `TARGET_DATE` в `auto` запрещён. Перед публикацией обязательны
   `PRIVACY_SETUP_CONFIRMED=true` и непустой приватный `DENYLIST_JSON`; иначе
   экспорт блокируется и не создаёт публичных файлов.
2. Time-driven триггер Apps Script вызывает `scheduledExport` каждые 30 минут.
   Он немедленно завершается без действий, если `EXPORT_MODE` не `auto`; внутри
   используется `LockService`. Триггер не является HTTP/web-app endpoint и
   создаётся только явным вызовом `activateAutoMode()` владельцем после
   отдельного согласования.
3. GitHub Actions по расписанию импортирует обе публичные папки Drive через
   OIDC/WIF (короткоживущий `drive.readonly`-токен), проверяет историю и
   изоляцию, собирает и проверяет composite и публикует его в GitHub Pages.

Расписание GitHub Actions (время в UTC, МСК = UTC+3):

| cron (UTC) | Время МСК | Назначение |
|---|---|---|
| `17,47 3-5 * * *` | 06:17, 06:47, 07:17, 07:47, 08:17, 08:47 | серия попыток до дедлайна 09:00 |
| `17 6 * * *` | 09:17 | контроль дедлайна и публикация опоздавшего выпуска |
| `17 7,11,15 * * *` | 10:17, 14:17, 18:17 | догоняющие проверки/повторы |

Свойства надёжности:

- **Повторные попытки.** Импорт из Drive выполняется до трёх раз с паузами
  10 и 20 с; скачивание manifest с опубликованного сайта использует curl retry;
  повторные запуски по расписанию и ручной `workflow_dispatch`/`runExport`
  продолжают восстановление. Постановка в очередь и деплой идемпотентны.
- **Без дублей.** Экспортёр не перезаписывает публичные файлы и создаёт новую
  ревизию только при изменении редакционного содержания; `LockService` и
  audit-файлы защищают от гонок и частичных записей. Composite-сборка
  детерминирована, а проверка истории блокирует удаление/изменение принятых
  ревизий. Повторный импорт той же даты не создаёт второй выпуск.
- **Последний корректный выпуск.** При ошибке импорта, сборки, проверки или
  deploy GitHub Pages не заменяется частичным артефактом; экспортёр при
  временном сбое оставляет прежние публичные файлы и повторяет попытку на
  следующем запуске.
- **Диагностика.** `production_status` различает `no_publication`, `ok`,
  `waiting`, `delayed`, `future`; статус попадает в job summary и аннотации, а
  при `delayed` после 09:00 МСК workflow завершается ошибкой. В Apps Script
  `getAutomationStatus()` показывает режим, privacy-блокировки, окно дат,
  последний публичный выпуск, наличие триггера и последний запуск (только
  коды/даты, без содержимого и denylist). Privacy-блокировка или отсутствие
  выпуска после 09:00 МСК вызывает ошибку триггера не чаще одного раза в сутки
  на код, чтобы владелец получил уведомление.
- **Защита от 60-дневного отключения schedule.** GitHub автоматически отключает
  `schedule` в публичном репозитории после 60 дней без коммитов (запуски
  workflow активностью не считаются). Отдельный job `keepalive` только для
  события `schedule` и успешной сборки раз в 20 дней коммитит только
  `.automation/heartbeat.json` (не более одного коммита за 20 дней). Job имеет
  единственное явное право `contents: write`, не запрашивает `pages`/`id-token`
  и не обращается к Drive; `GITHUB_TOKEN` не сохраняется в git credential
  store, push не force и допускает только fast-forward после rebase на
  `origin/main`. Коммит, сделанный `GITHUB_TOKEN`, не запускает другие
  workflow и не меняет production-данные, но обновляет HEAD `main`; это и есть
  необходимое минимальное действие для сохранения расписания. Остальные
  workflow репозитория запускаются только вручную. Если настройки репозитория
  запрещают `GITHUB_TOKEN` запись или защищают `main`, job завершится понятной
  ошибкой — тогда нужно разрешить Actions `contents: write` (или push в `main`)
  для этого job.

Порядок включения после отдельного согласования владельца:

1. В закрытом production Apps Script убедиться в актуальности `DENYLIST_JSON`,
   выполнить `confirmPrivacySetup()`, затем `activateAutoMode()` — только после
   этого появятся `EXPORT_MODE=auto`, `TARGET_DATE_MODE=moscow_recent` (без
   `TARGET_DATE`) и один триггер `scheduledExport`.
2. Слить подготовленную ветку в `main`: только после этого GitHub начнёт
   исполнять `schedule` (WIF-провайдер уже разрешает событие `schedule` для
   точного workflow в `main`, остальные ограничения сохранены).
3. Проверить `getAutomationStatus()` и первый плановый/ручной запуск
   production-workflow. До 17.12.2026 `target_dates=[]` и новых публикаций
   нет; с 17.12 после 06:50 МСК в окне только даты начиная с 17.12
   (`min_publication_date=2026-12-17`). Первые плановые запуски должны
   опубликовать выпуск за 17.12 до 09:00 МСК. Откат — `deactivateAutoMode()`
   и, при необходимости, revert слияния; ручной запуск остаётся доступным.

До отдельного согласования в `main` нет `schedule`, `EXPORT_MODE=auto` и
триггеров нет: ветка и код подготовлены, автоматическая публикация не
активирована.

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
  репозитория. На подготовленной ветке `auto` и триггеры ещё не включены; они
  активируются только владельцем после отдельного согласования. Структурная
  проверка, схема и denylist не гарантируют отсутствие чувствительного смысла в
  тексте: в автоматическом режиме остаётся риск семантической утечки, поэтому
  denylist должен поддерживаться владельцем.
- Защита истории не является криптографической подписью manifest. Доверенность
  определяет источник предыдущего manifest; в облачном workflow это опубликованный
  `dist/`.
- URL-фильтр отклоняет известные чувствительные параметры, но не заменяет проверку
  свободного текста.
- Нет поиска, PWA, накопительной аналитики, страниц старых ревизий и переноса старого
  архива. Расписание подготовлено в ветке и станет активным после слияния в `main`;
  Apps Script-триггер включается отдельно. GitHub `schedule` может запускаться с
  задержкой в несколько минут и является best-effort; дедлайн контролируется
  статусом и алертами, а не гарантией секундной точности.
- Рабочий процесс проверен на Linux runner GitHub Actions; результаты конкретных
  запусков доступны на странице Actions репозитория.
