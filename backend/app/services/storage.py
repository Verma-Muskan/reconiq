"""Uploaded files on local disk. File names are generated, never taken from the user."""

import logging
import shutil
import uuid
from pathlib import Path
from uuid import UUID

logger = logging.getLogger(__name__)


class FileStorage:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def path(self, relative: str) -> Path:
        candidate = (self.root / relative).resolve()
        if not candidate.is_relative_to(self.root):
            raise ValueError("Path is outside file storage.")
        return candidate

    def save(self, batch_id: UUID, extension: str, content: bytes) -> str:
        relative = f"{batch_id}/{uuid.uuid4().hex}{extension}"
        target = self.path(relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return relative

    def delete(self, relative: str) -> None:
        """A file that cannot be removed is logged; the record is already gone."""
        try:
            self.path(relative).unlink(missing_ok=True)
        except (OSError, ValueError):
            logger.exception("Could not delete a stored file")

    def delete_batch(self, batch_id: UUID) -> None:
        directory = self.path(str(batch_id))
        if directory.is_dir():
            shutil.rmtree(directory, onexc=lambda *_: logger.warning("Could not delete a file"))
