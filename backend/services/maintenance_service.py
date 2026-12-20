"""
Business logic for MaintenanceRequest.

Approve/Resolve are the only two stages that touch Asset.status, both
via AssetLifecycleService.transition() in the same session as this
row's own status update — one commit per operation, same pattern as
Allocation/Booking.

Maintenance can be raised against an AVAILABLE or ALLOCATED asset —
see AssetLifecycleService for the ALLOCATED <-> UNDER_MAINTENANCE edge
that makes this possible.

NOTIFICATIONS: added via NotificationService.create(), which only
db.add()s (no commit). For approve/resolve, this is called BEFORE
lifecycle.transition() so it rides that method's internal commit. For
reject/assign_technician/start_work, it's added before this service's
own explicit commit. Either way, the notification and the state change
land in the same transaction — never separately.
"""
from __future__ import annotations

from typing import Optional, Sequence

from sqlalchemy.orm import Session

from core.exceptions import ConflictException, NotFoundException, ValidationException
from models.asset import Asset
from models.enums import AssetStatusEnum, MaintenanceStatusEnum, NotificationTypeEnum
from models.maintenance import MaintenanceRequest
from models.user import User
from repositories.maintenance_repository import MaintenanceRepository
from schemas.maintenance import (
    MaintenanceRejection,
    MaintenanceRequestCreate,
    MaintenanceResolution,
    TechnicianAssignment,
)
from services.asset_lifecycle_service import AssetLifecycleService
from services.notification_service import NotificationService

import datetime as dt


