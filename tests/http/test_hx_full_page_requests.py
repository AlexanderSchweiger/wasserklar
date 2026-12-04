"""HTTP-Tests: Wann eine htmx-Anfrage die volle Seite bekommt.

Routen liefern bei "HX-Request" nur ein Fragment (z. B. die Tabelle einer
Liste). Geboostete Navigationen ("HX-Boosted") und das Nachladen einer Seite
beim Zurueck/Vorwaerts ("HX-History-Restore-Request": htmx ersetzt damit den
ganzen <body>) brauchen dagegen die volle Seite mit Seitenleiste — sonst stand
nach dem Zurueck nur noch die Tabelle da.
"""
import pytest

from app.extensions import db
from app.models import User
from tests.conftest import _ensure_role

# Steht nur in base.html, nie in einem Fragment.
FULL_PAGE_MARK = 'id="global-spinner"'


@pytest.fixture
def admin_client(app, client):
    role = _ensure_role("Admin")
    u = User(username="hxadmin", email="hxadmin@test.com", role_id=role.id)
    u.set_password("secret")
    db.session.add(u)
    db.session.commit()
    client.get("/auth/logout")
    client.post("/auth/login", data={"username": "hxadmin", "password": "secret"})
    return client


def _customers(client, headers):
    r = client.get("/customers/", headers=headers)
    assert r.status_code == 200
    return r.get_data(as_text=True)


class TestHxFullPage:
    def test_plain_htmx_request_gets_fragment(self, admin_client):
        body = _customers(admin_client, {"HX-Request": "true"})
        assert FULL_PAGE_MARK not in body

    def test_boosted_navigation_gets_full_page(self, admin_client):
        body = _customers(admin_client, {"HX-Request": "true", "HX-Boosted": "true"})
        assert FULL_PAGE_MARK in body

    def test_history_restore_gets_full_page(self, admin_client):
        body = _customers(admin_client, {"HX-Request": "true",
                                         "HX-History-Restore-Request": "true"})
        assert FULL_PAGE_MARK in body
