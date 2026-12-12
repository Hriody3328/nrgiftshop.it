import pytest

from apps.audit.models import ActivityLog
from apps.stock.errors import (
    NothingChangedError,
    PermissionDeniedError,
    StaleEditError,
    ValidationFailed,
)
from apps.stock.models import Supplier
from apps.stock.services import suppliers

pytestmark = pytest.mark.django_db


def _logs(action: str) -> list[ActivityLog]:
    return list(ActivityLog.objects.filter(action=action))


def test_staff_and_owner_create_and_normalise(staff, owner):
    s = suppliers.create_supplier(
        actor=staff,
        name="  Fiorita Srl ",
        phone="+39 (333) 123-4567",
        email="Info@Fiorita.TEST",
        vat_no="it 123.456",
        notes=" ok ",
    )
    assert (s.name, s.phone, s.email, s.vat_no, s.notes) == (
        "Fiorita Srl",
        "+393331234567",
        "info@fiorita.test",
        "IT123456",
        "ok",
    )
    assert s.created_by == staff
    assert suppliers.create_supplier(actor=owner, name="Altro").pk != s.pk


def test_create_log_has_field_names_and_no_values(staff):
    suppliers.create_supplier(actor=staff, name="Secret Name", phone="+393331234567", notes="n")
    (row,) = _logs("stock.supplier_created")
    assert row.object_type == "stock.supplier"
    assert row.data == {"fields": ["name", "phone", "notes"]}
    assert "Secret" not in str(row.data) and "393331234567" not in str(row.data)


@pytest.mark.parametrize("who", ["none", "customer", "inactive"])
def test_actor_refused(who, customer, staff):
    actor = {"none": None, "customer": customer, "inactive": staff}[who]
    if who == "inactive":
        type(staff).objects.filter(pk=staff.pk).update(is_active=False)
        staff.refresh_from_db()
    with pytest.raises(PermissionDeniedError):
        suppliers.create_supplier(actor=actor, name="X")


def test_actor_deactivated_after_request_started_is_refused(staff):
    type(staff).objects.filter(pk=staff.pk).update(is_active=False)  # `staff` still says active
    with pytest.raises(PermissionDeniedError):
        suppliers.create_supplier(actor=staff, name="X")
    assert not Supplier.objects.exists()


def test_duplicate_name_any_case_is_422(staff, supplier):
    with pytest.raises(ValidationFailed) as exc:
        suppliers.create_supplier(actor=staff, name="fiorita SRL")
    assert "name" in exc.value.errors


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "  "),
        ("name", "a\nb"),
        ("name", "x" * 121),
        ("phone", "12"),
        ("email", "nope"),
        ("vat_no", "AB-12"),
        ("vat_no", "A" * 21),
        ("notes", "n" * 501),
    ],
)
def test_bad_fields_are_422(staff, field, value):
    kw = {"name": "Ok", field: value}
    with pytest.raises(ValidationFailed) as exc:
        suppliers.create_supplier(actor=staff, **kw)
    assert field in exc.value.errors


def test_unique_race_in_insert_becomes_422(staff, supplier, monkeypatch):
    """The pre-check passes (stale read) but the DB UNIQUE refuses: 422, not IntegrityError."""
    monkeypatch.setattr(
        "apps.stock.services.suppliers.Supplier.objects.filter",
        lambda *a, **k: Supplier.objects.none(),
    )
    with pytest.raises(ValidationFailed):
        suppliers.create_supplier(actor=staff, name="FIORITA srl")
    assert Supplier.objects.count() == 1  # the savepoint kept the transaction usable


def test_update_changes_and_logs_names_only(staff, supplier):
    out = suppliers.update_supplier(
        supplier.pk,
        actor=staff,
        loaded_at=supplier.updated_at,
        name="Nuovo Nome",
        phone="+390611111",
    )
    assert out.name == "Nuovo Nome" and out.phone == "+390611111"
    (row,) = _logs("stock.supplier_updated")
    assert row.data == {"fields": ["name", "phone"]}


