# Полис.Понятно — Insurtech Policy Auditor

![](image.png)

Учебный MVP по исходному слайду «Страховой разбор»: FastAPI + HTML, PDF parsing (pypdf), LangGraph workflow, GigaChat API, RAG на ChromaDB, аудит недостающих условий, симуляция страховых событий и pytest.

## Возможности

- загрузка PDF и извлечение текстового слоя;
- разбор готовых учебных PDF-примеров: ОСАГО, КАСКО, ДМС;
- поиск номера полиса, типа страхования, страховщика, объекта, страховой суммы, премии, франшизы, срока, территории, рисков, исключений, порядка обращения, срока уведомления и документов;
- человекочитаемая сводка: через GigaChat API при настроенном ключе или локально без ключа;
- RAG-поиск по собранным справочным материалам; ChromaDB persistent store при установленной зависимости, локальный fallback при недоступности БД;
- аудит пробелов по 10-пунктовому чек-листу;
- симуляция пяти событий и собственного сценария;
- вопрос-ответ по загруженному полису и retrieved context;
- контрольные метрики на встроенном размеченном учебном наборе;
- скачивание каждого учебного PDF из интерфейса.

## Быстрый запуск

Требуется Python 3.11+ (рекомендуется 3.11 или 3.12).

### Linux / macOS

```bash
cd insurtech_policy_auditor
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8767 --reload
```

### Windows PowerShell

```powershell
cd insurtech_policy_auditor
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8767 --reload
```

Откройте в браузере: **http://127.0.0.1:8767**.

Запуск по умолчанию через `./run.sh` на Linux/macOS или `run.bat` на Windows. Альтернатива — `python -m app`. Эти варианты читают `APP_PORT` из `.env` (по умолчанию `8767`).

## Настройка GigaChat API

В корне уже находится файл `.env` с пустым полем `GIGACHAT_API_KEY`. Вставьте туда **Authorization Key** из проекта GigaChat API:

```env
GIGACHAT_API_KEY=ВАШ_AUTHORIZATION_KEY
GIGACHAT_SCOPE=GIGACHAT_API_PERS
GIGACHAT_MODEL=GigaChat-2-Pro
GIGACHAT_OAUTH_URL=https://ngw.devices.sberbank.ru:9443/api/v2/oauth
GIGACHAT_API_BASE=https://api.giga.chat/v1
GIGACHAT_VERIFY_SSL=true
GIGACHAT_CA_BUNDLE_FILE=certs/Russian_Trusted_Root_CA.cer
APP_PORT=8767
```

`GIGACHAT_API_KEY` — это Authorization Key из кабинета, а не короткоживущий access token. Сервис получает access token через OAuth, кэширует его в памяти и использует Bearer для вызовов Chat Completions. Поддерживается также переменная `GIGACHAT_CREDENTIALS` как запасной вариант.

