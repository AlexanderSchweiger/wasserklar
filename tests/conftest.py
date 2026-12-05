import pytest
from flask import g
from sqlalchemy import text
from app import create_app
from app.extensions import db as _db


@pytest.fixture(scope="session")
def app(tmp_path_factory):
    """Erstellt die Flask-App einmalig für die gesamte Test-Session.

    ``PDF_DIR`` zeigt auf einen Temp-Ordner: Rechnungs-/Mahnungsdateien und das
    Dokumentenregister landen sonst im echten ``instance/`` der Entwicklungsumgebung.
    """
    _app = create_app("testing")
    tenant = tmp_path_factory.mktemp("tenant")
    _app.config["PDF_DIR"] = str(tenant / "pdfs")
    (tenant / "pdfs").mkdir()
    ctx = _app.app_context()
    ctx.push()
    if _is_postgres():
        # TEST_DATABASE_URL (CI-Matrix): eine Wegwerf-Datenbank, Reste eines
        # abgebrochenen Laufs vorher wegräumen. drop_all/DELETE in Tabellenreihenfolge
        # gehen hier nicht: invoice_items <-> dunning_notices ist ein FK-Zyklus.
        _reset_public_schema()
    _db.create_all()
    yield _app
    _db.session.remove()
    if _is_postgres():
        _reset_public_schema()
    else:
        _db.drop_all()
    ctx.pop()


def _is_postgres():
    return _db.engine.dialect.name == "postgresql"


def _reset_public_schema():
    with _db.engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))


@pytest.fixture(scope="function", autouse=True)
def clean_db(app):
    """Leert nach jedem Test alle Tabellen (Schema bleibt erhalten).

    ``session.remove()`` am Ende verwirft die Scoped-Session inkl. Identity-Map.
    Ohne das bleiben ORM-Objekte des Vortests als schwache Referenzen in der
    Identity-Map; werden sie zwischenzeitlich vom GC eingesammelt, versucht
    SQLAlchemy beim naechsten Query mit gleicher Primaerschluessel-Id ein
    Refresh auf das tote Objekt (``state.obj()`` → None) und wirft einen
    ``AttributeError``. Das aeusserte sich als reihenfolgeabhaengige Fehler
    (u.a. unter pytest-randomly). Der frische Session-Reset macht die Suite
    reihenfolge-robust.
    """
    yield
    _db.session.rollback()
    if _is_postgres():
        names = ", ".join(t.name for t in _db.metadata.sorted_tables)
        _db.session.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
    else:
        for table in reversed(_db.metadata.sorted_tables):
            _db.session.execute(table.delete())
    _db.session.commit()
    _db.session.remove()
    # Flask-Login cached den eingeloggten User in flask.g. Da der App-Context
    # session-scoped ist, ueberlebt g zwischen Tests — nach session.remove()
    # zeigt g._login_user auf einen detachten User und der naechste Request
    # wirft DetachedInstanceError beim Zugriff auf z.B. .role. Daher leeren.
    for _attr in ("_login_user", "_flask_login_user"):
        try:
            delattr(g, _attr)
        except (AttributeError, RuntimeError):
            pass


@pytest.fixture
def client(app):
    return app.test_client()


def _ensure_role(name, perms=()):
    """Test-Helper: idempotent eine Rolle anlegen.

    Nach jedem Test laeuft ``clean_db`` und leert auch die ``roles``-Tabelle.
    Tests, die User anlegen, muessen daher die benoetigte Rolle vorher
    re-seeden. ``User.role_id`` ist NOT NULL, ein blosses ``role="admin"``-
    Anlegen kracht — daher diese Hilfsfunktion.
    """
    from app.models import Role, RolePermission
    role = Role.query.filter_by(name=name).first()
    if role is None:
        role = Role(name=name, is_system=(name == "Admin"))
        _db.session.add(role)
        _db.session.flush()
        for key in perms:
            _db.session.add(RolePermission(role_id=role.id, permission_key=key))
        _db.session.commit()
    return role


@pytest.fixture
def admin_role(app):
    return _ensure_role("Admin")
