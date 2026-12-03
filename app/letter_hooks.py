"""Erweiterungspunkt fuer zusaetzlichen Template-Kontext beim Rendern von
Briefen: Sitzungseinladung, Protokoll und Rundschreiben.

Gegenstueck zu ``app.invoices.render_hooks`` (Rechnung). Das OSS liefert die
Briefe ohne Zusatzkontext; eine aufsetzende Schicht (SaaS) kann z. B. die
„Schriftverkehr per E-Mail?"-Leiste, eigene Fusszeilen oder Pflichtangaben
beisteuern, ohne den Render-Pfad zu forken.

Provider-Signatur: ``fn(kind, customer, *, for_email) -> dict | None``

* ``kind`` — ``"invitation"``, ``"protocol"`` oder ``"circular"``.
* ``customer`` — Empfaenger (beim Protokoll ``None``; in der Vorschau ein
  nicht gespeicherter Musterkontakt ohne ``id``).
* ``for_email`` — der Brief geht als Mail-Anhang hinaus (Inhalte, die nur auf
  Papier Sinn ergeben, weglassen).

Ein fehlschlagender Provider wird geloggt und uebersprungen — er darf den Brief
nie verhindern.
"""
from __future__ import annotations

from typing import Callable, Optional

KIND_INVITATION = "invitation"
KIND_PROTOCOL = "protocol"
KIND_CIRCULAR = "circular"

_PROVIDERS: list[Callable[..., Optional[dict]]] = []


def register_letter_context_provider(fn: Callable[..., Optional[dict]]) -> None:
    if fn not in _PROVIDERS:
        _PROVIDERS.append(fn)


def reset_letter_context_providers() -> None:
    """Nur fuer Tests / wiederholte App-Erzeugung."""
    _PROVIDERS.clear()


def build_letter_context(kind: str, customer, *, for_email: bool = False) -> dict:
    """Sammelt den Zusatzkontext aller registrierten Provider."""
    ctx: dict = {}
    for fn in _PROVIDERS:
        try:
            extra = fn(kind, customer, for_email=for_email)
        except Exception:  # noqa: BLE001 - ein Provider darf den Brief nicht verhindern
            from flask import current_app
            current_app.logger.exception("Brief-Context-Provider fehlgeschlagen")
            extra = None
        if extra:
            ctx.update(extra)
    return ctx
