/**
 * main.js — IndicPro Desktop Portal
 * ═══════════════════════════════════════════════════════════════════════════════
 * GLOBAL NAVIGATION LOADING SYSTEM
 *
 * Shows a loading overlay when the user clicks a sidebar/nav link.
 * Uses full-page Flask navigation — NOT a SPA.
 * The overlay is destroyed automatically when the new page's HTML loads.
 * ═══════════════════════════════════════════════════════════════════════════════
 */

/* ── Internal state ─────────────────────────────────────────────────────────── */
let _navInProgress = false;
let _navTimeoutId = null;

const NAV_TIMEOUT_MS = 15000;

const PAGE_LABEL_MAP = {
    '/': 'Dashboard',
    '/schools': 'School Management',
    '/teachers': 'Teachers Directory',
    '/reports': 'Attendance Reports',
    '/notifications': 'Notifications',
    '/audit': 'Audit & Security Logs',
    '/settings': 'System Settings',
    '/change-password': 'Change Password',
    '/qr': 'QR Code Display',
    '/face': 'Face Attendance',
    '/erp/workspace': 'ERP Workspace',
    '/erp/academics': 'Academic Management',
    '/erp/students': 'Admissions & Student Records',
    '/erp/billing': 'Fees & Billing',
    '/erp/payments': 'Manual Payments & Receipts',
    '/erp/exams': 'Examinations & Report Cards',
    '/erp/transport': 'Transport Management',
    '/erp/student-attendance': 'Student Attendance Reports',
    '/erp/communication': 'School Notices',
    '/erp/reports': 'Centralized Reports Hub',
    '/erp/settings': 'ERP School Settings & Branding',
    '/erp/mobile-devices': 'Mobile Device Approval',
    '/erp/platform': 'ERP Platform Console',
    '/erp/pending': 'ERP Module Status',
    '/logout': 'Signing out…',
    '/register-school': 'School Registration',
};

/* ── Overlay HTML / CSS ─────────────────────────────────────────────────────── */
const OVERLAY_CSS = `
  #indicpro-nav-overlay {
    position: fixed;
    inset: 0;
    z-index: 99999;
    background: rgba(255,255,255,0.92);
    backdrop-filter: blur(3px);
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    opacity: 0;
    transition: opacity 0.18s ease;
    pointer-events: none;   /* idle: invisible AND click-through — never blocks page interaction */
    font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
  }
  #indicpro-nav-overlay.visible {
    opacity: 1;
    pointer-events: all;    /* active: blocks interaction only while navigation is in progress */
  }
  .nav-overlay-spinner {
    width: 44px; height: 44px;
    border: 4px solid rgba(37,99,235,0.18);
    border-top-color: #2563eb;
    border-radius: 50%;
    animation: indicpro-spin 0.75s linear infinite;
    margin-bottom: 1.1rem;
  }
  @keyframes indicpro-spin { to { transform: rotate(360deg); } }
  .nav-overlay-label {
    font-size: 1rem; font-weight: 600;
    color: #1e3a8a; letter-spacing: 0.01em;
  }
  .nav-overlay-sub {
    font-size: 0.82rem; color: #64748b;
    margin-top: 0.35rem; min-height: 1.2em;
    text-align: center; max-width: 320px;
  }
  #indicpro-nav-progress {
    position: fixed; top: 0; left: 0;
    height: 3px; width: 0%;
    background: linear-gradient(90deg, #2563eb, #60a5fa);
    z-index: 100000;
    transition: width 0.4s ease;
    border-radius: 0 2px 2px 0;
  }
`;

function _injectOverlayIfNeeded() {
    if (document.getElementById('indicpro-nav-overlay')) return;

    const style = document.createElement('style');
    style.textContent = OVERLAY_CSS;
    document.head.appendChild(style);

    const bar = document.createElement('div');
    bar.id = 'indicpro-nav-progress';
    document.body.appendChild(bar);

    const overlay = document.createElement('div');
    overlay.id = 'indicpro-nav-overlay';
    overlay.innerHTML = `
      <div class="nav-overlay-spinner"></div>
      <div class="nav-overlay-label" id="nav-overlay-label">Loading…</div>
      <div class="nav-overlay-sub"   id="nav-overlay-sub"></div>
    `;
    document.body.appendChild(overlay);
}

/* ── Public API ─────────────────────────────────────────────────────────────── */

