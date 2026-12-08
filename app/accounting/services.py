"""
Zentraler Buchhaltungs-Service.

Sämtliche Berechnungen rund um Konten, Kontostände, Jahresabschluss und
Umsatzsteuer-Voranmeldung sind hier gebündelt. Routen sollen ausschließlich
auf diese Funktionen zugreifen, um Doppelimplementierungen und divergierende
Storno-Behandlung zu vermeiden.

Storno-Regel (Generalumkehr)
----------------------------
Eine Stornierung erzeugt zwei Buchungen, die zusammen Null ergeben:

* die Originalbuchung mit ``status = "Storniert"`` — Datum und Betrag bleiben
* die Stornogegenbuchung mit ``storno_of_id = original.id``: Betrag negiert,
  Status "Verbucht", **Datum = Storno-Datum** (heute), alle übrigen Felder
  (Konto, Bank/Kasse, Projekt, Kontakt, Steuersatz …) wie das Original

**Auswertungen zählen beide Hälften** (:func:`ledger_filter`): jeder Zeitraum
bleibt so, wie er war — das Original im Zeitraum seines Datums, die Umkehr im
Zeitraum des Stornos. Über beide Zeiträume zusammen ergibt das Paar Null.
Damit ändert ein Storno nie eine schon gemeldete USt-Voranmeldung oder ein
abgeschlossenes Buchungsjahr; eine Buchung aus einem abgeschlossenen Jahr
lässt sich im offenen Jahr stornieren.

Die **Richtung** (Einnahme/Ausgabe) einer Gegenbuchung ist die ihres
Originals — eine stornierte Einnahme mindert die Einnahmen, sie ist keine
Ausgabe (:func:`income_side_clause`, :func:`is_income_side`); ihre Steuer
zählt negativ (:func:`signed_booking_tax`).

:func:`storno_filter` (beide Hälften weg) bleibt für die Frage „welche
Buchungen sind noch wirksam?“ — Bezahlt-Status, Belege, Bearbeitbarkeit —,
nicht für Summen über einen Zeitraum.
"""

from collections import OrderedDict
from datetime import date
from decimal import Decimal
import calendar

from sqlalchemy import extract, func

from app.extensions import db
from app.models import (
    Booking, Transfer, RealAccount, RealAccountYearBalance, FiscalYear,
    BookingGroup,
)


# ---------------------------------------------------------------------------
# Storno-Filter
# ---------------------------------------------------------------------------

def storno_filter():
    """SQLAlchemy-Filterausdruck, der beide Hälften eines Storno-Paares ausschließt."""
    return db.and_(
        Booking.status != Booking.STATUS_STORNIERT,
        Booking.storno_of_id.is_(None),
    )


def apply_storno_filter(query):
    """Wendet den Storno-Filter auf eine Booking-Query an."""
    return query.filter(storno_filter())


def is_effective_booking(booking):
    """True, wenn die Buchung noch wirksam ist (weder storniert noch Gegenbuchung)."""
    if booking is None:
        return False
    if booking.status == Booking.STATUS_STORNIERT:
        return False
    if booking.storno_of_id is not None:
        return False
    return True


# ---------------------------------------------------------------------------
# Hauptbuch-Sicht (Auswertungen über Zeiträume)
# ---------------------------------------------------------------------------

def ledger_filter():
    """Filter für Summen über einen Zeitraum: Original **und** Gegenbuchung zählen.

    Ausgeschlossen ist nur ein Original ohne Gegenbuchung (Altbestand, der vor
    der Generalumkehr ohne Partner auf „Storniert“ gesetzt wurde) — es zählte
    nie und darf nicht plötzlich wieder auftauchen.
    """
    return db.or_(
        Booking.status != Booking.STATUS_STORNIERT,
        Booking.storno_buchung.has(),
    )


def apply_ledger_filter(query):
    return query.filter(ledger_filter())


def counts_in_ledger(booking):
    """Python-Gegenstück zu :func:`ledger_filter`."""
    if booking is None:
        return False
    return booking.status != Booking.STATUS_STORNIERT or booking.storno_buchung is not None


def income_side_clause():
    """Einnahme-Seite: positive Buchungen und Gegenbuchungen stornierter Einnahmen."""
    return db.or_(
        db.and_(Booking.storno_of_id.is_(None), Booking.amount > 0),
        db.and_(Booking.storno_of_id.isnot(None), Booking.amount < 0),
    )


def expense_side_clause():
    """Ausgabe-Seite: negative Buchungen und Gegenbuchungen stornierter Ausgaben."""
    return db.or_(
        db.and_(Booking.storno_of_id.is_(None), Booking.amount < 0),
        db.and_(Booking.storno_of_id.isnot(None), Booking.amount > 0),
    )


def is_income_side(booking):
    """True für Einnahmen — bei einer Gegenbuchung nach der Richtung des Originals."""
    amount = booking.amount or 0
    return amount < 0 if booking.storno_of_id is not None else amount > 0


def signed_booking_tax(booking):
    """USt-Anteil mit Vorzeichen: positiv, bei einer Gegenbuchung negativ (mindert die Steuer)."""
    tax = booking_tax(booking)
    return -tax if booking.storno_of_id is not None else tax


# ---------------------------------------------------------------------------
# Allgemeine Helfer
# ---------------------------------------------------------------------------

def auto_post_bookings(today=None):
    """Nächtlicher Lauf (``mark-posted``): verbucht die offenen Buchungen laut Einstellung des
    Mandanten (``app/accounting/posting.py`` — je Voranmeldungszeitraum, täglich oder gar nicht).
    Liefert die Anzahl; committet."""
    from app.accounting import posting

    until = posting.current_cutoff(today)
    if until is None:
        return 0
    count = open_bookings_query(until).update({"status": Booking.STATUS_VERBUCHT},
                                              synchronize_session=False)
    db.session.commit()
    return count


def open_bookings_query(until=None):
    """Offene Buchungen bis einschließlich ``until`` (Standard: heute)."""
    return Booking.query.filter(Booking.status == Booking.STATUS_OFFEN,
                                Booking.date <= (until or date.today()))


def post_open_bookings(until=None):
    """Verbucht alle offenen Buchungen bis einschließlich ``until`` (Standard: heute) **sofort** —
    „Zeitraum abschließen“ der USt-Voranmeldung. Danach sind Datum, Betrag, Belegnummer und
    Steuersatz gesperrt, Löschen geht nur noch per Storno. Liefert die Anzahl; committet."""
    count = open_bookings_query(until).update({"status": Booking.STATUS_VERBUCHT},
                                              synchronize_session=False)
    db.session.commit()
    return count


def post_bookings(booking_ids):
    """Verbucht die offenen unter ``booking_ids`` (Übergabe an die Steuerberatung: was übergeben
    ist, ist festgeschrieben). Liefert die Anzahl; committet **nicht**."""
    ids = [i for i in (booking_ids or []) if i is not None]
    if not ids:
        return 0
    count = 0
    for start in range(0, len(ids), 500):       # IN-Listen klein halten (SQLite-Grenze)
        count += (Booking.query
                  .filter(Booking.id.in_(ids[start:start + 500]),
                          Booking.status == Booking.STATUS_OFFEN)
                  .update({"status": Booking.STATUS_VERBUCHT}, synchronize_session=False))
    return count


# ---------------------------------------------------------------------------
# Steuersatz nach dem Verbuchen
# ---------------------------------------------------------------------------
# Der Steuersatz ändert nur die Aufteilung des Bruttobetrags in Netto + Steuer, nie den Betrag,
# das Datum oder das Bankkonto. Deshalb darf er an einer verbuchten Buchung noch korrigiert werden —
# aber nur protokolliert (``BookingChange``: alter Wert bleibt feststellbar) und nur, wo der Satz
# nicht aus einer anderen Quelle kommt (Rechnung, Sammelbuchung, Storno-Paar, Übergabe).

