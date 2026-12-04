"""HTTP-Tests: Authentifizierung, Login-Schutz, Admin-Only-Routes."""
from urllib.parse import parse_qs, urlsplit

import pytest
from lxml import html

from app.extensions import db
from app.models import User
from tests.conftest import _ensure_role


@pytest.fixture
def admin_user(app):
    admin = _ensure_role("Admin")
    u = User(username="admin", email="admin@test.com", role_id=admin.id)
    u.set_password("secret")
    db.session.add(u)
    db.session.commit()
    return u


@pytest.fixture
def normal_user(app):
    # "Normal-User" hat eine Rolle ohne Rechte (entspricht dem alten role='user')
    role = _ensure_role("NurLesen")
    u = User(username="normal", email="normal@test.com", role_id=role.id)
    u.set_password("pass")
    db.session.add(u)
    db.session.commit()
    return u


def _login(client, username, password):
    return client.post("/auth/login", data={"username": username, "password": password})


class TestLoginProtection:
    """Alle Routen außer /auth/login müssen @login_required sein."""

    def test_dashboard_requires_login(self, client):
        r = client.get("/", follow_redirects=False)
        assert r.status_code == 302
        assert "/auth/login" in r.headers["Location"]

    def test_customers_requires_login(self, client):
        r = client.get("/customers/", follow_redirects=False)
        assert r.status_code == 302

    def test_invoices_requires_login(self, client):
        r = client.get("/invoices/", follow_redirects=False)
        assert r.status_code == 302

    def test_accounting_requires_login(self, client):
        r = client.get("/accounting/bookings", follow_redirects=False)
        assert r.status_code == 302


class TestLoginPage:
    def test_login_page_accessible(self, client):
        r = client.get("/auth/login")
        assert r.status_code == 200

    def test_wrong_password_stays_on_login(self, client, admin_user):
        r = client.post("/auth/login", data={"username": "admin", "password": "falsch"})
        assert r.status_code == 200
        assert "E-Mail/Benutzername oder Passwort falsch" in r.data.decode("utf-8")

    def test_wrong_username_stays_on_login(self, client):
        r = client.post("/auth/login", data={"username": "nobody", "password": "x"})
        assert r.status_code == 200
        assert "E-Mail/Benutzername oder Passwort falsch" in r.data.decode("utf-8")

    def test_successful_login_redirects(self, client, admin_user):
        r = _login(client, "admin", "secret")
        assert r.status_code == 302
        assert "/auth/login" not in r.headers["Location"]

    def test_login_with_email(self, client, admin_user):
        r = _login(client, "admin@test.com", "secret")
        assert r.status_code == 302
        assert "/auth/login" not in r.headers["Location"]

    def test_login_with_email_case_insensitive(self, client, admin_user):
        r = _login(client, "  Admin@Test.COM ", "secret")
        assert r.status_code == 302
        assert "/auth/login" not in r.headers["Location"]

    def test_login_with_email_wrong_password(self, client, admin_user):
        r = _login(client, "admin@test.com", "falsch")
        assert r.status_code == 200

    def test_authenticated_can_access_dashboard(self, client, admin_user):
        _login(client, "admin", "secret")
        r = client.get("/")
        assert r.status_code == 200

    def test_logout_ends_session(self, client, admin_user):
        _login(client, "admin", "secret")
        client.get("/auth/logout")
        r = client.get("/", follow_redirects=False)
        assert r.status_code == 302
        assert "/auth/login" in r.headers["Location"]

    def test_login_form_posts_to_login_route(self, client):
        """Das Formular schickt an /auth/login, nie an die aktuelle Adresse.

        Nach Abmelden + „Zurueck“ laedt htmx die Login-Seite unter der alten
        Adresse nach (z. B. /customers/, die Adresse bleibt stehen). Ohne festes
        action ging die Anmeldung dorthin: 405, der Knopf blieb gesperrt.
        """
        parts = urlsplit(_login_form_action(client.get("/auth/login")))
        assert parts.path == "/auth/login"
        assert parts.query == ""

    def test_login_form_keeps_next(self, client, admin_user):
        # So kommt die Login-Seite beim Zurueck an: login_required leitet mit next um.
        action = _login_form_action(client.get("/customers/", follow_redirects=True))
        parts = urlsplit(action)
        assert parts.path == "/auth/login"
        assert parse_qs(parts.query) == {"next": ["/customers/"]}
        r = client.post(action, data={"username": "admin", "password": "secret"})
        assert r.status_code == 302
        assert urlsplit(r.headers["Location"]).path == "/customers/"


def _login_form_action(resp):
    doc = html.fromstring(resp.get_data(as_text=True))
    actions = doc.xpath("//form[.//input[@name='password']]/@action")
    assert len(actions) == 1, actions
    return actions[0]


class TestAdminRoutes:
    def test_admin_can_access_user_list(self, client, admin_user):
        _login(client, "admin", "secret")
        r = client.get("/auth/users")
        assert r.status_code == 200

    def test_normal_user_redirected_from_admin_route(self, client, normal_user):
        _login(client, "normal", "pass")
        # admin_required redirects to main.dashboard, not 403
        r = client.get("/auth/users", follow_redirects=False)
        assert r.status_code == 302
        assert "/auth/login" not in r.headers["Location"]


class TestHtmxPartials:
    def test_invoices_full_page_without_htmx(self, client, admin_user):
        _login(client, "admin", "secret")
        r = client.get("/invoices/")
        assert r.status_code == 200
        # Vollständige Seite enthält <html>
        assert b"<html" in r.data

    def test_invoices_partial_with_htmx_header(self, client, admin_user):
        _login(client, "admin", "secret")
        r = client.get("/invoices/", headers={"HX-Request": "true"})
        assert r.status_code == 200
        # Partielles HTML hat kein <html>-Wrapper
        assert b"<html" not in r.data