class MaintenanceService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = MaintenanceRepository(db)
        self.lifecycle = AssetLifecycleService(db)

    def _require_status(self, request: MaintenanceRequest, expected: MaintenanceStatusEnum) -> None:
        if request.status != expected:
            raise ValidationException(
                f"Maintenance request {request.id} must be in '{expected.value}' state for this action "
                f"(currently '{request.status.value}')."
            )

    def create_request(self, payload: MaintenanceRequestCreate, actor: User) -> MaintenanceRequest:
        asset = self.db.get(Asset, payload.asset_id)
        if asset is None:
            raise NotFoundException(f"Asset {payload.asset_id} not found.")
        if asset.status not in (AssetStatusEnum.AVAILABLE, AssetStatusEnum.ALLOCATED):
            raise ValidationException(
                f"Asset {asset.asset_tag} is '{asset.status.value}'. Maintenance can only be requested "
                "for an AVAILABLE or currently ALLOCATED asset."
            )

        request = MaintenanceRequest(
            asset_id=payload.asset_id,
            raised_by_id=actor.id,
            issue_description=payload.issue_description,
            priority=payload.priority,
            photo_url=payload.photo_url,
            status=MaintenanceStatusEnum.PENDING,
        )
        self.repo.create(request)
        self.db.commit()
        self.db.refresh(request)
        return request

    def approve(self, request_id: int, actor: User) -> MaintenanceRequest:
        request = self.repo.get_by_id(request_id)
        if request is None:
            raise NotFoundException(f"Maintenance request {request_id} not found.")
        self._require_status(request, MaintenanceStatusEnum.PENDING)

        request.approved_by_id = actor.id
        request.approved_at = dt.datetime.now(dt.timezone.utc)
        request.status = MaintenanceStatusEnum.APPROVED

        NotificationService.create(
            self.db,
            user_id=request.raised_by_id,
            type=NotificationTypeEnum.MAINTENANCE,
            title="Maintenance Request Approved",
            message=f"Your maintenance request for asset #{request.asset_id} was approved.",
            related_entity_type="maintenance_request",
            related_entity_id=request.id,
        )

        self.lifecycle.transition(
            asset_id=request.asset_id,
            to_status=AssetStatusEnum.UNDER_MAINTENANCE,
            changed_by_id=actor.id,
            reason=f"Approved maintenance request #{request.id}",
        )
        # transition() commits internally — no separate commit here.
        self.db.refresh(request)
        return request

    def reject(self, request_id: int, payload: MaintenanceRejection, actor: User) -> MaintenanceRequest:
        request = self.repo.get_by_id(request_id)
        if request is None:
            raise NotFoundException(f"Maintenance request {request_id} not found.")
        self._require_status(request, MaintenanceStatusEnum.PENDING)

        request.status = MaintenanceStatusEnum.REJECTED
        request.rejection_reason = payload.rejection_reason

        NotificationService.create(
            self.db,
            user_id=request.raised_by_id,
            type=NotificationTypeEnum.MAINTENANCE,
            title="Maintenance Request Rejected",
            message=f"Your maintenance request for asset #{request.asset_id} was rejected: {payload.rejection_reason}",
            related_entity_type="maintenance_request",
            related_entity_id=request.id,
        )

        self.db.commit()
        self.db.refresh(request)
        return request

    def assign_technician(self, request_id: int, payload: TechnicianAssignment, actor: User) -> MaintenanceRequest:
        request = self.repo.get_by_id(request_id)
        if request is None:
            raise NotFoundException(f"Maintenance request {request_id} not found.")
        self._require_status(request, MaintenanceStatusEnum.APPROVED)

        request.technician_name = payload.technician_name
        request.assigned_at = dt.datetime.now(dt.timezone.utc)
        request.status = MaintenanceStatusEnum.TECHNICIAN_ASSIGNED

        NotificationService.create(
            self.db,
            user_id=request.raised_by_id,
            type=NotificationTypeEnum.MAINTENANCE,
            title="Technician Assigned",
            message=f"{payload.technician_name} was assigned to your maintenance request for asset #{request.asset_id}.",
            related_entity_type="maintenance_request",
            related_entity_id=request.id,
        )

        self.db.commit()
        self.db.refresh(request)
        return request

    def start_work(self, request_id: int, actor: User) -> MaintenanceRequest:
        request = self.repo.get_by_id(request_id)
        if request is None:
            raise NotFoundException(f"Maintenance request {request_id} not found.")
        self._require_status(request, MaintenanceStatusEnum.TECHNICIAN_ASSIGNED)

        request.started_at = dt.datetime.now(dt.timezone.utc)
        request.status = MaintenanceStatusEnum.IN_PROGRESS
        self.db.commit()
        self.db.refresh(request)
        return request

    def resolve(self, request_id: int, payload: MaintenanceResolution, actor: User) -> MaintenanceRequest:
        request = self.repo.get_by_id(request_id)
        if request is None:
            raise NotFoundException(f"Maintenance request {request_id} not found.")
        self._require_status(request, MaintenanceStatusEnum.IN_PROGRESS)

        request.resolved_at = dt.datetime.now(dt.timezone.utc)
        request.resolution_notes = payload.resolution_notes
        request.status = MaintenanceStatusEnum.RESOLVED

        NotificationService.create(
            self.db,
            user_id=request.raised_by_id,
            type=NotificationTypeEnum.MAINTENANCE,
            title="Maintenance Resolved",
            message=f"Your maintenance request for asset #{request.asset_id} has been resolved.",
            related_entity_type="maintenance_request",
            related_entity_id=request.id,
        )

        self.lifecycle.transition(
            asset_id=request.asset_id,
            to_status=payload.resulting_status,
            changed_by_id=actor.id,
            reason=f"Resolved maintenance request #{request.id}",
        )
        # transition() commits internally — no separate commit here.
        self.db.refresh(request)
        return request

    def get_request(self, request_id: int) -> MaintenanceRequest:
        request = self.repo.get_by_id(request_id)
        if request is None:
            raise NotFoundException(f"Maintenance request {request_id} not found.")
        return request

    def list_requests(
        self,
        asset_id: Optional[int] = None,
        status: Optional[MaintenanceStatusEnum] = None,
        skip: int = 0,
        limit: int = 50,
    ) -> Sequence[MaintenanceRequest]:
        return self.repo.list_filtered(asset_id, status, skip, limit)