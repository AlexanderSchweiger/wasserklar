"""Jahresabschluss — Korrekturen aus der Hauptlinie (JAHRESABSCHLUSS_PLAN.md, Phase 0).

* Der Abschluss verbucht die offenen Buchungen des Jahres (laut Hilfe-Seite schon immer so
  beschrieben, im Code fehlte es) — nur die des Jahres, alles in einer Transaktion.
* Reihenfolge: ein laufendes Jahr und ein Jahr mit offenem Vorjahr lassen sich nicht
  abschließen; ein Jahr mit abgeschlossenem Folgejahr nicht wieder öffnen. Der Endstand je
  Geldkonto baut auf dem Vorjahr auf.
* Recht: in dieser Version bleibt Abschließen/Wiederöffnen beim Stammdaten-Recht der Seite
  (die Hauptlinie hat es auf Buchhaltung umgestellt).
* Kontenentwicklung (Seite, Excel, Bestätigung) aus einer Quelle: je Zeile
  Stand 1.1. + Einnahmen + Ausgaben + Umbuchungen = Stand 31.12.
"""
import io
from datetime import date
from decimal import Decimal

import openpyxl
import pytest

from app.accounting import services as acc_svc
from app.auth.permissions import PERM_AUSWERTUNGEN, PERM_BUCHHALTUNG, PERM_STAMMDATEN
from app.extensions import db
from app.models import (Account, Booking, FiscalYear, RealAccount, RealAccountYearBalance,
                        Transfer, User)
from tests.conftest import _ensure_role

TODAY = date.today()
Y1 = TODAY.year - 2          # beide Jahre sind vorbei
Y2 = TODAY.year - 1


def _fy(year, closed=False):
    fy = FiscalYear(year=year, start_date=date(year, 1, 1), end_date=date(year, 12, 31),
                    closed=closed)
    db.session.add(fy)
    db.session.commit()
    return fy


def _login(client, perms=None):
    """Admin (perms=None) oder ein Nutzer mit genau ``perms``."""
    name = "Admin" if perms is None else "Rolle-" + "-".join(sorted(perms))
    role = _ensure_role(name, perms or ())
    db.session.commit()
    u = User(username="u", email="u@test.at", role_id=role.id)
    u.set_password("secret")
    db.session.add(u)
    db.session.commit()
    client.get("/auth/logout")
    client.post("/auth/login", data={"username": "u", "password": "secret"})
    return u


@pytest.fixture
def books(app):
    """Giro + Kassa, Eröffnungsbestand Kassa 800 €."""
    acc = Account(name="Wasserzins", code="WAS")
    giro = RealAccount(name="Giro", opening_balance=Decimal("1000"))
    kassa = RealAccount(name="Kassa", opening_balance=Decimal("800"), account_type="cash")
    db.session.add_all([acc, giro, kassa])
    db.session.commit()
    return dict(acc=acc, giro=giro, kassa=kassa)


def _booking(books, d, amount, ra="giro", status=Booking.STATUS_OFFEN):
    b = Booking(date=d, account_id=books["acc"].id, amount=Decimal(amount),
                description="Test", status=status, real_account_id=books[ra].id)
    db.session.add(b)
    db.session.commit()
    return b


def _status(booking_id):
    db.session.expire_all()
    return db.session.get(Booking, booking_id).status


# ---------------------------------------------------------------------------
# Abschluss verbucht
# ---------------------------------------------------------------------------

class TestClosePostsOpenBookings:
    def test_open_bookings_of_the_year_are_posted(self, client, books):
        _fy(Y1, closed=True)
        fy = _fy(Y2)
        _login(client)
        in_year = _booking(books, date(Y2, 12, 30), "50")
        next_year = _booking(books, date(Y2 + 1, 1, 2), "20")

        page = client.get(f"/accounting/fiscal-years/{Y2}/close")
        assert page.status_code == 200
        assert "1 offene Buchung" in page.get_data(as_text=True)

        resp = client.post(f"/accounting/fiscal-years/{Y2}/close", follow_redirects=True)
        assert "1 offene Buchung wurde verbucht" in resp.get_data(as_text=True)
        assert _status(in_year.id) == Booking.STATUS_VERBUCHT
        assert _status(next_year.id) == Booking.STATUS_OFFEN   # Folgejahr bleibt offen
        db.session.expire_all()
        assert db.session.get(FiscalYear, Y2).closed is True
        snap = RealAccountYearBalance.query.filter_by(
            real_account_id=books["giro"].id, year=Y2).one()
        assert Decimal(snap.closing_balance) == Decimal("1050")
        assert fy.year == Y2

    def test_service_does_not_commit(self, app, books):
        fy = _fy(Y2)
        b = _booking(books, date(Y2, 6, 1), "10")
        posted = acc_svc.close_fiscal_year(fy, user_id=None)
        assert posted == 1
        db.session.rollback()                                   # alles oder nichts
        assert _status(b.id) == Booking.STATUS_OFFEN
        assert db.session.get(FiscalYear, Y2).closed is False


# ---------------------------------------------------------------------------
# Reihenfolge
# ---------------------------------------------------------------------------

