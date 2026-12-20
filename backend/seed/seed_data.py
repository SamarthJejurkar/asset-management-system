"""
Seed data for local development / demo.

INSERT ORDER MATTERS here more than in most seed scripts, because of two
structural dependencies baked into the schema on purpose:

1. Departments and Users are circularly linked (Department.department_head_id
   -> Users.id, User.department_id -> Departments.id). Resolution: insert
   departments WITHOUT a head, insert users WITH a department, then UPDATE
   departments to set department_head_id. This is exactly the two-phase
   pattern any real onboarding flow (Admin promotes an employee to Dept
   Head) will also follow - the seed script isn't a hack, it mirrors the
   real workflow.

2. AssetAllocation's partial unique index (one active allocation per
   asset) means seed data for "already allocated" demo assets must each
   get exactly one active allocation row - trying to seed two active
   allocations for the same asset will raise IntegrityError by design.

Run from backend/ with: python -m seed.seed_data
Demo login: any seeded email (e.g. admin@assetflow.io) with password "Password@123".
"""
from datetime import date, datetime, timedelta, timezone

from sqlalchemy.orm import Session

from core.security import hash_password
from database.database import SessionLocal
from models import (
    Asset,
    AssetAllocation,
    AssetCategory,
    Booking,
    Department,
    MaintenanceRequest,
    User,
)
from models.enums import (
    ActiveStatusEnum,
    AllocationStatusEnum,
    AssetConditionEnum,
    AssetStatusEnum,
    BookingStatusEnum,
    MaintenancePriorityEnum,
    MaintenanceStatusEnum,
    RoleEnum,
)

# Every demo account shares this password (bcrypt-hashed once at import).
DEMO_PASSWORD = "Password@123"
DEMO_PASSWORD_HASH = hash_password(DEMO_PASSWORD)