def tax_change_blocker(booking):
    """Grund (deutsch), warum der Steuersatz von ``booking`` nicht geändert werden darf, sonst None.

    Gilt für offene wie verbuchte Buchungen gleichermaßen; die Sperre für Datum, Betrag und
    Belegnummer verbuchter Buchungen bleibt davon unberührt.
    """
    from app.accounting import handover as handover_svc     # lokal: handover importiert services

    if booking.group_id is not None:
        return "Der Steuersatz einer Sammelbuchung wird in der Sammelbuchung geändert."
    if booking.status == Booking.STATUS_STORNIERT:
        return "Stornierte Buchungen können nicht geändert werden."
    if booking.storno_of_id is not None:
        return "Der Steuersatz einer Storno-Gegenbuchung folgt dem Original."
    if booking.invoice_id is not None:
        return "Der Steuersatz kommt aus der Rechnung — bitte die Rechnung bzw. ihre Positionen prüfen."
    fy = locked_fiscal_year(booking.date)
    if fy is not None:
        return f"Das Buchungsjahr {fy.year} ist abgeschlossen."
    handover = handover_svc.active_handover_for(booking)
    if handover is not None:
        return handover_svc.lock_message(handover)
    return None


def _tax_value(rate):
    """Speicherform eines Steuersatzes an der Buchung: 0/None → None (= keine Steuer)."""
    if rate is None:
        return None
    rate = Decimal(str(rate))
    return rate if rate > 0 else None


def _tax_text(rate):
    return None if rate is None else format(Decimal(str(rate)).normalize(), "f")


def set_booking_tax_rate(booking, new_rate, user_id):
    """Setzt den Steuersatz von ``booking`` (offen oder verbucht).

    Bei einer verbuchten Buchung entsteht ein ``BookingChange`` mit altem und neuem Wert. Der Aufrufer
    prüft vorher :func:`tax_change_blocker`; der Satz muss ein bekannter sein (``None``/0 = keine
    Steuer). Liefert True, wenn sich etwas geändert hat. Committet nicht.
    """
    from app.models import BookingChange

    new_rate = _tax_value(new_rate)
    old_rate = _tax_value(booking.tax_rate)
    if new_rate == old_rate:
        return False
    if booking.status == Booking.STATUS_VERBUCHT:
        db.session.add(BookingChange(
            booking=booking, field=BookingChange.FIELD_TAX_RATE,
            old_value=_tax_text(old_rate), new_value=_tax_text(new_rate),
            changed_by_id=user_id,
        ))
    booking.tax_rate = new_rate
    return True


# ---------------------------------------------------------------------------
# Protokoll offener Buchungen + Betrag-Schutz
# ---------------------------------------------------------------------------
# Offene Buchungen bleiben bis zum Sperrtag ihres Voranmeldungszeitraums änderbar
# (``app/accounting/posting.py``). Damit der ursprüngliche Inhalt feststellbar bleibt, werden
# Änderungen und Löschungen ab dem Tag nach der Erfassung protokolliert; am Erfassungstag selbst
# gilt eine Korrektur als Teil der Eingabe.

_CHANGE_VALUE_MAX = 100     # booking_changes.old_value/new_value


def _logged_after_entry_day(obj, today=None):
    """True, wenn ``obj`` (Buchung/Sammelbuchung) nicht heute erfasst wurde."""
    created = getattr(obj, "created_at", None)
    if created is None:
        return True
    return created.date() < (today or date.today())


def _clip(text):
    if text is None:
        return None
    text = str(text)
    return text if len(text) <= _CHANGE_VALUE_MAX else text[:_CHANGE_VALUE_MAX - 1] + "…"


def _label_account(account_id):
    from app.models import Account

    if not account_id:
        return None
    acc = db.session.get(Account, account_id)
    if acc is None:
        return f"#{account_id}"
    return f"{acc.code} {acc.name}" if getattr(acc, "code", None) else acc.name


def _label_model(model, obj_id, attr="name"):
    if not obj_id:
        return None
    obj = db.session.get(model, obj_id)
    return getattr(obj, attr, None) if obj is not None else f"#{obj_id}"


def _amount_text(value):
    if value is None:
        return None
    return format(Decimal(str(value)).quantize(Decimal("0.01")), "f").replace(".", ",")


def _booking_field_texts(values):
    """Lesbare Texte je protokolliertem Feld aus einem dict mit Buchungswerten."""
    from app.models import BookingChange, Customer, Project, RealAccount

    out = {}
    if "date" in values:
        d = values["date"]
        out[BookingChange.FIELD_DATE] = d.strftime("%d.%m.%Y") if d else None
    if "amount" in values:
        out[BookingChange.FIELD_AMOUNT] = _amount_text(values["amount"])
    if "reference" in values:
        out[BookingChange.FIELD_REFERENCE] = (values["reference"] or None)
    if "description" in values:
        out[BookingChange.FIELD_DESCRIPTION] = (values["description"] or None)
    if "account_id" in values:
        out[BookingChange.FIELD_ACCOUNT] = _label_account(values["account_id"])
    if "real_account_id" in values:
        out[BookingChange.FIELD_REAL_ACCOUNT] = _label_model(RealAccount, values["real_account_id"])
    if "project_id" in values:
        out[BookingChange.FIELD_PROJECT] = _label_model(Project, values["project_id"])
    if "customer_id" in values:
        out[BookingChange.FIELD_CUSTOMER] = _label_model(Customer, values["customer_id"])
    if "tax_rate" in values:
        out[BookingChange.FIELD_TAX_RATE] = _tax_text(_tax_value(values["tax_rate"]))
    return out


def record_booking_changes(booking, new_values, user_id, today=None):
    """Protokolliert, was ``new_values`` an einer **offenen** Buchung ändert (``BookingChange``).

    Nur ab dem Tag nach der Erfassung; verbuchte Buchungen protokollieren ihren Steuersatz über
    :func:`set_booking_tax_rate`. Aufruf **vor** dem Zuweisen der neuen Werte. Liefert die Anzahl
    der Einträge; committet nicht.
    """
    from app.models import BookingChange

    if booking.status != Booking.STATUS_OFFEN or not _logged_after_entry_day(booking, today):
        return 0
    old = _booking_field_texts({key: getattr(booking, key) for key in new_values})
    new = _booking_field_texts(new_values)
    count = 0
    for field, new_text in new.items():
        old_text = old.get(field)
        if (old_text or None) == (new_text or None):
            continue
        db.session.add(BookingChange(booking=booking, field=field, old_value=_clip(old_text),
                                     new_value=_clip(new_text), changed_by_id=user_id))
        count += 1
    return count


def _booking_snapshot(b):
    texts = _booking_field_texts({
        "date": b.date, "amount": b.amount, "reference": b.reference, "description": b.description,
        "account_id": b.account_id, "real_account_id": b.real_account_id,
        "project_id": b.project_id, "customer_id": b.customer_id, "tax_rate": b.tax_rate,
    })
    return {
        "id": b.id, "status": b.status,
        "created_at": b.created_at.isoformat() if b.created_at else None,
        "created_by": b.created_by.username if getattr(b, "created_by", None) else None,
        "invoice_id": b.invoice_id, "open_item_id": b.open_item_id,
        **{key: value for key, value in texts.items()},
    }


