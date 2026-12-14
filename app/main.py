from __future__ import annotations

import logging
import uuid

import httpx
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, StringConstraints
from starlette.requests import Request

from app.config import BASE_DIR, get_settings
from app.services.comparison import recommend
from app.services.evaluation import run_metrics
from app.services.gigachat import GigaChatClient, GigaChatError
from app.services.handwriting import pdf_page, photo, prepare_pdf, reviewed_pages, transcribe_pages
from app.services.pdf_parser import PDFParseError, read_pages
from app.services.simulations import default_scenario_items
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
    version="1.3.0",
    description="Учебный сервис для разбора страховых полисов",
    lifespan=app_lifespan,
)
app.mount('/static', StaticFiles(directory=BASE_DIR / 'app' / 'static'), name='static')


class SimulateRequest(BaseModel):
    analysis_id: str
    event: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=1500)]


class CompareRequest(BaseModel):
    analysis_ids: tuple[str, str]


class AskRequest(BaseModel):
    analysis_id: str
    question: str = Field(min_length=3, max_length=1200)


def _sample_path(sample_id: str, extension: str = 'pdf') -> Path:
    path = BASE_DIR / 'data' / 'samples' / f'{sample_id}.{extension}'
    if not path.exists():
        raise HTTPException(status_code=404, detail="Образец не найден")
    return path


@app.exception_handler(GigaChatError)
async def model_error(request, exc):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(httpx.RequestError)
async def model_connection_error(request, exc):
    return JSONResponse(status_code=503, content={"detail": "Нет соединения с GigaChat. Проверьте сеть и настройки TLS, затем повторите запрос."})


@app.exception_handler(PDFParseError)
async def document_error(request, exc):
    return JSONResponse(status_code=422, content={"detail": str(exc)})


async def _run_analysis(data: bytes, file_name: str, reviewed=None) -> dict[str, Any]:
    if data.startswith(b'%PDF'):
        pages = await run_in_threadpool(read_pages, data, settings.max_pdf_pages, reviewed=reviewed)
    else:
        if not reviewed or set(reviewed) != {1}:
            raise PDFParseError("Для фото сначала включите распознавание и проверьте текст.")
        await run_in_threadpool(photo, data, render=False)
        pages = [reviewed[1]]
    return await _analyze_pages(pages, file_name, reviewed)


async def _analyze_pages(pages: list[str], file_name: str, reviewed=None) -> dict[str, Any]:
    result = await workflow.analyze(pages, file_name)
    if reviewed:
        note = ("На стр. " + ", ".join(map(str, sorted(reviewed)))
                + " использована подтверждённая расшифровка. Сверяйте цитаты с оригиналом.")
        result["ai_warning"] = " ".join(filter(None, (result.get("ai_warning"), note)))
    analysis_id = str(uuid.uuid4())
    result.update({
        "analysis_id": analysis_id,
        "page_count": len(pages),
        "pages": pages,
    })
    fields = result["fields"]
    result["presets"] = default_scenario_items(fields, pages[0][:600])
    if not result.get("scenarios"):
        result["scenarios"] = result["presets"]
    ANALYSES[analysis_id] = result
    # Keep only the latest 50 results in this demo process.
    while len(ANALYSES) > 50:
        ANALYSES.pop(next(iter(ANALYSES)))
    # Keep the full policy text server-side for follow-up requests; do not send it back to the browser.
    return {key: value for key, value in result.items() if key != 'pages'}


@app.get('/', response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request=request, name='index.html', context={
        "app_name": settings.app_name,
        "upload_limit": settings.upload_max_mb, "pages_limit": settings.max_pdf_pages,
        "samples": [{"id": key, **value} for key, value in SAMPLE_META.items()],
    })


async def probe_gigachat_on_startup(application: FastAPI | None = None) -> None:
    """Check the live GigaChat API once when the application starts."""
    target_app = application or app
    if not llm_client.configured:
        target_app.state.gigachat_probe = {
            "status": "not_configured",
            "available": False,
            "message": "GigaChat API key is not set; analysis requires a configured model.",
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }
        logger.warning("GigaChat startup probe skipped: GIGACHAT_API_KEY is empty")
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
        logger.warning("GigaChat startup probe failed: %s", message)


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
    path = _sample_path(sample_id)
    return await _run_analysis(path.read_bytes(), f"{path.name} (учебный образец)")


async def _upload(file: UploadFile) -> bytes:
    name = (file.filename or '').lower()
    if not name.endswith(('.pdf', '.jpg', '.jpeg', '.png')):
        raise HTTPException(status_code=400, detail='Загрузите PDF, JPG или PNG.')
    max_bytes = settings.upload_max_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(status_code=413, detail=f'Размер файла превышает {settings.upload_max_mb} МБ.')
    if name.endswith('.pdf') != data.startswith(b'%PDF'):
        raise HTTPException(status_code=400, detail='Содержимое файла не соответствует формату.')
    return data


@app.post('/api/handwriting')
async def handwriting(file: UploadFile = File(...), pages: str = Form("", max_length=600)):
    data = await _upload(file)
    numbers, source, baseline = [1], [], None
    if data.startswith(b'%PDF'):
        numbers, source = await run_in_threadpool(prepare_pdf, data, pages, settings.max_pdf_pages)
        if all(source[n - 1] for n in numbers):
            try:
                baseline = await _analyze_pages(source, file.filename)
            except (GigaChatError, httpx.RequestError):
                # The user can still check the draft and retry analysis after editing.
                logger.warning("Initial text analysis unavailable during review")
    draft = await transcribe_pages(workflow.gigachat, data, numbers, source, settings.max_pdf_pages)
    return {"pages": draft, "baseline": baseline}


@app.post('/api/handwriting/preview')
async def preview_page(file: UploadFile = File(...), page: int = Form(..., ge=1)):
    data = await _upload(file)
    if not data.startswith(b'%PDF'):
        raise PDFParseError("Для просмотра страницы нужен PDF.")
    image = await run_in_threadpool(pdf_page, data, settings.max_pdf_pages, page)
    return Response(content=image, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post('/api/analyze')
async def analyze_upload(file: UploadFile = File(...), transcript: str | None = Form(None)):
    data = await _upload(file)
    reviewed = reviewed_pages(transcript, settings.max_pdf_pages)
    return await _run_analysis(data, file.filename, reviewed)


def _get_analysis(analysis_id: str):
    analysis = ANALYSES.get(analysis_id)
    if not analysis:
        raise HTTPException(status_code=404, detail='Анализ не найден. Загрузите полис ещё раз.')
    return analysis


@app.post('/api/compare')
async def compare(payload: CompareRequest):
    left, right = map(_get_analysis, payload.analysis_ids)
    if left['pages'] == right['pages']:
        raise HTTPException(status_code=422, detail='Текст полисов совпадает. Выберите другой документ.')
    return await recommend(left, right, workflow.gigachat)


@app.post('/api/simulate')
async def simulate(payload: SimulateRequest):
    analysis = _get_analysis(payload.analysis_id)
    return await workflow.answer(analysis['pages'], payload.event, simulation=True, fields=analysis['fields'])


@app.post('/api/ask')
async def ask(payload: AskRequest):
    analysis = _get_analysis(payload.analysis_id)
    return await workflow.answer(analysis['pages'], payload.question)


@app.get('/api/metrics')
async def metrics():
    return await run_metrics(workflow)


@app.get('/api/sources')
async def sources():
    docs = BASE_DIR / 'docs' / 'SOURCES.md'
    return {"markdown": docs.read_text(encoding='utf-8')}


@app.get('/favicon.ico')
async def favicon():
    raise HTTPException(status_code=404)