def test_update_stale_is_409_and_nothing_written(staff, supplier):
    old = supplier.updated_at
    suppliers.update_supplier(supplier.pk, actor=staff, loaded_at=old, name="Uno")
    with pytest.raises(StaleEditError):
        suppliers.update_supplier(supplier.pk, actor=staff, loaded_at=old, name="Due")
    assert Supplier.objects.get(pk=supplier.pk).name == "Uno"


def test_update_no_change_raises_and_writes_nothing(staff, supplier):
    with pytest.raises(NothingChangedError):
        suppliers.update_supplier(
            supplier.pk, actor=staff, loaded_at=supplier.updated_at, name=supplier.name
        )
    assert not _logs("stock.supplier_updated")
    assert Supplier.objects.get(pk=supplier.pk).updated_at == supplier.updated_at


def test_update_to_a_name_of_another_supplier_is_422(staff, owner, supplier):
    other = suppliers.create_supplier(actor=owner, name="Beta")
    with pytest.raises(ValidationFailed):
        suppliers.update_supplier(
            other.pk, actor=staff, loaded_at=other.updated_at, name="fiorita srl"
        )


def test_deactivate_is_owner_only_even_when_called_directly(staff, owner, supplier):
    with pytest.raises(PermissionDeniedError):
        suppliers.set_supplier_active(supplier.pk, False, actor=staff)
    assert Supplier.objects.get(pk=supplier.pk).active
    suppliers.set_supplier_active(supplier.pk, False, actor=owner)
    assert not Supplier.objects.get(pk=supplier.pk).active
    assert len(_logs("stock.supplier_deactivated")) == 1
    suppliers.set_supplier_active(supplier.pk, False, actor=owner)  # same state: no row
    assert len(_logs("stock.supplier_deactivated")) == 1
    suppliers.set_supplier_active(supplier.pk, True, actor=owner)
    assert len(_logs("stock.supplier_reactivated")) == 1


def test_owner_demoted_after_load_cannot_deactivate(owner, make_user, supplier):
    type(owner).objects.filter(pk=owner.pk).update(
        role="staff", is_staff=False
    )  # `owner` object still says owner
    with pytest.raises(PermissionDeniedError):
        suppliers.set_supplier_active(supplier.pk, False, actor=owner)


def test_quick_supplier_creates_once_and_is_idempotent(staff):
    a = suppliers.quick_supplier(actor=staff, name="  Nuova Ditta ")
    b = suppliers.quick_supplier(actor=staff, name="nuova ditta")
    assert a.pk == b.pk and Supplier.objects.count() == 1
    assert len(_logs("stock.supplier_created")) == 1


def test_quick_supplier_refuses_an_inactive_namesake(staff, owner, supplier):
    suppliers.set_supplier_active(supplier.pk, False, actor=owner)
    with pytest.raises(ValidationFailed) as exc:
        suppliers.quick_supplier(actor=staff, name="Fiorita Srl")
    assert "name" in exc.value.errors
    assert Supplier.objects.count() == 1


def test_quick_supplier_blank_name_is_422(staff):
    with pytest.raises(ValidationFailed):
        suppliers.quick_supplier(actor=staff, name=" ")


def test_update_supplier_refuses_staff_on_an_inactive_supplier(staff, owner, supplier):
    suppliers.set_supplier_active(supplier.pk, False, actor=owner)
    supplier.refresh_from_db()
    with pytest.raises(PermissionDeniedError):
        suppliers.update_supplier(
            supplier.pk, actor=staff, loaded_at=supplier.updated_at, name="Other"
        )
    suppliers.update_supplier(supplier.pk, actor=owner, loaded_at=supplier.updated_at, name="Other")
    supplier.refresh_from_db()
    assert supplier.name == "Other"


def test_length_error_carries_params_for_translation(staff):
    with pytest.raises(ValidationFailed) as exc:
        suppliers.quick_supplier(actor=staff, name="x" * 121)
    (message,) = exc.value.errors["name"]
    assert str(message) == "Use at most %(n)d characters on one line." and message.params == {
        "n": 120
    }
