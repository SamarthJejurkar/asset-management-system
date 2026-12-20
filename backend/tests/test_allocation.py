"""Rule: an asset has at most one ACTIVE allocation, and history is kept."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy.exc import IntegrityError

from core.exceptions import ConflictException
from database.database import SessionLocal
from models import AssetAllocation
from models.enums import (
    AllocationStatusEnum,
    AssetConditionEnum,
    AssetStatusEnum,
    RoleEnum,
)
from schemas.allocation import AllocationCreate
from services.allocation_service import AllocationService


def _allocate(client, headers, manager, asset, employee):
    return client.post(
        "/allocations", json={"asset_id": asset.id, "employee_id": employee.id}, headers=headers(manager)
    )


def test_second_active_allocation_is_a_409_naming_the_holder(client, make_user, make_asset, headers):
    manager, alice, bob, laptop = make_user(RoleEnum.ASSET_MANAGER), make_user(), make_user(), make_asset()

    assert _allocate(client, headers, manager, laptop, alice).status_code == 201
    second = _allocate(client, headers, manager, laptop, bob)

    assert second.status_code == 409
    assert second.json()["detail"]["held_by_employee_id"] == alice.id


def test_asset_can_be_reallocated_after_return(client, make_user, make_asset, headers, db):
    """Why the unique index is PARTIAL: returned rows must not block reuse."""
    manager, alice, bob, laptop = make_user(RoleEnum.ASSET_MANAGER), make_user(), make_user(), make_asset()

    first = _allocate(client, headers, manager, laptop, alice).json()["data"]
    returned = client.post(
        f"/allocations/{first['id']}/return",
        json={"return_condition": AssetConditionEnum.GOOD.value},
        headers=headers(manager),
    )
    assert returned.status_code == 200
    assert _allocate(client, headers, manager, laptop, bob).status_code == 201

    rows = db.query(AssetAllocation).filter_by(asset_id=laptop.id).all()
    assert len(rows) == 2  # history preserved
    assert sorted(r.status for r in rows) == [AllocationStatusEnum.ACTIVE, AllocationStatusEnum.RETURNED]


def test_employee_cannot_allocate(client, make_user, make_asset, headers):
    employee, other, laptop = make_user(), make_user(), make_asset()
    assert _allocate(client, headers, employee, laptop, other).status_code == 403


def test_allocation_target_must_be_employee_or_department_not_both(db, make_user, make_asset, make_department):
    """CHECK constraint ck_allocation_target_xor, bypassing the service."""
    from datetime import datetime, timezone

    user, dept, laptop = make_user(), make_department(), make_asset()
    db.add(AssetAllocation(
        asset_id=laptop.id, employee_id=user.id, department_id=dept.id,
        allocated_by_id=user.id, allocated_at=datetime.now(timezone.utc),
    ))
    with pytest.raises(IntegrityError) as exc:
        db.commit()
    assert "ck_allocation_target_xor" in str(exc.value.orig)
    db.rollback()


def test_unavailable_asset_cannot_be_allocated(client, make_user, make_asset, headers):
    manager, alice = make_user(RoleEnum.ASSET_MANAGER), make_user()
    broken = make_asset(status=AssetStatusEnum.UNDER_MAINTENANCE)
    assert _allocate(client, headers, manager, broken, alice).status_code in (400, 422)


def test_writing_off_an_allocated_asset_closes_its_allocation(client, make_user, make_asset, headers, db):
    """Regression: a LOST/RETIRED asset must not keep an ACTIVE allocation."""
    from services.asset_lifecycle_service import AssetLifecycleService

    manager, alice, laptop = make_user(RoleEnum.ASSET_MANAGER), make_user(), make_asset()
    _allocate(client, headers, manager, laptop, alice)

    AssetLifecycleService(db).transition(laptop.id, to_status=AssetStatusEnum.LOST, changed_by_id=manager.id)

    db.expire_all()
    allocation = db.query(AssetAllocation).filter_by(asset_id=laptop.id).one()
    assert allocation.status == AllocationStatusEnum.RETURNED
    assert allocation.returned_at is not None


def test_concurrent_allocations_only_one_wins(make_user, make_asset):
    manager = make_user(RoleEnum.ASSET_MANAGER)
    employees = [make_user() for _ in range(8)]
    laptop = make_asset()
    barrier = Barrier(len(employees))

    def attempt(employee):
        session = SessionLocal()
        try:
            actor = session.get(type(manager), manager.id)
            barrier.wait()
            AllocationService(session).create_allocation(
                AllocationCreate(asset_id=laptop.id, employee_id=employee.id), actor
            )
            return "ok"
        except ConflictException:
            return "conflict"
        except Exception as exc:  # the lifecycle check can also reject a late loser
            return f"other:{type(exc).__name__}"
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=len(employees)) as pool:
        results = list(pool.map(attempt, employees))

    assert results.count("ok") == 1, results
    session = SessionLocal()
    try:
        active = session.query(AssetAllocation).filter_by(asset_id=laptop.id, status=AllocationStatusEnum.ACTIVE).count()
    finally:
        session.close()
    assert active == 1
