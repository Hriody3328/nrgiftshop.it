"""File helpers shared by every app."""

import logging
from collections.abc import Iterable

from django.db import transaction
from django.db.models.fields.files import FieldFile

logger = logging.getLogger(__name__)


def delete_files_on_commit(files: Iterable[FieldFile]) -> None:
    """Remove stored files after the surrounding transaction commits (not on rollback).

    The storage and name are captured now, so later changes to the field do not matter."""
    targets = [(f.storage, f.name) for f in files if f and f.name]

    def _delete() -> None:
        for storage, name in targets:
            try:
                storage.delete(name)
            except Exception:  # never raise after COMMIT: the caller would undo its new files
                logger.exception("Could not delete the old file %s", name)

    transaction.on_commit(_delete)
