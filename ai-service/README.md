# AI Service for Messenger

Сервис предоставляет перевод, ИИ-помощника, сводки, распознавание речи и
анализ строительных терминов с ссылками на источник.

Текущий статус модели, ограничения проверки 27 языков и требования к запуску
реальной модели описаны в [`docs/AI_MODEL_STATUS.md`](../docs/AI_MODEL_STATUS.md).

## Запуск через Docker Compose (рекомендуется)

1. Скопируйте `.env.example` в `.env` и при необходимости заполните:
   ```bash
   cp .env.example .env
   ```
2. Из корня проекта выполните:
   ```bash
   docker compose up --build ai-service
   ```
3. Сервис будет доступен на `http://localhost:8000`
4. Документация API (Swagger): `http://localhost:8000/docs`

## Локальный запуск (без Docker)

1. Перейдите в папку `ai-service`:
   ```bash
   cd ai-service
   ```
2. Создайте виртуальное окружение:
   ```bash
   python -m venv venv
   source venv/bin/activate  # или venv\Scripts\activate на Windows
   ```
3. Установите зависимости:
   ```bash
   pip install -r requirements.txt
   ```
4. Скопируйте `.env.example` в `.env` и настройте.
5. Запустите сервер:
   ```bash
   uvicorn src.main:app --reload --port 8000
   ```

## Тестирование

```bash
cd ai-service
pytest tests -v
```

Полная инструкция с контрактами AI и Backend, режимами запуска, ошибками,
командами сборки и проверками находится в [`docs/ai-run-and-check.md`](../docs/ai-run-and-check.md).

## Рабочий AI-контур

По умолчанию `AI_PROVIDER=mock` и `STT_PROVIDER=mock`, поэтому локальный
запуск не требует внешних сервисов. Для стенда задайте
`AI_MOCK_MODE=false`, `AI_PROVIDER=lmstudio` и укажите
`AI_BASE_URL`/`AI_MODEL` из OpenAI-совместимого сервера LM Studio.
Для Qwen задайте `AI_REASONING_EFFORT=none` и `AI_MAX_TOKENS=512`, чтобы
ответ не заканчивался внутри скрытого рассуждения или на середине JSON.
Перевод, `/assist` и `/summary` используют один текстовый провайдер.

### Облачное дообучение и запуск

Инструкции по формированию проверенного датасета, запуску Qwen LoRA в облачной
GPU задаче и подключению приватного OpenAI-совместимого endpoint находятся в
[`training/README.md`](training/README.md). Для hosted endpoint задайте
`AI_PROVIDER=openai_compatible`, `AI_BASE_URL`, `AI_MODEL` и серверный секрет
`AI_API_KEY`. Это не требует LM Studio на компьютере разработчика. Обучение
запрещено на датасете, где примеры не отмечены как `human_reviewed`.

`POST /construction-terms` извлекает только строительные термины, присутствующие
в сообщении, ищет страницу в Wikipedia на языке отправителя и просит модель
кратко изложить найденную выдержку на языке интерфейса. В тело запроса входят
`text`, `source_language`, `response_language`, `country_code` (ISO alpha-2) и
необязательный `max_terms` (1–10, по умолчанию 5). Ответ содержит точные
`start`/`end` смещения UTF-16, определение, метаданные источника, `provider`,
`mock` и `correlation_id`. Без найденной статьи и определения термин не
возвращается.

Для поиска используется публичный MediaWiki Action API (`/w/api.php`), API-ключ
не нужен. Запрос отправляет описательный User-Agent с контактной ссылкой на
репозиторий. Нужен исходящий HTTPS; тайм-аут настраивается через
`CONSTRUCTION_REFERENCE_TIMEOUT_SECONDS` (по умолчанию 8 секунд). Код страны
передаётся модели как контекст, но не добавляется в поисковый запрос и не
подтверждает соответствие официальным нормам конкретной юрисдикции. В
mock-режиме endpoint вернёт пустой список и не будет выполнять поиск терминов.

LM Studio не принимает аудио. Для `/stt` нужен отдельный Whisper-сервис с
совместимым endpoint `/v1/audio/transcriptions`:

```env
STT_PROVIDER=openai_compatible
STT_BASE_URL=http://whisper:9000/v1
STT_MODEL=whisper-1
STT_API_KEY=
```

Для локального стенда в репозитории есть готовый адаптер на `faster-whisper`.
Он запускается отдельным процессом на хосте, а контейнер `ai-service` обращается
к нему через `host.docker.internal`:

```powershell
cd ai-service
python -m pip install -r requirements-stt-local.txt
$env:WHISPER_MODEL = "Systran/faster-whisper-base"
$env:WHISPER_DEVICE = "cpu"
$env:WHISPER_COMPUTE_TYPE = "int8"
python tools/local_whisper_server.py
```

После запуска адаптера задайте `STT_PROVIDER=openai_compatible`,
`STT_BASE_URL=http://host.docker.internal:9000/v1` и
`STT_MODEL=whisper-1`. Для standalone-запуска без Docker используйте
`http://127.0.0.1:9000/v1`.

`/stt` проверяет формат и размер файла, а `/summary` проверяет список сообщений.
Ошибки валидации возвращаются с HTTP 422, слишком большой файл — с 413,
неподдерживаемый тип — с 415, недоступный провайдер — с 503, тайм-аут — с 504,
а ошибка ответа провайдера — с 502. Контракт `/translate` и `/assist` описан в
`../docs/api-contracts.md`.
Тесты провайдеров используют транспорт без сети; реальный стенд нужно проверить
smoke-запросами после запуска LM Studio и Whisper.

Запуск `docker compose up --build ai-service` по умолчанию оставляет оба
провайдера в mock-режиме. Mock-ответ содержит поле `mock: true` (для STT —
`provider: "mock"`). Это не проверяет модель или её качество. Для real-режима
выставьте `AI_MOCK_MODE=false`, `AI_PROVIDER=lmstudio` и
`STT_PROVIDER=openai_compatible`; убедитесь, что `AI_MODEL` соответствует модели,
загруженной в LM Studio. Результат считается реальным только если ответ содержит
`mock: false`/`provider: "lmstudio"` и STT указывает `provider: "openai_compatible"`.

## Структура проекта

- `src/main.py` – основной файл приложения FastAPI
- `src/config.py` – загрузка переменных окружения
- `tests/` – модульные тесты
- `requirements.txt` – зависимости

