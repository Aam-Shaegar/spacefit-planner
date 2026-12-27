# SpaceFit

Сервис для проверки, поместится ли мебель в квартире и сохранится ли проход нужной ширины. Интерфейс на русском языке. Первый контрольный пример — комната 450 × 340 см, два стола, диван и проход 80 см.

## Проверка исходников

В корне клона выполните `git config core.hooksPath .githooks`, затем `python3 scripts/guard.py index` и `python3 scripts/guard.py history`. Нужны Git и Python 3.12. Правила ревью описаны в [CONTRIBUTING.md](CONTRIBUTING.md). Репозиторий распространяется без отдельной лицензии. Условия сторонних компонентов сохраняются.

## Среда Python

Установите uv 0.14.0, выполните `uv sync --frozen --all-extras` и `uv run --no-sync pytest -q`. Для проверки примера только по сечению подойдёт `uv run --no-sync pytest -q tests/test_model.py`. [Словарь](docs/domain.md) содержит формулы и смысл ограничений, [проверки](docs/testing.md) перечисляют критерии.

## Запуск API

Для изолированной базы PostgreSQL 18 в пустом окружении используйте уже настроенную аутентификацию PostgreSQL и отдельную роль разработки. Параметр host и роль берутся из переменных PGHOST и PGUSER. Выполните в корне после синхронизации Python.

```sh
source .venv/bin/activate
createdb spacefit_dev
export SPACEFIT_DATABASE_URL="dbname=spacefit_dev"
export SPACEFIT_ORIGIN=http://127.0.0.1:51880
export SPACEFIT_ENV=development
export SPACEFIT_ORG=north
python -m spacefit.cli migrate
python -m spacefit.cli seed
python -m spacefit.cli api
```

Во втором терминале с теми же переменными запустите `python -m spacefit.cli worker`. В третьем выполните `python scripts/smoke.py`. Ожидается verified с 950/900 и needs_measurement с 800/750. Остановите процессы через Ctrl+C. Повторный запуск требует уже существующей БД. [Контракт поиска](docs/api/search.md) и [архитектура](docs/architecture.md) описывают обмен.

## Редактор

Нужны Node.js 26.3.1 и npm 11.16.0. В каталоге web выполните `npm ci --ignore-scripts`, затем `npm run check` и `npm run build`. Запустите API после сборки и откройте http://127.0.0.1:51880. Запускайте npm из web, Python из корня проекта. [Инструкция покупателя](docs/user/planner.md) охватывает подбор, замер, загрузку, историю, PDF и права. [Контракт проектов](docs/api/projects.md) описывает вход и работу с файлами. Материалы лицензий зависимостей браузера собираются в web/dist/third-party.txt.

## Чертежи и организация

Для работы с изображениями подключите закрытое хранилище и запустите [сервис распознавания](docs/integrations/recognition.md). Параметры и ограничения модели приведены в [паспорте обучения](docs/ml/training.md). Для работы с организацией используйте [инструкцию кабинета](docs/user/catalog.md), [пример остатков](examples/stock.csv) и [контракт каталога](docs/api/catalog.md).

Для встраивания и записи на просмотр изучите [установку виджета](docs/integrations/widget.md), [профили CRM](docs/integrations/crm.md), [API заявок](docs/api/visits.md) и [условия пилота](docs/operations/pilot.md). По умолчанию внешние каналы отключены.

Поиск в каталоге бесплатен. [Разовые пакеты сравнений и тарифы](docs/api/billing.md) применяются в настройках организации. Для испытания покупок используйте изолированный [приёмник платежей](docs/integrations/payment.md).

## Проверка выпуска

Для оценки задержки используйте [нагрузочный сценарий](docs/operations/latency.md). [Проверка по независимым обмерам](docs/ml/quality.md) и [порядок возврата кандидата](docs/operations/rollout.md) описывают работу с двумя версиями распознавания. Прямой автоматической публикации распознанных планов нет.

Статистика поисков, отказы и ручные проверки доступны администратору в разделе «Состояние». [Наблюдение и реакция](docs/operations/monitoring.md) включают проверку готовности извне, действия при сбоях и условия оценки целевого уровня доступности.

[Аварийная тренировка](docs/operations/recovery.md) включает зашифрованную копию БД и файлов, проверку целостности, перенос на отдельный узел, сверку с CRM и оплатами, возврат предыдущего приложения и повторную установку.
