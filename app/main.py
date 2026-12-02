from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.requests import Request

from app.config import BASE_DIR, get_settings
from app.services.evaluation import run_metrics
from app.services.gigachat import GigaChatClient
from app.services.pdf_parser import PDFParseError, extract_pdf_text
from app.services.simulations import DEFAULT_SCENARIOS, local_simulation
from app.services.workflow import PolicyWorkflow

logger = logging.getLogger("polis_ponyatno")
settings = get_settings()
templates = Jinja2Templates(directory=BASE_DIR / 'app' / 'templates')
workflow = PolicyWorkflow()
llm_client = GigaChatClient()
# Share one client so the startup probe warms the OAuth token used by actual requests.
workflow.gigachat = llm_client
ANALYSES: dict[str, dict[str, Any]] = {}
SAMPLE_META = {
    'osago-demo': {"title": "ОСАГО · ответственность", "type": "ОСАГО", "description": "Лимиты, участники ДТП, порядок обращения и законодательная рамка."},
    'kasko-demo': {"title": "КАСКО · автомобиль", "type": "КАСКО", "description": "ДТП, угон, пожар, вода, франшиза и исключения."},
    'dms-demo': {"title": "ДМС · медицина", "type": "ДМС", "description": "Медицинская программа, территория, согласование и исключения."},
}


@asynccontextmanager
async def app_lifespan(application: FastAPI):
    await probe_gigachat_on_startup(application)
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Учебный сервис для разбора страховых полисов",
    lifespan=app_lifespan,
)
app.mount('/static', StaticFiles(directory=BASE_DIR / 'app' / 'static'), name='static')


class SimulateRequest(BaseModel):
    analysis_id: str
    event: str = Field(min_length=5, max_length=1500)


class AskRequest(BaseModel):
    analysis_id: str
    question: str = Field(min_length=3, max_length=1200)


def _sample_path(sample_id: str, extension: str = 'pdf') -> Path:
    path = BASE_DIR / 'data' / 'samples' / f'{sample_id}.{extension}'
    if not path.exists():
        raise HTTPException(status_code=404, detail="Образец не найден")
    return path


async def _run_analysis(text: str, file_name: str, page_count: int | None = None) -> dict[str, Any]:
    result = await workflow.analyze(text, file_name)
    analysis_id = str(uuid.uuid4())
    result.update({
        "analysis_id": analysis_id,
        "page_count": page_count,
        "policy_text": text,
        "scenarios": DEFAULT_SCENARIOS,
    })
    ANALYSES[analysis_id] = result
    # Keep only the latest 50 results in this demo process.
    while len(ANALYSES) > 50:
        ANALYSES.pop(next(iter(ANALYSES)))
    # Keep the full policy text server-side for follow-up requests; do not send it back to the browser.
    return {key: value for key, value in result.items() if key != 'policy_text'}


@app.get('/', response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request=request, name='index.html', context={
        "app_name": settings.app_name,
        "samples": [{"id": key, **value} for key, value in SAMPLE_META.items()],
    })


async def probe_gigachat_on_startup(application: FastAPI | None = None) -> None:
    """Check the live GigaChat API once when the application starts."""
    target_app = application or app
    if not llm_client.configured:
        target_app.state.gigachat_probe = {
            "status": "not_configured",
            "available": False,
            "message": "GigaChat API key is not set; local analysis will be used.",
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }
        logger.warning("GigaChat startup probe skipped: GIGACHAT_API_KEY is empty; local fallback is active")
        return

    try:
        reply = await llm_client.probe()
        target_app.state.gigachat_probe = {
            "status": "available",
            "available": True,
            "message": "GigaChat API responded successfully.",
            "reply": reply[:80],
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }
        logger.info("GigaChat startup probe succeeded")
    except Exception as exc:
        message = str(exc)[:350]
        target_app.state.gigachat_probe = {
            "status": "unavailable",
            "available": False,
            "message": message,
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }
        logger.warning("GigaChat startup probe failed; local fallback is active: %s", message)


