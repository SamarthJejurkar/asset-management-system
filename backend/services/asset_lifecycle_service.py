"""
The Asset lifecycle state machine. This is the ONLY place status
transitions are validated and applied — no other service should ever
write directly to Asset.status. Other modules (Allocation, Booking,
Maintenance) call transition() to move an asset through its lifecycle
as a side effect of their own workflow.

ALLOCATED <-> UNDER_MAINTENANCE (added): lets an employee's own
allocated device go into maintenance and come back to them afterward.
The underlying AssetAllocation row is never touched by this service —
it stays ACTIVE the whole time, so resolving back to ALLOCATED simply
resumes the same allocation with no side effects needed.

TERMINAL STATES CLOSE THE ALLOCATION: if an asset that still has an
ACTIVE allocation moves to LOST / RETIRED / DISPOSED (for example a
maintenance resolution that writes the device off), the allocation is
closed in the same transaction. Otherwise the table would show an ACTIVE
allocation against an asset that no longer exists, and the partial
unique index would keep blocking it.
"""
from sqlalchemy.orm import Session

from datetime import datetime, timezone

from repositories.allocation_repository import AllocationRepository
from repositories.asset_repository import AssetRepository
from models.enums import AllocationStatusEnum, AssetStatusEnum
from core.exceptions import ValidationException, NotFoundException

# Writing an asset off ends whoever was holding it.
_WRITE_OFF_STATES = {AssetStatusEnum.LOST, AssetStatusEnum.RETIRED, AssetStatusEnum.DISPOSED}

# Explicit transition table — the single source of truth for what's legal.
# DISPOSED has no outgoing edges: fully terminal.
_ALLOWED_TRANSITIONS: dict[AssetStatusEnum, set[AssetStatusEnum]] = {
    AssetStatusEnum.AVAILABLE: {
        AssetStatusEnum.ALLOCATED,
        AssetStatusEnum.RESERVED,
        AssetStatusEnum.UNDER_MAINTENANCE,
        AssetStatusEnum.LOST,
        AssetStatusEnum.RETIRED,
    },
    AssetStatusEnum.ALLOCATED: {
        AssetStatusEnum.AVAILABLE,
        AssetStatusEnum.LOST,
        AssetStatusEnum.UNDER_MAINTENANCE,
    },
    AssetStatusEnum.RESERVED: {AssetStatusEnum.AVAILABLE, AssetStatusEnum.ALLOCATED},
    AssetStatusEnum.UNDER_MAINTENANCE: {
        AssetStatusEnum.AVAILABLE,
        AssetStatusEnum.ALLOCATED,
        AssetStatusEnum.LOST,
        AssetStatusEnum.RETIRED,
        AssetStatusEnum.DISPOSED,
    },
    AssetStatusEnum.LOST: {AssetStatusEnum.AVAILABLE},
    AssetStatusEnum.RETIRED: {AssetStatusEnum.DISPOSED},
    AssetStatusEnum.DISPOSED: set(),
}


class AssetLifecycleService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = AssetRepository(db)

    def transition(self, asset_id: int, *, to_status: AssetStatusEnum, changed_by_id: int, reason: str | None = None):
        asset = self.repo.get_by_id(asset_id)
        if not asset:
            raise NotFoundException("Asset not found.")

        from_status = asset.status
        self._validate_transition(from_status, to_status)

        if to_status in _WRITE_OFF_STATES:
            active = AllocationRepository(self.db).get_active_for_asset(asset.id)
            if active is not None:
                active.status = AllocationStatusEnum.RETURNED
                active.returned_at = datetime.now(timezone.utc)
                active.return_notes = f"Closed automatically: asset marked {to_status.value}."

        asset.status = to_status
        self.repo.add_status_history(
            asset_id=asset.id,
            from_status=from_status,
            to_status=to_status,
            changed_by_id=changed_by_id,
            reason=reason,
        )
        # Single commit — status change and history write happen atomically.
        return self.repo.save(asset)

    def _validate_transition(self, from_status: AssetStatusEnum, to_status: AssetStatusEnum):
        if from_status == to_status:
            raise ValidationException(f"Asset is already in status '{to_status.value}'.")

        allowed = _ALLOWED_TRANSITIONS.get(from_status, set())
        if to_status not in allowed:
            raise ValidationException(
                f"Cannot transition asset from '{from_status.value}' to '{to_status.value}'. "
                f"Allowed next states: {', '.join(s.value for s in allowed) or 'none (terminal state)'}."
            )