Официальная документация GigaChat: [авторизация](https://developers.sber.ru/docs/ru/gigachat/api/reference/rest/gigachat-api), [получение токена](https://developers.sber.ru/docs/ru/gigachat/api/reference/rest/post-token), [Python-интеграция](https://developers.sber.ru/docs/ru/gigachain/tools/python/gigachat).

При наличии `GIGACHAT_API_KEY` сервис по умолчанию отправляет запросы в GigaChat для расшифровки, симуляции и вопросов. Если ключ не задан либо API недоступен, интерфейс выводит предупреждение и автоматически выполняет локальный анализ.

Корневой сертификат Минцифры, приложенный пользователем, хранится в `certs/Russian_Trusted_Root_CA.cer`. Он добавляется к стандартному хранилищу доверенных CA Python, а проверка TLS остаётся включённой. Путь можно переопределить через `GIGACHAT_CA_BUNDLE_FILE`. Отключать `GIGACHAT_VERIFY_SSL` не рекомендуется.

Без ключа приложение работает в локальном демо-режиме: PDF-парсер, regex-извлечение, чек-лист, RAG fallback, локальная симуляция и Q&A по найденным полям доступны без внешнего API. В UI режим обозначается явно. Когда ключ настроен, текст полиса и контекст анализа передаются в GigaChat API для генерации объяснения, симуляций и ответов; перед использованием на реальных договорах проверьте правовые основания такой передачи и при необходимости обезличьте персональные данные.

## Проверка

```bash
pytest -q
```

API метрик доступно по адресу `/api/metrics`; состояние зависимостей и конфигурации — `/api/health`.

Контрольный набор в `app/services/evaluation.py` содержит три учебных договора и пять размеченных сценариев КАСКО. Показатели относятся только к этому демонстрационному набору и не являются оценкой точности на реальных полисах.

## Архитектура

```text
Browser (HTML/CSS/JS)
        |
        v
FastAPI endpoints
  |       |          |
  |       |          +--> PDF parser (pypdf)
  |       +------------> LangGraph workflow
  |                         | extract (regex + evidence)
  |                         | retrieve (ChromaDB RAG)
  |                         | explain (GigaChat / local fallback)
  |                         +--> gap audit
  +--> simulation / Q&A / metrics
```

### RAG

Материалы находятся в `data/knowledge/`. На старте документы разбиваются на небольшие фрагменты. Для лёгкого локального запуска используются фиксированные hashing-векторы, которые сохраняются в ChromaDB. Это демонстрационный эмбеддер, а не семантическая модель уровня production. Для промышленного качества рекомендуется заменить `_hash_embedding()` в `app/services/rag.py` на согласованную multilingual embedding-модель или доступную embedding-модель GigaChat и пересоздать коллекцию.

### Метрики

- **Precision извлечения**: точность извлечённых ключевых полей против ручной разметки трёх учебных полисов.
- **Согласие симуляции**: доля совпавших предсказаний локального симулятора с пятью эталонными сценариями.
- **Охват аудита к baseline**: относительное увеличение количества потенциально пропущенных пунктов, выявляемых расширенным 10-пунктовым чек-листом по сравнению с базовым чек-листом из пяти ключевых пунктов. Это именно расширение охвата списка проверок, а не доказательство роста юридической полноты на реальных договорах.

## Ограничения и безопасность

1. Поддерживаются PDF с текстовым слоем. Сканированные PDF пока не проходят OCR — сервис сообщит об этом.
2. Для защиты данных не логируйте содержимое пользовательских договоров; текущая реализация держит последние 50 анализов в памяти процесса для функций симуляции и вопросов. При перезапуске сервера они исчезают. При настроенном GigaChat извлечённый текст отправляется во внешний API — не загружайте конфиденциальный документ без надлежащего основания и согласования.
3. Демонстрационный сервер не содержит аутентификации, разграничения пользователей, шифрования пользовательских файлов или production rate limits. Не публикуйте его в открытый интернет без доработки.
4. В `storage/chroma/` может сохраняться локальный индекс справочных материалов. Пользовательские PDF в него не записываются.
5. Никакие учебные примеры не являются действующими полисами. Сервис не проверяет подлинность полиса в АИС/НСИС, не обещает выплату и не заменяет юридическое заключение.
6. Условия всегда нужно сверять с полным комплектом договора: полисом, правилами, приложениями, программой, КИД и дополнительными соглашениями.

## Структура проекта

```text
app/
  main.py                  # FastAPI app and endpoints
  config.py                # .env settings
  services/
    pdf_parser.py          # pypdf extraction
    extractor.py           # field extraction with evidence
    rag.py                  # ChromaDB + local retrieval fallback
    gigachat.py             # GigaChat OAuth, chat completions and TLS CA setup
    workflow.py             # LangGraph pipeline
    auditor.py              # gap checklist
    simulations.py          # local what-if evaluator
    evaluation.py           # sample benchmark metrics
data/
  knowledge/                # curated source notes
  samples/                  # sample PDF + source TXT
app/templates/index.html
app/static/style.css
app/static/app.js
tests/
docs/SOURCES.md
certs/Russian_Trusted_Root_CA.cer  # добавленный корневой сертификат Минцифры
app/__main__.py             # запуск на порту из .env
```


## Проверка GigaChat при запуске

При старте приложения выполняется короткий реальный запрос к GigaChat API (OAuth + chat completions). Статус отображается в верхней панели сайта и доступен через `/api/health` в поле `gigachat_probe`. Если ключ не задан или API не ответил, сервис запускается в локальном режиме и показывает предупреждение. Таймаут пробного запроса задаётся через `GIGACHAT_PROBE_TIMEOUT_SECONDS` (по умолчанию 10 секунд).

Ответы GigaChat отображаются с форматированием Markdown (заголовки, списки, выделение, ссылки, таблицы и блоки кода); HTML из текста модели экранируется. Карточка каждого учебного полиса целиком открывает разбор, а ссылка «Скачать PDF» остаётся отдельным действием.
