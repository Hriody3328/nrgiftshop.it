"""Settings row locks for callers outside the shop app.

Global lock order (plan-022 R1-2): advisory locks, then the settings row, then the Order
insert, then stock. No path may lock an Order and then the settings row."""

from django.db import connection


def share_settings() -> None:
    """Take `FOR SHARE` on the settings row, inside the caller's transaction.

    It conflicts with `lock_settings` (FOR UPDATE), so a Payments save and an order placement
    that reads the options never overlap: the save's guard sees every committed B / C order,
    and a placement started after the save sees the new options."""
    with connection.cursor() as cur:
        cur.execute("SELECT 1 FROM shop_shopsettings WHERE id = 1 FOR SHARE")
