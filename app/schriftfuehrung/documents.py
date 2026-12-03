"""PDF-/Word-Erzeugung für Einladungen und Protokolle.

PDF läuft über WeasyPrint (wie bei den Rechnungen — Import wird vom Aufrufer
mit ImportError/OSError-Fallback gekapselt); Word über python-docx. Das
Rechnungs-Design (Farben/Schrift, Briefkopf) wird wiederverwendet.

**Vorlage je Design:** ein Design darf eigene Vorlagen mitbringen
(``design["invitation_template"]`` bzw. ``design["protocol_template"]``, wie
``design["template"]`` bei der Rechnung) — die SaaS hängt so die quellstube-
Fassungen ein. Ohne Schlüssel gelten die neutralen Vorlagen unter
``schriftfuehrung/pdf/``. Zusätzlicher Kontext (z. B. E-Mail-Leiste, eigene
Fußzeile) kommt über ``app.letter_hooks``.

**Platzhalter:** Einleitungs- und Abschlusstext dürfen ``{anrede}`` und
``{name}`` enthalten (wie das Rundschreiben); sie werden je Empfänger ersetzt
(``personalize``).
"""
import io
import re
from datetime import date
from html import unescape

from flask import render_template
from markupsafe import escape

from app.letter_hooks import KIND_INVITATION, KIND_PROTOCOL, build_letter_context
from app.models import AppSetting, MeetingAttendance, MeetingResolution
from app.schriftfuehrung import constants
from app.invoices.design import get_design
from app.settings_service import (
    wg_settings, get_contact_info, get_contact_info_font_size,
    get_invoice_sender_address,
)

INVITATION_TEMPLATE = "schriftfuehrung/pdf/invitation.html"
PROTOCOL_TEMPLATE = "schriftfuehrung/pdf/protocol.html"

# Platzhalter in Einleitungs-/Abschlusstext (Hinweis im Sitzungsformular).
PLACEHOLDERS = [
    ("anrede", "Anredezeile, z. B. „Sehr geehrte Frau Huber“"),
    ("name", "Name des Empfängers, z. B. „Maria Huber“"),
]


def current_design():
    return get_design(AppSetting.get("invoice.design", "classic"))


def _template(design, key, default):
    return design.get(key) or default


def personalize(text, customer):
    """Ersetzt ``{anrede}``/``{name}`` in einem Einladungstext durch die Werte
    des Empfängers (``salutation_line``/``letter_name``).

    Der Text ist gesäubertes Rich-Text-HTML; die eingesetzten Werte werden
    escaped (ein Name mit ``<`` bleibt Text). Ohne Empfänger gilt die
    Sammelanrede."""
    if not text:
        return ""
    anrede = customer.salutation_line if customer is not None else "Sehr geehrte Damen und Herren"
    name = customer.letter_name if customer is not None else ""
    return (text.replace("{anrede}", str(escape(anrede)))
                .replace("{name}", str(escape(name))))


def wg_city():
    """Ort der Genossenschaft für „Ort, am …“ (strukturierte Anschrift, sonst aus
    der Kontaktadresse zerlegt); leer, wenn nicht erkennbar."""
    try:
        from app.einvoice.mapper import seller_address
        return seller_address()[2] or ""
    except Exception:  # noqa: BLE001 - nur Beschriftung, nie ein Abbruchgrund
        return ""


def german_date(value):
    """„20. März 2026“ (Monatsname nach Land, AT „Jänner“)."""
    from app.country import term
    months = [term("january"), "Februar", "März", "April", "Mai", "Juni", "Juli",
              "August", "September", "Oktober", "November", "Dezember"]
    return f"{value.day}. {months[value.month - 1]} {value.year}"


def address_lines(customer):
    """Anschrift zeilenweise (Straße / PLZ Ort / Land) — für das Fensterkuvert,
    nie als eine Zeile mit Kommas."""
    from app.country import is_foreign
    lines = []
    street = " ".join(p for p in (customer.strasse, customer.hausnummer) if p)
    city = " ".join(p for p in (customer.plz, customer.ort) if p)
    if street:
        lines.append(street)
    if city:
        lines.append(city)
    if is_foreign(customer.land):
        lines.append(customer.land)
    return lines


# ── PDF (WeasyPrint-HTML) ────────────────────────────────────────────────────

