"""Thin router for the logged-in user's notifications."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from database.database import get_db
from dependencies.auth import get_current_user
from models.user import User
from schemas.notification import NotificationRead
from services.notification_service import NotificationService

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("", response_model=list[NotificationRead])
def list_notifications(
    unread_only: bool = False,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    return NotificationService(db).list_for_user(actor.id, unread_only, skip, limit)


@router.get("/unread-count", response_model=dict)
def unread_count(
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    return {"count": NotificationService(db).unread_count(actor.id)}


@router.post("/{notification_id}/read", response_model=NotificationRead)
def mark_read(
    notification_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    return NotificationService(db).mark_read(notification_id, actor.id)


@router.post("/read-all", response_model=dict)
def mark_all_read(
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    updated = NotificationService(db).mark_all_read(actor.id)
    return {"marked_read": updated}