# SpaceFit

Сервис для проверки, поместится ли мебель в квартире и сохранится ли проход нужной ширины. Интерфейс на русском языке. Первый контрольный пример — комната 450 × 340 см, два стола, диван и проход 80 см.

## Проверка исходников

В корне клона выполните `git config core.hooksPath .githooks`, затем `python3 scripts/guard.py index` и `python3 scripts/guard.py history`. Нужны Git и Python 3.12. Правила ревью описаны в [CONTRIBUTING.md](CONTRIBUTING.md). Репозиторий распространяется без отдельной лицензии. Условия сторонних компонентов сохраняются.

## Среда Python

Установите uv 0.14.0, выполните `uv sync --frozen --all-extras` и `uv run --no-sync pytest -q`. Для проверки примера только по сечению подойдёт `uv run --no-sync pytest -q tests/test_model.py`. [Словарь](docs/domain.md) содержит формулы и смысл ограничений, [проверки](docs/testing.md) перечисляют критерии.