def record_booking_removal(*, booking=None, group=None, reason=None, user_id=None, today=None):
    """Hält eine gelöschte Buchung bzw. Sammelbuchung als Abbild fest (``BookingRemoval``).

    Nur ab dem Tag nach der Erfassung. Aufruf **vor** dem ``db.session.delete``. Liefert den
    Eintrag oder ``None``; committet nicht.
    """
    import json
    from app.models import BookingRemoval

    obj = booking if booking is not None else group
    if obj is None or not _logged_after_entry_day(obj, today):
        return None
    reason = reason or BookingRemoval.REASON_DELETED
    if booking is not None:
        snapshot = _booking_snapshot(booking)
        entry = BookingRemoval(original_booking_id=booking.id, booking_date=booking.date,
                               amount=booking.amount or 0, description=booking.description or "",
                               reference=booking.reference, created_at=booking.created_at)
    else:
        children = list(group.children)
        snapshot = {
            "group_id": group.id, "date": group.date.strftime("%d.%m.%Y") if group.date else None,
            "description": group.description, "reference": group.reference,
            "invoice_id": group.invoice_id,
            "created_at": group.created_at.isoformat() if group.created_at else None,
            "children": [_booking_snapshot(c) for c in children],
        }
        total = sum((Decimal(str(c.amount or 0)) for c in children), Decimal("0"))
        entry = BookingRemoval(original_group_id=group.id, booking_date=group.date,
                               amount=total, description=group.description or "",
                               reference=group.reference, created_at=group.created_at)
    entry.reason = reason
    entry.snapshot = json.dumps(snapshot, ensure_ascii=False)
    entry.removed_by_id = user_id
    db.session.add(entry)
    return entry


def bank_line_booking_ids(booking_ids):
    """Buchungs-IDs, die aus einer Bankauszugszeile entstanden sind (eine Abfrage)."""
    from app.models import BankStatementLine

    ids = [i for i in (booking_ids or []) if i is not None]
    if not ids:
        return set()
    rows = (db.session.query(BankStatementLine.booking_id)
            .filter(BankStatementLine.booking_id.in_(ids)).distinct())
    return {row[0] for row in rows}


def payment_lock(booking, from_bank=None):
    """Grund, warum Betrag (und bei Bankimport die Bank/Kasse) einer Buchung fest ist, sonst ``None``.

    Gilt auch für **offene** Buchungen: der Betrag einer Zahlung zu einer Rechnung bzw. einem
    Offenen Posten bestimmt deren Status, der einer Bankimport-Buchung steht auf dem Kontoauszug —
    beides liefe sonst auseinander. Korrigiert wird per Storno. Liefert ``(grund, bank)``;
    ``bank`` = Bankimport (Bank/Kasse ebenfalls fest).
    """
    if booking is None or booking.id is None:
        return None
    if from_bank is None:
        from_bank = booking.id in bank_line_booking_ids([booking.id])
    if from_bank:
        return ("Der Betrag stammt aus dem Kontoauszug — Betrag und Bank/Kasse lassen sich nicht "
                "ändern; zum Korrigieren die Buchung stornieren.", True)
    if booking.invoice_id is not None or booking.open_item_id is not None:
        return ("Der Betrag gleicht eine Rechnung bzw. einen Offenen Posten aus und lässt sich nicht "
                "ändern — zum Korrigieren die Buchung stornieren.", False)
    return None


def locked_fiscal_year(booking_date):
    """Gibt das abgeschlossene Buchungsjahr zurück, in das ``booking_date`` fällt.

    Es wird sowohl der Datumsbereich als auch das Kalenderjahr geprüft, damit
    irrtümlich falsch konfigurierte FY-Daten (z. B. end_date im Folgejahr) keinen
    falschen Sperrblock auslösen.
    """
    fy = FiscalYear.query.filter(
        FiscalYear.closed == True,  # noqa: E712
        FiscalYear.start_date <= booking_date,
        FiscalYear.end_date >= booking_date,
    ).first()
    if fy is not None and fy.year != booking_date.year:
        return None
    return fy


def fiscal_year_for_date(target_date):
    """Gibt das Buchungsjahr zurück, das ``target_date`` enthält (offen oder geschlossen)."""
    fy = FiscalYear.query.filter(
        FiscalYear.start_date <= target_date,
        FiscalYear.end_date >= target_date,
    ).first()
    if fy is not None and fy.year != target_date.year:
        return None
    return fy


def open_fiscal_year_error(target_date):
    """Prüft, ob für ``target_date`` ein offenes Buchungsjahr existiert.

    Gibt ``None`` zurück, wenn ein offenes Buchungsjahr existiert, sonst eine
    Fehlermeldung (deutsch) mit der konkreten Ursache (kein FY angelegt oder
    FY geschlossen).
    """
    fy = fiscal_year_for_date(target_date)
    if fy is None:
        return (
            f"Für den {target_date.strftime('%d.%m.%Y')} existiert kein Buchungsjahr. "
            f"Bitte legen Sie zuerst das Buchungsjahr {target_date.year} an."
        )
    if fy.closed:
        return (
            f"Das Buchungsjahr {fy.year} ist abgeschlossen. "
            f"Anlage nicht möglich."
        )
    return None


def is_year_vat_liable(year):
    """Gibt True zurück, wenn das Buchungsjahr umsatzsteuerpflichtig ist.

    Wenn kein Buchungsjahr existiert, wird False zurückgegeben.
    """
    fy = FiscalYear.query.get(year)
    return bool(fy and fy.is_vat_liable)


def default_water_tax_rate(year):
    """Standard-Steuersatz (Decimal) für Wasserpositionen im angegebenen Jahr.

    Liefert den gepflegten Wasser-Satz (``tax_service.water_tax_rate``, Default
    je Land: AT 10 %, DE 7 %) für umsatzsteuerpflichtige Jahre, sonst None.
    """
    if is_year_vat_liable(year):
        from app import tax_service
        return tax_service.water_tax_rate()
    return None


def booking_tax(booking):
    """Berechnet den USt-Anteil einer Buchung (immer als positiver Wert)."""
    if not booking.tax_rate or booking.tax_rate == 0:
        return Decimal("0")
    rate = Decimal(str(booking.tax_rate))
    return (abs(booking.amount) * rate / (100 + rate)).quantize(Decimal("0.01"))


# ---------------------------------------------------------------------------
# Bankkonto-Salden
# ---------------------------------------------------------------------------

def _sum_bookings(ra_id, *date_filters):
    q = db.session.query(func.sum(Booking.amount)).filter(
        Booking.real_account_id == ra_id,
        *date_filters,
    )
    q = apply_ledger_filter(q)
    return q.scalar() or Decimal("0")


def _sum_transfers_in(ra_id, *date_filters):
    return db.session.query(func.sum(Transfer.amount)).filter(
        Transfer.to_real_account_id == ra_id,
        *date_filters,
    ).scalar() or Decimal("0")


def _sum_transfers_out(ra_id, *date_filters):
    return db.session.query(func.sum(Transfer.amount)).filter(
        Transfer.from_real_account_id == ra_id,
        *date_filters,
    ).scalar() or Decimal("0")


def jan1_balance(ra, year):
    """Kontostand am 1.1. des angegebenen Jahres (Jahresanfangsstand).

    Sucht den zuletzt gespeicherten ``RealAccountYearBalance`` vor ``year`` als
    Basis. Wenn keiner vorhanden, wird ``ra.opening_balance`` verwendet.
    Lückenjahre (zwischen gespeichertem Jahr+1 und year-1) werden aufaddiert.
    """
    prev = (RealAccountYearBalance.query
            .filter_by(real_account_id=ra.id)
            .filter(RealAccountYearBalance.year < year)
            .order_by(RealAccountYearBalance.year.desc())
            .first())

    if prev:
        base = Decimal(str(prev.closing_balance))
        start_year = prev.year + 1
    else:
        base = Decimal(str(ra.opening_balance))
        start_year = 1

    if start_year < year:
        bookings = _sum_bookings(
            ra.id,
            extract("year", Booking.date) >= start_year,
            extract("year", Booking.date) < year,
        )
        inc = _sum_transfers_in(
            ra.id,
            extract("year", Transfer.date) >= start_year,
            extract("year", Transfer.date) < year,
        )
        out = _sum_transfers_out(
            ra.id,
            extract("year", Transfer.date) >= start_year,
            extract("year", Transfer.date) < year,
        )
        base += Decimal(str(bookings)) + Decimal(str(inc)) - Decimal(str(out))

    return base