def seed(session: Session) -> None:
    if session.query(User).filter_by(email="admin@assetflow.io").first():
        print("Database already seeded; nothing to do.")
        return

    # --- Phase 1: departments, no head yet (breaks the circular dependency) ---
    engineering = Department(name="Engineering", code="ENG", status=ActiveStatusEnum.ACTIVE)
    operations = Department(name="Operations", code="OPS", status=ActiveStatusEnum.ACTIVE)
    session.add_all([engineering, operations])
    session.flush()  # need real IDs before users can reference department_id

    # --- Phase 2: users, referencing departments ---
    admin = User(
        employee_code="EMP-0001",
        full_name="Aditi Sharma",
        email="admin@assetflow.io",
        password_hash=DEMO_PASSWORD_HASH,
        role=RoleEnum.ADMIN,
        status=ActiveStatusEnum.ACTIVE,
    )
    priya = User(
        employee_code="EMP-0002",
        full_name="Priya Nair",
        email="priya.nair@assetflow.io",
        password_hash=DEMO_PASSWORD_HASH,
        department_id=engineering.id,
        role=RoleEnum.DEPARTMENT_HEAD,
        status=ActiveStatusEnum.ACTIVE,
    )
    raj = User(
        employee_code="EMP-0003",
        full_name="Raj Verma",
        email="raj.verma@assetflow.io",
        password_hash=DEMO_PASSWORD_HASH,
        department_id=engineering.id,
        role=RoleEnum.EMPLOYEE,
        status=ActiveStatusEnum.ACTIVE,
    )
    asset_manager = User(
        employee_code="EMP-0004",
        full_name="Kabir Singh",
        email="kabir.singh@assetflow.io",
        password_hash=DEMO_PASSWORD_HASH,
        department_id=operations.id,
        role=RoleEnum.ASSET_MANAGER,
        status=ActiveStatusEnum.ACTIVE,
    )
    session.add_all([admin, priya, raj, asset_manager])
    session.flush()  # need user IDs before setting department heads

    # --- Phase 3: close the loop ---
    engineering.department_head_id = priya.id
    operations.department_head_id = asset_manager.id

    # --- Categories ---
    electronics = AssetCategory(
        name="Electronics",
        description="Laptops, monitors, phones",
        custom_fields_schema=[
            {"key": "warranty_months", "label": "Warranty (months)", "type": "integer"}
        ],
    )
    furniture = AssetCategory(name="Furniture", description="Desks, chairs, cabinets")
    rooms = AssetCategory(name="Meeting Rooms", description="Bookable shared spaces")
    session.add_all([electronics, furniture, rooms])
    session.flush()

    # --- Assets ---
    laptop = Asset(
        asset_tag="AF-0114",
        name="Dell Latitude 5440",
        category_id=electronics.id,
        department_id=engineering.id,
        serial_number="SN-DL5440-001",
        acquisition_date=date(2025, 1, 15),
        acquisition_cost=1200.00,
        condition=AssetConditionEnum.GOOD,
        status=AssetStatusEnum.ALLOCATED,  # matches the seeded active allocation below
        location="Engineering Floor 2",
        is_bookable=False,
        custom_fields={"warranty_months": 24},
    )
    room_b2 = Asset(
        asset_tag="AF-0201",
        name="Room B2",
        category_id=rooms.id,
        acquisition_date=date(2024, 6, 1),
        condition=AssetConditionEnum.GOOD,
        status=AssetStatusEnum.AVAILABLE,
        location="Building B, Floor 2",
        is_bookable=True,
    )
    spare_monitor = Asset(
        asset_tag="AF-0305",
        name="Dell 27-inch Monitor",
        category_id=electronics.id,
        acquisition_date=date(2024, 11, 1),
        acquisition_cost=250.00,
        condition=AssetConditionEnum.NEW,
        status=AssetStatusEnum.AVAILABLE,
        location="IT Storage",
        is_bookable=False,
    )
    session.add_all([laptop, room_b2, spare_monitor])
    session.flush()

    # --- The "Priya has AF-0114" scenario from the brief ---
    session.add(
        AssetAllocation(
            asset_id=laptop.id,
            employee_id=priya.id,
            allocated_by_id=asset_manager.id,
            allocated_at=datetime.now(timezone.utc) - timedelta(days=30),
            expected_return_date=date.today() + timedelta(days=60),
            status=AllocationStatusEnum.ACTIVE,
        )
    )

    # --- A booking on Room B2, to demonstrate the overlap window from the brief ---
    start = (datetime.now(timezone.utc) + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    session.add(
        Booking(
            asset_id=room_b2.id,
            booked_by_id=raj.id,
            start_time=start,
            end_time=start + timedelta(hours=1),  # 9:00-10:00
            status=BookingStatusEnum.UPCOMING,
            purpose="Sprint planning",
        )
    )

    # --- A pending maintenance request ---
    session.add(
        MaintenanceRequest(
            asset_id=spare_monitor.id,
            raised_by_id=raj.id,
            issue_description="Flickering display on power-on",
            priority=MaintenancePriorityEnum.LOW,
            status=MaintenanceStatusEnum.PENDING,
        )
    )

    _seed_more(session, engineering, operations, electronics, furniture, rooms, asset_manager)

    session.commit()
    print("Seed complete.")


def _seed_more(session, engineering, operations, electronics, furniture, rooms, asset_manager) -> None:
    """A realistic amount of demo data, so the dashboard and reports have
    something to show. Every ALLOCATED asset gets exactly one ACTIVE
    allocation, as the partial unique index requires."""
    people = []
    for i, (name, dept) in enumerate([
        ("Ananya Kulkarni", engineering), ("Rohan Mehta", engineering),
        ("Sneha Patil", operations), ("Vikram Rao", operations), ("Meera Iyer", engineering),
    ], start=5):
        user = User(
            employee_code=f"EMP-{i:04d}",
            full_name=name,
            email=name.lower().replace(" ", ".") + "@assetflow.io",
            password_hash=DEMO_PASSWORD_HASH,
            department_id=dept.id,
            role=RoleEnum.EMPLOYEE,
            status=ActiveStatusEnum.ACTIVE,
        )
        people.append(user)
    session.add_all(people)
    session.flush()

    catalog = [
        ("AF-0115", "Dell Latitude 5440", electronics, engineering, 1200, AssetStatusEnum.ALLOCATED),
        ("AF-0116", "MacBook Pro 14", electronics, engineering, 2100, AssetStatusEnum.ALLOCATED),
        ("AF-0117", "MacBook Pro 14", electronics, engineering, 2100, AssetStatusEnum.ALLOCATED),
        ("AF-0118", "Lenovo ThinkPad T14", electronics, operations, 1100, AssetStatusEnum.ALLOCATED),
        ("AF-0119", "Lenovo ThinkPad T14", electronics, operations, 1100, AssetStatusEnum.AVAILABLE),
        ("AF-0120", "HP EliteBook 840", electronics, operations, 1050, AssetStatusEnum.AVAILABLE),
        ("AF-0306", "Dell 27-inch Monitor", electronics, engineering, 250, AssetStatusEnum.ALLOCATED),
        ("AF-0307", "LG 32-inch 4K Monitor", electronics, engineering, 420, AssetStatusEnum.AVAILABLE),
        ("AF-0401", "Epson Projector EB-X51", electronics, None, 650, AssetStatusEnum.AVAILABLE),
        ("AF-0501", "Ergonomic Chair", furniture, engineering, 300, AssetStatusEnum.AVAILABLE),
        ("AF-0502", "Standing Desk", furniture, operations, 550, AssetStatusEnum.AVAILABLE),
        ("AF-0108", "Dell Latitude 7420", electronics, engineering, 1300, AssetStatusEnum.RETIRED),
    ]
    assets = []
    for i, (tag, name, cat, dept, cost, status) in enumerate(catalog):
        assets.append(Asset(
            asset_tag=tag, name=name, category_id=cat.id,
            department_id=dept.id if dept else None,
            serial_number=f"SN-{tag}",
            acquisition_date=date(2021 + i % 5, 1 + i % 12, 10),
            acquisition_cost=cost, condition=AssetConditionEnum.GOOD,
            status=status, location="HQ", is_bookable=False,
        ))
    room_a1 = Asset(asset_tag="AF-0202", name="Room A1", category_id=rooms.id,
                    acquisition_date=date(2024, 6, 1), condition=AssetConditionEnum.GOOD,
                    status=AssetStatusEnum.AVAILABLE, location="Building A, Floor 1", is_bookable=True)
    session.add_all(assets + [room_a1])
    session.flush()

    allocated = [a for a in assets if a.status == AssetStatusEnum.ALLOCATED]
    now = datetime.now(timezone.utc)
    for n, (asset, person) in enumerate(zip(allocated, people)):
        session.add(AssetAllocation(
            asset_id=asset.id, employee_id=person.id, allocated_by_id=asset_manager.id,
            allocated_at=now - timedelta(days=10 * (n + 1)),
            # one allocation is already past its return date, to populate "overdue"
            expected_return_date=date.today() + (timedelta(days=-3) if n == 0 else timedelta(days=30 * (n + 1))),
            status=AllocationStatusEnum.ACTIVE,
        ))

    tomorrow = (now + timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
    for hour, length, person, purpose in [(10, 1, people[0], "Design review"),
                                         (13, 2, people[2], "Vendor demo"),
                                         (16, 1, people[1], "1:1")]:
        start = tomorrow.replace(hour=hour)
        session.add(Booking(asset_id=room_a1.id, booked_by_id=person.id, start_time=start,
                            end_time=start + timedelta(hours=length), status=BookingStatusEnum.UPCOMING,
                            purpose=purpose))

    projector = next(a for a in assets if a.asset_tag == "AF-0401")
    session.add(MaintenanceRequest(
        asset_id=projector.id, raised_by_id=people[3].id,
        issue_description="Lamp dims after 20 minutes", priority=MaintenancePriorityEnum.HIGH,
        status=MaintenanceStatusEnum.PENDING,
    ))


if __name__ == "__main__":
    # Uses YOUR engine/settings.DATABASE_URL from app/core/config.py + .env -
    # no separate connection string to keep in sync.
    # NOTE: since you're using Alembic (you have alembic.ini + versions/),
    # don't call Base.metadata.create_all() against a real dev/prod DB -
    # that bypasses migration history. Run `alembic upgrade head` first,
    # then run this script purely to insert data.
    with SessionLocal() as session:
        seed(session)
