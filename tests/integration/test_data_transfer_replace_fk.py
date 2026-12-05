"""Vollersatz-Import in eine Datenbank, die schon Mahngebühr-Positionen hat.

``invoice_items.dunning_notice_id`` zeigt auf eine später eingefügte Mahnung (zurückgestellter
FK). Das Leeren in umgekehrter Einfügereihenfolge löschte die Mahnungen vor den Positionen —
Postgres lehnte das mit einer FK-Verletzung ab (vom OSS-Rundlauf der SaaS gefunden). Der Test
schaltet die FK-Prüfung von SQLite ein, damit er auch hier anschlägt.
"""
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.extensions import db
from app.models import Customer, DunningNotice, Invoice, InvoiceItem
from tests.integration.test_document_transfer import do_import, export, tenant  # noqa: F401


@pytest.fixture
def fk_on(app):
    """FK-Prüfung von SQLite für die Dauer des Tests (Pragma außerhalb einer Transaktion)."""
    if db.engine.dialect.name != "sqlite":
        yield
        return
    db.session.remove()
    with db.engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    yield
    db.session.remove()
    with db.engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")


def _invoice_with_fee():
    customer = Customer(name="Mahn Kunde")
    db.session.add(customer)
    db.session.flush()
    invoice = Invoice(invoice_number="2025-00001", customer_id=customer.id, date=date(2025, 3, 1),
                      status="Versendet", total_amount=Decimal("15.00"))
    db.session.add(invoice)
    db.session.flush()
    notice = DunningNotice(invoice_id=invoice.id, level_snapshot=1, name_snapshot="1. Mahnung",
                           issued_date=date(2025, 4, 1), fee_amount=Decimal("5.00"))
    db.session.add(notice)
    db.session.flush()
    fee = InvoiceItem(invoice_id=invoice.id, description="Mahngebühr", unit_price=Decimal("5"),
                      amount=Decimal("5.00"), dunning_notice_id=notice.id)
    db.session.add(fee)
    db.session.flush()
    notice.fee_invoice_item_id = fee.id
    db.session.commit()
    return notice.id, fee.id


def test_replace_import_over_existing_dunning_fees(app, tenant, fk_on):
    notice_id, fee_id = _invoice_with_fee()
    data = export(mahnwesen=True)

    do_import(data, tenant, mode="replace")    # Ziel hat dieselben Zeilen schon

    fee = db.session.get(InvoiceItem, fee_id)
    notice = db.session.get(DunningNotice, notice_id)
    assert fee.dunning_notice_id == notice_id
    assert notice.fee_invoice_item_id == fee_id


def test_fk_check_is_active(app, fk_on):
    """Gegenprobe: ohne gültiges Ziel lehnt die Datenbank ab (sonst prüfte der Test nichts)."""
    if db.engine.dialect.name != "sqlite":
        pytest.skip("nur SQLite braucht das Pragma")
    with pytest.raises(Exception):
        db.session.execute(text("INSERT INTO invoice_items (invoice_id, description, unit_price, amount) "
                                "VALUES (999999, 'x', 1, 1)"))
        db.session.flush()
    db.session.rollback()
