"""(De-)Serialisierung des Datentransfers: Uhrzeiten überleben den Rundlauf.

Regression: ``meetings.start_time``/``end_time`` (``Time``) wurden als String
zurückgegeben; SQLite lehnt beim Insert alles außer ``time``-Objekten ab, jeder
Import mit Sitzungen brach dort ab (vom OSS-Rundlauf der SaaS gefunden).
"""

from datetime import date, time
from decimal import Decimal

from sqlalchemy import Column, Date, Numeric, Time

from app.data_transfer.serializers import decode_value, encode_value


def test_time_round_trip():
    col = Column("start_time", Time)
    raw = encode_value(time(19, 30))
    assert raw == "19:30:00"
    assert decode_value(col, raw) == time(19, 30)


def test_time_with_seconds_and_old_exports():
    col = Column("end_time", Time)
    # ältere Exporte: json.dumps-Fallback schrieb ebenfalls isoformat()
    assert decode_value(col, "20:45:00") == time(20, 45)
    assert decode_value(col, "07:05:09") == time(7, 5, 9)
    assert decode_value(col, None) is None


def test_date_and_decimal_unchanged():
    assert decode_value(Column("d", Date), encode_value(date(2026, 3, 1))) == date(2026, 3, 1)
    assert decode_value(Column("n", Numeric(10, 2)), encode_value(Decimal("1.50"))) == Decimal("1.50")
