class DocumentError(Exception):
    """A problem with a document that can be explained to the user."""


class OcrUnavailableError(DocumentError):
    """A scanned page needs OCR but OCR cannot run."""
