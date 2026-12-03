"""Briefe der Schriftführung (Einladung, Protokoll) und das Rundschreiben:
Vorlage je Design, Erweiterungspunkt ``app.letter_hooks``, Anschrift zeilenweise,
Datum, Platzhalter ``{anrede}``/``{name}``, Protokoll-Darstellung (Beschluss-
fähigkeit in einem Satz, Anwesenheit gruppiert, TOP-Bezug, vertagt ohne Stimmen)
und die Word-Einladung im Rechnungsdesign.

Lokal ohne WeasyPrint liefern die Routen HTML — die Prüfungen laufen daher gegen
das gerenderte HTML bzw. gegen ``render_template``-Aufrufe.
"""
import io
from datetime import date, time

import pytest

from app import letter_hooks
from app.circulars import documents as circ_docs
from app.extensions import db
from app.invoices.design import INVOICE_DESIGNS
from app.models import (
    AppSetting, Circular, Customer, Meeting, MeetingAgendaItem, MeetingAttendance,
    MeetingProtocol, MeetingResolution, User,
)
from app.schriftfuehrung import documents
from tests.conftest import _ensure_role


@pytest.fixture
def admin(app):
    role = _ensure_role("Admin")
    u = User(username="admin", email="admin@test.test", role_id=role.id)
    u.set_password("secret")
    db.session.add(u)
    db.session.commit()
    return u


@pytest.fixture(autouse=True)
def _clean_hooks():
    yield
    letter_hooks.reset_letter_context_providers()
    for key in [k for k in INVOICE_DESIGNS if k.startswith("test_")]:
        del INVOICE_DESIGNS[key]


def _login(client):
    client.get("/auth/logout")
    return client.post("/auth/login", data={"username": "admin", "password": "secret"})


def _customer(**kw):
    defaults = dict(name="Huber Maria", first_name="Maria", last_name="Huber",
                    salutation="Frau", strasse="Am Mühlbach", hausnummer="7",
                    plz="4232", ort="Hagenberg")
    defaults.update(kw)
    c = Customer(**defaults)
    db.session.add(c)
    db.session.commit()
    return c


def _meeting(**kw):
    defaults = dict(meeting_type=Meeting.TYPE_ASSEMBLY, title="Hauptversammlung 2026",
                    status=Meeting.STATUS_PLANNING, meeting_date=date(2026, 3, 20),
                    start_time=time(19, 0), end_time=time(21, 30), location="Gasthaus Linde",
                    intro_text="<p>{anrede},</p><p>wir laden ein.</p>",
                    closing_text="<p>Grüße an {name}</p>")
    defaults.update(kw)
    m = Meeting(**defaults)
    db.session.add(m)
    db.session.flush()
    db.session.add_all([
        MeetingAgendaItem(meeting_id=m.id, position=1, title="Begrüßung"),
        MeetingAgendaItem(meeting_id=m.id, position=2, title="Wasserpreis", requires_vote=True),
    ])
    db.session.commit()
    return m


def _capture_template(monkeypatch, module):
    calls = []

    def fake(name, **ctx):
        calls.append((name, ctx))
        return "<html></html>"

    monkeypatch.setattr(module, "render_template", fake)
    return calls


# ── Platzhalter ──────────────────────────────────────────────────────────────

class TestPersonalize:
    def test_replaces_and_escapes(self, app):
        c = Customer(name="X", first_name="<b>Eva</b>", last_name="Muster", salutation="Frau")
        out = documents.personalize("<p>{anrede}, {name}</p>", c)
        assert "Sehr geehrte Frau Muster" in out
        assert "&lt;b&gt;Eva&lt;/b&gt; Muster" in out
        assert "<b>Eva" not in out

    def test_without_customer_uses_collective_salutation(self, app):
        assert documents.personalize("{anrede}", None) == "Sehr geehrte Damen und Herren"

    def test_empty(self, app):
        assert documents.personalize(None, None) == ""


# ── Einladung ────────────────────────────────────────────────────────────────

