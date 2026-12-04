"""HTTP-Tests: Die Login-Seite leert den htmx-Zurueck-Speicher.

htmx haelt die zuletzt besuchten Seiten (mit Namen, Adressen, IBANs) im
localStorage. Nach dem Abmelden zeigte „Zurueck“ sie ohne Anfrage an den
Server wieder an. Die Login-Seite raeumt den Speicher deshalb ab — im <body>,
denn nur dort laeuft das Skript auch, wenn hx-boost die Seite beim Abmelden
eintauscht (den <head> uebernimmt htmx nicht).
"""
from lxml import html

CLEAR = "localStorage.removeItem('htmx-history-cache')"


def _body_scripts(resp):
    doc = html.fromstring(resp.get_data(as_text=True))
    return " ".join(s.text_content() for s in doc.xpath("//body//script"))


class TestLoginClearsHistoryCache:
    def test_login_page_clears_cache_in_body(self, client):
        client.get("/auth/logout")
        r = client.get("/auth/login")
        assert r.status_code == 200
        assert CLEAR in _body_scripts(r)

    def test_logout_lands_on_clearing_page(self, client):
        r = client.get("/auth/logout", follow_redirects=True)
        assert r.status_code == 200
        assert "Bitte anmelden" in r.get_data(as_text=True)
        assert CLEAR in _body_scripts(r)