@app.get('/api/health')
async def health():
    probe = getattr(app.state, "gigachat_probe", {
        "status": "not_checked",
        "available": False,
        "message": "Startup probe has not run yet.",
        "checked_at": None,
    })
    return {
        "status": "ok",
        "gigachat_configured": llm_client.configured,
        "gigachat_available": bool(probe.get("available")),
        "gigachat_probe": probe,
        "langgraph_available": workflow.graph is not None,
        "certificate_file_exists": Path(settings.gigachat_ca_bundle_file).is_file(),
        "rag_backend": workflow.knowledge.backend,
    }


@app.get('/api/samples')
async def samples():
    return [{"id": key, **value, "download_url": f"/api/samples/{key}/download"} for key, value in SAMPLE_META.items()]


@app.get('/api/samples/{sample_id}/download')
async def download_sample(sample_id: str):
    path = _sample_path(sample_id)
    return FileResponse(path, media_type='application/pdf', filename=path.name)


@app.post('/api/analyze/sample/{sample_id}')
async def analyze_sample(sample_id: str):
    if sample_id not in SAMPLE_META:
        raise HTTPException(status_code=404, detail='Образец не найден')
    txt_path = _sample_path(sample_id, 'txt')
    text = txt_path.read_text(encoding='utf-8')
    return await _run_analysis(text, f"{sample_id}.pdf (учебный образец)", page_count=1)


@app.post('/api/analyze')
async def analyze_upload(file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith('.pdf'):
        raise HTTPException(status_code=400, detail='Загрузите файл в формате PDF.')
    max_bytes = settings.upload_max_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(status_code=413, detail=f'Размер файла превышает {settings.upload_max_mb} МБ.')
    if not data.startswith(b'%PDF'):
        raise HTTPException(status_code=400, detail='Файл не похож на PDF.')
    try:
        text, pages = extract_pdf_text(data, max_pages=settings.max_pdf_pages)
    except PDFParseError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return await _run_analysis(text, file.filename, page_count=pages)


@app.post('/api/simulate')
async def simulate(payload: SimulateRequest):
    analysis = ANALYSES.get(payload.analysis_id)
    if not analysis:
        raise HTTPException(status_code=404, detail='Анализ не найден. Загрузите полис ещё раз.')
    prompt = (
        "Оцени сценарий страхового события строго по условиям загруженного полиса. "
        "Верни краткий ответ: предварительный статус (предварительно покрывается / вероятно не покрывается / недостаточно данных), "
        "цитату из полиса и что нужно проверить. Не делай окончательный вывод о выплате.\n\n"
        f"СЦЕНАРИЙ: {payload.event}\nПОЛИС:\n{analysis['policy_text'][:9000]}\nПОЛЯ: {analysis['fields']}"
    )
    if llm_client.configured:
        try:
            answer = await llm_client.complete(prompt, max_tokens=900)
            return {"event": payload.event, "ai_enabled": True, "result": answer}
        except Exception as exc:
            fallback = local_simulation(analysis['policy_text'], analysis['fields'], payload.event)
            fallback['ai_enabled'] = False
            fallback['ai_error'] = str(exc)[:300]
            fallback['ai_warning'] = f"Не удалось обратиться к GigaChat ({str(exc)[:250]}). Выполнена локальная симуляция."
            return fallback
    fallback = local_simulation(analysis['policy_text'], analysis['fields'], payload.event)
    fallback['ai_enabled'] = False
    fallback['ai_warning'] = "GigaChat не настроен: задайте GIGACHAT_API_KEY в .env. Выполнена локальная симуляция."
    return fallback


@app.post('/api/ask')
async def ask(payload: AskRequest):
    analysis = ANALYSES.get(payload.analysis_id)
    if not analysis:
        raise HTTPException(status_code=404, detail='Анализ не найден. Загрузите полис ещё раз.')
    return await workflow.answer_question(analysis['policy_text'], analysis['fields'], payload.question)


@app.get('/api/metrics')
async def metrics():
    return run_metrics()


@app.get('/api/sources')
async def sources():
    docs = BASE_DIR / 'docs' / 'SOURCES.md'
    return {"markdown": docs.read_text(encoding='utf-8')}


@app.get('/favicon.ico')
async def favicon():
    raise HTTPException(status_code=404)