class TestInvitation:
    def test_address_lines_date_and_placeholders(self, app):
        c = _customer()
        m = _meeting()
        with app.test_request_context("/"):
            html = documents.render_invitation_html(m, c, m.agenda_items,
                                                    letter_date=date(2026, 3, 2))
        assert "Am Mühlbach 7<br>" in html
        assert "4232 Hagenberg<br>" in html
        assert "Am Mühlbach 7, 4232" not in html          # nie eine Zeile mit Kommas
        assert "2. März 2026" in html
        assert "Sehr geehrte Frau Huber," in html
        assert "Grüße an Maria Huber" in html
        assert "{anrede}" not in html

    def test_wordmark_instead_of_name(self, app):
        AppSetting.set("wg.logo_text", "WG Hagenberg")
        AppSetting.set("wg.logo_subtitle", "Wassergenossenschaft")
        db.session.commit()
        c = _customer()
        m = _meeting()
        with app.test_request_context("/"):
            html = documents.render_invitation_html(m, c, m.agenda_items)
        assert "bw-name" in html and "WG Hagenberg" in html
        assert "Wassergenossenschaft" in html

    def test_design_template_key(self, app, monkeypatch):
        INVOICE_DESIGNS["test_letters"] = {**INVOICE_DESIGNS["classic"],
                                           "invitation_template": "test/invitation.html"}
        AppSetting.set("invoice.design", "test_letters")
        db.session.commit()
        calls = _capture_template(monkeypatch, documents)
        c = _customer()
        m = _meeting()
        with app.test_request_context("/"):
            documents.render_invitation_html(m, c, m.agenda_items)
        assert calls[0][0] == "test/invitation.html"

    def test_default_template_without_key(self, app, monkeypatch):
        calls = _capture_template(monkeypatch, documents)
        c = _customer()
        m = _meeting()
        with app.test_request_context("/"):
            documents.render_invitation_html(m, c, m.agenda_items)
        assert calls[0][0] == documents.INVITATION_TEMPLATE

    def test_letter_hook_gets_kind_customer_and_for_email(self, app, monkeypatch):
        seen = []

        def provider(kind, customer, *, for_email):
            seen.append((kind, customer, for_email))
            return {"extra_value": "aus dem Hook"}

        letter_hooks.register_letter_context_provider(provider)
        calls = _capture_template(monkeypatch, documents)
        c = _customer()
        m = _meeting()
        with app.test_request_context("/"):
            documents.render_invitation_html(m, c, m.agenda_items, for_email=True)
        assert seen == [("invitation", c, True)]
        assert calls[0][1]["extra_value"] == "aus dem Hook"

    def test_failing_hook_does_not_break_the_letter(self, app):
        def broken(kind, customer, *, for_email):
            raise RuntimeError("kaputt")

        letter_hooks.register_letter_context_provider(broken)
        c = _customer()
        m = _meeting()
        with app.test_request_context("/"):
            html = documents.render_invitation_html(m, c, m.agenda_items)
        assert "Einladung zur Hauptversammlung" in html

    def test_preview_route_uses_sample_salutation(self, client, admin):
        _login(client)
        m = _meeting()
        r = client.get(f"/schriftfuehrung/meetings/{m.id}/invitation-preview")
        assert r.status_code == 200
        body = r.get_data(as_text=True)
        assert "Sehr geehrte Frau Muster," in body       # Musterkontakt mit Anrede

    def test_new_meeting_defaults_are_invitation_texts(self, client, admin):
        _login(client)
        r = client.get("/schriftfuehrung/assemblies")
        body = r.get_data(as_text=True)
        assert "{anrede}" in body
        assert "eröffnet die ordentliche Hauptversammlung" not in body


class TestInvitationDocx:
    def test_docx_has_address_lines_date_and_design_font(self, app):
        from docx import Document as DocxDocument

        c = _customer()
        m = _meeting()
        with app.test_request_context("/"):
            data = documents.build_invitation_docx(m, c, m.agenda_items, "Hauptversammlung",
                                                   letter_date=date(2026, 3, 2))
        doc = DocxDocument(io.BytesIO(data))
        text = "\n".join(p.text for p in doc.paragraphs)
        assert "Maria Huber\nAm Mühlbach 7\n4232 Hagenberg" in text
        assert "2. März 2026" in text
        assert "Sehr geehrte Frau Huber," in text
        assert doc.styles["Normal"].font.name == INVOICE_DESIGNS["classic"]["docx_font"]


# ── Protokoll ────────────────────────────────────────────────────────────────

