"""Mapping von Flask-Endpoints zu Doku-Slugs.

Wird vom Help-Button in `app/templates/base.html` ueber den Context-Processor
in `app/__init__.py` ausgewertet. Unbekannte Endpoints fallen auf den
Doku-Index zurueck.
"""

ENDPOINT_TO_DOC = {
    # Dashboard
    "main.dashboard": "dashboard",

    # Stammdaten
    "customers.index":             "mitglieder",
    "customers.detail":            "mitglieder",
    "customers.new":               "mitglieder#anlegen",
    "customers.edit":              "mitglieder",
    "members.index":               "mitglieder#mitgliederliste",
    "members.print_view":          "mitglieder#mitgliederliste",
    "customers.import_upload":     "csv-import#kunden",
    "customers.import_preview":    "csv-import#kunden",
    "customers.import_result":     "csv-import#kunden",

    "properties.index":            "objekte",
    "properties.detail":           "objekte",
    "properties.new":              "objekte#anlegen",
    "properties.edit":             "objekte",
    "properties.import_upload":    "csv-import#objekte",
    "properties.import_preview":   "csv-import#objekte",
    "properties.import_result":    "csv-import#objekte",

    "meters.index":                "wasserzaehler",
    "meters.meter_new":            "wasserzaehler#zaehler-anlegen",
    "meters.meter_edit":           "wasserzaehler",
    "meters.meter_replace":        "wasserzaehler#wechsel",
    "meters.readings":             "wasserzaehler#ablesung",
    "meters.add_reading":          "wasserzaehler#ablesung",
    "meters.bulk_read":            "wasserzaehler#bulk",
    "meters.import_upload":        "wasserzaehler#csv-import",
    "meters.import_preview":       "wasserzaehler#csv-import",
    "meters.import_result":        "wasserzaehler#csv-import",
    "meters.meter_master_import_upload":  "csv-import#zaehler",
    "meters.meter_master_import_preview": "csv-import#zaehler",
    "meters.meter_master_import_result":  "csv-import#zaehler",
    "meters.swap_import_upload":   "csv-import#zaehlertausch",
    "meters.swap_import_preview":  "csv-import#zaehlertausch",
    "meters.swap_import_result":   "csv-import#zaehlertausch",

    # Zaehlertausch-Touren (Feature-Flag FEATURE_METER_TOURS)
    "meter_tours.due":             "zaehlertausch-touren",
    "meter_tours.index":           "zaehlertausch-touren#tour-planen",
    "meter_tours.detail":          "zaehlertausch-touren#unterwegs",
    "meter_tours.batch":           "zaehlertausch-touren#zettel-workflow",
    "meter_tours.notify":          "zaehlertausch-touren#ankuendigung",

    # Eigentuemerwechsel-Workflow
    "owner_change.start":          "eigentuemerwechsel",
    "owner_change.meters":         "eigentuemerwechsel#zaehlerstaende",
    "owner_change.member":         "eigentuemerwechsel#mitgliedschaft",
    "owner_change.settlement":     "eigentuemerwechsel#schlussrechnung",
    "owner_change.confirm":        "eigentuemerwechsel#bestaetigung",
    "owner_change.result":         "eigentuemerwechsel",

    # Rechnungen / OP
    "invoices.index":              "rechnungen",
    "invoices.detail":             "rechnungen#status",
    "invoices.einvoice_xml":       "e-rechnung",
    "invoices.new":                "rechnungen#einzeln",
    "invoices.edit":               "rechnungen",
    "invoices.generate":           "rechnungen#rechnungslauf",
    "invoices.billing_runs":       "rechnungen#rechnungslauf",
    "invoices.billing_run_detail": "rechnungen#rechnungslauf",
    "invoices.tariffs":            "rechnungen#tarife",
    "invoices.tariff_new":         "rechnungen#tarife",
    "invoices.tariff_edit":        "rechnungen#tarife",
    "invoices.email_settings":     "einstellungen#mail",
    "installments.index":          "teilrechnungen",
    "installments.period":         "teilrechnungen#berechnen",
    "installments.calculate":      "teilrechnungen#berechnen",

    # Buchhaltung
    "accounting.bookings":           "buchhaltung#buchungen",
    "accounting.booking_new":        "buchhaltung#buchungen",
    "accounting.booking_edit":       "buchhaltung#buchungen",
    "accounting.documents":          "belege",
    "accounting.document_detail":    "belege#beleg",
    "accounting.transfers":          "buchhaltung#umbuchungen",
    "accounting.transfer_new":       "buchhaltung#umbuchungen",
    "accounting.transfer_edit":      "buchhaltung#umbuchungen",
    "accounting.fiscal_years":       "buchhaltung#jahresabschluss",
    "accounting.fiscal_year_new":    "buchhaltung#jahresabschluss",
    "accounting.fiscal_year_close":  "buchhaltung#jahresabschluss",
    "accounting.fiscal_year_reopen": "buchhaltung#jahresabschluss",
    "accounting.real_accounts":      "buchhaltung#bankkonten",
    "accounting.real_account_new":   "buchhaltung#bankkonten",
    "accounting.real_account_edit":  "buchhaltung#bankkonten",
    "accounting.accounts":           "buchhaltung#kontenplan",
    "accounting.account_new":        "buchhaltung#kontenplan",
    "accounting.account_edit":       "buchhaltung#kontenplan",
    "accounting.open_items":         "buchhaltung#offene-posten",
    "accounting.open_item_invoice":  "buchhaltung#offene-posten",
    "accounting.report":             "buchhaltung",
    "accounting.ust":                "buchhaltung#ust-voranmeldung",

    # Leitungsnetz (Wasserleitungsplan)
    "network.index":               "leitungsnetz#karte",
    "network.print_view":          "leitungsnetz#drucken",
    "network.elements":            "leitungsnetz#elementliste",
    "network.feature_edit":        "leitungsnetz#elemente",
    "network.plans_index":         "leitungsnetz#plaene",
    "network.import_view":         "leitungsnetz#import",

    # Störungsjournal
    "incidents.index":             "stoerungsjournal",
    "incidents.detail":            "stoerungsjournal#detail",
    "incidents.map_view":          "stoerungsjournal#karte",
    "incidents.print_view":        "stoerungsjournal#bericht",

    # Rundschreiben & Notfall-Kommunikation
    "circulars.index":             "rundschreiben",
    "circulars.detail":            "rundschreiben",
    "circulars.recipients":        "rundschreiben#empfaenger",
    "circulars.map_select":        "rundschreiben#netzbereich",
    "circulars.send":              "rundschreiben#versand",

    # Schriftführung (nur WG-Modus)
    "schriftfuehrung.board_meetings": "schriftfuehrung#sitzungen",
    "schriftfuehrung.assemblies":     "schriftfuehrung#sitzungen",
    "schriftfuehrung.meeting_detail": "schriftfuehrung#tagesordnung",
    "schriftfuehrung.send":           "schriftfuehrung#einladungen",
    "schriftfuehrung.history":        "schriftfuehrung#versandprotokoll",
    "schriftfuehrung.protocol":       "schriftfuehrung#protokoll",
    "schriftfuehrung.resolutions":    "schriftfuehrung#beschluesse",
    "schriftfuehrung.archive":        "schriftfuehrung#schriftverkehr",

    # Plankostenrechnung (Tarifplanung + Verbrauchshistorie)
    "cost_planning.index":               "plankostenrechnung",
    "cost_planning.goal_detail":         "plankostenrechnung#tarifpakete",
    "cost_planning.goal_form":           "plankostenrechnung#ziele",
    "cost_planning.consumption_index":   "plankostenrechnung#verbrauch",
    "cost_planning.consumption_manual":  "plankostenrechnung#verbrauch-manuell",
    "cost_planning.goal_print":          "plankostenrechnung#beschlussvorlage",

    # Projekte
    "projects.index":              "projekte",

    # Mahnwesen
    "dunning.index":               "mahnwesen",
    "dunning.notices":             "mahnwesen#uebersicht",
    "dunning.notice_detail":       "mahnwesen#uebersicht",
    "dunning.notice_defer":        "mahnwesen#defer",
    "dunning.run":                 "mahnwesen#mahnlauf",
    "dunning.run_execute":         "mahnwesen#mahnlauf",
    "dunning.policies":            "mahnwesen#vorlagen",
    "dunning.policy_new":          "mahnwesen#vorlagen",
    "dunning.policy_edit":         "mahnwesen#vorlagen",

    # Stammdaten-Import (kombiniert)
    "import_csv.upload":           "csv-import#kombiniert",
    "import_csv.preview":          "csv-import#kombiniert",

    # SEPA-Lastschrift (Einzugslaeufe)
    "direct_debit.index":          "lastschrift",
    "direct_debit.new":            "lastschrift#einzug",
    "direct_debit.detail":         "lastschrift#nach-dem-einzug",

    # Verwaltung
    "settings.index":              "einstellungen",
    "settings.share_binding":      "einstellungen#anteile",
    "auth.users":                  "einstellungen#benutzer-rollen",
    "auth.user_new":               "einstellungen#benutzer-rollen",
    "auth.user_edit":              "einstellungen#benutzer-rollen",
    "auth.roles":                  "einstellungen#benutzer-rollen",
    "auth.role_new":               "einstellungen#benutzer-rollen",
    "auth.role_edit":              "einstellungen#benutzer-rollen",
    "data_transfer.index":         "einstellungen#datensicherung",
    "data_transfer.export_form":   "einstellungen#datensicherung",
    "data_transfer.import_form":   "einstellungen#datensicherung",

    # SaaS-Endpoints (existieren nur, wenn die SaaS-Blueprints registriert
    # sind — das Mapping schadet sonst nicht).
    "billing.index":               "abonnement",
    "support.index":               "faq",
    "support.new":                 "faq",
    "documents.index":             "dokumente",
    "documents.storage_overview":  "dokumente#speicheruebersicht",
    "backups.index":               "einstellungen#datensicherung",
    "api_admin.index":             "api-rest",
    "getting_started.index":       "erste-schritte",
    "datev.index":                 "datev-export",
    "datev.setup":                 "datev-export#einrichten",
    "invoice_layout.index":        "rechnungsdesign",
    "bank_import.index":           "buchhaltung",
}


def help_url_for(endpoint, base_url):
    """Baut die Help-URL fuer den aktuellen Request-Endpoint.

    - `endpoint` darf None sein (z.B. 404-Fall) — fallback auf Index.
    - `base_url` ist `app.config['HELP_BASE_URL']`. Leerer String =
      Help-Button deaktivieren (Caller checkt das Template-seitig).
    - Slug kann einen `#anchor`-Suffix enthalten — der wird unveraendert
      an die URL angehaengt.
    """
    if not base_url:
        return ""
    base = base_url.rstrip("/")
    slug = ENDPOINT_TO_DOC.get(endpoint or "", "")
    if not slug:
        return base
    return f"{base}/{slug}"
