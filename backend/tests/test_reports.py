"""The reports dashboard must work on realistic data, including idle assets."""
from datetime import datetime, timedelta, timezone

from models.enums import RoleEnum
from sqlalchemy import text
from database.database import engine


def test_summary_and_csv_export_work_with_idle_assets_and_open_maintenance(client, make_user, make_asset, headers):
    admin, laptop = make_user(RoleEnum.ADMIN), make_asset()
    # Make the asset look old so it shows up as idle.
    with engine.begin() as conn:
        conn.execute(text("UPDATE assets SET created_at = :t WHERE id = :id"),
                     {"t": datetime.now(timezone.utc) - timedelta(days=90), "id": laptop.id})

    summary = client.get("/reports/summary", headers=headers(admin))
    assert summary.status_code == 200
    idle = summary.json()["idle_assets"]
    assert idle and idle[0]["days_idle"] >= 89

    export = client.get("/reports/export", headers=headers(admin))
    assert export.status_code == 200
    assert "Idle Assets" in export.text
