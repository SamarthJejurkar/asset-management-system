"""Rule: two people can never hold overlapping bookings on the same asset."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier

from sqlalchemy.exc import IntegrityError

from core.exceptions import ConflictException
from database.database import SessionLocal
from models import Booking
from models.enums import BookingStatusEnum, RoleEnum
from schemas.booking import BookingCreate
from services.booking_service import BookingService
from tests.conftest import in_hours


def _payload(asset_id, start, end):
    return {"asset_id": asset_id, "start_time": start.isoformat(), "end_time": end.isoformat(), "purpose": "test"}


def test_overlapping_booking_returns_409_with_suggested_slot(client, make_user, make_asset, headers):
    room, alice, bob = make_asset(bookable=True), make_user(), make_user()
    s, e = in_hours(10, 2)  # 10:00-12:00

    assert client.post("/bookings", json=_payload(room.id, s, e), headers=headers(alice)).status_code == 201

    clash = client.post("/bookings", json=_payload(room.id, *in_hours(11, 2)), headers=headers(bob))
    assert clash.status_code == 409
    body = clash.json()
    suggestion = body["detail"]["suggested_slot"]
    # Next free slot of the same length starts when Alice's booking ends.
    assert datetime.fromisoformat(suggestion["start_time"]) == e  # same instant, any UTC offset
    assert datetime.fromisoformat(suggestion["end_time"]) - datetime.fromisoformat(suggestion["start_time"]) == e - s


def test_back_to_back_bookings_are_allowed(client, make_user, make_asset, headers):
    """'[)' ranges: 10:00-11:00 followed by 11:00-12:00 must not clash."""
    room, alice = make_asset(bookable=True), make_user()
    first = client.post("/bookings", json=_payload(room.id, *in_hours(10, 1)), headers=headers(alice))
    second = client.post("/bookings", json=_payload(room.id, *in_hours(11, 1)), headers=headers(alice))
    assert first.status_code == 201
    assert second.status_code == 201


def test_cancelled_slot_can_be_booked_again(client, make_user, make_asset, headers):
    room, alice, bob = make_asset(bookable=True), make_user(), make_user()
    s, e = in_hours(14, 1)
    booking = client.post("/bookings", json=_payload(room.id, s, e), headers=headers(alice)).json()["data"]

    cancel = client.post(
        f"/bookings/{booking['id']}/cancel", json={"cancellation_reason": "plans changed"}, headers=headers(alice)
    )
    assert cancel.status_code == 200
    assert client.post("/bookings", json=_payload(room.id, s, e), headers=headers(bob)).status_code == 201


def test_same_time_on_different_assets_is_fine(client, make_user, make_asset, headers):
    room_a, room_b, alice = make_asset(bookable=True), make_asset(bookable=True), make_user()
    s, e = in_hours(9, 1)
    assert client.post("/bookings", json=_payload(room_a.id, s, e), headers=headers(alice)).status_code == 201
    assert client.post("/bookings", json=_payload(room_b.id, s, e), headers=headers(alice)).status_code == 201


def test_non_bookable_asset_is_rejected(client, make_user, make_asset, headers):
    laptop, alice = make_asset(bookable=False), make_user()
    resp = client.post("/bookings", json=_payload(laptop.id, *in_hours(9, 1)), headers=headers(alice))
    assert resp.status_code in (400, 422)


def test_only_owner_or_manager_can_cancel(client, make_user, make_asset, headers):
    room, alice, mallory = make_asset(bookable=True), make_user(), make_user()
    booking = client.post("/bookings", json=_payload(room.id, *in_hours(9, 1)), headers=headers(alice)).json()["data"]
    forbidden = client.post(
        f"/bookings/{booking['id']}/cancel", json={"cancellation_reason": "x"}, headers=headers(mallory)
    )
    assert forbidden.status_code == 403
    manager = make_user(role=RoleEnum.ASSET_MANAGER)
    ok = client.post(f"/bookings/{booking['id']}/cancel", json={"cancellation_reason": "x"}, headers=headers(manager))
    assert ok.status_code == 200


def test_database_rejects_overlap_even_when_service_is_bypassed(db, make_user, make_asset):
    """Proves the rule lives in PostgreSQL, not only in Python."""
    room, alice = make_asset(bookable=True), make_user()
    s, e = in_hours(10, 2)
    db.add(Booking(asset_id=room.id, booked_by_id=alice.id, start_time=s, end_time=e, status=BookingStatusEnum.UPCOMING))
    db.commit()

    db.add(Booking(asset_id=room.id, booked_by_id=alice.id, start_time=s, end_time=e, status=BookingStatusEnum.UPCOMING))
    try:
        db.commit()
        raised = False
    except IntegrityError as exc:
        raised = "ex_no_overlapping_bookings" in str(exc.orig)
        db.rollback()
    assert raised


def test_concurrent_requests_for_same_slot_only_one_wins(make_user, make_asset):
    """The TOCTOU race: N users book the same room and slot at the same
    moment. Exactly one must succeed; the rest must get a 409-style conflict."""
    room = make_asset(bookable=True)
    users = [make_user() for _ in range(8)]
    s, e = in_hours(10, 1)
    barrier = Barrier(len(users))

    def attempt(user):
        session = SessionLocal()
        try:
            barrier.wait()  # release every thread at the same instant
            BookingService(session).create_booking(
                BookingCreate(asset_id=room.id, start_time=s, end_time=e), user
            )
            return "ok"
        except ConflictException:
            return "conflict"
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=len(users)) as pool:
        results = list(pool.map(attempt, users))

    assert results.count("ok") == 1
    assert results.count("conflict") == len(users) - 1
