"""Dispozitivele pentru notificări push: `/users/me/push-devices`."""

import pytest
from sqlalchemy import select

from app.models import PushDevice
from app.services.push_device_service import MAX_DEVICES_PER_USER
from tests.conftest import ANDREI, DARIA, headers

URL = "/v1/users/me/push-devices"


def register(client, token="fcm-token-1", platform="android", user=ANDREI):
    return client.post(
        URL, json={"token": token, "platform": platform}, headers=headers(user)
    )


def devices(db) -> list[PushDevice]:
    db.expire_all()
    return list(db.scalars(select(PushDevice).order_by(PushDevice.id)))


def test_register_creates_the_device(client, db):
    response = register(client)
    assert response.status_code == 201
    body = response.json()
    assert body["platform"] == "android"
    assert set(body) == {"id", "platform", "createdAt", "lastSeenAt"}
    assert "+02:00" in body["createdAt"] or "+03:00" in body["createdAt"]
    [device] = devices(db)
    assert device.id == body["id"]
    assert device.user_id == ANDREI and device.token == "fcm-token-1"


def test_registering_the_same_token_again_updates_it(client, db):
    first = register(client).json()
    second = register(client, platform="web").json()
    assert second["id"] == first["id"]
    [device] = devices(db)
    assert device.platform == "web"


def test_same_device_moves_to_the_new_account(client, db):
    register(client, user=ANDREI)
    register(client, user=DARIA)
    [device] = devices(db)
    assert device.user_id == DARIA


def test_too_many_devices_drop_the_oldest(client, db):
    for i in range(MAX_DEVICES_PER_USER + 2):
        assert register(client, token=f"token-{i}").status_code == 201
    tokens = [d.token for d in devices(db)]
    assert len(tokens) == MAX_DEVICES_PER_USER
    assert "token-0" not in tokens and "token-1" not in tokens


@pytest.mark.parametrize(
    "body",
    [
        {"token": "abc"},
        {"platform": "ios"},
        {"token": "", "platform": "ios"},
        {"token": "   ", "platform": "ios"},
        {"token": "a\nb", "platform": "ios"},
        {"token": "x" * 4097, "platform": "ios"},
        {"token": "abc", "platform": "windows"},
        {"token": "abc", "platform": "ios", "userId": DARIA},
    ],
)
def test_invalid_body_is_rejected(client, db, body):
    response = client.post(URL, json=body, headers=headers(ANDREI))
    assert response.status_code == 400
    assert devices(db) == []


def test_delete_removes_my_device(client, db):
    device_id = register(client).json()["id"]
    response = client.delete(f"{URL}/{device_id}", headers=headers(ANDREI))
    assert response.status_code == 204
    assert devices(db) == []
    assert client.delete(f"{URL}/{device_id}", headers=headers(ANDREI)).status_code == (
        404
    )


def test_cannot_delete_someone_elses_device(client, db):
    device_id = register(client, user=DARIA).json()["id"]
    response = client.delete(f"{URL}/{device_id}", headers=headers(ANDREI))
    assert response.status_code == 404
    assert len(devices(db)) == 1


def test_requires_authentication(client):
    assert client.post(URL, json={"token": "a", "platform": "web"}).status_code == 401
    assert client.delete(f"{URL}/1").status_code == 401
