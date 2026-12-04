/* WG Verwaltung — zentrale Client-Skripte.
   Wird im <head> mit defer geladen, laeuft also GENAU EINMAL pro Browser-Tab:
   durch hx-boost wird nur der <body> getauscht, dieser Script-Tag im <head>
   bleibt bestehen und wird nicht neu ausgewertet. Dadurch koennen Listener
   hier einmalig registriert werden, ohne doppelte Einhaengungen bei
   Seitenwechseln. */

(function () {
  // --- Widget-Initialisierer ------------------------------------------------

  function tomSelectScore(query) {
    var q = query.toLowerCase();
    return function (item) {
      var text = (item.text || '').toLowerCase();
      if (text.startsWith(q)) return 2;
      if (text.indexOf(q) >= 0) return 1;
      return 0;
    };
  }

  // Optionale Farb-Swatch-Darstellung: Selects, deren <option>s ein
  // data-color tragen (z.B. das Projekt-Feld der Buchung), bekommen einen
  // farbigen Punkt vor dem Text. Die Farbzuordnung wird einmalig aus dem DOM
  // gelesen, damit der Renderer nicht von TomSelect-Interna abhaengt.
  function colorSwatchRender(el) {
    var colorByValue = {};
    var hasColor = false;
    el.querySelectorAll('option[data-color]').forEach(function (o) {
      if (o.value) { colorByValue[o.value] = o.getAttribute('data-color'); hasColor = true; }
    });
    if (!hasColor) return null;
    function dot(color) {
      return '<span style="display:inline-block;width:.8rem;height:.8rem;border-radius:50%;'
        + 'flex:0 0 auto;background:' + color + ';margin-right:.45rem;vertical-align:middle;'
        + 'border:1px solid rgba(0,0,0,.15)"></span>';
    }
    return {
      option: function (data, escape) {
        var color = colorByValue[data.value];
        return '<div class="d-flex align-items-center py-1">'
          + (color ? dot(escape(color)) : '')
          + '<span>' + escape(data.text) + '</span></div>';
      },
      item: function (data, escape) {
        var color = colorByValue[data.value];
        return '<div class="d-flex align-items-center">'
          + (color ? dot(escape(color)) : '')
          + '<span>' + escape(data.text) + '</span></div>';
      }
    };
  }

  // In einem Modal die Dropdown-Liste an <body> haengen, sonst schneidet der
  // Modal-Overflow (besonders modal-dialog-scrollable) sie ab. App-weit gueltig.
  function dropdownParentFor(el) {
    return el.closest('.modal') ? 'body' : null;
  }

  // Async-Create fuer TomSelects mit data-create-url: tippt der Nutzer einen
  // neuen Namen, wird der Kontakt per POST im Hintergrund (mit leeren
  // Adressdaten) angelegt und sofort ausgewaehlt — ohne separates Modal.
  // data-create-type steuert is_customer/is_supplier (default: supplier).
  function makeCreateHandler(el) {
    var url = el.dataset.createUrl;
    var type = el.dataset.createType || 'supplier';
    return function (input, callback) {
      var name = (input || '').trim();
      if (!name) { callback(false); return; }
      var fd = new FormData();
      fd.append('name', name);
      fd.append('force', '1');   // Dubletten-Dialog ueberspringen (Inline-Flow)
      if (type === 'customer' || type === 'both') fd.append('is_customer', '1');
      if (type === 'supplier' || type === 'both') fd.append('is_supplier', '1');
      var form = el.closest('form');
      var csrf = form && form.querySelector('input[name="csrf_token"]');
      if (csrf) fd.append('csrf_token', csrf.value);
      fetch(url, {
        method: 'POST', body: fd, headers: {'X-Requested-With': 'XMLHttpRequest'}
      })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          if (data && data.ok) callback({value: String(data.id), text: data.name});
          else callback(false);
        })
        .catch(function () { callback(false); });
    };
  }

  // Aus einem gecachten/serialisierten DOM-Snapshot (htmx-History-Restore,
  // View-Transition, POST→Redirect auf dieselbe URL) kann ein bereits
  // gerendertes .ts-wrapper-DOM neben dem <select> zurueckbleiben, waehrend die
  // lebende .tomselect-Referenz am Element fehlt (frischer, aus einem HTML-
  // String deserialisierter Knoten). Der Guard `if (el.tomselect) return`
  // greift dann NICHT und es wird ein ZWEITES Widget daneben gebaut — das
  // beobachtete „doppelte Status-Dropdown". Vor dem Neuaufbau daher etwaige
  // Waisen-Wrapper entfernen. Idempotent: ohne Waisen passiert nichts.
  function removeOrphanTomSelect(el) {
    var sib;
    while ((sib = el.previousElementSibling) && sib.classList.contains('ts-wrapper')) sib.remove();
    while ((sib = el.nextElementSibling) && sib.classList.contains('ts-wrapper')) sib.remove();
    el.classList.remove('tomselected', 'ts-hidden-accessible');
  }

  // TomSelect 2.3 filtert beim Tippen erst refreshThrottle (300 ms) nach dem
  // letzten Tastendruck. Wird vorher gewaehlt (Klick, Enter, Tab), laeuft der
  // Timer trotzdem ab: refreshOptions -> open -> focus() holt den Fokus ins
  // schon verlassene Feld zurueck und oeffnet dort die Liste — wer flott
  // „Gir" + Tab tippt, landet wieder im vorigen Feld (Umbuchung: Ausgangskonto
  // ueberdeckt danach das Zielkonto). Den offenen Timer bei Auswahl und beim
  // Verlassen verwerfen. refreshTimeout ist TomSelect-intern (2.3.1 gepinnt).
  function dropPendingRefresh(ts) {
    var drop = function () {
      if (ts.refreshTimeout) {
        clearTimeout(ts.refreshTimeout);
        ts.refreshTimeout = null;
      }
    };
    ts.on('item_add', drop);
    ts.on('blur', drop);
  }

  function initTomSelects(root) {
    (root || document).querySelectorAll('select.tom-select').forEach(function (el) {
      if (el.tomselect) return;
      removeOrphanTomSelect(el);
      var cfg = {
        allowEmptyOption: true,
        selectOnTab: true,            // Tab waehlt die markierte Option + springt weiter
        score: tomSelectScore,
        dropdownParent: dropdownParentFor(el)
      };
      var render = colorSwatchRender(el) || {};
      if (el.dataset.createUrl) {
        cfg.create = makeCreateHandler(el);
        cfg.createOnBlur = false;   // nur bewusst per Enter/Tab/Klick, nicht beim Wegklicken
        render.option_create = function (data, escape) {
          return '<div class="create"><i class="fas fa-user-plus me-1"></i>'
            + '„' + escape(data.input) + '“ als neuen Kontakt anlegen</div>';
        };
      }
      if (Object.keys(render).length) cfg.render = render;
      dropPendingRefresh(new TomSelect(el, cfg));
    });
  }

  // TomSelect-Instanzen vor dem htmx-History-Snapshot zerstoeren. Sonst wird das
  // bereits gerenderte .ts-wrapper-DOM mitgecacht; beim Restore fehlt dem
  // Original-<select> die .tomselect-Referenz, der Guard greift nicht, und es
  // entsteht ein ZWEITES Widget daneben (das beobachtete „Doppelt-Anzeigen").
  function destroyTomSelects(root) {
    (root || document).querySelectorAll('select.tom-select, select.color-select').forEach(function (el) {
      if (el.tomselect) { try { el.tomselect.destroy(); } catch (e) {} }
    });
  }

  // htmx schreibt beim Swap die Attribute jedes Elements MIT id zweimal: erst
  // die des alten Knotens (damit CSS-Transitions vom alten Zustand starten),
  // dann am Ende des Settle-Schritts die aus der Server-Antwort. Dabei wird das
  // KOMPLETTE class-Attribut ersetzt — also auch die Klassen `tomselected` und
  // `ts-hidden-accessible`, die TomSelect im afterSwap-Init auf das Original-
  // <select> gesetzt hat (Settle laeuft NACH afterSwap). Das <select> ist danach
  // wieder sichtbar und steht als ZWEITES Dropdown neben dem TomSelect-Widget —
  // das beobachtete „doppelte Status-Dropdown" nach einem Statuswechsel.
  // Nach dem Settle daher die Verstecken-Klassen wieder aufsetzen. Bewusst nur
  // die Klassen (kein tabIndex o.ae.): das ist exakt der Zustand, den ein
  // frischer Init hinterlaesst. Idempotent — ohne Clobber passiert nichts.
  function restoreTomSelectHiding(root) {
    (root || document).querySelectorAll('select.tom-select, select.color-select').forEach(function (el) {
      if (el.tomselect) el.classList.add('tomselected', 'ts-hidden-accessible');
    });
  }

  function initColorSelects(root) {
    (root || document).querySelectorAll('select.color-select').forEach(function (el) {
      if (el.tomselect) return;
      removeOrphanTomSelect(el);
      new TomSelect(el, {
        allowEmptyOption: true,
        selectOnTab: true,
        controlInput: null,
        dropdownParent: el.closest('.modal') ? 'body' : null,
        render: {
          option: function (data, escape) {
            if (!data.value) return '<div class="py-1 px-2 text-muted">\u2013</div>';
            return '<div class="d-flex align-items-center py-1 px-2">'
              + '<span class="badge bg-' + escape(data.value) + ' text-' + escape(data.value) + '-fg" style="width:1.2rem;height:1.2rem;display:inline-block">&nbsp;</span>'
              + '<span class="ms-2">' + escape(data.text) + '</span></div>';
          },
          item: function (data, escape) {
            if (!data.value) return '<div class="text-muted">\u2013</div>';
            return '<div class="d-flex align-items-center">'
              + '<span class="badge bg-' + escape(data.value) + ' text-' + escape(data.value) + '-fg" style="width:1.2rem;height:1.2rem;display:inline-block">&nbsp;</span></div>';
          }
        }
      });
    });
  }

  // --- Filter-Leisten: Zuruecksetzen-Button nur bei aktivem Filter ----------

  // Felder tragen data-filter-field (+ optional data-filter-default, sonst
  // "" angenommen); der Reset-Link/-Button traegt data-filter-reset. Der
  // Server rendert den initialen Zustand schon korrekt (has_filter), aber
  // bei Seiten, deren Filter per htmx nur einen Ergebnis-Fragment-Container
  // neu laden (hx-target="#xyz-table" o.ae.), bleibt die Filterleiste selbst
  // unangetastet — der Reset-Button wuerde also nie erscheinen/verschwinden,
  // wenn der Nutzer tippt/waehlt, ohne dass die ganze Seite neu laedt. Diese
  // Funktion haelt ihn stattdessen rein client-seitig synchron. Bei Seiten
  // mit vollem hx-boost-Seitenwechsel ist sie ein no-op-aehnliches Extra
  // (der Server liefert nach jedem Submit ohnehin einen frischen Zustand).
  // Checkboxen tragen ihren "an"-Wert fest in .value — dort zaehlt .checked
  // gegen data-filter-default="true" (Default sonst: unchecked).
  function syncFilterResets() {
    var active = false;
    document.querySelectorAll('[data-filter-field]').forEach(function (f) {
      if (f.type === 'checkbox') {
        if (f.checked !== (f.dataset.filterDefault === 'true')) active = true;
        return;
      }
      var def = f.dataset.filterDefault || '';
      if ((f.value || '').trim() !== def) active = true;
    });
    document.querySelectorAll('[data-filter-reset]').forEach(function (el) {
      el.classList.toggle('d-none', !active);
    });
  }

  // --- Boost-Ausschluss fuer Downloads / externe Links ----------------------

  // Pfad-/Query-Muster, bei denen der Server eine Datei ausliefert
  // (PDF/DOCX/ZIP/CSV/XLSX/Excel-Downloads, Backup-Export usw.).
  // Achtung: "/export/" oder "/backups/" alleine (SaaS-Index-Seiten) bleiben
  // geboostet — ausgeschlossen werden nur nicht-fuehrende Pfadsegmente wie
  // "/accounting/.../export".
  var DL_PATH_RX = new RegExp(
      '(?:^|\\/)(?:pdf|pdfs|docx|xlsx|csv|zip|excel)(?:[\\/?#]|$)' +
      '|\\/bulk[-_][^\\/?#]+(?:[\\/?#]|$)' +
      '|\\/download(?:[-_][^\\/?#]*)?(?:[\\/?#]|$)' +
      '|\\/[^\\/?#]+\\/(?:export|backup|backups)(?:[\\/?#]|$)',
      'i'
  );
  var DL_QUERY_RX = /[?&]fmt=(pdf|docx|csv|xlsx|excel)/i;

  function looksLikeDownload(href) {
    if (!href) return false;
    return DL_PATH_RX.test(href) || DL_QUERY_RX.test(href);
  }

  function isExternal(href) {
    if (!href) return false;
    if (/^https?:\/\//i.test(href)) {
      return href.indexOf(window.location.origin) !== 0;
    }
    return false;
  }

  function isBoosted(el) {
    var cur = el;
    while (cur && cur.nodeType === 1) {
      var v = cur.getAttribute && cur.getAttribute('hx-boost');
      if (v === 'false') return false;
      if (v === 'true') return true;
      cur = cur.parentElement;
    }
    return false;
  }

  // --- Globaler Lade-Spinner ------------------------------------------------

  var pending = 0;
  var timer = null;

  function spinnerShow() {
    if (timer) return;
    timer = setTimeout(function () {
      var el = document.getElementById('global-spinner');
      if (el) el.classList.add('active');
    }, 300);
  }
  function spinnerHide() {
    clearTimeout(timer);
    timer = null;
    var el = document.getElementById('global-spinner');
    if (el) el.classList.remove('active');
  }
  function spinnerStart() { if (++pending === 1) spinnerShow(); }
  function spinnerEnd()   { if (--pending <= 0) { pending = 0; spinnerHide(); } }
  function spinnerReset() { pending = 0; spinnerHide(); }

  // --- Event-Listener (einmalig im head, bleiben ueber hx-boost-Swaps) -----

  // VOR jedem Swap die TomSelects im Ziel zerstoeren. Sonst bleiben — speziell
  // bei dropdownParent:'body' (Modal) — die ans <body> gehaengten Dropdown-
  // Listen als Waisen zurueck, wenn htmx den alten Formularinhalt ersetzt
  // (z.B. Fehler-Redisplay). Folge sonst: das neu gebaute Feld oeffnet eine
  // leere/kaputte Liste (nur Scrollbalken). Danach baut afterSwap frisch auf.
  document.addEventListener('htmx:beforeSwap', function (e) {
    if (e.detail && e.detail.target) destroyTomSelects(e.detail.target);
  });

  // Nach jedem HTMX-Swap (Boost oder Inline) Widgets neu initialisieren.
  document.addEventListener('htmx:afterSwap', function (e) {
    initTomSelects(e.detail.target);
    initColorSelects(e.detail.target);
  });

  // Nach dem Settle das von htmx zurueckgeschriebene class-Attribut reparieren
  // (siehe restoreTomSelectHiding). Bewusst ueber das ganze Dokument statt ueber
  // e.detail.target: bei outerHTML-Swaps ist das Ziel nicht zuverlaessig der
  // Container des betroffenen <select>, und die Pruefung kostet nichts.
  document.addEventListener('htmx:afterSettle', function () {
    restoreTomSelectHiding(document);
  });

  // Reset-Button-Sichtbarkeit bei jeder Feldaenderung nachziehen (siehe
  // syncFilterResets oben) — 'input' fuer Textsuche waehrend des Tippens,
  // 'change' fuer Selects/Datumsfelder.
  document.addEventListener('input', function (e) {
    if (e.target.matches && e.target.matches('[data-filter-field]')) syncFilterResets();
  });
  document.addEventListener('change', function (e) {
    if (e.target.matches && e.target.matches('[data-filter-field]')) syncFilterResets();
  });

  // Selbstheilung des Lade-Spinners nach einer geboosteten Voll-Navigation.
  // Der pending-Counter (s.u.) ueberlebt hx-boost-Swaps, das #global-spinner-
  // Element NICHT — es liegt im getauschten <body>. Faellt waehrend einer
  // (langsamen) Navigation ein Hintergrund-Request mit dem Body-Swap zusammen,
  // wird sein ausloesendes Element abgekoppelt; dessen htmx:afterRequest feuert
  // dann auf dem detachten Element und erreicht document nie -> spinnerEnd
  // bleibt aus -> pending haengt > 0 -> der 300ms-Timer setzt .active auf den
  // frischen Spinner, der nie wieder entfernt wird (Vollbild-Overlay haengt).
  // Da nach einem Body-Swap ohnehin die fertige Seite steht, ist ein Nav-
  // Spinner hier immer obsolet: Counter + Timer hart zuruecksetzen, Overlay weg.
  // NUR fuer den Body-Swap (geboostete Navigation) — Fragment-/Badge-Swaps
  // duerfen einen WAEHREND einer langsamen Navigation laufenden Spinner nicht
  // vorzeitig abraeumen.
  document.addEventListener('htmx:afterSwap', function (e) {
    var t = e && e.detail && e.detail.target;
    if (t && t.tagName === 'BODY') spinnerReset();
  });

  // Scroll-Sperre eines weggetauschten Modals aufheben. Bootstrap setzt beim
  // Oeffnen `modal-open` + inline `overflow:hidden; padding-right` auf <body>
  // und nimmt beides erst in hidden.bs.modal wieder weg. hx-boost tauscht aber
  // nur den INHALT des <body> — die Attribute bleiben. Verschwindet ein offenes
  // (oder gerade schliessendes) Modal mit dem Swap (Formular im Modal mit
  // Redirect, Link im Modal, Zurueck bei offenem Dialog), feuert hidden.bs.modal
  // nie: die Seite laesst sich nicht mehr scrollen, bis zum harten Reload, und
  // zwar auf JEDER folgenden Seite. Daher nach jedem Swap: ist kein Modal mehr
  // offen oder in Animation, Reste wegraeumen. `_isShown` setzt Bootstrap
  // synchron in show() — ein gerade erst geoeffnetes Modal (Auto-Open-Skript
  // der neuen Seite) wird also nicht angetastet; `_isTransitioning` schuetzt
  // das regulaere Schliessen nach einem Modal-Submit (Row-Swap + Close), das
  // sonst mitten in der Ausblende-Animation den Backdrop verloere.
  function modalStateReset() {
    var modals = document.querySelectorAll('.modal');
    for (var i = 0; i < modals.length; i++) {
      var inst = window.bootstrap && window.bootstrap.Modal &&
                 window.bootstrap.Modal.getInstance(modals[i]);
      if (modals[i].classList.contains('show')) return;
      if (inst && (inst._isShown || inst._isTransitioning)) return;
    }
    document.querySelectorAll('.modal-backdrop').forEach(function (el) { el.remove(); });
    var b = document.body;
    if (!b) return;
    b.classList.remove('modal-open');
    b.style.removeProperty('overflow');
    b.style.removeProperty('padding-right');
    // Von Bootstraps ScrollBarHelper gemerkte Ausgangswerte — stehen sie
    // noch, stellt der naechste Modal-Close sie wieder her.
    b.removeAttribute('data-bs-overflow');
    b.removeAttribute('data-bs-padding-right');
  }
  document.addEventListener('htmx:afterSettle', modalStateReset);
  document.addEventListener('htmx:historyRestore', modalStateReset);

  // Vor dem History-Snapshot: den Lade-Spinner aus dem Bild nehmen. htmx
  // speichert die alte Seite, WAEHREND die Navigation noch laeuft (vor dem
  // Swap und vor htmx:afterRequest) — bei jeder Navigation ueber 300 ms steht
  // .active also im Schnappschuss. Beim Zurueck/Vorwaerts kam das Vollbild-
  // Overlay damit wieder und blieb stehen, sobald der Reset im historyRestore
  // nicht mehr griff. Nur die Klasse: Counter und Timer laufen normal weiter,
  // htmx:afterRequest bzw. der Body-Swap raeumen sie gleich danach ab.
  // Eigener Listener, damit ein Fehler beim TomSelect-Abbau ihn nicht aufhaelt.
  document.addEventListener('htmx:beforeHistorySave', function () {
    var el = document.getElementById('global-spinner');
    if (el) el.classList.remove('active');
  });

  // Vor dem History-Snapshot: TomSelects abbauen, damit kein gerendertes
  // Widget-DOM in den Cache wandert (sonst Doppel-Init beim Zurueck/Vorwaerts).
  document.addEventListener('htmx:beforeHistorySave', function () {
    destroyTomSelects(document);
  });

  // Nach einem History-Restore (Cache-Hit ODER Server-Reload) die Widgets auf
  // dem wiederhergestellten, sauberen DOM frisch aufbauen.
  document.addEventListener('htmx:historyRestore', function () {
    initTomSelects(); initColorSelects();
  });
  document.addEventListener('htmx:historyCacheMissLoad', function () {
    initTomSelects(); initColorSelects();
  });

  // Spinner fuer HTMX-Requests (inkl. geboosteten Navigationen).
  // Ein abgebrochener Request (ein frueherer Listener hat htmx:beforeRequest
  // per preventDefault gestoppt, z.B. „Ungespeicherte Aenderungen — Seite
  // trotzdem verlassen?“ → Abbrechen) bekommt nie ein htmx:afterRequest:
  // gezaehlt wuerde er den Spinner fuer immer stehen lassen.
  document.addEventListener('htmx:beforeRequest', function (e) {
    if (e.defaultPrevented) return;
    spinnerStart();
  });
  document.addEventListener('htmx:afterRequest',  spinnerEnd);

  // fetch()-Monkey-Patch (fuer E-Mail-Versand, Test-Mail etc.)
  // Opt-out per `fetch(url, {..., spinner: false})` fuer Aufrufe mit eigenem
  // Fortschritts-UI (Serienversand, siehe _bulk_send_helpers.html) — sonst
  // liegt das Vollbild-Overlay ueber genau der Tabelle, die den Fortschritt
  // zeigt. Der unbekannte Init-Key wird vom nativen fetch ignoriert.
  var _fetch = window.fetch;
  window.fetch = function (input, init) {
    if (init && init.spinner === false) return _fetch.apply(this, arguments);
    spinnerStart();
    return _fetch.apply(this, arguments).finally(spinnerEnd);
  };

  // Capture-Phase: geboostete Klicks auf Download-/Externe-Links abfangen,
  // damit HTMX nicht versucht, eine Binary-Response in den Body zu swappen.
  // stopImmediatePropagation verhindert, dass HTMX's Element-Listener feuert;
  // die Browser-Default-Action (href folgen / Datei laden) bleibt erhalten.
  // Bewusst KEIN Spinner: bei Content-Disposition-Downloads erfolgt kein
  // Seitenwechsel, ein Spinner wuerde bis zum Fallback-Timer haengen;
  // fuer externe Links zeigt der Browser selbst den Ladezustand.
  document.addEventListener('click', function (e) {
    var link = e.target.closest && e.target.closest('a[href]');
    if (!link) return;
    if (!isBoosted(link)) return;
    var href = link.getAttribute('href') || '';
    var needsNative =
      href === '' || href.charAt(0) === '#' ||
      href.indexOf('javascript:') === 0 ||
      href.indexOf('mailto:') === 0 ||
      href.indexOf('tel:') === 0 ||
      link.target === '_blank' ||
      link.hasAttribute('download') ||
      isExternal(href) ||
      looksLikeDownload(href);
    if (!needsNative) return;
    e.stopImmediatePropagation();
  }, true);

  // Dasselbe fuer Formulare: Download-Submits (Bulk-PDF, Files-Download-Zip,
  // Report-Excel etc.) und externe Ziele muessen nativ durchgereicht werden.
  // File-Uploads brauchen aber den Spinner als User-Feedback waehrend der
  // Upload-Zeit.
  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (!form || form.tagName !== 'FORM') return;
    if (!isBoosted(form)) return;
    // Formulare mit eigenem hx-post/-get/... (Modal-Formulare) sind keine
    // geboosteten Navigationen: htmx MUSS sie abfangen, auch wenn sie ein
    // File-Input tragen (Beleg-Picker im Buchungsformular). Sonst geht das
    // Submit nativ als GET an die aktuelle Seite (Filter statt Speichern).
    if (form.hasAttribute('hx-post') || form.hasAttribute('hx-put') ||
        form.hasAttribute('hx-patch') || form.hasAttribute('hx-delete') ||
        form.hasAttribute('hx-get')) return;
    var action = form.getAttribute('action') || '';
    // formaction auf Submit-Buttons beruecksichtigen
    var submitter = e.submitter;
    if (submitter && submitter.getAttribute('formaction')) {
      action = submitter.getAttribute('formaction');
    }
    var hasFileUpload = !!form.querySelector('input[type="file"]');
    var isDownload = looksLikeDownload(action);
    var isExt = isExternal(action);
    if (!hasFileUpload && !isDownload && !isExt) return;
    e.stopImmediatePropagation();
    // Nur bei Upload Spinner zeigen — Download-Response und externe
    // Navigationen brauchen keinen Modal-Blocker.
    if (hasFileUpload && !isDownload) {
      spinnerStart();
      setTimeout(spinnerEnd, 30000);
    }
  }, true);

  // Zurueck/Vorwaerts-Navigation: Spinner ist nach einem pageshow nie
  // legitim aktiv — Seite wurde gerade frisch (oder aus bfcache) angezeigt.
  // Immer hart resetten, nicht nur bei e.persisted: bei einem hx-boost
  // "Zurueck" mit history-cache-miss feuert HTMX einen internen Fetch ueber
  // loadHistoryFromServer, der den htmx:beforeRequest/afterRequest-Lifecycle
  // NICHT durchlaeuft → unser `pending` wuerde nie dekrementiert, der
  // Spinner haengt.
  window.addEventListener('pageshow', spinnerReset);

  // HTMX-History-Restore (hx-boost Zurueck/Vorwaerts, sowohl Cache-Hit als
  // auch Cache-Miss). Setzt den Spinner zurueck, falls in dem Loch zwischen
  // popstate und Body-Swap noch eine alte Request-Spur haengt.
  document.addEventListener('htmx:historyRestore', spinnerReset);
  document.addEventListener('htmx:historyCacheMissLoad', spinnerReset);

  // Erst-Init, nachdem alle defer-Scripte (TomSelect, HTMX) geladen sind.
  // defer-Scripte laufen vor DOMContentLoaded; daher beim Erst-Lauf einmal
  // triggern und zusaetzlich auf das Event hoeren, falls HTML noch parst.
  function firstInit() {
    initTomSelects();
    initColorSelects();
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', firstInit, { once: true });
  } else {
    firstInit();
  }
})();
