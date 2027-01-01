/* Samsite VDR report workbench: the faceted down-select.
 *
 * The Headline Stats toggle cards and the text input drive one combined Tabulator filter
 * (facets AND each other AND the text term). This file owns the filter (the input deliberately
 * does NOT use panel-table.js's id) and reaches the table through Tabulator.findTable once
 * panel-table.js has built it.
 *
 * The panel template holds no inline script: TAP 0.10 serves pages with a content security
 * policy that runs only scripts from /static/ or carrying the page's nonce, and a panel that
 * arrives by htmx cannot carry that nonce. So this file starts from the markup, once per
 * panel, on page load and when htmx adds a panel. The panel's id is read from the root's
 * data-ss-facets attribute.
 */
(function () {
  "use strict";

  var WORKBENCH = "[data-ss-facets]";

  function wire(root) {
    // The mark is an attribute, so a browser check can see that this file ran.
    if (root.hasAttribute("data-ss-facets-wired")) return;
    root.setAttribute("data-ss-facets-wired", "");
    var panelId = root.getAttribute("data-ss-facets");
    var mountSel = "#tap-table-mount-" + panelId;
    var TEXT_FIELDS = ["title", "resource", "source", "cve", "disposition", "pain"];
    var cards = root.querySelectorAll("[data-ss-facet]:not(.is-empty)");  // zero-count facets are inert
    var clears = root.querySelectorAll("[data-ss-facet-clear]");
    var input = root.querySelector("[data-ss-facet-filter]");
    var active = new Map();  // key -> {field, type, value}

    function getTable() {
      var tabulator = window.Tabulator;
      if (!(tabulator && tabulator.findTable)) return null;
      var found = tabulator.findTable(mountSel);
      return (found && found.length) ? found[0] : null;
    }
    // A row's own value for a field named by the markup; a name the row does not hold reads as undefined.
    function valueOf(row, name) {
      var held = Object.getOwnPropertyDescriptor(row, name);
      return held ? held.value : undefined;
    }
    function matches(row, f) {
      var v = valueOf(row, f.field);
      if (f.type === "eq") return String(v) === String(f.value);
      return v === true;  // bool
    }
    function apply() {
      var table = getTable();
      if (!table) return;
      var term = ((input && input.value) || "").trim().toLowerCase();
      var facets = Array.from(active.values());
      table.setFilter(function (row) {
        if (!facets.every(function (f) { return matches(row, f); })) return false;
        if (!term) return true;
        return TEXT_FIELDS.some(function (name) {
          var val = valueOf(row, name);
          return val != null && String(val).toLowerCase().indexOf(term) !== -1;
        });
      });
    }

    cards.forEach(function (card) {
      card.addEventListener("click", function () {
        var key = card.getAttribute("data-ss-facet");
        if (active.has(key)) { active.delete(key); card.classList.remove("is-active"); }
        else {
          active.set(key, {
            field: card.getAttribute("data-ss-facet-field"),
            type: card.getAttribute("data-ss-facet-type") || "bool",
            value: card.getAttribute("data-ss-facet-value"),
          });
          card.classList.add("is-active");
        }
        apply();
      });
    });
    clears.forEach(function (el) {
      el.addEventListener("click", function () {
        active.clear();
        cards.forEach(function (c) { c.classList.remove("is-active"); });
        apply();
      });
    });
    if (input) input.addEventListener("input", apply);

    // panel-table.js builds the Tabulator on htmx:afterSettle / DOMContentLoaded,
    // which may be after this file wires the panel, so poll briefly for it.
    var tries = 0;
    (function waitForTable() {
      if (getTable()) { apply(); return; }
      if (tries++ < 80) setTimeout(waitForTable, 50);
    })();
  }

  function start(root) {
    var scope = root && root.querySelectorAll ? root : document;
    if (scope.matches && scope.matches(WORKBENCH)) wire(scope);
    Array.prototype.slice.call(scope.querySelectorAll(WORKBENCH)).forEach(wire);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { start(document); });
  } else {
    start(document);
  }
  // A panel arrives by htmx after the page loaded.
  document.addEventListener("htmx:afterSettle", function (evt) { start(evt.target || document); });
})();