function showNavLoader(label, subLabel) {
    _injectOverlayIfNeeded();
    _navInProgress = true;

    document.getElementById('nav-overlay-label').textContent = label || 'Loading…';
    document.getElementById('nav-overlay-sub').textContent = subLabel || '';

    const bar = document.getElementById('indicpro-nav-progress');
    if (bar) {
        bar.style.width = '0%';
        requestAnimationFrame(() => { bar.style.width = '55%'; });
        setTimeout(() => { if (bar) bar.style.width = '80%'; }, 800);
    }

    document.getElementById('indicpro-nav-overlay').classList.add('visible');

    clearTimeout(_navTimeoutId);
    _navTimeoutId = setTimeout(() => {
        const sub = document.getElementById('nav-overlay-sub');
        if (sub) sub.textContent = 'Loading is taking longer than expected…';
    }, NAV_TIMEOUT_MS);
}

function hideNavLoader() {
    _navInProgress = false;
    clearTimeout(_navTimeoutId);
    const overlay = document.getElementById('indicpro-nav-overlay');
    if (!overlay) return;
    const bar = document.getElementById('indicpro-nav-progress');
    if (bar) bar.style.width = '100%';
    overlay.classList.remove('visible');
    setTimeout(() => { if (bar) bar.style.width = '0%'; }, 300);
}

/* ── Navigation interception ─────────────────────────────────────────────────── */

function _labelForPath(href) {
    try {
        const path = new URL(href, window.location.origin).pathname;
        if (PAGE_LABEL_MAP[path]) return PAGE_LABEL_MAP[path];
        for (const [key, val] of Object.entries(PAGE_LABEL_MAP)) {
            if (key !== '/' && path.startsWith(key)) return val;
        }
        return 'page';
    } catch (e) {
        return 'page';
    }
}

function _isInternalNavLink(anchor) {
    const href = anchor.getAttribute('href') || '';

    // Not a nav link — skip
    if (!href || href === '#' || href.startsWith('#') || href.startsWith('javascript:')) return false;

    // Skip explicit download links and local Blob/Data URIs
    if (anchor.hasAttribute('download')) return false;
    if (href.startsWith('blob:') || href.startsWith('data:')) return false;

    // Must be same origin
    try {
        const url = new URL(href, window.location.origin);
        if (url.origin !== window.location.origin) return false;
    } catch (e) {
        return false;
    }

    // Skip links that trigger JS actions (onclick that calls functions)
    // We detect this by checking for an onclick that does not navigate
    // — but since we can't easily check, we rely on href being a real path.

    return true;
}

// Guard: only register once per page
let _navListenerRegistered = false;

function _setupNavInterception() {
    if (_navListenerRegistered) return;   // ← KEY FIX: never register twice
    _navListenerRegistered = true;

    document.addEventListener('click', function (e) {
        // Walk up from click target to find nearest <a>
        const anchor = e.target.closest('a[href]');
        if (!anchor) return;

        // Only intercept internal navigation links
        if (!_isInternalNavLink(anchor)) return;

        // Allow browser native behavior for modifier-key clicks (open in new tab)
        if (e.ctrlKey || e.metaKey || e.shiftKey || e.button === 1) return;

        // ── CRITICAL FIX ────────────────────────────────────────────────────
        // Do NOT call e.preventDefault() here.
        // Normal full-page Flask navigation must proceed unmodified.
        // The overlay is shown as visual feedback only.
        // When the new page loads it replaces the DOM — overlay disappears naturally.
        // ─────────────────────────────────────────────────────────────────────

        // Skip showing loader for same-page clicks (no navigation would occur)
        const href = anchor.getAttribute('href');
        const destPath = (() => { try { return new URL(href, window.location.origin).pathname; } catch { return href; } })();
        const currPath = window.location.pathname;
        if (destPath === currPath) return;   // already on this page — don't show loader

        // Show the loader
        const isLogout = href === '/logout' || href.endsWith('/logout');
        const pageLabel = anchor.dataset.navLabel || _labelForPath(href);
        showNavLoader(
            isLogout ? 'Signing out…' : `Loading ${pageLabel}…`,
            isLogout ? 'Clearing your session…' : ''
        );

        // Navigation proceeds normally — browser follows the href.
        // No e.preventDefault(), no manual window.location assignment.

    }, true /* capture phase */);
}

/* ── Performance measurement ─────────────────────────────────────────────────── */

