from app.auth import hash_password
from app.models import User


def create_refresh_test_user(db):
    user = User(
        full_name="Refresh Test Student",
        email="refresh-test@example.com",
        password_hash=hash_password("TestPassword123"),
        role="student",
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_account_refresh_rotates_token_and_keeps_session_active(client, db_session):
    create_refresh_test_user(db_session)
    login = client.post(
        "/auth/login",
        json={"email": "refresh-test@example.com", "password": "TestPassword123"},
    )
    assert login.status_code == 200
    login_data = login.json()
    assert login_data["access_token"]
    assert login_data["refresh_token"]

    refreshed = client.post(
        "/auth/refresh",
        json={"refresh_token": login_data["refresh_token"]},
    )
    assert refreshed.status_code == 200
    refreshed_data = refreshed.json()
    assert refreshed_data["access_token"] != login_data["access_token"]
    assert refreshed_data["refresh_token"] != login_data["refresh_token"]

    old_refresh = client.post(
        "/auth/refresh",
        json={"refresh_token": login_data["refresh_token"]},
    )
    assert old_refresh.status_code == 401

    profile = client.get(
        "/users/me",
        headers={"Authorization": f"Bearer {refreshed_data['access_token']}"},
    )
    assert profile.status_code == 200
    assert profile.json()["email"] == "refresh-test@example.com"


def test_account_logout_revokes_refresh_and_access_tokens(client, db_session):
    create_refresh_test_user(db_session)
    login = client.post(
        "/auth/login",
        json={"email": "refresh-test@example.com", "password": "TestPassword123"},
    )
    assert login.status_code == 200
    data = login.json()

    logout = client.post(
        "/auth/logout",
        json={"refresh_token": data["refresh_token"]},
    )
    assert logout.status_code == 200

    refresh_after_logout = client.post(
        "/auth/refresh",
        json={"refresh_token": data["refresh_token"]},
    )
    assert refresh_after_logout.status_code == 401

    old_access = client.get(
        "/users/me",
        headers={"Authorization": f"Bearer {data['access_token']}"},
    )
    assert old_access.status_code == 401


def test_account_refresh_is_revoked_when_account_is_deactivated(client, db_session):
    user = create_refresh_test_user(db_session)
    login = client.post(
        "/auth/login",
        json={"email": "refresh-test@example.com", "password": "TestPassword123"},
    )
    assert login.status_code == 200
    token = login.json()["refresh_token"]

    user.is_active = False
    user.active_session_id = None
    user.account_refresh_token_hash = None
    db_session.commit()

    refreshed = client.post("/auth/refresh", json={"refresh_token": token})
    assert refreshed.status_code == 401


def test_account_refresh_is_revoked_after_password_change(client, db_session):
    create_refresh_test_user(db_session)
    login = client.post(
        "/auth/login",
        json={"email": "refresh-test@example.com", "password": "TestPassword123"},
    )
    assert login.status_code == 200
    data = login.json()

    changed = client.patch(
        "/users/me/password",
        headers={"Authorization": f"Bearer {data['access_token']}"},
        json={"current_password": "TestPassword123", "new_password": "NewPassword456"},
    )
    assert changed.status_code == 200

    refresh_after_password_change = client.post(
        "/auth/refresh",
        json={"refresh_token": data["refresh_token"]},
    )
    assert refresh_after_password_change.status_code == 401
