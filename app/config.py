from functools import lru_cache
from pathlib import Path
import os

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - dotenv is in requirements
    load_dotenv = None

BASE_DIR = Path(__file__).resolve().parents[1]
if load_dotenv:
    load_dotenv(BASE_DIR / '.env')


class Settings:
    def __init__(self) -> None:
        self.app_name = os.getenv('APP_NAME', 'Полис.Понятно — разбор страховых полисов')
        self.environment = os.getenv('ENVIRONMENT', 'development')
        self.app_host = os.getenv('APP_HOST', '127.0.0.1').strip()
        self.app_port = int(os.getenv('APP_PORT', '8767'))
        self.app_reload = os.getenv('APP_RELOAD', 'true').lower() not in {'0', 'false', 'no'}
        self.gigachat_api_key = os.getenv('GIGACHAT_API_KEY', os.getenv('GIGACHAT_CREDENTIALS', '')).strip()
        self.gigachat_scope = os.getenv('GIGACHAT_SCOPE', 'GIGACHAT_API_PERS').strip()
        self.gigachat_model = os.getenv('GIGACHAT_MODEL', 'GigaChat-3-Pro').strip()
        self.gigachat_oauth_url = os.getenv('GIGACHAT_OAUTH_URL', 'https://ngw.devices.sberbank.ru:9443/api/v2/oauth').strip()
        self.gigachat_api_base = os.getenv('GIGACHAT_API_BASE', 'https://api.giga.chat/v1').rstrip('/')
        self.gigachat_verify_ssl = os.getenv('GIGACHAT_VERIFY_SSL', 'true').lower() not in {'0', 'false', 'no'}
        ca_bundle = os.getenv('GIGACHAT_CA_BUNDLE_FILE', 'certs/Russian_Trusted_Root_CA.cer').strip()
        ca_path = Path(ca_bundle).expanduser()
        self.gigachat_ca_bundle_file = str(ca_path if ca_path.is_absolute() else (BASE_DIR / ca_path).resolve())
        self.tesseract_cmd = os.getenv('TESSERACT_CMD', 'tesseract')
        self.ocr_languages = os.getenv('OCR_LANGUAGES', 'rus+eng')
        self.upload_max_mb = int(os.getenv('UPLOAD_MAX_MB', '12'))
        self.max_pdf_pages = int(os.getenv('MAX_PDF_PAGES', '100'))
        self.chroma_dir = os.getenv('CHROMA_DIR', str(BASE_DIR / 'storage' / 'chroma'))
        self.model_timeout_seconds = float(os.getenv('MODEL_TIMEOUT_SECONDS', '45'))
        self.gigachat_probe_timeout_seconds = float(os.getenv('GIGACHAT_PROBE_TIMEOUT_SECONDS', '10'))
        self.gigachat_trust_env = os.getenv('GIGACHAT_TRUST_ENV', 'false').lower() in {'1', 'true', 'yes'}
        self.gigachat_bypass_vpn = os.getenv('GIGACHAT_BYPASS_VPN', 'true').lower() not in {'0', 'false', 'no'}
        self.gigachat_local_address = os.getenv('GIGACHAT_LOCAL_ADDRESS', '').strip()
        self.gigachat_embeddings_model = os.getenv('GIGACHAT_EMBEDDINGS_MODEL', 'Embeddings').strip()
        self.rag_use_gigachat_embeddings = os.getenv('RAG_USE_GIGACHAT_EMBEDDINGS', 'false').lower() in {'1', 'true', 'yes'}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
