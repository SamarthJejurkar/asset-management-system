"""Test harness.

These tests run against a REAL PostgreSQL database. AssetFlow's two most
important rules (no overlapping bookings, one active allocation per
asset) are enforced by PostgreSQL features (an EXCLUDE constraint and a
partial unique index). SQLite cannot represent them, so mocking the
database would test nothing.

Point TEST_DATABASE_URL at a throwaway database whose name contains
"test"; the suite truncates every table before each test and refuses to
run against anything else.
"""
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from itertools import count

import pytest

TEST_DB_URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
if not TEST_DB_URL or "test" not in TEST_DB_URL.rsplit("/", 1)[-1]:
    raise RuntimeError(
        "Set TEST_DATABASE_URL to a throwaway database whose name contains 'test' "
        "(e.g. postgresql+psycopg2://postgres:postgres@localhost:5432/assetflow_test)."
    )
os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.main import app  # noqa: E402
from core.security import create_access_token, hash_password  # noqa: E402
from database.database import SessionLocal, engine  # noqa: E402
from models import Asset, AssetCategory, Department, User  # noqa: E402
from models.enums import (  # noqa: E402
    ActiveStatusEnum,
    AssetConditionEnum,
    AssetStatusEnum,
    RoleEnum,
)

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="session", autouse=True)
def migrated_database():
    """Build the schema through the real Alembic migrations (not create_all),
    so the tests also prove the migrations produce the constraints."""
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR, check=True, capture_output=True,
    )


@pytest.fixture(autouse=True)
def clean_tables(migrated_database):
    with engine.begin() as conn:
        names = conn.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename <> 'alembic_version'")
        ).scalars().all()
        if names:
            conn.execute(text("TRUNCATE " + ", ".join(f'"{n}"' for n in names) + " RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client():
    return TestClient(app)


_seq = count(1)


@pytest.fixture
def make_user(db):
    def _make(role=RoleEnum.EMPLOYEE, department_id=None, status=ActiveStatusEnum.ACTIVE) -> User:
        n = next(_seq)
        user = User(
            employee_code=f"T{n:05d}",
            full_name=f"Test User {n}",
            email=f"user{n}@test.io",
            password_hash=hash_password("Password@123"),
            role=role,
            status=status,
            department_id=department_id,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user
    return _make


@pytest.fixture
def make_asset(db):
    def _make(bookable=False, status=AssetStatusEnum.AVAILABLE) -> Asset:
        n = next(_seq)
        category = db.query(AssetCategory).first()
        if category is None:
            category = AssetCategory(name="Test Category")
            db.add(category)
            db.flush()
        asset = Asset(
            asset_tag=f"AST-{n:05d}",
            name=f"Asset {n}",
            category_id=category.id,
            condition=AssetConditionEnum.GOOD,
            status=status,
            is_bookable=bookable,
            acquisition_date=date(2025, 1, 1),
        )
        db.add(asset)
        db.commit()
        db.refresh(asset)
        return asset
    return _make


@pytest.fixture
def make_department(db):
    def _make(name=None) -> Department:
        n = next(_seq)
        dept = Department(name=name or f"Dept {n}", code=f"D{n}", status=ActiveStatusEnum.ACTIVE)
        db.add(dept)
        db.commit()
        db.refresh(dept)
        return dept
    return _make


def auth_header(user: User) -> dict:
    token = create_access_token(subject=str(user.id), role=user.role.value)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def headers():
    return auth_header


def in_hours(start_h: float, length_h: float = 1.0):
    """(start, end) datetimes relative to now, for future-dated bookings."""
    base = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(days=1)
    return base + timedelta(hours=start_h), base + timedelta(hours=start_h + length_h)
