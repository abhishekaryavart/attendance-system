"""
_audit_width_probe.py — Audit page table-width runtime probe
============================================================
Run from project root:

    python _audit_width_probe.py --label before
    python _audit_width_probe.py --label after  --width 1600 --height 900

What it does
------------
1. Imports the REAL desktop Flask app (desktop_app.main.app) — the same app
   the desktop EXE runs — and starts it on 127.0.0.1:5057.
2. Registers one extra diagnostic route (/__probe/audit) AT RUNTIME that
   renders the real audit.html template while bypassing only the login gate.
   No source file, no backend/API route is modified.
3. Opens the page in PyWebView (WebView2/Edge Chromium — the exact runtime
   the frozen EXE uses) and measures the rendered width of every element in
   the ancestor chain of .table-container / #auditTable, plus page-level
   horizontal-scroll state.
4. Prints a summary and writes the raw JSON to
   _audit_width_<label>_w<width>.json for before/after comparison.

Diagnostic only — safe to delete.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


# ── JS measured inside the real page (synchronous; returns a JSON string) ─────
MEASURE_JS = r"""
(() => {
  const R = el => { const b = el.getBoundingClientRect();
                    return {x: Math.round(b.x), w: Math.round(b.width),
                            rectW: Math.round(b.width)}; };
  const S = el => getComputedStyle(el);

  const mc = document.querySelector('.main-content');
  const tc = document.querySelector('.table-container');
  const tbl = document.getElementById('auditTable');
  if (!mc || !tc || !tbl) {
    return JSON.stringify({error: 'elements missing',
                           mc: !!mc, tc: !!tc, tbl: !!tbl});
  }

  // Full ancestor chain of .table-container with every width-related prop
  const chain = [];
  let el = tc;
  while (el) {
    const s = S(el), b = el.getBoundingClientRect();
    const cls = (typeof el.className === 'string' && el.className.trim())
                ? '.' + el.className.trim().split(/\s+/).join('.') : '';
    chain.push({
      sel: el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + cls,
      rectW: Math.round(b.width),
      cssWidth: s.width, cssMinWidth: s.minWidth, cssMaxWidth: s.maxWidth,
      display: s.display, boxSizing: s.boxSizing,
      overflowX: s.overflowX, overflowY: s.overflowY,
      flex: s.flex, alignSelf: s.alignSelf, alignItems: s.alignItems,
      clientW: el.clientWidth, scrollW: el.scrollWidth
    });
    el = el.parentElement;
  }

  const siblingW = sel => { const e = document.querySelector(sel);
                            return e ? Math.round(e.getBoundingClientRect().width) : null; };

  const out = {
    viewport: {w: window.innerWidth, h: window.innerHeight,
               dpr: window.devicePixelRatio},
    page: {
      docClientW: document.documentElement.clientWidth,
      docScrollW: document.documentElement.scrollWidth,
      bodyScrollW: document.body.scrollWidth,
      hScroll: document.documentElement.scrollWidth >
               document.documentElement.clientWidth
    },
    mainContent: Object.assign(R(mc), {
      clientW: mc.clientWidth, scrollW: mc.scrollWidth,
      overflowX: S(mc).overflowX, padL: S(mc).paddingLeft, padR: S(mc).paddingRight
    }),
    siblings: {
      headerBar:   siblingW('.header-bar'),
      statsGrid:   siblingW('.stats-grid'),
      filters:     siblingW('.filters-section')
    },
    tableContainer: Object.assign(R(tc), {
      clientW: tc.clientWidth, scrollW: tc.scrollWidth,
      cssWidth: S(tc).width, cssMaxWidth: S(tc).maxWidth,
      overflowX: S(tc).overflowX, overflowY: S(tc).overflowY,
      hScroll: tc.scrollWidth > tc.clientWidth
    }),
    table: Object.assign(R(tbl), {
      offsetW: tbl.offsetWidth,
      cssWidth: S(tbl).width, cssMinWidth: S(tbl).minWidth,
      tableLayout: S(tbl).tableLayout
    }),
    columns: [...tbl.querySelectorAll('thead th')].map(th => ({
      t: th.textContent.trim().slice(0, 14),
      w: Math.round(th.getBoundingClientRect().width)
    })),
    chain: chain
  };
  // Positive → table is NARROWER than its scroll container's visible area
  out.tableGap = out.tableContainer.clientW - out.table.offsetW;
  // Positive → .table-container is narrower than .main-content content box
  out.containerGap = (out.mainContent.clientW -
                      parseInt(out.mainContent.padL) -
                      parseInt(out.mainContent.padR)) - out.tableContainer.rectW;
  return JSON.stringify(out);
})()
"""

# ── Self-measurement script for headless Edge (?selftest=1) ──────────────────
# Writes MEASURE_JS result into <pre id="probe-out">; re-measures after data
# loads so the final dumped DOM contains post-render widths.
SELFTEST_SCRIPT = (
    "<script>\n(function () {\n"
    "  function measure() {\n"
    "    try {\n"
    "      var pre = document.getElementById('probe-out');\n"
    "      if (!pre) { pre = document.createElement('pre'); pre.id = 'probe-out';\n"
    "                  document.body.appendChild(pre); }\n"
    "      pre.textContent = " + "MEASURE_PLACEHOLDER" + ";\n"
    "    } catch (e) {\n"
    "      var pre2 = document.getElementById('probe-out');\n"
    "      if (!pre2) { pre2 = document.createElement('pre'); pre2.id = 'probe-out';\n"
    "                   document.body.appendChild(pre2); }\n"
    "      pre2.textContent = JSON.stringify({error: String(e)});\n"
    "    }\n"
    "  }\n"
    "  measure();\n"
    "  var tries = 0;\n"
    "  var iv = setInterval(function () {\n"
    "    tries++;\n"
    "    var rows = document.querySelectorAll('#auditTbody tr').length;\n"
    "    if (rows > 1 || tries > 40) { clearInterval(iv); measure(); }\n"
    "  }, 250);\n"
    "  window.addEventListener('load', measure);\n"
    "})();\n</script>\n"
).replace("MEASURE_PLACEHOLDER", "(" + MEASURE_JS.strip() + ")")

# ── The real desktop app (same object the EXE's run_desktop_app uses) ─────────
from desktop_app.main import app as desktop_app  # noqa: E402

PROBE_PORT = int(os.getenv("AUDIT_PROBE_PORT", "5057"))
PROBE_PATH = "/__probe/audit"
OLD_PROBE_PATH = "/__probe/audit_old"          # renders EXE-bundled stale template
OLD_CSS_PATH = "/__probe/style_old.css"        # serves EXE-bundled stale stylesheet
OLD_DIR = os.path.join(ROOT, "_extracted_exe") # extracted from dist/AttendanceSystem.exe


def _register_probe_route() -> None:
    """Register diagnostic routes on the desktop app AT RUNTIME (not in source)."""
    existing = {r.rule for r in desktop_app.url_map.iter_rules()}

    # ── Realistic mock data so the table renders like production ──────────────
    # (replaces the two proxy view functions only inside THIS diagnostic process)
    import random
    from datetime import datetime, timedelta

    _random = random.Random(42)
    _actions = ["TEACHER_LOGIN_SUCCESS", "TEACHER_LOGIN_FAILED", "ATTENDANCE_MARKED",
                "SCHOOL_APPROVED", "QR_SESSION_STARTED", "PASSWORD_CHANGED",
                "SETTINGS_UPDATED", "USER_CREATED", "EXPORT_EXCEL", "ROLE_PERMISSION_CHANGED"]
    _cats = ["AUTHENTICATION", "ATTENDANCE", "SCHOOL_MANAGEMENT", "SECURITY",
             "USER_MANAGEMENT", "SYSTEM", "NOTIFICATION"]
    _results = ["SUCCESS", "FAILURE", "WARNING", "BLOCKED"]
    _sevs = ["INFO", "INFO", "INFO", "WARNING", "HIGH", "CRITICAL"]
    _base_ts = datetime(2026, 9, 29, 9, 0, 0)

    def _mock_rows(n: int = 50) -> list:
        rows = []
        for i in range(n):
            ts = _base_ts - timedelta(minutes=7 * i)
            rows.append({
                "id": str(_random.getrandbits(128)),
                "created_at": ts.strftime("%Y-%m-%dT%H:%M:%S+05:30"),
                "action": _random.choice(_actions),
                "category": _random.choice(_cats),
                "result": _random.choice(_results),
                "severity": _random.choice(_sevs),
                "user_id": ("00000000-0000-0000-0000-000000000000" if i % 7 == 0
                            else str(_random.getrandbits(128))),
                "ip_address": f"10.52.131.{_random.randint(2, 250)}",
                "request_path": "/api/attendance/mark",
                "http_method": "POST", "http_status": 200,
                "details": {"probe": "row", "index": i},
            })
        return rows

    def _mock_logs():  # noqa: ANN202
        from flask import jsonify
        return jsonify({"data": _mock_rows(),
                        "pagination": {"page": 1, "pages": 3, "total": 150}})

    def _mock_stats():  # noqa: ANN202
        from flask import jsonify
        return jsonify({"total_events": 1523, "successful_logins": 421,
                        "failed_logins": 17, "attendance_events": 980,
                        "security_events": 96, "suspicious_events": 9})

    # Swap implementations by endpoint name — only in this diagnostic process.
    for endpoint, fn in (("proxy_audit_logs", _mock_logs),
                         ("proxy_audit_stats", _mock_stats)):
        if endpoint in desktop_app.view_functions:
            desktop_app.view_functions[endpoint] = fn

    if PROBE_PATH in existing:
        return

    from flask import render_template, request, session

    def _maybe_selftest(html: str) -> str:
        """Append the self-measurement script when ?selftest=1 (headless Edge)."""
        if request.args.get("selftest"):
            html = html.replace("</body>", SELFTEST_SCRIPT + "</body>")
        return html

    @desktop_app.route(PROBE_PATH)
    def _probe_audit():  # noqa: ANN202
        session["admin_jwt"] = "width-probe-token"
        session["role"] = "SUPER_ADMIN"
        session["admin_user"] = {
            "full_name": "Width Probe",
            "username": "width_probe",
            "role": "SUPER_ADMIN",
        }
        session["school_id"] = None
        return _maybe_selftest(
            render_template("audit.html", user=session["admin_user"])
        )

    # ── OLD variant: render the EXE-extracted template + stylesheet ───────────
    from jinja2 import Environment, FileSystemLoader
    old_env = Environment(loader=FileSystemLoader(OLD_DIR))

    @desktop_app.route(OLD_CSS_PATH)
    def _probe_style_old():  # noqa: ANN202
        from flask import Response
        with open(os.path.join(OLD_DIR, "style.css"), "rb") as fh:
            return Response(fh.read(), mimetype="text/css")

    @desktop_app.route(OLD_PROBE_PATH)
    def _probe_audit_old():  # noqa: ANN202
        session["admin_jwt"] = "width-probe-token"
        session["role"] = "SUPER_ADMIN"
        session["admin_user"] = {
            "full_name": "Width Probe",
            "username": "width_probe",
            "role": "SUPER_ADMIN",
        }
        session["school_id"] = None
        # Old template has exactly one url_for → css/style.css (served stale).
        html = old_env.get_template("audit.html").render(
            url_for=lambda ep, **kw: OLD_CSS_PATH,
            user=session["admin_user"],
            is_super_admin=True,
        )
        return _maybe_selftest(html)



def _wait_http(url: str, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as resp:
                if resp.status < 500:
                    return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def _js(win, expr: str, tries: int = 80, delay: float = 0.25):
    """evaluate_js with retries (window/page may still be materialising)."""
    last = None
    for _ in range(tries):
        try:
            return win.evaluate_js(expr)
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(delay)
    raise RuntimeError(f"evaluate_js failed: {last}")


def _measure_in_webview(url: str, width: int, height: int) -> dict:
    import webview  # lazy — only needed for the measurement run

    win = webview.create_window(
        "Audit width probe",
        url,
        width=width,
        height=height,
        resizable=True,
    )
    box: dict = {}

    def _runner() -> None:  # runs in its own thread after the window exists
        try:
            # 1) wait for the document to finish loading
            for _ in range(120):
                if _js(win, "document.readyState", tries=4) == "complete":
                    break
                time.sleep(0.25)
            # 2) wait for the page-load overlay to go idle (data settled)
            for _ in range(80):
                visible = _js(
                    win,
                    "(function(){var o=document.getElementById("
                    "'indicpro-nav-overlay');"
                    "return o?o.classList.contains('visible'):false;})()",
                    tries=4,
                )
                if not visible:
                    break
                time.sleep(0.25)
            time.sleep(0.8)
            # 3) measure
            raw = _js(win, MEASURE_JS)
            box["raw"] = raw
        except Exception as exc:  # noqa: BLE001
            box["error"] = str(exc)
        finally:
            try:
                win.destroy()
            except Exception:  # noqa: BLE001
                pass

    webview.start(_runner)

    if "error" in box:
        raise RuntimeError(box["error"])
    return json.loads(box["raw"])


# ── Headless Edge engine (true viewport sizes beyond this machine's screen) ──
_EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def _measure_in_edge(url: str, width: int, height: int) -> dict:
    """Load ?selftest=1 in headless Edge, dump DOM, parse <pre id=probe-out>."""
    import html as html_mod
    import re
    import subprocess
    import tempfile

    exe = next((p for p in _EDGE_CANDIDATES if os.path.exists(p)), None)
    if not exe:
        raise RuntimeError("msedge.exe not found")

    sep = "?" if "?" not in url else "&"
    full_url = f"{url}{sep}selftest=1"
    user_data = os.path.join(tempfile.gettempdir(), "audit_probe_edge_profile")

    cmd = [
        exe, "--headless=new", "--disable-gpu", "--no-first-run",
        f"--user-data-dir={user_data}",
        f"--window-size={width},{height}",
        "--virtual-time-budget=15000",
        "--dump-dom", full_url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    dom = proc.stdout
    m = re.search(r'<pre id="probe-out">(.*?)</pre>', dom, re.S)
    if not m:
        tail = dom[-2000:] if dom else (proc.stderr or "")[-2000:]
        raise RuntimeError(f"probe-out not found in dumped DOM. Tail: {tail}")
    raw = html_mod.unescape(m.group(1)).strip()
    return json.loads(raw)


def _print_summary(label: str, data: dict) -> None:
    v, page = data.get("viewport", {}), data.get("page", {})
    mc = data.get("mainContent", {})
    tc = data.get("tableContainer", {})
    tb = data.get("table", {})
    print()
    print(f"===== [{label}] viewport {v.get('w')}x{v.get('h')} =====")
    print(f"  main-content       rectW={mc.get('rectW')}  clientW={mc.get('clientW')}"
          f"  scrollW={mc.get('scrollW')}  pad={mc.get('padL')}/{mc.get('padR')}"
          f"  overflowX={mc.get('overflowX')}")
    print(f"  .table-container   rectW={tc.get('rectW')}  clientW={tc.get('clientW')}"
          f"  scrollW={tc.get('scrollW')}  cssWidth={tc.get('cssWidth')}"
          f"  cssMaxWidth={tc.get('cssMaxWidth')}  overflowX={tc.get('overflowX')}")
    print(f"  #auditTable        rectW={tb.get('rectW')}  offsetW={tb.get('offsetW')}"
          f"  cssWidth={tb.get('cssWidth')}  minWidth={tb.get('cssMinWidth')}"
          f"  layout={tb.get('tableLayout')}")
    sib = data.get("siblings", {})
    print(f"  siblings           header={sib.get('headerBar')}"
          f"  stats={sib.get('statsGrid')}  filters={sib.get('filters')}")
    print(f"  tableGap (tc.clientW - table.offsetW) = {data.get('tableGap')}"
          "   <- positive = table NARROWER than container")
    print(f"  containerGap (main content box - tc)  = {data.get('containerGap')}"
          "   <- positive = container NARROWER than available width")
    print(f"  page h-scroll: {page.get('hScroll')}"
          f"  (docScrollW={page.get('docScrollW')} docClientW={page.get('docClientW')})")
    print(f"  table-container h-scroll available: {tc.get('hScroll')}")
    print("  ancestor chain:")
    for node in data.get("chain", []):
        print(f"    {node['sel']:<46} rectW={node['rectW']:>5}  width={node['cssWidth']:>10}"
              f"  max={node['cssMaxWidth']:>10}  min={node['cssMinWidth']:>9}"
              f"  {node['display']:<12} overflow-x={node['overflowX']}")
    print("  columns:")
    print("    " + " | ".join(f"{c['t']}:{c['w']}" for c in data.get("columns", [])))


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit table width probe")
    parser.add_argument("--label", default="run", help="before / after / ...")
    parser.add_argument("--variant", choices=("new", "old"), default="new",
                        help="new = source template; old = EXE-bundled stale template+CSS")
    parser.add_argument("--width", type=int, default=1280,
                        help="window width (EXE default 1280)")
    parser.add_argument("--height", type=int, default=820,
                        help="window height (EXE default 820)")
    args = parser.parse_args()

    _register_probe_route()

    flask_thread = threading.Thread(
        target=lambda: desktop_app.run(
            host="127.0.0.1",
            port=PROBE_PORT,
            debug=False,
            use_reloader=False,
            threaded=True,
        ),
        name="AuditProbeFlask",
        daemon=True,
    )
    flask_thread.start()

    path = OLD_PROBE_PATH if args.variant == "old" else PROBE_PATH
    url = f"http://127.0.0.1:{PROBE_PORT}{path}"
    if not _wait_http(url):
        print(f"FATAL: probe server did not come up at {url}", file=sys.stderr)
        return 1

    data = _measure_in_webview(url, args.width, args.height)
    _print_summary(args.label, data)

    out_path = os.path.join(
        ROOT, f"_audit_width_{args.label}_w{args.width}.json"
    )
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    print(f"\n  raw JSON -> {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