def render_invitation_html(meeting, customer, agenda_items, *, for_email=False, letter_date=None):
    """HTML einer einzelnen Einladung (für WeasyPrint), im Rechnungs-Stil.

    Die Labels werden explizit übergeben (nicht nur über den Blueprint-Context-
    Processor): der Druck läuft in der SaaS auch außerhalb von
    ``/schriftfuehrung``-Requests (Job-Dispatch bzw. Worker). ``for_email``:
    die Einladung geht als Mail-Anhang hinaus (reicht der Erweiterungspunkt an
    die Provider weiter). ``letter_date`` = Datum des Schreibens (Standard heute).
    """
    design = current_design()
    letter_date = letter_date or date.today()
    ctx = dict(
        meeting=meeting, customer=customer, agenda_items=agenda_items,
        sf_meeting_type_labels=constants.MEETING_TYPE_LABELS,
        design=design,
        contact_info=get_contact_info(),
        contact_info_font_size=get_contact_info_font_size(),
        sender_address=get_invoice_sender_address(),
        wg=wg_settings(),
        intro_html=personalize(meeting.intro_text, customer),
        closing_html=personalize(meeting.closing_text, customer),
        address_lines=address_lines(customer),
        letter_date=letter_date,
        letter_date_long=german_date(letter_date),
        meeting_date_long=german_date(meeting.meeting_date) if meeting.meeting_date else "",
        wg_city=wg_city(),
    )
    ctx.update(build_letter_context(KIND_INVITATION, customer, for_email=for_email))
    return render_template(_template(design, "invitation_template", INVITATION_TEMPLATE), **ctx)


def attendance_groups(attendances):
    """``[(label, [namen])]`` je Status (anwesend, entschuldigt, abwesend) — leere
    Gruppen fallen weg. Kompakter als eine Zeile je Person."""
    groups = []
    for status in (MeetingAttendance.STATUS_PRESENT, MeetingAttendance.STATUS_EXCUSED,
                   MeetingAttendance.STATUS_ABSENT):
        names = [a.customer.name if a.customer else "—"
                 for a in attendances if a.status == status]
        if names:
            groups.append((constants.ATTENDANCE_STATUS_LABELS[status], names))
    return groups


def quorum_text(quorum, protocol):
    """Ein Satz zur Beschlussfähigkeit (statt „beschlussfähig.“ und danach noch
    einmal der Satz zur Wartefrist)."""
    counts = (f"{quorum['present']} von {quorum['total']} eingeladenen "
              "Stimmberechtigten anwesend")
    if protocol is not None and protocol.reconvened:
        wait = (f" nach einer Wartefrist von {protocol.reconvene_wait_minutes} Minuten"
                if protocol.reconvene_wait_minutes else " nach einer Wartefrist")
        return ("Zur festgesetzten Zeit nicht beschlussfähig;" + wait
                + " erneut eröffnet und damit mit den Anwesenden beschlussfähig ("
                + counts + ").")
    return counts + (" — beschlussfähig." if quorum["is_quorate"] else " — nicht beschlussfähig.")


def render_protocol_html(meeting, protocol, attendances, resolutions, quorum):
    """HTML des Protokolls (für WeasyPrint): Kopf mit Anwesenheit/Quorum,
    Beschluss-Tabelle und narrativer Rich-Text.

    Labels werden explizit übergeben (wie bei der Einladung) — die Vorlage hängt
    damit nicht am Context-Processor des Blueprints."""
    design = current_design()
    top_numbers = {item.id: i for i, item in enumerate(meeting.agenda_items, start=1)}
    ctx = dict(
        meeting=meeting, protocol=protocol, attendances=attendances,
        resolutions=resolutions, quorum=quorum,
        design=design,
        contact_info=get_contact_info(),
        contact_info_font_size=get_contact_info_font_size(),
        wg=wg_settings(),
        sf_meeting_type_labels=constants.MEETING_TYPE_LABELS,
        sf_attendance_status_labels=constants.ATTENDANCE_STATUS_LABELS,
        sf_resolution_status_labels=constants.RESOLUTION_STATUS_LABELS,
        attendance_groups=attendance_groups(attendances),
        quorum_text=quorum_text(quorum, protocol),
        top_numbers=top_numbers,
        postponed=MeetingResolution.STATUS_POSTPONED,
        wg_city=wg_city(),
    )
    ctx.update(build_letter_context(KIND_PROTOCOL, None, for_email=False))
    return render_template(_template(design, "protocol_template", PROTOCOL_TEMPLATE), **ctx)


# ── Word (python-docx) ───────────────────────────────────────────────────────

_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_BLOCK_RE = re.compile(r"</(p|div|li)>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")


def html_to_text(html):
    """Wandelt das reduzierte Rich-Text-HTML (b/i/u/br/span) in reinen Text mit
    Zeilenumbrüchen — für die Word-Ausgabe (formatfrei, aber lesbar)."""
    if not html:
        return ""
    text = _BR_RE.sub("\n", html)
    text = _BLOCK_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    return unescape(text).strip()


def _meeting_when(meeting):
    parts = []
    if meeting.meeting_date:
        parts.append(meeting.meeting_date.strftime("%d.%m.%Y"))
    if meeting.start_time:
        t = meeting.start_time.strftime("%H:%M")
        if meeting.end_time:
            t += "–" + meeting.end_time.strftime("%H:%M")
        parts.append(t + " Uhr")
    return ", ".join(parts)


