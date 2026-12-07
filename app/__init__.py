import os
from flask import Flask, current_app
from config import config


def create_app(config_name=None):
    if config_name is None:
        config_name = os.environ.get("FLASK_ENV", "default")

    # instance_path defaultet auf <package_root>/instance. Im SaaS-Stack liegt
    # das OSS-Paket aber unter /app/wasserklar/, waehrend das persistente Volume
    # bei /app/instance gemountet ist — ohne Override schriebe die App auf das
    # ephemere Container-FS und verloere alle Tenant-PDFs/Backups beim Redeploy.
    # WASSERKLAR_INSTANCE_PATH (absolut) biegt instance_path auf das Volume.
    instance_path = os.environ.get("WASSERKLAR_INSTANCE_PATH") or None
    app = Flask(__name__, instance_relative_config=True, instance_path=instance_path)
    app.config.from_object(config[config_name])

    # SECRET_KEY-Haertung: in produktiven Configs (Staging/Production, d.h. nicht
    # DEBUG und nicht TESTING) darf NICHT der oeffentlich bekannte Dev-Default
    # (oder ein leerer Wert aus fehlgeschlagener Env-Interpolation) greifen.
    # SECRET_KEY signiert Session-Cookies UND alle itsdangerous-Tokens
    # (Passwort-Reset; im SaaS zusaetzlich Invite-/Self-Service-/Opt-In-Tokens).
    # Lokales OSS-Standalone-Dev (DEBUG) und die Tests bleiben unberuehrt.
    _secret = app.config.get("SECRET_KEY")
    if not app.config.get("DEBUG") and not app.config.get("TESTING"):
        if not _secret or _secret == "dev-secret-change-in-production":
            raise RuntimeError(
                "SECRET_KEY ist in Produktion nicht (sicher) gesetzt. Einen "
                "starken Zufallswert via Umgebungsvariable setzen, z.B.:\n"
                "  python -c \"import secrets; print(secrets.token_hex(32))\""
            )

    # Verzeichnisse sicherstellen
    os.makedirs(app.instance_path, exist_ok=True)
    os.makedirs(app.config["PDF_DIR"], exist_ok=True)

    # Extensions initialisieren
    from app.extensions import db, login_manager, mail, migrate, csrf
    db.init_app(app)
    login_manager.init_app(app)
    mail.init_app(app)
    migrate.init_app(app, db)

    # Belegablage: Upload-Obergrenze je Request (bewusst nicht global — der Daten-Import
    # nimmt grosse ZIPs an). MUSS vor csrf.init_app stehen: der CSRF-Schutz liest das
    # Formular schon in seinem before_request, danach waere die Grenze wirkungslos.
    from flask import request as _doc_request

    # Upload-Endpunkte des Dokumentenregisters → Seite, auf die ein zu grosser Upload zurueckfuehrt.
    _DOCUMENT_UPLOADS = {
        "accounting.document_upload": "accounting.documents",
        "schriftfuehrung.archive_upload": "schriftfuehrung.archive",
        "schriftfuehrung.protocol_upload": None,          # zurueck zur Sitzung (Referrer)
    }

    @app.before_request
    def _limit_document_uploads():
        if _doc_request.method == "POST" and _doc_request.endpoint in _DOCUMENT_UPLOADS:
            _doc_request.max_content_length = (int(app.config["DOCUMENT_MAX_UPLOAD_MB"]) + 1) * 1024 * 1024

    csrf.init_app(app)

    # Blueprints registrieren
    from app.auth import bp as auth_bp
    app.register_blueprint(auth_bp)

    from app.customers import bp as customers_bp
    app.register_blueprint(customers_bp)

    from app.members import bp as members_bp
    app.register_blueprint(members_bp)

    from app.properties import bp as properties_bp
    app.register_blueprint(properties_bp)

    from app.meters import bp as meters_bp
    app.register_blueprint(meters_bp)

    from app.meter_tours import bp as meter_tours_bp
    app.register_blueprint(meter_tours_bp)

    from app.owner_change import bp as owner_change_bp
    app.register_blueprint(owner_change_bp)

    from app.periods import bp as periods_bp
    app.register_blueprint(periods_bp)

    from app.invoices import bp as invoices_bp
    app.register_blueprint(invoices_bp)

    from app.accounting import bp as accounting_bp
    app.register_blueprint(accounting_bp)

    from app.projects import bp as projects_bp
    app.register_blueprint(projects_bp)

    from app.main import bp as main_bp
    app.register_blueprint(main_bp)

    from app.import_csv import bp as import_csv_bp
    app.register_blueprint(import_csv_bp)

    from app.settings import bp as settings_bp
    app.register_blueprint(settings_bp)

    from app.dunning import bp as dunning_bp
    app.register_blueprint(dunning_bp)

    from app.data_transfer import bp as data_transfer_bp
    app.register_blueprint(data_transfer_bp)

    from app.bank_import import bp as bank_import_bp
    app.register_blueprint(bank_import_bp)

    from app.network import bp as network_bp
    app.register_blueprint(network_bp)

    from app.incidents import bp as incidents_bp
    app.register_blueprint(incidents_bp)

    from app.schriftfuehrung import bp as schriftfuehrung_bp
    app.register_blueprint(schriftfuehrung_bp)

    from app.circulars import bp as circulars_bp
    app.register_blueprint(circulars_bp)

    from app.cost_planning import bp as cost_planning_bp
    app.register_blueprint(cost_planning_bp)

    from app.notes import bp as notes_bp
    app.register_blueprint(notes_bp)

    from app.direct_debit import bp as direct_debit_bp
    app.register_blueprint(direct_debit_bp)

    from app.installments.routes import bp as installments_bp
    app.register_blueprint(installments_bp)
    # Belegtitel der Teilrechnung beeinflusst gesperrte Belege (Render-Cache).
    from app.invoices.render_cache import register_render_keys
    from app.installments.terms import RENDER_KEYS as _installment_render_keys
    register_render_keys(app, *_installment_render_keys)

    # hx-boost-Navigationen (base.html: <body hx-boost="true">) senden
    # sowohl "HX-Request: true" als auch "HX-Boosted: true". Unsere Routen
    # verwenden "HX-Request" als Signal fuer Partial-Fragment-Antworten
    # (z.B. _table.html bei Filter-Input). Bei geboosteten Voll-Navigationen
    # muss aber die komplette Seite inkl. base.html-Layout zurueckkommen,
    # sonst verschwindet das Sidebar-Menu. Daher "HX-Request" entfernen,
    # wenn "HX-Boosted" gesetzt ist — existierende Route-Checks sehen dann
    # einen normalen GET und rendern das volle Template.
    # Dasselbe gilt fuer "HX-History-Restore-Request": Fehlt eine Seite beim
    # Zurueck/Vorwaerts im History-Cache, laedt htmx sie per XHR nach (mit
    # "HX-Request", aber ohne "HX-Boosted") und ersetzt damit den ganzen
    # <body>. Ohne diese Ausnahme kam bei Listen nur das Tabellen-Fragment
    # zurueck — die Seite stand ohne Seitenleiste da.
    from flask import request as _request

    @app.before_request
    def _strip_hx_request_on_boost():
        if (_request.headers.get("HX-Boosted")
                or _request.headers.get("HX-History-Restore-Request")):
            _request.environ.pop("HTTP_HX_REQUEST", None)

    # Jinja2-Filter für deutsche Zahlenformatierung
    def de_number(value, decimals=2, signed=False):
        """Formatiert eine Zahl im deutschen Format (z. B. 1.250,90).

        signed=True erzwingt ein explizites +/- Vorzeichen.
        """
        try:
            num = float(value)
            if signed and num >= 0:
                formatted = f"+{num:,.{decimals}f}"
            else:
                formatted = f"{num:,.{decimals}f}"
            # Python verwendet Komma als Tausender und Punkt als Dezimal → tauschen
            return formatted.replace(",", "X").replace(".", ",").replace("X", ".")
        except (TypeError, ValueError):
            return value

    app.jinja_env.filters["de_number"] = de_number

    def de_price(value, decimals=2):
        """Preis je m³ im deutschen Format mit den Nachkommastellen der
        Gebührenart — nie weniger, als der Preis hat (``price_format``)."""
        from app.invoices.price_format import LEGACY_PLACES, price_places
        if value is None:
            return ""
        if not isinstance(decimals, int):    # fehlt (Altdaten, Undefined/None): wie bisher
            decimals = LEGACY_PLACES
        return de_number(value, price_places(value, decimals))

    app.jinja_env.filters["de_price"] = de_price

    # Jinja-Globals fuer per-entity import preview macros (ROW_* status vocabulary).
    # The meter-reading import_preview.html passes its own status_badge/status_row_class
    # as render-kwargs and shadows these globals locally — no regression there.
    from app.imports.common import (
        status_badge as _status_badge,
        status_row_class as _status_row_class,
    )
    app.jinja_env.globals["status_badge"] = _status_badge
    app.jinja_env.globals["status_row_class"] = _status_row_class

    # Jinja-Global fuer Pagination: erzeugt URLs mit ueberlagerten Query-Args
    # (siehe app/pagination.py + templates/_pagination.html).
    from app.pagination import page_url as _page_url
    app.jinja_env.globals["page_url"] = _page_url

    # Berechtigungs-Liste fuer Rollen-Formular + Permission-Konstanten in Templates.
    from app.auth.permissions import ALL_PERMISSIONS as _ALL_PERMISSIONS
    app.jinja_env.globals["ALL_PERMISSIONS"] = _ALL_PERMISSIONS

    # Produkt-/Markenname fuer Templates (Footer etc.). OSS-Default aus der
    # Config; der SaaS-Layer setzt APP_BRAND_NAME um und re-injiziert den Global.
    app.jinja_env.globals["app_brand_name"] = app.config["APP_BRAND_NAME"]

    # WG-Domaene (Mandant-Typ Wassergenossenschaft): Label-/Badge-Dicts +
    # Funktions-Label-Helper fuer Formulare und Listen.
    from app.wg import (
        STATUS_LABELS as _wg_status_labels,
        STATUS_BADGE as _wg_status_badge,
        function_label as _wg_function_label,
        function_keys_ordered as _wg_function_keys_ordered,
    )
    app.jinja_env.globals["wg_status_labels"] = _wg_status_labels
    app.jinja_env.globals["wg_status_badge"] = _wg_status_badge
    # wg_function_labels kommt je Request aus inject_org_type (Begriffe je
    # Land: Obmann/Vorsitzender, Kassier/Kassierer …).
    app.jinja_env.globals["wg_function_label"] = _wg_function_label
    app.jinja_env.globals["wg_function_keys_ordered"] = _wg_function_keys_ordered

    # Anteilsbuch (Anteile am Mitglied): Beschriftung + Badge je Eintragsart.
    from app.wg_shares import KIND_BADGE as _share_kind_badge
    from app.wg_shares import KIND_LABELS as _share_kind_labels
    app.jinja_env.globals["wg_share_kind_labels"] = _share_kind_labels
    app.jinja_env.globals["wg_share_kind_badge"] = _share_kind_badge
    # Anteilsbuch der Liegenschaft: Anlass-/Art-Beschriftung + Badge je Eintrag.
    from app.property_shares import entry_badge as _prop_share_badge
    from app.property_shares import entry_label as _prop_share_label
    app.jinja_env.globals["property_share_label"] = _prop_share_label
    app.jinja_env.globals["property_share_badge"] = _prop_share_badge

    def _share_area_rule_for_templates():
        """Regel "Flaeche je Anteil" fuer den Browser-Vorschlag (oder None)."""
        from app.settings_service import share_area_rule
        rule = share_area_rule()
        if not rule:
            return None
        plain = format(rule["per_share"].normalize(), "f")
        return {"per_share": plain, "per_share_text": plain.replace(".", ","),
                "rounding": rule["rounding"]}
    app.jinja_env.globals["share_area_rule"] = _share_area_rule_for_templates

    # Tarif-Staffel und -Bedingung als Text (Tarifliste, Laufdetail).
    from app.invoices.tariff_spec import (condition_text, levels_text,
                                          minimum_short_text, minimum_text)
    app.jinja_env.globals["tariff_levels_text"] = levels_text
    app.jinja_env.globals["tariff_condition_text"] = condition_text
    app.jinja_env.globals["tariff_minimum_text"] = minimum_text
    app.jinja_env.globals["tariff_minimum_short_text"] = minimum_short_text

    # Liefer-/Leistungsangabe einer Rechnung (Beschriftung, Text).
    from app.invoices.services import service_display
    app.jinja_env.globals["invoice_service_display"] = service_display

    # USt-Anteil einer Buchung mit Vorzeichen (Storno-Gegenbuchung negativ).
    from app.accounting.services import signed_booking_tax
    app.jinja_env.globals["signed_booking_tax"] = signed_booking_tax

    # Nummernkreise am Kontakt (Kunden-/Mitgliedsnummer, Lieferantennummer):
    # Beschriftung je WG-Status + Formular-Kontext (Vorschlag, Schutz).
    from app.customers.numbers import (number_label as _contact_number_label,
                                       form_context as _contact_number_context)
    app.jinja_env.globals["contact_number_label"] = _contact_number_label
    app.jinja_env.globals["contact_number_context"] = _contact_number_context

    # Adress-Land: ``{% if customer.land is foreign_country %}`` druckt das Land
    # nur bei Auslandsanschriften (Inland = Land des Mandanten, app/country.py).
    from app.country import (is_foreign as _is_foreign_country,
                             map_config as _map_config, term as _country_term)
    app.jinja_env.tests["foreign_country"] = _is_foreign_country
    # ``term()`` auch als Global: per ``{% from … import %}`` geladene Makro-
    # Dateien bekommen keinen Context-Processor-Kontext (Schriftführung).
    # Im normalen Render-Kontext ueberschattet ihn inject_country (schneller,
    # weil das Profil dort nur einmal je Request aufgeloest wird).
    app.jinja_env.globals["term"] = _country_term
    # Karten-Konfiguration je Land (Basiskarten/Startausschnitt) fuer
    # _map_config.html -> static/js/basemaps.js.
    app.jinja_env.globals["map_config"] = _map_config

    # Steuersatz-Anzeige ("7 %", "7 % – ermäßigt") fuer Auswahllisten/Tabellen.
    from app.tax_service import (default_label as _tax_rate_label,
                                 display_label as _tax_rate_display)
    app.jinja_env.globals["tax_rate_label"] = _tax_rate_label
    app.jinja_env.globals["tax_rate_display"] = _tax_rate_display
    from app.tax_service import tax_rates as _tax_rate_options
    app.jinja_env.globals["tax_rate_options"] = _tax_rate_options
    # Gepflegte Wasser-USt des Mandanten (sonst Länder-Default AT 10 / DE 7).
    from app.tax_service import water_tax_rate as _water_tax_rate
    app.jinja_env.globals["water_tax_rate"] = _water_tax_rate

    # Individuelle Gebuehren (Kunde/Objekt): Formularzeilen + Anzeige.
    from app.invoices.charges import (minimum_override_rows as _minimum_rows,
                                      override_form_rows as _override_rows,
                                      overrides_display as _overrides_display)
    app.jinja_env.globals["charge_override_rows"] = _override_rows
    app.jinja_env.globals["minimum_override_rows"] = _minimum_rows
    app.jinja_env.globals["charge_overrides_display"] = _overrides_display

    # Notiz-Helfer als Jinja-Globals: Detailseiten/Dashboard rendern ihr Panel
    # via ``hx-trigger=load`` (kein Direkt-Query noetig), aber die Zeilen-Pins in
    # Listen ziehen ihre Notizen ueber ``notes_by_entity_for`` in EINER Query je
    # Tabelle (kein N+1). ``notes_for`` ist der Single-Entity-Fallback fuer den
    # Row-Swap (eine Zeile, keine Map vorhanden). Beide sind reine Lese-Helfer.
    from app.notes import services as _notes_svc
    app.jinja_env.globals["notes_by_entity_for"] = _notes_svc.notes_by_entity_for
    app.jinja_env.globals["notes_for"] = _notes_svc.notes_for

    # Belegablage: Bueroklammer-Pins in Buchungslisten (eine Abfrage je Tabelle), Groessenformat.
    from app.documents import service as _documents_svc
    app.jinja_env.globals["document_counts_for"] = _documents_svc.counts_by_entity
    app.jinja_env.filters["filesize"] = _documents_svc.format_size

    # Übergabe an die Steuerberatung: Zuordnungsfelder (Sachkonto, Steuerschlüssel) und
    # Menüpunkte erscheinen nur, wenn eine Erweiterung ein Format angemeldet hat und der
    # Mandant es eingeschaltet hat (siehe app/accounting/handover.py).
    from app.accounting import handover as _handover
    app.jinja_env.globals["handover_active"] = _handover.is_active
    app.jinja_env.globals["handover_format_info"] = _handover.active_format_info
    app.jinja_env.globals["handover_formats"] = _handover.available_formats
    app.jinja_env.globals["handover_default_tax_keys"] = _handover.default_tax_keys

    # Festschreiben je Voranmeldungszeitraum: „änderbar bis …“ an offenen Buchungen.
    from app.accounting import posting as _posting
    app.jinja_env.globals["posting_open_hint"] = _posting.open_hint
    app.jinja_env.globals["posting_lock_date"] = _posting.booking_lock_date
    app.jinja_env.globals["posting_late_entry"] = _posting.late_entry_context

    # Zu grosser Upload (Request ueber der Grenze, siehe _limit_document_uploads): deutsche
    # Meldung, fuer fetch (Beleg-Upload) als JSON, sonst als Hinweis auf der Belegseite.
    from flask import flash as _flash, jsonify as _jsonify, redirect as _redirect, url_for as _url_for

    @app.errorhandler(413)
    def _request_too_large(_error):
        message = f"Die Datei ist größer als {app.config['DOCUMENT_MAX_UPLOAD_MB']} MB."
        best = _doc_request.accept_mimetypes
        if best.accept_json and not best.accept_html:
            return _jsonify(ok=False, error=message), 413
        _flash(message, "danger")
        target = _DOCUMENT_UPLOADS.get(_doc_request.endpoint, "accounting.documents")
        if target is None:
            return _redirect(_doc_request.referrer or _url_for("schriftfuehrung.archive"))
        return _redirect(_url_for(target))

    # Context Processor: WG-Einstellungen in alle Templates injizieren
    @app.context_processor
    def inject_wg_settings():
        from app.settings_service import wg_settings
        try:
            return dict(wg=wg_settings())
        except Exception:
            return dict(wg={})

    # Context Processor: Mandant-Typ in alle Templates injizieren. ``is_wg``
    # schaltet die genossenschafts-spezifischen Felder/Spalten/Filter (Default
    # True = Wassergenossenschaft, da das der Standardfall der App ist).
    @app.context_processor
    def inject_org_type():
        from app.settings_service import (org_type, is_wassergenossenschaft,
                                          shares_on_person)
        from app.wg import FUNCTION_LABELS, function_labels
        try:
            return dict(org_type=org_type(), is_wg=is_wassergenossenschaft(),
                        shares_on_person=shares_on_person(),
                        wg_function_labels=function_labels())
        except Exception:
            from app.wg import ORG_COOPERATIVE
            return dict(org_type=ORG_COOPERATIVE, is_wg=True,
                        shares_on_person=False,
                        wg_function_labels=FUNCTION_LABELS)

    # Context Processor: Länderprofil des Mandanten (app/country.py) — Defaults
    # wie Landname, Eichfrist-Hinweis, Rechnungs-Pflichtangaben-Beschriftungen.
    @app.context_processor
    def inject_country():
        from app import country as _country
        try:
            prof = _country.current_profile()
        except Exception:
            prof = _country.PROFILES[_country.DEFAULT_COUNTRY]
        return dict(country=prof,
                    term=lambda key: _country.term(key, prof.code))

    # Context Processor: E-Rechnung an/aus (Einstellungen). Aus = Kontaktformular,
    # Filter und Badges blenden alles E-Rechnungs-Spezifische aus.
    @app.context_processor
    def inject_einvoice_enabled():
        from app.einvoice.service import is_enabled
        try:
            return dict(einvoice_enabled=is_enabled())
        except Exception:
            return dict(einvoice_enabled=True)

    # Menuepunkt „Lastschrift-Einzug“ nur, wenn Lastschrift genutzt wird — als
    # Funktion (nicht Context-Processor), damit nur die Seitenleiste die Abfrage zahlt.
    def direct_debit_nav_visible():
        from app.direct_debit.services import nav_visible
        try:
            return nav_visible()
        except Exception:
            return False

    app.jinja_env.globals["direct_debit_nav_visible"] = direct_debit_nav_visible

    # Teilrechnungen (app/installments/): Menuepunkt + Beschriftungen.
    def installments_enabled():
        from app.installments.terms import is_enabled
        try:
            return is_enabled()
        except Exception:
            return False

    def _installment_word():
        from app.installments.terms import installment_word
        return installment_word()

    def _installment_title():
        from app.installments.terms import installment_title
        return installment_title()

    def installment_summary(invoice):
        from app.installments.settlement import summary
        try:
            return summary(invoice)
        except Exception:
            current_app.logger.exception("Teilrechnungs-Zusammenfassung fehlgeschlagen")
            return None

    def invoice_display_items(invoice):
        from app.installments.settlement import display_items
        return display_items(invoice)

    app.jinja_env.globals["installments_enabled"] = installments_enabled
    app.jinja_env.globals["installment_word"] = _installment_word

    def _installment_words():
        from app.installments.terms import installment_words
        return installment_words()

    app.jinja_env.globals["installment_words"] = _installment_words
    app.jinja_env.globals["installment_title"] = _installment_title
    app.jinja_env.globals["installment_summary"] = installment_summary
    app.jinja_env.globals["invoice_display_items"] = invoice_display_items

    def editable_items(invoice):
        from app.invoices.routes import editable_items as _editable
        return _editable(invoice)

    app.jinja_env.globals["editable_items"] = editable_items

    def mandate_reference_hint(customer):
        from app.direct_debit.notice import mandate_reference_hint as _hint
        try:
            return _hint(customer)
        except Exception:
            return "automatisch"

    app.jinja_env.globals["mandate_reference_hint"] = mandate_reference_hint

    # Context Processor: OSS-Version fuer Footer/About — SaaS-Layer
    # ueberschreibt den Footer-Block selbst und kombiniert mit saas_version.
    @app.context_processor
    def inject_oss_version():
        from app.__version__ import __version__
        return dict(oss_version=__version__)

    # Context Processor: Massenversand-Pause (ms) fuers frontend-getriebene
    # serielle Massenmailing. 0 beim Plattform-Relay (Vollgas), sonst die
    # konfigurierte Drossel fuer eigenen SMTP. Siehe
    # settings_service.bulk_mail_delay_ms.
    @app.context_processor
    def inject_bulk_mail_delay():
        from app.settings_service import bulk_mail_delay_ms, BULK_MAIL_DELAY_DEFAULT_S
        try:
            return dict(bulk_mail_delay_ms=bulk_mail_delay_ms())
        except Exception:
            return dict(bulk_mail_delay_ms=int(BULK_MAIL_DELAY_DEFAULT_S * 1000))

    # Context Processor: flag setzen, wenn mindestens ein USt-pflichtiges Jahr existiert
    @app.context_processor
    def inject_vat_flag():
        try:
            from app.models import FiscalYear
            has_vat = FiscalYear.query.filter_by(is_vat_liable=True).first() is not None
            return dict(has_vat_fiscal_year=has_vat)
        except Exception:
            return dict(has_vat_fiscal_year=False)

    # WASSERKLAR_MAIL_KEY-Warnung: ohne Key kann das DB-gespeicherte
    # SMTP-Passwort nicht entschluesselt werden. Hart-failen will man nicht
    # (Erststart ohne Mail-Konfig soll laufen), aber lautlos schweigen auch
    # nicht. Wenn in der DB schon ein verschluesseltes Passwort liegt, kommt
    # spaeter beim send_mail() ein RuntimeError aus _fernet() — der ist
    # absichtlich nicht abgefangen.
    if not app.config.get("WASSERKLAR_MAIL_KEY"):
        app.logger.warning(
            "WASSERKLAR_MAIL_KEY ist nicht gesetzt — gespeicherte SMTP-Passwoerter "
            "koennen nicht entschluesselt werden. Generieren: "
            "python -c \"from cryptography.fernet import Fernet; "
            "print(Fernet.generate_key().decode())\""
        )

    # Mail-Einstellungen aus DB laden (überschreibt .env-Werte)
    with app.app_context():
        try:
            from app.settings_service import apply_mail_settings
            apply_mail_settings()
        except Exception:
            pass  # DB noch nicht initialisiert (Erststart)

        # Offene Buchungen der Vortage als "Verbucht" markieren (Catch-up beim Start,
        # falls der Scheduler-Container um Mitternacht nicht lief)
        try:
            from app.accounting.services import auto_post_bookings
            auto_post_bookings()
        except Exception:
            pass  # DB noch nicht initialisiert (Erststart)

    # CLI-Befehle
    from cli import register_commands
    register_commands(app)

    return app
