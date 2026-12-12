"""delete_files_on_commit: files go after the commit, never on rollback."""

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.db import transaction

from apps.core.files import delete_files_on_commit

pytestmark = pytest.mark.django_db


class _Field:
    """Minimal stand-in for a FieldFile holder."""

    def __init__(self, storage: FileSystemStorage, name: str) -> None:
        self.field = type("F", (), {"storage": storage})()
        self.instance = None
        self.storage = storage
        self.name = name

    def __bool__(self) -> bool:
        return bool(self.name)


@pytest.fixture
def storage(tmp_path) -> FileSystemStorage:
    return FileSystemStorage(location=str(tmp_path))


def test_file_is_deleted_only_after_commit(storage, django_capture_on_commit_callbacks):
    name = storage.save("a.txt", ContentFile(b"x"))
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        delete_files_on_commit([_Field(storage, name)])  # type: ignore[list-item]
        assert storage.exists(name)
    assert len(callbacks) == 1
    callbacks[0]()
    assert not storage.exists(name)


def test_rollback_keeps_the_file(storage):
    name = storage.save("b.txt", ContentFile(b"x"))
    with pytest.raises(RuntimeError), transaction.atomic():
        delete_files_on_commit([_Field(storage, name)])  # type: ignore[list-item]
        raise RuntimeError
    assert storage.exists(name)


def test_empty_fields_are_skipped(storage, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        delete_files_on_commit([_Field(storage, "")])  # type: ignore[list-item]


def test_a_failing_delete_does_not_raise_after_commit(
    storage, caplog, django_capture_on_commit_callbacks
):
    class _Broken(FileSystemStorage):
        def delete(self, name: str) -> None:
            raise OSError("disk says no")

    good = storage.save("c.txt", ContentFile(b"x"))
    broken = _Broken(location=storage.location)
    with django_capture_on_commit_callbacks(execute=True):
        delete_files_on_commit([_Field(broken, "stuck.txt"), _Field(storage, good)])  # type: ignore[list-item]
    assert not storage.exists(good)  # the next file is still removed
    assert "Could not delete the old file" in caplog.text