def _protocol_setup(reconvened=False):
    m = _meeting(status=Meeting.STATUS_HELD)
    people = [_customer(name=f"Mitglied {i}", first_name=None, last_name=None, salutation=None)
              for i in range(4)]
    for p, st in zip(people, ("present", "present", "excused", "absent")):
        db.session.add(MeetingAttendance(meeting_id=m.id, customer_id=p.id, status=st, is_member=True))
    vote_item = m.agenda_items[1]
    db.session.add_all([
        MeetingResolution(meeting_id=m.id, agenda_item_id=vote_item.id, title="Wasserpreis 1,85 €",
                          status=MeetingResolution.STATUS_ACCEPTED, votes_for=2),
        MeetingResolution(meeting_id=m.id, title="Grundstück Nord",
                          status=MeetingResolution.STATUS_POSTPONED),
    ])
    proto = MeetingProtocol(meeting_id=m.id, content_html="<p>Verlauf.</p>",
                            reconvened=reconvened, reconvene_wait_minutes=30 if reconvened else None)
    db.session.add(proto)
    db.session.commit()
    return m, proto


def _render_protocol(meeting, proto):
    from app.schriftfuehrung import services
    present, total, is_quorate = services.compute_quorum(meeting)
    return documents.render_protocol_html(
        meeting, proto, sorted(meeting.attendances, key=lambda a: a.customer.name),
        sorted(meeting.resolutions, key=lambda r: r.id),
        dict(present=present, total=total, is_quorate=is_quorate))


class TestProtocol:
    def test_renders_outside_the_blueprint(self, app):
        """Labels kommen explizit — kein Context-Processor des Blueprints nötig."""
        m, proto = _protocol_setup()
        with app.test_request_context("/"):
            html = _render_protocol(m, proto)
        assert "Protokoll — Hauptversammlung" in html
        assert "Angenommen" in html and "Vertagt" in html

    def test_groups_attendance_and_marks_resolutions(self, app):
        m, proto = _protocol_setup()
        with app.test_request_context("/"):
            html = _render_protocol(m, proto)
        assert "Anwesend (2)" in html and "Mitglied 0, Mitglied 1" in html
        assert "Entschuldigt (1)" in html and "Abwesend (1)" in html
        assert "zu TOP 2" in html
        # vertagt: keine Stimmen „0 / 0 / 0“, sondern Striche
        postponed_row = html.split("Grundstück Nord")[1].split("</tr>")[0]
        assert postponed_row.count("—") == 3

    def test_footer_identifies_every_page(self, app):
        m, proto = _protocol_setup()
        with app.test_request_context("/"):
            html = _render_protocol(m, proto)
        assert 'class="page-foot">Protokoll · Hauptversammlung 2026 · 20.03.2026' in html

    def test_quorum_in_one_sentence(self, app):
        m, proto = _protocol_setup(reconvened=True)
        with app.test_request_context("/"):
            html = _render_protocol(m, proto)
        assert "nach einer Wartefrist von 30 Minuten erneut eröffnet" in html
        assert html.count("beschlussfähig") == 2   # „nicht beschlussfähig; … damit … beschlussfähig“

    def test_design_template_key(self, app, monkeypatch):
        INVOICE_DESIGNS["test_letters"] = {**INVOICE_DESIGNS["classic"],
                                           "protocol_template": "test/protocol.html"}
        AppSetting.set("invoice.design", "test_letters")
        db.session.commit()
        calls = _capture_template(monkeypatch, documents)
        m, proto = _protocol_setup()
        with app.test_request_context("/"):
            _render_protocol(m, proto)
        assert calls[0][0] == "test/protocol.html"
        assert calls[0][1]["sf_resolution_status_labels"]


# ── Rundschreiben ────────────────────────────────────────────────────────────

class TestCircularLetter:
    def _circular(self):
        circ = Circular(kind=Circular.KIND_GENERAL, subject="Spülung", body="{anrede},\nText")
        db.session.add(circ)
        db.session.commit()
        return circ

    def test_date_and_salutation(self, app):
        c = _customer()
        with app.test_request_context("/"):
            html = circ_docs.render_letter_html(self._circular(), c, letter_date=date(2026, 4, 1))
        assert "1. April 2026" in html
        assert "Sehr geehrte Frau Huber," in html

    def test_design_template_key_and_hook(self, app, monkeypatch):
        INVOICE_DESIGNS["test_letters"] = {**INVOICE_DESIGNS["classic"],
                                           "circular_template": "test/letter.html"}
        AppSetting.set("invoice.design", "test_letters")
        db.session.commit()
        seen = []
        letter_hooks.register_letter_context_provider(
            lambda kind, customer, *, for_email: seen.append((kind, for_email)) or None)
        calls = _capture_template(monkeypatch, circ_docs)
        with app.test_request_context("/"):
            circ_docs.render_letter_html(self._circular(), _customer())
        assert calls[0][0] == "test/letter.html"
        assert seen == [("circular", False)]
