"""Notification service — read/mark-read for the logged-in user, plus a
reusable create() helper other services call when a business event
happens (e.g. maintenance approved, transfer requested).
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from core.exceptions import NotFoundException
from models.activity import Notification
from models.enums import NotificationTypeEnum


class NotificationService:
    def __init__(self, db: Session):
        self.db = db

    def list_for_user(self, user_id: int, unread_only: bool = False, skip: int = 0, limit: int = 50):
        query = self.db.query(Notification).filter(Notification.user_id == user_id)
        if unread_only:
            query = query.filter(Notification.is_read.is_(False))
        return query.order_by(Notification.created_at.desc()).offset(skip).limit(limit).all()

    def unread_count(self, user_id: int) -> int:
        return (
            self.db.query(Notification)
            .filter(Notification.user_id == user_id, Notification.is_read.is_(False))
            .count()
        )

    def mark_read(self, notification_id: int, user_id: int) -> Notification:
        notif = (
            self.db.query(Notification)
            .filter(Notification.id == notification_id, Notification.user_id == user_id)
            .first()
        )
        if notif is None:
            raise NotFoundException("Notification not found")
        notif.is_read = True
        self.db.commit()
        self.db.refresh(notif)
        return notif

    def mark_all_read(self, user_id: int) -> int:
        updated = (
            self.db.query(Notification)
            .filter(Notification.user_id == user_id, Notification.is_read.is_(False))
            .update({"is_read": True})
        )
        self.db.commit()
        return updated

    @staticmethod
    def create(
        db: Session,
        *,
        user_id: int,
        type: NotificationTypeEnum,
        title: str,
        message: str,
        related_entity_type: str | None = None,
        related_entity_id: int | None = None,
    ) -> Notification:
        """Call this from other services when a business event happens —
        e.g. NotificationService.create(db, user_id=req.raised_by_id,
        type=NotificationTypeEnum.MAINTENANCE, title="Request Approved",
        message=f"Your maintenance request for asset #{req.asset_id} was approved.")
        Does not commit — caller's existing transaction commits it, so
        the notification and the business action land atomically together.
        """
        notif = Notification(
            user_id=user_id,
            type=type,
            title=title,
            message=message,
            related_entity_type=related_entity_type,
            related_entity_id=related_entity_id,
        )
        db.add(notif)
        return notif