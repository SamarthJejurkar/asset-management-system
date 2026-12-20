"""Authentication and role-based access control."""
from models.enums import ActiveStatusEnum, RoleEnum


def test_register_always_creates_an_employee_even_if_role_is_sent(client):
    resp = client.post("/auth/register", json={
        "full_name": "Eve Attacker", "email": "eve@test.io", "password": "Password@123", "role": "admin",
    })
    assert resp.status_code == 201
    assert resp.json()["role"] == "employee"


def test_login_returns_a_token_that_works(client, make_user):
    user = make_user()
    login = client.post("/auth/login", json={"email": user.email, "password": "Password@123"})
    assert login.status_code == 200
    token = login.json()["access_token"]
    assert client.get("/allocations", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_wrong_password_is_401(client, make_user):
    user = make_user()
    assert client.post("/auth/login", json={"email": user.email, "password": "nope-nope"}).status_code == 401


def test_deactivated_account_cannot_log_in(client, make_user):
    user = make_user(status=ActiveStatusEnum.INACTIVE)
    assert client.post("/auth/login", json={"email": user.email, "password": "Password@123"}).status_code == 403


def test_no_token_is_401_and_wrong_role_is_403(client, make_user, headers):
    assert client.get("/allocations").status_code in (401, 403)  # HTTPBearer rejects a missing header
    employee = make_user(RoleEnum.EMPLOYEE)
    resp = client.post("/allocations", json={"asset_id": 1, "employee_id": 1}, headers=headers(employee))
    assert resp.status_code == 403


def test_deactivating_a_user_invalidates_their_existing_token(client, make_user, headers, db):
    user = make_user()
    token_headers = headers(user)
    assert client.get("/allocations", headers=token_headers).status_code == 200
    user.status = ActiveStatusEnum.INACTIVE
    db.commit()
    assert client.get("/allocations", headers=token_headers).status_code == 401


def test_health_endpoints(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/health/ready").json()["database"] == "up"
