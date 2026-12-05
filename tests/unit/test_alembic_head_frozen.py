"""Head-Wächter der Wartungslinie (ADR-005): das Schema ist eingefroren.

Die Open-Source-Version 1.52.x bekommt keine Migration mehr. Ihr Schema bei der
Schnitt-Revision R0 ist der Vertrag mit der gehosteten Version: deren „Export für die
Open-Source-Version“ rechnet die Daten genau auf dieses Schema herunter. Eine neue
Migration hier bräche diesen Export — der Test scheitert deshalb, sobald der
Alembic-Head nicht mehr R0 ist.
"""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

R0 = "b2e6d4a8c3f1"


def test_alembic_head_is_frozen_at_r0():
    migrations = Path(__file__).resolve().parents[2] / "migrations"
    cfg = Config()
    cfg.set_main_option("script_location", str(migrations))
    heads = ScriptDirectory.from_config(cfg).get_heads()
    assert heads == [R0], (
        f"Alembic-Head ist {heads}, erwartet {R0}. Die Wartungslinie bekommt keine Migrationen "
        "(ADR-005) — neue Funktionen und Schemaänderungen gehören in die gehostete Version.")