def year_end_balance(ra, year):
    """Kontostand am 31.12. des angegebenen Jahres (Jahresabschlussstand)."""
    base = jan1_balance(ra, year)
    bookings = _sum_bookings(ra.id, extract("year", Booking.date) == year)
    inc = _sum_transfers_in(ra.id, extract("year", Transfer.date) == year)
    out = _sum_transfers_out(ra.id, extract("year", Transfer.date) == year)
    return base + Decimal(str(bookings)) + Decimal(str(inc)) - Decimal(str(out))


def current_balance(ra):
    """Aktueller Kontostand: letzter gespeicherter Jahresabschluss + alle Bewegungen danach."""
    last = (RealAccountYearBalance.query
            .filter_by(real_account_id=ra.id)
            .order_by(RealAccountYearBalance.year.desc())
            .first())

    if last:
        base = Decimal(str(last.closing_balance))
        from_date = date(last.year + 1, 1, 1)
        bookings = _sum_bookings(ra.id, Booking.date >= from_date)
        inc = _sum_transfers_in(ra.id, Transfer.date >= from_date)
        out = _sum_transfers_out(ra.id, Transfer.date >= from_date)
    else:
        base = Decimal(str(ra.opening_balance))
        bookings = _sum_bookings(ra.id)
        inc = _sum_transfers_in(ra.id)
        out = _sum_transfers_out(ra.id)

    return base + Decimal(str(bookings)) + Decimal(str(inc)) - Decimal(str(out))


def year_movements(ra_id, year):
    """Bewegungen eines Bankkontos für ein Jahr.

    Liefert ``(income, expense, year_total)``:

    * ``income``  – Summe positiver Buchungen + eingehender Umbuchungen
    * ``expense`` – Summe negativer Buchungen (positiv) + ausgehender Umbuchungen
    * ``year_total`` – Saldo (income - expense bzw. Buchungssumme + Umbuchungssaldo)

    Storno-Gegenbuchungen zählen auf der Seite ihres Originals (mindern also die
    Einnahmen bzw. Ausgaben im Jahr des Stornos).
    """
    income_book = _sum_bookings(
        ra_id,
        extract("year", Booking.date) == year,
        income_side_clause(),
    )
    expense_book = _sum_bookings(
        ra_id,
        extract("year", Booking.date) == year,
        expense_side_clause(),
    )
    incoming = _sum_transfers_in(ra_id, extract("year", Transfer.date) == year)
    outgoing = _sum_transfers_out(ra_id, extract("year", Transfer.date) == year)

    income = Decimal(str(income_book)) + Decimal(str(incoming))
    expense = -Decimal(str(expense_book)) + Decimal(str(outgoing))
    year_total = (
        Decimal(str(income_book)) + Decimal(str(expense_book))
        + Decimal(str(incoming)) - Decimal(str(outgoing))
    )
    return income, expense, year_total


# ---------------------------------------------------------------------------
# Jahres-Auswertung (Einnahmen/Ausgaben nach Konto, Projektübersicht)
# ---------------------------------------------------------------------------

def year_account_totals(year, real_account_id=None):
    """Liefert pro Erfolgskonto getrennte Summen für Einnahmen und Ausgaben.

    Jeder Eintrag hat ``id``, ``name``, ``income`` (Summe aller positiven
    Buchungsbeträge) und ``expense`` (Summe der Beträge aller negativen
    Buchungen, als positiver Wert). Damit summieren sich die Konto-Werte
    buchungsweise auf — identisch zum ``kind=income/expense``-Filter in der
    Buchungsübersicht. Konten mit gemischten Buchungen (z. B. Erstattung auf
    einem Ausgabenkonto) erscheinen daher in beiden Listen.
    """
    from sqlalchemy import case
    from app.models import Account

    income_expr = func.coalesce(
        func.sum(case((income_side_clause(), Booking.amount), else_=0)),
        0,
    )
    expense_expr = func.coalesce(
        func.sum(case((expense_side_clause(), -Booking.amount), else_=0)),
        0,
    )

    q = (
        db.session.query(
            Account.id.label("id"),
            Account.name.label("name"),
            income_expr.label("income"),
            expense_expr.label("expense"),
        )
        .join(Booking, Booking.account_id == Account.id)
        .filter(extract("year", Booking.date) == year)
    )
    q = apply_ledger_filter(q)
    if real_account_id:
        q = q.filter(Booking.real_account_id == real_account_id)
    return q.group_by(Account.id).order_by(Account.name).all()


def year_income_expense(year, real_account_id=None):
    """Liefert ``(income_rows, expense_rows, total_income, total_expense, balance)``.

    ``income_rows`` und ``expense_rows`` sind Listen von Tripeln
    ``(account_id, account_name, betrag)``. Beträge sind buchungsweise
    aggregiert (siehe :func:`year_account_totals`), daher matchen
    ``total_income`` / ``total_expense`` exakt die Summen der Buchungs-
    übersicht mit ``kind=income`` bzw. ``kind=expense``.
    """
    rows = year_account_totals(year, real_account_id=real_account_id)
    income_rows = []
    expense_rows = []
    for r in rows:
        inc = Decimal(str(r.income or 0))
        exp = Decimal(str(r.expense or 0))
        # != 0 statt > 0: liegt nur die Storno-Hälfte eines Paares im Jahr,
        # ist der Kontowert negativ und muss trotzdem in der Summe stehen.
        if inc != 0:
            income_rows.append((r.id, r.name, inc))
        if exp != 0:
            expense_rows.append((r.id, r.name, exp))
    total_income = sum((r[2] for r in income_rows), Decimal("0"))
    total_expense = sum((r[2] for r in expense_rows), Decimal("0"))
    balance = total_income - total_expense
    return income_rows, expense_rows, total_income, total_expense, balance


def year_project_summary(year, real_account_id=None):
    """Projektübersicht: Einnahmen/Ausgaben pro Projekt+Konto.

    Pro Projekt+Konto werden Einnahmen (Summe positiver Buchungsbeträge) und
    Ausgaben (Summe der Beträge negativer Buchungen, positiv dargestellt)
    getrennt aufsummiert — analog zu :func:`year_account_totals`. Die
    Projektsummen ``income`` / ``expense`` matchen dadurch exakt die
    Buchungsübersicht mit aktivem Projekt-Filter und ``kind=income`` bzw.
    ``kind=expense``.

    Jeder Account-Eintrag ist ein Quadrupel
    ``(account_id, account_name, income, expense)``; ``income`` oder
    ``expense`` können 0 sein, beide gleichzeitig nur wenn das Projekt+Konto
    keine Buchungen hat (passiert in dieser Query nicht, da gejoined wird).
    """
    from sqlalchemy import case
    from app.models import Account, Project

    income_expr = func.coalesce(
        func.sum(case((income_side_clause(), Booking.amount), else_=0)),
        0,
    )
    expense_expr = func.coalesce(
        func.sum(case((expense_side_clause(), -Booking.amount), else_=0)),
        0,
    )

    q = (
        db.session.query(
            Project.id.label("project_id"),
            Project.name.label("project_name"),
            Account.id.label("account_id"),
            Account.name.label("account_name"),
            income_expr.label("income"),
            expense_expr.label("expense"),
        )
        .select_from(Booking)
        .outerjoin(Project, Booking.project_id == Project.id)
        .join(Account, Booking.account_id == Account.id)
        .filter(extract("year", Booking.date) == year)
    )
    q = apply_ledger_filter(q)
    if real_account_id:
        q = q.filter(Booking.real_account_id == real_account_id)
    rows = q.group_by(Project.id, Project.name, Account.id, Account.name).order_by(
        case((Project.id == None, 1), else_=0),  # noqa: E711
        Project.name,
        Account.name,
    ).all()

    summary = {}
    for row in rows:
        key = row.project_id
        if key not in summary:
            summary[key] = {
                "id": row.project_id,
                "name": row.project_name or "Ohne Projekt",
                "accounts": [],
                "income": Decimal("0"),
                "expense": Decimal("0"),
            }
        inc = Decimal(str(row.income or 0))
        exp = Decimal(str(row.expense or 0))
        summary[key]["accounts"].append((row.account_id, row.account_name, inc, exp))
        summary[key]["income"] += inc
        summary[key]["expense"] += exp

    return [v for k, v in sorted(summary.items(), key=lambda x: (x[0] is None, x[1]["name"]))]


