from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import get_session, session_factory_dependency
from app.extraction.ocr import PaddleOcrEngine
from app.llm import build_llm_client
from app.services.pipeline import DocumentPipeline
from app.services.storage import FileStorage

SessionDep = Annotated[Session, Depends(get_session)]
SessionFactoryDep = Annotated[sessionmaker[Session], Depends(session_factory_dependency)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_storage(settings: SettingsDep) -> FileStorage:
    return FileStorage(settings.storage_dir)


@lru_cache
def _default_pipeline() -> DocumentPipeline:
    """One per process, so OCR models are loaded only once."""
    settings = get_settings()
    ocr = None
    if settings.ocr_enabled:
        ocr = PaddleOcrEngine(
            settings.ocr_detection_model,
            settings.ocr_recognition_model,
            settings.ocr_cache_dir,
            settings.ocr_detection_max_side,
        )
    return DocumentPipeline(settings, ocr, build_llm_client(settings))


def get_pipeline() -> DocumentPipeline:
    return _default_pipeline()


StorageDep = Annotated[FileStorage, Depends(get_storage)]
PipelineDep = Annotated[DocumentPipeline, Depends(get_pipeline)]
