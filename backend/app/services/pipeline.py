"""The steps that turn one file into validated data. No database access here."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from app.core.config import Settings
from app.domain.enums import DocumentType, ProcessingStage
from app.extraction.classifier import classify
from app.extraction.errors import DocumentError
from app.extraction.extractor import Extraction, extract
from app.extraction.llm_assist import classify_with_llm, fill_missing
from app.extraction.ocr import OcrEngine
from app.extraction.text_source import read_document
from app.llm import LLMClient
from app.services.validation import validate

StageListener = Callable[[ProcessingStage], None]


@dataclass
class Analysis:
    doc_type: DocumentType
    extraction: Extraction


class DocumentPipeline:
    def __init__(self, settings: Settings, ocr: OcrEngine | None, llm: LLMClient | None) -> None:
        self.settings = settings
        self.ocr = ocr
        self.llm = llm

    def analyse(
        self,
        path: Path,
        mime_type: str,
        document_id: UUID,
        chosen_type: DocumentType | None,
        on_stage: StageListener,
        on_type: Callable[[DocumentType], None] = lambda _: None,
    ) -> Analysis:
        on_stage(ProcessingStage.CLASSIFICATION)
        text = read_document(
            path,
            mime_type,
            ocr=self.ocr,
            dpi=self.settings.ocr_dpi,
            max_pages=self.settings.max_pages_per_document,
        )
        doc_type = chosen_type or classify(text)
        if doc_type is DocumentType.UNKNOWN and self.llm:
            doc_type = classify_with_llm(self.llm, text)
        if doc_type is DocumentType.UNKNOWN:
            raise DocumentError(
                "The document type could not be determined. Choose it and process again."
            )
        on_type(doc_type)

        on_stage(ProcessingStage.EXTRACTION)
        extraction = extract(text, doc_type, document_id)
        if self.llm:
            extraction = fill_missing(self.llm, text, doc_type, document_id, extraction)

        on_stage(ProcessingStage.VALIDATION)
        extraction.issues += validate(doc_type, extraction.data)
        return Analysis(doc_type, extraction)
