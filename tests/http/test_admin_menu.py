"""HTTP-Tests: Menügruppe „Verwaltung“ und die Reiter ihrer Seiten.

Die Gruppe ist mit Zwischenüberschriften gegliedert (kein „weitere“ mehr);
Rollen & Rechte und Export/Import sind Reiter ihrer Hauptseite, der Menüpunkt
bleibt auf allen Reitern aktiv.
"""
import pytest
from lxml import html

from app.extensions import db
from app.models import User
from tests.conftest import _ensure_role


@pytest.fixture
def admin_client(app, client):
    role = _ensure_role("Admin")
    u = User(username="menuadmin", email="menuadmin@test.com", role_id=role.id)
    u.set_password("secret")
    db.session.add(u)
    db.session.commit()
    client.get("/auth/logout")
    client.post("/auth/login", data={"username": "menuadmin", "password": "secret"})
    return client


def _page(client, url):
    r = client.get(url)
    assert r.status_code == 200, url
    return html.fromstring(r.get_data(as_text=True))


def _admin_group(doc):
    (group,) = doc.xpath('//div[@id="navbar-verwaltung"]')
    return group


def _text(el):
    return " ".join(el.text_content().split())


class TestAdminGroup:
    def test_sections_and_items_without_more_toggle(self, admin_client):
        group = _admin_group(_page(admin_client, "/"))
        sections = [_text(s) for s in group.xpath('.//li[contains(@class,"wk-nav-section")]')]
        assert sections == ["Einrichtung", "Daten"]
        links = [_text(a) for a in group.xpath(".//a[contains(@class,'nav-link')]")]
        assert links == ["Einstellungen", "Benutzer & Rollen", "Datensicherung"]
        assert not group.xpath('.//*[contains(@class,"wk-more-toggle")]')
        assert "weitere" not in _text(group)

    @pytest.mark.parametrize("url, label", [
        ("/auth/users", "Benutzer & Rollen"),
        ("/auth/roles", "Benutzer & Rollen"),
        ("/auth/roles/new", "Benutzer & Rollen"),
        ("/data-transfer/", "Datensicherung"),
        ("/data-transfer/export", "Datensicherung"),
        ("/einstellungen/", "Einstellungen"),
    ])
    def test_active_entry(self, admin_client, url, label):
        doc = _page(admin_client, url)
        group = _admin_group(doc)
        assert "show" in group.get("class")
        active = [_text(a) for a in group.xpath(".//a[contains(concat(' ', @class, ' '), ' active ')]")]
        assert active == [label]

    def test_personal_pages_do_not_open_group(self, admin_client):
        """Passwort/2FA sind persönliche Seiten aus dem Benutzermenü."""
        group = _admin_group(_page(admin_client, "/auth/security"))
        assert "show" not in group.get("class")

    def test_user_menu_points_to_users_and_roles(self, admin_client):
        doc = _page(admin_client, "/")
        items = [_text(a) for a in doc.xpath('//header//a[contains(@class,"dropdown-item")]')]
        assert "Benutzer & Rollen" in items


class TestTabs:
    @pytest.mark.parametrize("url, active", [
        ("/auth/users", "Benutzer"),
        ("/auth/roles", "Rollen & Rechte"),
    ])
    def test_users_roles_tabs(self, admin_client, url, active):
        doc = _page(admin_client, url)
        tabs = doc.xpath('//ul[contains(@class,"nav-tabs")]//a')
        assert [_text(a) for a in tabs] == ["Benutzer", "Rollen & Rechte"]
        current = [_text(a) for a in tabs if " active" in " " + a.get("class")]
        assert current == [active]
        assert _text(doc.xpath('//h2[contains(@class,"page-title")]')[0]) == "Benutzer & Rollen"

    def test_data_page_without_extension_has_no_tab_bar(self, admin_client):
        """Selbst gehostet gibt es nur Export/Import — eine Reiterleiste mit
        einem einzigen Reiter wäre nur Rauschen."""
        doc = _page(admin_client, "/data-transfer/")
        assert _text(doc.xpath('//h2[contains(@class,"page-title")]')[0]) == "Datensicherung"
        assert not doc.xpath('//ul[contains(@class,"nav-tabs")]')