window.escHtml = function escHtml(val) {
    return String(val === null || val === undefined ? '' : val)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
};

function _reportNavigationTiming() {
    try {
        const [nav] = performance.getEntriesByType('navigation');
        if (!nav) return;

        const ttfb = (nav.responseStart - nav.requestStart).toFixed(1);
        const total = (nav.loadEventEnd - nav.fetchStart).toFixed(1);

        console.info(
            `[NavPerf] ${window.location.pathname} — ` +
            `TTFB: ${ttfb}ms  Total: ${total}ms`
        );

        if (parseFloat(ttfb) > 2000) console.warn(`[NavPerf] ⚠ SLOW BACKEND: TTFB = ${ttfb}ms`);
        if (parseFloat(total) > 5000) console.warn(`[NavPerf] ⚠ SLOW PAGE: Total = ${total}ms`);
    } catch (e) { /* Timing API not available */ }
}

/* ── Sidebar persistence ─────────────────────────────────────────────────────── */

function _initSidebar() {
    const sidebar = document.querySelector('.sidebar');
    const toggleBtn = document.getElementById('sidebarToggle');
    if (!sidebar || !toggleBtn) return;

    if (localStorage.getItem('sidebarState') === 'collapsed') {
        sidebar.classList.add('collapsed');
    }

    toggleBtn.addEventListener('click', function () {
        sidebar.classList.toggle('collapsed');
        localStorage.setItem('sidebarState',
            sidebar.classList.contains('collapsed') ? 'collapsed' : 'expanded');
    });
}

/* ── PageLoadTracker — async-data pages (Audit, Reports, etc.) ──────────────── */

class PageLoadTracker {
    constructor(keys, label) {
        this._pending = new Set(keys);
        this._start = performance.now();
        this._label = label || ('Loading ' + (PAGE_LABEL_MAP[window.location.pathname] || 'page') + '…');

        if (keys.length > 0) {
            showNavLoader(this._label,
                `Fetching ${keys.length} data source${keys.length > 1 ? 's' : ''}…`);
        }
    }

    complete(key) {
        this._pending.delete(key);
        if (this._pending.size === 0) {
            const elapsed = (performance.now() - this._start).toFixed(0);
            console.info(`[NavPerf] ${window.location.pathname} data ready in ${elapsed}ms`);
            hideNavLoader();
        } else {
            const sub = document.getElementById('nav-overlay-sub');
            if (sub) sub.textContent = `Waiting for ${this._pending.size} more…`;
        }
    }

    error(key, message) {
        this._pending.delete(key);
        console.error(`[NavPerf] ${key} failed:`, message);
        if (this._pending.size === 0) hideNavLoader();
    }
}

function _setupDesktopCsrfFetch() {
    if (window._indicproCsrfFetchInstalled || typeof window.fetch !== 'function') return;
    window._indicproCsrfFetchInstalled = true;
    const origFetch = window.fetch.bind(window);
    window.fetch = function (input, init) {
        const opts = init ? Object.assign({}, init) : {};
        const method = String(opts.method || 'GET').toUpperCase();
        const urlStr = typeof input === 'string' ? input : (input && input.url ? input.url : '');
        const isSameOrigin = !urlStr || urlStr.startsWith('/') || urlStr.startsWith(window.location.origin);
        if (isSameOrigin && !['GET', 'HEAD', 'OPTIONS'].includes(method)) {
            const meta = document.querySelector('meta[name="desktop-csrf-token"]');
            const token = meta ? meta.getAttribute('content') : '';
            if (token) {
                const headers = new Headers(opts.headers || {});
                if (!headers.has('X-CSRF-Token')) {
                    headers.set('X-CSRF-Token', token);
                }
                opts.headers = headers;
            }
        }
        return origFetch(input, opts);
    };
}

/* ── Bootstrap — runs exactly once ──────────────────────────────────────────── */

(function init() {
    function setup() {
        _setupDesktopCsrfFetch();
        _injectOverlayIfNeeded();
        _setupNavInterception();   // guarded by _navListenerRegistered — safe to call multiple times
        _initSidebar();
        _reportNavigationTiming();
        // Each new page load resets the overlay state
        hideNavLoader();
    }

    if (document.readyState === 'loading') {
        // DOM not ready yet — wait for it
        document.addEventListener('DOMContentLoaded', setup, { once: true });
    } else {
        // DOM already ready (script loaded after DOM)
        setup();
    }
})();