class TestOrder:
    def test_running_year_cannot_be_closed(self, client, books):
        fy = _fy(TODAY.year)
        _login(client)
        assert "läuft noch" in acc_svc.fiscal_year_close_blocker(fy)

        resp = client.post(f"/accounting/fiscal-years/{TODAY.year}/close", follow_redirects=True)
        assert "läuft noch" in resp.get_data(as_text=True)
        db.session.expire_all()
        assert db.session.get(FiscalYear, TODAY.year).closed is False

        listing = client.get("/accounting/fiscal-years").get_data(as_text=True)
        assert f'id="fy-close-blocked-{TODAY.year}"' in listing
        assert f'id="fy-close-{TODAY.year}"' not in listing

    def test_older_open_year_blocks(self, client, books):
        _fy(Y1)
        _fy(Y2)
        _login(client)
        resp = client.post(f"/accounting/fiscal-years/{Y2}/close", follow_redirects=True)
        assert f"Zuerst das Buchungsjahr {Y1} abschließen" in resp.get_data(as_text=True)
        db.session.expire_all()
        assert db.session.get(FiscalYear, Y2).closed is False
        # das ältere Jahr geht
        listing = client.get("/accounting/fiscal-years").get_data(as_text=True)
        assert f'id="fy-close-{Y1}"' in listing
        assert f'id="fy-close-blocked-{Y2}"' in listing

    def test_reopen_blocked_while_newer_year_closed(self, client, books):
        _fy(Y1, closed=True)
        _fy(Y2, closed=True)
        _login(client)
        resp = client.post(f"/accounting/fiscal-years/{Y1}/reopen", data={"reason": "Fehler"},
                           follow_redirects=True)
        assert f"Zuerst das Buchungsjahr {Y2} wieder öffnen" in resp.get_data(as_text=True)
        db.session.expire_all()
        assert db.session.get(FiscalYear, Y1).closed is True

        listing = client.get("/accounting/fiscal-years").get_data(as_text=True)
        assert f'id="fy-reopen-blocked-{Y1}"' in listing
        assert f'id="fy-reopen-{Y2}"' in listing

        client.post(f"/accounting/fiscal-years/{Y2}/reopen", data={"reason": "Korrektur"})
        db.session.expire_all()
        assert db.session.get(FiscalYear, Y2).closed is False


# ---------------------------------------------------------------------------
# Recht
# ---------------------------------------------------------------------------

class TestPermission:
    def test_master_data_closes(self, client, books):
        _fy(Y2)
        _login(client, perms=[PERM_STAMMDATEN])
        html = client.get("/accounting/fiscal-years").get_data(as_text=True)
        assert "Neues Buchungsjahr" in html
        assert f'id="fy-close-{Y2}"' in html

        client.post(f"/accounting/fiscal-years/{Y2}/close")
        db.session.expire_all()
        assert db.session.get(FiscalYear, Y2).closed is True

    def test_accounting_only_cannot_close(self, client, books):
        _fy(Y2)
        _login(client, perms=[PERM_BUCHHALTUNG, PERM_AUSWERTUNGEN])
        assert client.get("/accounting/fiscal-years").status_code == 302

        resp = client.post(f"/accounting/fiscal-years/{Y2}/close")
        assert resp.status_code == 302
        db.session.expire_all()
        assert db.session.get(FiscalYear, Y2).closed is False


# ---------------------------------------------------------------------------
# Kontenentwicklung aus einer Quelle
# ---------------------------------------------------------------------------

@pytest.fixture
def year_with_transfer(books):
    """Kassa 1.1. 800 €, Bareinnahme +200 €, Bareinzahlung 500 € auf die Bank."""
    _fy(Y2)
    _booking(books, date(Y2, 3, 1), "200", ra="kassa")
    _booking(books, date(Y2, 3, 2), "-30", ra="giro")
    db.session.add(Transfer(date=date(Y2, 3, 5), amount=Decimal("500"), description="Einzahlung",
                            from_real_account_id=books["kassa"].id,
                            to_real_account_id=books["giro"].id))
    db.session.commit()
    return books


class TestAccountDevelopment:
    def test_each_row_adds_up(self, app, year_with_transfer):
        rows = {r["ra"].name: r for r in acc_svc.fiscal_year_close_summary(Y2)}
        kassa, giro = rows["Kassa"], rows["Giro"]
        assert (kassa["jan1"], kassa["einnahmen"], kassa["transfers_netto"], kassa["dec31"]) == (
            Decimal("800"), Decimal("200"), Decimal("-500"), Decimal("500"))
        assert giro["dec31"] == Decimal("1470")
        for r in rows.values():
            assert r["jan1"] + r["einnahmen"] + r["ausgaben"] + r["transfers_netto"] == r["dec31"]

    def test_report_page_shows_transfers(self, client, year_with_transfer):
        _login(client)
        html = client.get(f"/accounting/report?year={Y2}").get_data(as_text=True)
        table = html.split('id="report-account-development"', 1)[1].split("</table>", 1)[0]
        assert "Umbuchungen" in table
        assert "Bewegung" not in table
        assert "-500,00" in table and "+500,00" in table

    def test_excel_accounts_sheet_adds_up(self, client, year_with_transfer):
        _login(client)
        resp = client.get(f"/accounting/report/export/excel?year={Y2}")
        assert resp.status_code == 200
        ws = openpyxl.load_workbook(io.BytesIO(resp.data))["Konten"]
        header = [c.value for c in ws[1]]
        assert header == ["Konto", "IBAN", f"Stand 1.1.{Y2}", "Einnahmen", "Ausgaben",
                          "Umbuchungen", f"Stand 31.12.{Y2}"]
        values = {row[0]: row[2:7] for row in ws.iter_rows(min_row=2, values_only=True)
                  if row[0]}
        assert values["Kassa"] == (800, 200, 0, -500, 500)
        for name in ("Kassa", "Giro"):
            jan1, inc, exp, tr, dec31 = values[name]
            assert round(jan1 + inc + exp + tr, 2) == dec31
        assert values["Gesamt"][3] == 0                         # Umbuchungen heben sich auf