def year_bookings(year, real_account_id=None):
    """Liefert alle Buchungen eines Jahres, die im Hauptbuch zählen (inkl. Stornopaare)."""
    q = Booking.query.filter(extract("year", Booking.date) == year)
    q = apply_ledger_filter(q)
    if real_account_id:
        q = q.filter(Booking.real_account_id == real_account_id)
    return q.order_by(Booking.date, Booking.id).all()


def year_billing_runs(year):
    """Rechnungsläufe eines Kalenderjahres (nach ``created_at``) mit Anzahl und
    Summe der nicht stornierten Rechnungen.

    Liefert eine Liste von Dicts ``{id, created_at, period_name, tariff_name,
    invoices_created, invoices_skipped, count, sum_total}``, aufsteigend nach
    ``created_at``. ``sum_total`` ist die Brutto-Summe (``Invoice.total_amount``)
    der nicht stornierten Rechnungen des Laufs; Läufe ganz ohne gültige Rechnung
    erscheinen mit ``count=0`` / ``sum_total=0``. Rechnungsläufe sind **nicht**
    bankkonto-gebunden — daher kein ``real_account_id``-Filter.
    """
    from app.models import BillingRun, Invoice, BillingPeriod

    q = (
        db.session.query(
            BillingRun.id.label("id"),
            BillingRun.created_at.label("created_at"),
            BillingRun.tariff_name.label("tariff_name"),
            BillingRun.invoices_created.label("invoices_created"),
            BillingRun.invoices_skipped.label("invoices_skipped"),
            BillingPeriod.name.label("period_name"),
            func.count(Invoice.id).label("count"),
            func.coalesce(func.sum(Invoice.total_amount), 0).label("sum_total"),
        )
        .outerjoin(BillingPeriod, BillingRun.billing_period_id == BillingPeriod.id)
        .outerjoin(
            Invoice,
            db.and_(
                Invoice.billing_run_id == BillingRun.id,
                Invoice.status != Invoice.STATUS_CANCELLED,
            ),
        )
        .filter(extract("year", BillingRun.created_at) == year)
        .group_by(
            BillingRun.id, BillingRun.created_at, BillingRun.tariff_name,
            BillingRun.invoices_created, BillingRun.invoices_skipped,
            BillingPeriod.name,
        )
        .order_by(BillingRun.created_at)
    )

    return [
        {
            "id": r.id,
            "created_at": r.created_at,
            "period_name": r.period_name,
            "tariff_name": r.tariff_name,
            "invoices_created": r.invoices_created,
            "invoices_skipped": r.invoices_skipped,
            "count": r.count,
            "sum_total": Decimal(str(r.sum_total or 0)),
        }
        for r in q.all()
    ]


# ---------------------------------------------------------------------------
# Umsatzsteuer
# ---------------------------------------------------------------------------

_MONTH_NAMES = (
    None, None, "Februar", "März", "April", "Mai", "Juni", "Juli",
    "August", "September", "Oktober", "November", "Dezember",
)


def month_name(month):
    """Deutscher Monatsname; der Jänner/Januar kommt aus dem Länderprofil."""
    if month == 1:
        from app import country
        return country.term("january")
    return _MONTH_NAMES[month]


def ust_period(year, quartal, month=0):
    """``(date_from, date_to)`` für Jahr/Quartal/Monat.

    ``month`` (1–12) geht vor ``quartal`` (1–4); sind beide 0 → Gesamtjahr.
    """
    if month in range(1, 13):
        return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    if quartal in (1, 2, 3, 4):
        m_start = (quartal - 1) * 3 + 1
        m_end = quartal * 3
        return date(year, m_start, 1), date(year, m_end, calendar.monthrange(year, m_end)[1])
    return date(year, 1, 1), date(year, 12, 31)


def parse_ust_period(value):
    """Zeitraum-Schlüssel der Voranmeldung → ``(quartal, month)``.

    ``"q1"``–``"q4"`` Quartal, ``"m1"``–``"m12"`` Monat, alles andere
    (leer, ``"year"``, Unsinn) → Gesamtjahr ``(0, 0)``.
    """
    value = (value or "").strip().lower()
    if len(value) >= 2 and value[0] in "qm" and value[1:].isdigit():
        number = int(value[1:])
        if value[0] == "q" and number in range(1, 5):
            return number, 0
        if value[0] == "m" and number in range(1, 13):
            return 0, number
    return 0, 0


def ust_period_key(quartal, month=0):
    """Gegenstück zu :func:`parse_ust_period` (Wert der Zeitraum-Auswahl)."""
    if month in range(1, 13):
        return f"m{month}"
    if quartal in (1, 2, 3, 4):
        return f"q{quartal}"
    return "year"


def ust_period_label(year, quartal, month=0):
    """Anzeige des Zeitraums: „März 2026“, „Q1/2026“ oder „2026“."""
    if month in range(1, 13):
        return f"{month_name(month)} {year}"
    if quartal in (1, 2, 3, 4):
        return f"Q{quartal}/{year}"
    return str(year)