def build_invitation_docx(meeting, customer, agenda_items, type_label, *, letter_date=None):
    """Erzeugt eine Einladung als .docx (bytes) — Brief mit Briefkopf (Wortmarke +
    Kontaktinfo wie die Word-Rechnung), Empfänger, Datum, Termin, Agenda und
    Schlusstext. Schrift und Farben kommen aus dem Rechnungsdesign
    (``docx_font``, ``heading_color`` …), wie bei der Word-Rechnung; das Logo-Bild
    bleibt (wie dort) weg."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, Cm

    from app.invoices.document_service import (
        _hex_to_rgb, _parse_rich_text, _remove_table_borders,
    )

    design = current_design()
    font_name = design.get("docx_font", "Arial")
    text_rgb = _hex_to_rgb(design.get("text_color", "#333333"))
    muted_rgb = _hex_to_rgb(design.get("muted_color", "#666666"))
    heading_rgb = _hex_to_rgb(design.get("heading_color", "#333333"))
    accent_rgb = _hex_to_rgb(design.get("accent_color", "#333333"))
    letter_date = letter_date or date.today()

    doc = Document()
    section = doc.sections[0]
    section.top_margin = Cm(2)
    section.bottom_margin = Cm(2)
    section.left_margin = Cm(2.5)
    section.right_margin = Cm(2)

    style = doc.styles["Normal"]
    style.font.name = font_name
    style.font.size = Pt(11)
    style.font.color.rgb = text_rgb

    wg = wg_settings()
    contact_size = get_contact_info_font_size()

    # Briefkopf: links die Wortmarke (falls gepflegt), rechts die Kontaktinfo.
    header_tbl = doc.add_table(rows=1, cols=2)
    _remove_table_borders(header_tbl)
    header_tbl.columns[0].width = Cm(9.5)
    header_tbl.columns[1].width = Cm(7)
    left = header_tbl.cell(0, 0)
    left.paragraphs[0].clear()
    brand = wg.get("logo_text") or ("" if wg.get("logo") else wg.get("name") or "")
    if brand:
        run = left.paragraphs[0].add_run(brand)
        run.bold = True
        run.font.size = Pt(15)
        run.font.color.rgb = heading_rgb
        if wg.get("logo_text") and wg.get("logo_subtitle"):
            sub = left.add_paragraph().add_run(wg["logo_subtitle"])
            sub.font.size = Pt(8)
            sub.font.color.rgb = muted_rgb
    right = header_tbl.cell(0, 1)
    right.paragraphs[0].clear()
    first = True
    for line in _parse_rich_text(get_contact_info()):
        p = right.paragraphs[0] if first else right.add_paragraph()
        first = False
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        pf = p.paragraph_format
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)
        pf.line_spacing = 1.0
        for text, bold, italic, underline, run_size in line:
            run = p.add_run(text)
            run.font.size = Pt(run_size if run_size is not None else contact_size)
            run.font.color.rgb = accent_rgb
            run.bold, run.italic, run.underline = bold, italic, underline

    # Empfänger-Adressblock (zeilenweise wie auf der Rechnung).
    doc.add_paragraph()
    sender_return = get_invoice_sender_address()
    if sender_return:
        run = doc.add_paragraph().add_run(sender_return)
        run.font.size = Pt(7)
        run.font.color.rgb = muted_rgb
    addr = doc.add_paragraph()
    addr.add_run(customer.letter_name).bold = True
    for line in address_lines(customer):
        addr.add_run("\n" + line)

    # Datum des Schreibens (rechtsbündig).
    city = wg_city()
    dp = doc.add_paragraph()
    dp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    dp.add_run(f"{city}, {german_date(letter_date)}" if city else german_date(letter_date))

    # Überschrift (konfigurierbar; Default "Einladung zur <Typ>") + Termin/Ort.
    subj = doc.add_paragraph()
    run = subj.add_run(meeting.invitation_heading or f"Einladung zur {type_label}")
    run.bold = True
    run.font.size = Pt(16)
    run.font.color.rgb = heading_rgb
    when = _meeting_when(meeting)
    if when or meeting.location:
        meta = doc.add_paragraph()
        if when:
            meta.add_run("Termin: ").bold = True
            meta.add_run(when)
        if meeting.location:
            if when:
                meta.add_run("\n")
            meta.add_run("Ort: ").bold = True
            meta.add_run(meeting.location)

    # Einleitung (mit Platzhaltern).
    intro = html_to_text(personalize(meeting.intro_text, customer))
    if intro:
        doc.add_paragraph(intro)

    # Tagesordnung.
    head = doc.add_paragraph()
    head.paragraph_format.space_before = Pt(8)
    run = head.add_run("Tagesordnung")
    run.bold = True
    run.font.color.rgb = heading_rgb
    if not agenda_items:
        doc.add_paragraph("Die Tagesordnung wird gesondert bekannt gegeben.")
    for item in agenda_items:
        line = doc.add_paragraph(style="List Number")
        line.add_run(item.title)
        if item.description:
            sub = doc.add_paragraph()
            sub.paragraph_format.left_indent = Cm(1)
            r = sub.add_run(item.description)
            r.font.size = Pt(9.5)
            r.font.color.rgb = muted_rgb

    # Schlusstext (mit Platzhaltern).
    closing = html_to_text(personalize(meeting.closing_text, customer))
    if closing:
        doc.add_paragraph()
        doc.add_paragraph(closing)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