def vat_period_label(booking_date):
    """Voranmeldungszeitraum, in den ``booking_date`` fällt (nach ``tax.vat_return_period``)."""
    from app import tax_service
    if tax_service.vat_return_period() == tax_service.VAT_RETURN_MONTH:
        return ust_period_label(booking_date.year, 0, booking_date.month)
    return ust_period_label(booking_date.year, (booking_date.month - 1) // 3 + 1)


def ust_compute(year, quartal, month=0):
    """Berechnet USt/Vorsteuer-Gruppen für einen Zeitraum.

    Liefert ``(ust_rows, vst_rows)`` als sortierte Listen
    ``[(rate, {brutto, netto, steuer}), ...]``.

    Eine Storno-Gegenbuchung zählt im Zeitraum des Stornos **negativ** auf der
    Seite ihres Originals (USt bzw. Vorsteuer); das Original bleibt in seinem
    Zeitraum stehen.
    """
    date_from, date_to = ust_period(year, quartal, month)

    q = (
        Booking.query
        .filter(Booking.date >= date_from, Booking.date <= date_to)
        .filter(Booking.tax_rate.isnot(None), Booking.tax_rate > 0)
    )
    q = apply_ledger_filter(q)
    bookings = q.join(Booking.account).order_by(Booking.date, Booking.id).all()

    ust_rows = {}
    vst_rows = {}
    for b in bookings:
        sign = -1 if b.storno_of_id is not None else 1
        tax = booking_tax(b) * sign
        brutto = abs(b.amount) * sign
        netto = brutto - tax
        target = ust_rows if is_income_side(b) else vst_rows
        rate_key = int(b.tax_rate)
        if rate_key not in target:
            target[rate_key] = {"brutto": Decimal("0"), "steuer": Decimal("0"), "netto": Decimal("0")}
        target[rate_key]["brutto"] += brutto
        target[rate_key]["steuer"] += tax
        target[rate_key]["netto"] += netto
    return sorted(ust_rows.items()), sorted(vst_rows.items())


def ust_totals(year, quartal, month=0):
    """Liefert kompakte Summen-Übersicht für USt-Voranmeldung.

    Returns dict with: ``ust_rows, vst_rows, total_ust, total_vst, zahllast,
    ust_brutto, ust_netto, vst_brutto, vst_netto, date_from, date_to``.
    """
    date_from, date_to = ust_period(year, quartal, month)
    ust_rows, vst_rows = ust_compute(year, quartal, month)
    total_ust = sum((v["steuer"] for _, v in ust_rows), Decimal("0"))
    total_vst = sum((v["steuer"] for _, v in vst_rows), Decimal("0"))
    return {
        "date_from": date_from,
        "date_to": date_to,
        "ust_rows": ust_rows,
        "vst_rows": vst_rows,
        "total_ust": total_ust,
        "total_vst": total_vst,
        "zahllast": total_ust - total_vst,
        "ust_brutto": sum((v["brutto"] for _, v in ust_rows), Decimal("0")),
        "ust_netto": sum((v["netto"] for _, v in ust_rows), Decimal("0")),
        "vst_brutto": sum((v["brutto"] for _, v in vst_rows), Decimal("0")),
        "vst_netto": sum((v["netto"] for _, v in vst_rows), Decimal("0")),
    }


# ---------------------------------------------------------------------------
# Jahresabschluss
# ---------------------------------------------------------------------------

def fiscal_year_close_blocker(fy, today=None):
    """Grund (deutsch), warum ``fy`` jetzt nicht abgeschlossen werden kann, sonst ``None``.

    * Ein laufendes Jahr sperrt nicht — sonst wären die restlichen Tage gesperrt.
    * Ältere Jahre zuerst: der Endstand je Geldkonto (``RealAccountYearBalance``) baut auf dem
      Endstand des Vorjahres auf. Wird ein jüngeres Jahr abgeschlossen, solange ein älteres offen
      ist, rechnet der Snapshot mit dem Vorjahr von heute — jede spätere Änderung dort macht ihn
      falsch, und der Anfangsstand des Folgejahres erbt den Fehler.
    """
    if fy.closed:
        return f"Das Buchungsjahr {fy.year} ist bereits abgeschlossen."
    today = today or date.today()
    if fy.end_date >= today:
        return (f"Das Buchungsjahr {fy.year} läuft noch bis {fy.end_date:%d.%m.%Y}. "
                f"Abschließen geht erst danach.")
    older_open = (FiscalYear.query
                  .filter(FiscalYear.year < fy.year, FiscalYear.closed == False)  # noqa: E712
                  .order_by(FiscalYear.year)
                  .first())
    if older_open is not None:
        return (f"Zuerst das Buchungsjahr {older_open.year} abschließen. Die Kontostände "
                f"bauen auf dem Vorjahr auf.")
    return None


def fiscal_year_reopen_blocker(fy):
    """Grund (deutsch), warum ``fy`` jetzt nicht wieder geöffnet werden kann, sonst ``None``.

    Spiegel von :func:`fiscal_year_close_blocker`: solange ein jüngeres Jahr abgeschlossen ist,
    bliebe dessen gespeicherter Endstand bei jeder Änderung im wieder geöffneten Jahr falsch.
    """
    if not fy.closed:
        return f"Das Buchungsjahr {fy.year} ist nicht abgeschlossen."
    newer_closed = (FiscalYear.query
                    .filter(FiscalYear.year > fy.year, FiscalYear.closed == True)  # noqa: E712
                    .order_by(FiscalYear.year.desc())
                    .first())
    if newer_closed is not None:
        return (f"Zuerst das Buchungsjahr {newer_closed.year} wieder öffnen. Sein Endstand "
                f"baut auf {fy.year} auf.")
    return None


def fiscal_year_open_bookings(fy):
    """Offene Buchungen im Zeitraum des Buchungsjahrs — der Abschluss verbucht sie."""
    return Booking.query.filter(Booking.status == Booking.STATUS_OFFEN,
                                Booking.date >= fy.start_date,
                                Booking.date <= fy.end_date)


def close_fiscal_year(fy, user_id, now=None):
    """Schließt ``fy`` ab: verbucht die offenen Buchungen des Jahres, speichert den Endstand
    je Geldkonto und sperrt das Jahr. Liefert die Zahl der verbuchten Buchungen.

    Prüft :func:`fiscal_year_close_blocker` **nicht** — das macht der Aufrufer vorher (Route
    mit Meldung). Committet **nicht**: alles oder nichts in der Transaktion des Aufrufers.
    """
    from datetime import datetime

    posted = fiscal_year_open_bookings(fy).update({"status": Booking.STATUS_VERBUCHT},
                                                  synchronize_session=False)
    for ra in RealAccount.query.order_by(RealAccount.name).all():
        dec31 = year_end_balance(ra, fy.year)
        existing = RealAccountYearBalance.query.filter_by(
            real_account_id=ra.id, year=fy.year).first()
        if existing:
            existing.closing_balance = dec31
        else:
            db.session.add(RealAccountYearBalance(
                real_account_id=ra.id, year=fy.year, closing_balance=dec31))
    fy.closed = True
    fy.closed_at = now or datetime.utcnow()
    fy.closed_by_id = user_id
    return posted


def fiscal_year_close_summary(year):
    """Kontenentwicklung je Geldkonto — **eine** Quelle für Abschluss-Bestätigung,
    Jahresbericht (Seite) und Excel-Jahresbericht.

    Liefert eine Liste mit Eintrag pro Konto: ``ra``, ``jan1``, ``einnahmen``,
    ``ausgaben`` (negativ), ``transfers_netto``, ``dec31``. Je Zeile gilt
    ``jan1 + einnahmen + ausgaben + transfers_netto == dec31`` — eine Spalte
    „Bewegung“ nur aus Buchungen ginge nicht auf, sobald zwischen eigenen Konten
    umgebucht wurde (Bareinzahlung Kassa → Bank).
    Storno-Gegenbuchungen zählen auf der Seite ihres Originals.
    """
    real_accs = RealAccount.query.order_by(RealAccount.name).all()
    summary = []
    for ra in real_accs:
        jan1 = jan1_balance(ra, year)
        einnahmen = _sum_bookings(
            ra.id,
            extract("year", Booking.date) == year,
            income_side_clause(),
        )
        ausgaben = _sum_bookings(
            ra.id,
            extract("year", Booking.date) == year,
            expense_side_clause(),
        )
        transfers_in = _sum_transfers_in(ra.id, extract("year", Transfer.date) == year)
        transfers_out = _sum_transfers_out(ra.id, extract("year", Transfer.date) == year)
        dec31 = (
            jan1
            + Decimal(str(einnahmen))
            + Decimal(str(ausgaben))
            + Decimal(str(transfers_in))
            - Decimal(str(transfers_out))
        )
        summary.append({
            "ra": ra,
            "jan1": jan1,
            "einnahmen": Decimal(str(einnahmen)),
            "ausgaben": Decimal(str(ausgaben)),
            "transfers_netto": Decimal(str(transfers_in)) - Decimal(str(transfers_out)),
            "dec31": dec31,
        })
    return summary


# ---------------------------------------------------------------------------
# Sammelbuchung (BookingGroup) — ADR-002
# ---------------------------------------------------------------------------

def recompute_group_total(group_id):
    """Aktualisiert ``booking_groups.total_amount`` als Summe aller aktiven Kinder.

    Stornierte Kinder und Storno-Gegenbuchungen werden ausgeschlossen, damit
    der Header-Betrag dem tatsächlichen Netto-Zahlungswert entspricht.
    """
    group = db.session.get(BookingGroup, group_id)
    if group is None:
        return
    q = db.session.query(func.sum(Booking.amount)).filter(Booking.group_id == group_id)
    q = apply_storno_filter(q)
    group.total_amount = q.scalar() or Decimal("0")


def _split_invoice_by_dimensions(invoice, gross_amount, fallback_account_id=None):
    """Splittet den Brutto-Zahlbetrag einer Rechnung nach (account_id, project_id, tax_rate).

    Die Rechnungs-Positionen werden über ihren Nettobetrag gewichtet, der
    letzte Split-Eintrag gleicht Rundungsdifferenzen aus, damit die Summe
    exakt dem Zahlbetrag entspricht.

    Das Konto kommt primär von der Position selbst (``InvoiceItem.account_id``,
    gesetzt vom Tarif im Rechnungslauf oder von Hand im Positions-Editor).
    Positionen ohne eigenes Konto erben das Default-Konto.

    Liefert eine Liste ``[{account_id, project_id, tax_rate, amount, description}, ...]``
    mit den gruppierten Zeilen (Reihenfolge stabil nach Einfügen). ``description``
    übernimmt dabei die Positionstexte der Rechnung (zusammengeführt, falls
    mehrere Positionen im selben Split landen).
    """
    gross_amount = Decimal(str(gross_amount))

    # Default-Konto fuer Positionen ohne eigene Kontierung:
    # expliziter Parameter > OpenItem.account_id.
    default_account_id = fallback_account_id
    if not default_account_id and invoice.open_item and invoice.open_item.account_id:
        default_account_id = invoice.open_item.account_id

    # Positionen gruppieren, Netto & Brutto je (account_id, project_id, tax_rate) sammeln.
    groups = OrderedDict()
    for item in invoice.items:
        acc_id = item.account_id or default_account_id
        proj_id = item.project_id
        rate = item.tax_rate if item.tax_rate is not None else Decimal("0")
        net = Decimal(str(item.amount or 0))
        if rate and rate > 0:
            gross = net + (net * Decimal(str(rate)) / Decimal("100")).quantize(Decimal("0.01"))
        else:
            gross = net
        key = (acc_id, proj_id, Decimal(str(rate)))
        if key not in groups:
            groups[key] = {
                "account_id": acc_id,
                "project_id": proj_id,
                "tax_rate": Decimal(str(rate)),
                "net": Decimal("0"),
                "gross": Decimal("0"),
                "descriptions": [],
            }
        groups[key]["net"] += net
        groups[key]["gross"] += gross
        if item.description:
            d = item.description.strip()
            if d and d not in groups[key]["descriptions"]:
                groups[key]["descriptions"].append(d)

    invoice_gross = sum((g["gross"] for g in groups.values()), Decimal("0"))
    if invoice_gross == 0:
        # Defensiver Fallback: alles in eine einzige Zeile
        return [{
            "account_id": default_account_id,
            "project_id": None,
            "tax_rate": Decimal("0"),
            "amount": gross_amount,
            "description": None,
        }]

    # Proportional auf Zahlbetrag umlegen (wichtig bei Teilzahlung/Rundung).
    result = []
    remaining = gross_amount
    keys = list(groups.keys())
    for i, key in enumerate(keys):
        g = groups[key]
        if i == len(keys) - 1:
            portion = remaining
        else:
            portion = (gross_amount * g["gross"] / invoice_gross).quantize(Decimal("0.01"))
            remaining -= portion
        if portion == 0:
            continue
        # Positionstexte zusammenführen; bei Überlänge defensiv kürzen, damit
        # die VARCHAR(500)-Grenze der Booking-Beschreibung sicher eingehalten wird.
        desc = ", ".join(g["descriptions"]) if g["descriptions"] else None
        if desc and len(desc) > 480:
            desc = desc[:477] + "…"
        result.append({
            "account_id": g["account_id"],
            "project_id": g["project_id"],
            "tax_rate": g["tax_rate"],
            "amount": portion,
            "description": desc,
        })

    return result


def invoice_missing_account(invoice, fallback_account_id=None):
    """True, wenn die Zahlung dieser Rechnung an einer fehlenden Kontierung scheitern wuerde.

    Prueft mit derselben Aufloesung, die ``booking_group_from_invoice_payment``
    verwendet (Position > OpenItem > Fallback), ob mindestens ein Split ohne
    Buchungskonto bliebe. Die UI entscheidet damit vorab, ob der „Bezahlt"-
    Button direkt buchen darf oder erst ein Konto abfragen muss — statt den
    Nutzer in den Rollback mit ``ValueError`` laufen zu lassen.
    """
    splits = _split_invoice_by_dimensions(
        invoice, invoice.total_amount or 0, fallback_account_id=fallback_account_id,
    )
    return any(s["account_id"] is None for s in splits)


def settlement_status(target_amount, balance):
    """Status-Paar ``(OpenItem, Invoice)`` nach einer Zahlung bzw. Rueckzahlung.

    ``target_amount`` ist der Soll-Betrag (``OpenItem.amount`` bzw.
    ``Invoice.total_amount``), ``balance`` der danach verbleibende Rest
    (Soll minus Gebuchtes).

    Das Vorzeichen entscheidet die Leserichtung: ein **positiver** Soll-Betrag
    ist eine Forderung (der Kunde zahlt an uns), ein **negativer** eine
    Verbindlichkeit aus einer Storno-Rechnung (wir zahlen an den Kunden
    zurueck). Bei einer Gutschrift heisst ein Restsaldo darum NICHT
    „Gutschrift"/„Ueberzahlung", sondern schlicht: noch nicht fertig
    ausbezahlt.

    Der zweite Rueckgabewert ist ``None``, wenn der Rechnungs-Status
    unveraendert bleiben soll (Teilzahlung — die Rechnung bleibt „Versendet"
    bzw. bei einer Gutschrift „Versendet" = ausgestellt).
    """
    from app.models import Invoice, OpenItem

    target = Decimal(str(target_amount or 0))
    balance = Decimal(str(balance or 0))

    if balance == 0:
        # Voll beglichen — bei einer Gutschrift heisst das: voll zurueckgezahlt.
        return OpenItem.STATUS_PAID, Invoice.STATUS_PAID
    if target < 0:
        return OpenItem.STATUS_PARTIAL, None
    if balance < 0:
        return OpenItem.STATUS_CREDIT, Invoice.STATUS_CREDIT
    return OpenItem.STATUS_PARTIAL, None


def booking_group_from_invoice_payment(
    invoice,
    amount,
    payment_date,
    real_account_id,
    created_by_id,
    open_item=None,
    reference=None,
    fallback_account_id=None,
):
    """Erzeugt (bei Bedarf) eine Sammelbuchung für eine Rechnungs-Zahlung.

    Regel (ADR-002): Liefert der Split nach ``(account_id, project_id, tax_rate)``
    genau eine Zeile, wird eine einfache Einzelbuchung angelegt (kein
    ``BookingGroup``-Eintrag). Bei ≥ 2 Zeilen wird ein Gruppen-Header plus
    pro Split-Zeile ein Kind angelegt.

    Parameter
    ---------
    invoice : Invoice
        Zu bezahlende Rechnung, deren Positionen die Dimensionen liefern.
    amount : Decimal | float | int
        Brutto-Zahlbetrag (positiv für Einnahmen, negativ für Rückzahlungen).
    payment_date : date
    real_account_id : int
        Bankkonto, über das die Zahlung lief.
    created_by_id : int
    open_item : OpenItem | None
        Wenn übergeben, werden alle Kinder ebenfalls mit ``open_item_id`` verknüpft.
    reference : str | None
        Belegnummer (default = ``invoice.invoice_number``).

    Rückgabe
    --------
    tuple (group, children)
        ``group`` ist ``BookingGroup`` oder ``None`` (bei Einzelbuchung);
        ``children`` ist die Liste der angelegten ``Booking``-Objekte.
    """
    amount = Decimal(str(amount))
    reference = reference or invoice.invoice_number
    open_item_id = open_item.id if open_item is not None else None
    fallback_desc = f"Zahlung Rechnung {invoice.invoice_number}"

    splits = _split_invoice_by_dimensions(invoice, amount, fallback_account_id=fallback_account_id)

    # Einzelzeile → flache Einzelbuchung, wie bisher
    if len(splits) <= 1:
        s = splits[0]
        acc_id = s["account_id"]
        if acc_id is None:
            raise ValueError(
                "Zahlungsbuchung kann nicht angelegt werden: Kein Buchungskonto "
                "auf der Rechnungsposition und kein Fallback übergeben."
            )
        booking = Booking(
            date=payment_date,
            account_id=acc_id,
            project_id=s.get("project_id"),
            amount=s["amount"],
            description=s.get("description") or fallback_desc,
            reference=reference,
            invoice_id=invoice.id,
            open_item_id=open_item_id,
            real_account_id=real_account_id,
            customer_id=invoice.customer_id,
            tax_rate=s["tax_rate"] if s["tax_rate"] and s["tax_rate"] > 0 else None,
            created_by_id=created_by_id,
        )
        db.session.add(booking)
        db.session.flush()
        return None, [booking]

    # ≥ 2 Zeilen → Sammelbuchung anlegen
    group = BookingGroup(
        date=payment_date,
        description=fallback_desc,
        reference=reference,
        invoice_id=invoice.id,
        customer_id=invoice.customer_id,
        total_amount=amount,
        status=BookingGroup.STATUS_AKTIV,
        created_by_id=created_by_id,
    )
    db.session.add(group)
    db.session.flush()

    children = []
    for s in splits:
        acc_id = s["account_id"]
        if acc_id is None:
            raise ValueError(
                "Zahlungsbuchung kann nicht angelegt werden: Kein Buchungskonto "
                "auf der Rechnungsposition und kein Fallback übergeben."
            )
        child = Booking(
            date=payment_date,
            account_id=acc_id,
            project_id=s.get("project_id"),
            amount=s["amount"],
            description=s.get("description") or fallback_desc,
            reference=reference,
            invoice_id=invoice.id,
            open_item_id=open_item_id,
            real_account_id=real_account_id,
            customer_id=invoice.customer_id,
            tax_rate=s["tax_rate"] if s["tax_rate"] and s["tax_rate"] > 0 else None,
            group_id=group.id,
            created_by_id=created_by_id,
        )
        db.session.add(child)
        children.append(child)
    db.session.flush()

    # Summe denormalisieren (falls Rundung den Übergabewert verfälscht hat).
    recompute_group_total(group.id)
    return group, children


def storno_blocker(storno_date=None):
    """Deutsche Fehlermeldung, wenn am ``storno_date`` (Standard: heute) nicht
    storniert werden darf, sonst ``None``.

    Maßgeblich ist das Buchungsjahr der **Gegenbuchung**, nicht das des
    Originals: das Original bleibt unverändert in seinem (auch abgeschlossenen)
    Jahr stehen, die Umkehr landet im offenen Jahr.
    """
    storno_date = storno_date or date.today()
    fy = locked_fiscal_year(storno_date)
    if fy is not None:
        return (
            f"Das Buchungsjahr {fy.year} ist abgeschlossen — am "
            f"{storno_date.strftime('%d.%m.%Y')} kann nicht storniert werden."
        )
    return None


def _storno_partner(original, reason, created_by_id, storno_date):
    """Gegenbuchung zu ``original``: Betrag negiert, Datum = Storno-Datum, sonst alles gleich."""
    return Booking(
        date=storno_date,
        account_id=original.account_id,
        amount=-Decimal(str(original.amount)),
        description=f"Storno: {original.description}",
        reference=original.reference,
        invoice_id=original.invoice_id,
        open_item_id=original.open_item_id,
        project_id=original.project_id,
        real_account_id=original.real_account_id,
        customer_id=original.customer_id,
        tax_rate=original.tax_rate,
        status=Booking.STATUS_VERBUCHT,
        storno_of_id=original.id,
        storno_reason=reason,
        storno_date=storno_date,
        group_id=original.group_id,
        created_by_id=created_by_id,
    )


def _mark_storniert(original, reason, storno_date):
    original.status = Booking.STATUS_STORNIERT
    original.storno_reason = reason
    original.storno_date = storno_date


def storno_booking(booking, reason, created_by_id, storno_date=None):
    """Storniert eine Einzelbuchung per Generalumkehr (siehe Modul-Docstring).

    Legt die Gegenbuchung mit dem Storno-Datum an und setzt das Original auf
    ``Storniert`` (Belege: die Verknüpfung bleibt als Nachweis). Prüfungen
    (Sammelbuchungs-Kind, schon storniert, :func:`storno_blocker`) macht der
    Aufrufer. Committet nicht; liefert die Gegenbuchung.
    """
    storno_date = storno_date or date.today()
    partner = _storno_partner(booking, reason, created_by_id, storno_date)
    db.session.add(partner)
    _mark_storniert(booking, reason, storno_date)
    db.session.flush()
    return partner


def storno_invoice_bookings(invoice, reason, created_by_id, storno_date=None):
    """Storniert alle wirksamen Buchungen einer Rechnung (Einzel- und Sammelbuchungen).

    Wird beim Stornieren einer Rechnung **nur** aufgerufen, wenn die Zahlung
    nie eingegangen ist (Rechnung irrtümlich als bezahlt erfasst — Schalter im
    Storno-Dialog), damit sie nicht als Phantom-Einnahme in den Auswertungen
    hängen bleibt. Eine echte Zahlung bleibt beim Storno stehen; die
    Rücküberweisung über die Gutschrift gleicht sie aus (sonst stünde die
    Rückzahlung doppelt in der Buchhaltung, siehe ``app/invoices/credit_note.py``).
    Jede betroffene Buchung wird per Generalumkehr storniert
    (:func:`storno_booking`), Sammelbuchungen gruppen-atomar über
    :func:`storno_booking_group`.

    Ist das Buchungsjahr des Storno-Datums abgeschlossen, wird **nichts**
    storniert und eine deutsche Fehlermeldung zurückgegeben; sonst ``None``.
    Die Funktion committet nicht — der Aufrufer ist dafür zuständig.
    """
    storno_date = storno_date or date.today()
    bookings = (
        Booking.query
        .filter(Booking.invoice_id == invoice.id)
        .filter(storno_filter())
        .all()
    )
    if not bookings:
        return None

    blocker = storno_blocker(storno_date)
    if blocker:
        return f"{blocker} Die Rechnung lässt sich daher nicht stornieren."

    seen_groups = set()
    for b in bookings:
        if b.group_id is not None:
            if b.group_id in seen_groups:
                continue
            seen_groups.add(b.group_id)
            group = db.session.get(BookingGroup, b.group_id)
            if group is not None:
                storno_booking_group(group, reason, created_by_id, storno_date)
            continue
        storno_booking(b, reason, created_by_id, storno_date)

    db.session.flush()
    return None


def storno_booking_group(group, reason, created_by_id, storno_date=None):
    """Storniert eine Sammelbuchung gruppen-atomar (ADR-002).

    Für *jedes* aktive Kind wird eine Gegenbuchung angelegt (Betrag negiert,
    Datum = Storno-Datum, ``storno_of_id`` gesetzt, Status ``Verbucht``, in
    derselben Gruppe), das Kind selbst
    wird auf ``Storniert`` gesetzt. Header wird ebenfalls als storniert
    markiert. Die Funktion committet nicht — Aufrufer ist für
    ``db.session.commit()`` verantwortlich.

    Eine verknüpfte Rechnung wird **nicht** automatisch storniert; das macht
    der Aufrufer analog zur heutigen ``booking_stornieren``-Kaskade weiter.
    """
    if group.status == BookingGroup.STATUS_STORNIERT:
        return []
    storno_date = storno_date or date.today()

    new_partners = []
    for child in group.children:
        if child.status == Booking.STATUS_STORNIERT:
            continue
        if child.storno_of_id is not None:
            continue
        partner = _storno_partner(child, reason, created_by_id, storno_date)
        db.session.add(partner)
        _mark_storniert(child, reason, storno_date)
        new_partners.append(partner)

    group.status = BookingGroup.STATUS_STORNIERT
    group.storno_reason = reason
    group.storno_date = storno_date
    db.session.flush()
    recompute_group_total(group.id)
    return new_partners
