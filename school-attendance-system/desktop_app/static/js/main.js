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
  #indicpro-toast-container {
    position: fixed;
    top: 1rem;
    right: 1rem;
    z-index: 100002;
    display: flex;
    flex-direction: column;
    gap: 0.65rem;
    max-width: 410px;
    width: calc(100vw - 2rem);
    pointer-events: none;
  }
  .indicpro-toast {
    pointer-events: auto;
    display: flex;
    align-items: flex-start;
    gap: 0.65rem;
    padding: 0.85rem 1rem;
    border-radius: 10px;
    border: 1px solid #cbd5e1;
    border-left-width: 5px;
    box-shadow: 0 12px 24px -6px rgba(15, 23, 42, 0.16);
    font-family: var(--font-family, 'Segoe UI', system-ui, -apple-system, sans-serif);
    font-size: 0.88rem;
    line-height: 1.4;
    background: #ffffff;
    color: #0f172a;
    opacity: 0;
    transform: translateY(-6px);
    transition: opacity 0.18s ease, transform 0.18s ease;
  }
  .indicpro-toast.visible { opacity: 1; transform: translateY(0); }
  .indicpro-toast-success { background: #f0fdf4; border-color: #86efac; border-left-color: #16a34a; color: #166534; }
  .indicpro-toast-error   { background: #fef2f2; border-color: #fca5a5; border-left-color: #dc2626; color: #991b1b; }
  .indicpro-toast-warning { background: #fff7ed; border-color: #fdba74; border-left-color: #ea580c; color: #9a3412; }
  .indicpro-toast-info    { background: #eff6ff; border-color: #93c5fd; border-left-color: #2563eb; color: #1e40af; }
  .indicpro-toast-body { flex: 1; word-break: break-word; }
  .indicpro-toast-title { font-weight: 700; font-size: 0.84rem; margin-bottom: 0.15rem; }
  .indicpro-toast-close {
    background: transparent;
    border: none;
    color: inherit;
    font-size: 1.1rem;
    line-height: 1;
    cursor: pointer;
    opacity: 0.7;
    padding: 0 0.2rem;
  }
  .indicpro-toast-close:hover { opacity: 1; }
  #indicpro-confirm-backdrop {
    position: fixed;
    inset: 0;
    z-index: 100003;
    background: rgba(15, 23, 42, 0.45);
    backdrop-filter: blur(2px);
    display: none;
    align-items: center;
    justify-content: center;
    padding: 1rem;
  }
  #indicpro-confirm-backdrop.visible { display: flex; }
  .indicpro-confirm-card {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 12px;
    max-width: 440px;
    width: 100%;
    padding: 1.25rem 1.35rem;
    box-shadow: 0 20px 30px -10px rgba(15, 23, 42, 0.25);
    font-family: var(--font-family, 'Segoe UI', system-ui, -apple-system, sans-serif);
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

    if (!document.getElementById('indicpro-toast-container')) {
        const tc = document.createElement('div');
        tc.id = 'indicpro-toast-container';
        tc.setAttribute('aria-live', 'polite');
        document.body.appendChild(tc);
    }

    if (!document.getElementById('indicpro-confirm-backdrop')) {
        const cb = document.createElement('div');
        cb.id = 'indicpro-confirm-backdrop';
        cb.innerHTML = `
          <div class="indicpro-confirm-card" role="dialog" aria-modal="true">
            <h3 id="indicpro-confirm-title" style="font-size:1.02rem;font-weight:700;color:#0f172a;margin-bottom:0.45rem;">Confirm Action</h3>
            <p id="indicpro-confirm-msg" style="font-size:0.88rem;color:#475569;margin-bottom:1.1rem;line-height:1.45;"></p>
            <div style="display:flex;justify-content:flex-end;gap:0.6rem;">
              <button type="button" id="indicpro-confirm-cancel" class="btn btn-secondary" style="padding:0.45rem 0.9rem;font-size:0.85rem;">Cancel</button>
              <button type="button" id="indicpro-confirm-ok" class="btn btn-primary" style="padding:0.45rem 0.9rem;font-size:0.85rem;">Confirm</button>
            </div>
          </div>
        `;
        document.body.appendChild(cb);
    }
}

window.sanitizeUiErrorMessage = function sanitizeUiErrorMessage(rawMessage, fallbackMessage) {
    const fallback = fallbackMessage || 'Operation could not be completed. Please verify input and try again.';
    const text = String(rawMessage === null || rawMessage === undefined ? '' : rawMessage).trim();
    if (!text) return fallback;
    const lower = text.toLowerCase();
    if (lower.includes('uq_school_active_subscription_scope')) {
        return 'An active subscription already exists for this school and scope. Please edit or cancel the existing subscription instead.';
    }
    if (
        lower.includes('violates unique constraint') ||
        lower.includes('duplicate resource') ||
        lower.includes('traceback (most recent call last)') ||
        lower.includes('postgresql://') ||
        lower.includes('postgres://') ||
        lower.includes('psycopg2') ||
        lower.includes('pgcode') ||
        lower.includes('detail: key') ||
        lower.includes('sqlstate')
    ) {
        return fallback;
    }
    return text;
};

window.showToast = function showToast(message, type, options) {
    if (!document.body) return null;
    _injectOverlayIfNeeded();
    const container = document.getElementById('indicpro-toast-container');
    if (!container) return null;

    const cleanType = ['success', 'error', 'warning', 'info'].includes(String(type || '').toLowerCase())
        ? String(type).toLowerCase()
        : 'info';
    const opts = options || {};
    const titles = { success: 'Success', error: 'Error', warning: 'Warning', info: 'Information' };
    const safeMsg = cleanType === 'error'
        ? window.sanitizeUiErrorMessage(message, 'Operation failed. Please try again.')
        : String(message || '').trim();
    if (!safeMsg) return null;

    const nowMs = Date.now();
    const dedupKey = `${cleanType}:${safeMsg}`;
    if (window._indicproLastToastKey === dedupKey && (nowMs - (window._indicproLastToastTs || 0)) < 1000) {
        return null;
    }
    window._indicproLastToastKey = dedupKey;
    window._indicproLastToastTs = nowMs;

    const toast = document.createElement('div');
    toast.className = `indicpro-toast indicpro-toast-${cleanType}`;
    toast.setAttribute('role', 'alert');

    const body = document.createElement('div');
    body.className = 'indicpro-toast-body';
    const titleEl = document.createElement('div');
    titleEl.className = 'indicpro-toast-title';
    titleEl.textContent = opts.title || titles[cleanType];
    const msgEl = document.createElement('div');
    msgEl.textContent = safeMsg;
    body.appendChild(titleEl);
    body.appendChild(msgEl);

    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'indicpro-toast-close';
    closeBtn.setAttribute('aria-label', 'Close notification');
    closeBtn.innerHTML = '&times;';

    function dismiss() {
        toast.classList.remove('visible');
        setTimeout(() => { if (toast.parentNode) toast.parentNode.removeChild(toast); }, 180);
    }
    closeBtn.addEventListener('click', dismiss);

    toast.appendChild(body);
    toast.appendChild(closeBtn);
    container.appendChild(toast);
    requestAnimationFrame(() => toast.classList.add('visible'));

    const duration = typeof opts.duration === 'number'
        ? opts.duration
        : (cleanType === 'success' ? 4000 : (cleanType === 'info' ? 5000 : 0));
    if (duration > 0) {
        setTimeout(dismiss, duration);
    }
    return toast;
};

window.showNotification = window.showToast;

window.showConfirmDialog = function showConfirmDialog(options) {
    const opts = options || {};
    if (!document.body) {
        return Promise.resolve(window.confirm(opts.message || 'Are you sure?'));
    }
    _injectOverlayIfNeeded();
    const backdrop = document.getElementById('indicpro-confirm-backdrop');
    const titleEl = document.getElementById('indicpro-confirm-title');
    const msgEl = document.getElementById('indicpro-confirm-msg');
    const cancelBtn = document.getElementById('indicpro-confirm-cancel');
    const okBtn = document.getElementById('indicpro-confirm-ok');

    titleEl.textContent = opts.title || 'Confirm Action';
    msgEl.textContent = opts.message || 'Please confirm you want to proceed.';
    cancelBtn.textContent = opts.cancelText || 'Cancel';
    okBtn.textContent = opts.confirmText || 'Confirm';
    okBtn.style.background = opts.danger ? '#dc2626' : '';
    okBtn.style.borderColor = opts.danger ? '#dc2626' : '';

    return new Promise((resolve) => {
        function cleanup(result) {
            backdrop.classList.remove('visible');
            cancelBtn.removeEventListener('click', onCancel);
            okBtn.removeEventListener('click', onOk);
            document.removeEventListener('keydown', onKey);
            resolve(result);
        }
        function onCancel() { cleanup(false); }
        function onOk() { cleanup(true); }
        function onKey(e) {
            if (e.key === 'Escape') cleanup(false);
        }
        cancelBtn.addEventListener('click', onCancel);
        okBtn.addEventListener('click', onOk);
        document.addEventListener('keydown', onKey);
        backdrop.classList.add('visible');
    });
};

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

function _hookLegacyPageAlerts() {
    const fnNames = [
        'showPlatformBanner',
        'showSettingsBanner',
        'showAcadAlert',
        'showBillAlert',
        'showPayAlert',
        'showNoticeAlert',
        'showExAlert',
        'showDeviceAlert',
        'showStuAlert',
        'showTrAlert',
        'showFeeAlert',
    ];
    fnNames.forEach((name) => {
        const orig = window[name];
        if (typeof orig === 'function' && !orig.__indicproToastWrapped && !orig.__indicproToastDirect) {
            const wrapped = function (msg, levelOrErr) {
                const level = typeof levelOrErr === 'string'
                    ? levelOrErr
                    : (levelOrErr ? 'error' : 'success');
                const safeMsg = level === 'error'
                    ? window.sanitizeUiErrorMessage(msg)
                    : msg;
                try {
                    return orig.call(this, safeMsg, levelOrErr);
                } finally {
                    window.showToast(safeMsg, level);
                }
            };
            wrapped.__indicproToastWrapped = true;
            window[name] = wrapped;
        }
    });
}

window.ErpCentralCache = (function () {
    let _master = null;
    let _masterPromise = null;

    async function getMaster(force) {
        if (!force && _master) return _master;
        if (_masterPromise && !force) return _masterPromise;
        _masterPromise = fetch('/api/desktop/erp/cache/master')
            .then((r) => r.json())
            .then((body) => {
                if (body && body.success && body.data) {
                    _master = body.data;
                }
                return _master || {};
            })
            .catch(() => _master || {})
            .finally(() => {
                _masterPromise = null;
            });
        return _masterPromise;
    }

    async function refresh() {
        const res = await fetch('/api/desktop/erp/cache/refresh', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({}),
        });
        const body = await res.json().catch(() => ({}));
        if (res.ok && body && body.success && body.data) {
            if (body.data.master) _master = body.data.master;
            else _master = null;
            return body.data;
        }
        throw new Error((body && body.error && body.error.message) || 'Cache refresh failed.');
    }

    async function getStatus() {
        const res = await fetch('/api/desktop/erp/cache/status');
        const body = await res.json().catch(() => ({}));
        return (body && body.success && body.data && body.data.cache_status) || {};
    }

    async function search(params) {
        const qs = new URLSearchParams();
        const opts = params || {};
        ['q', 'academic_year_id', 'class_id', 'section_id', 'roll_no', 'status', 'limit', 'source'].forEach((k) => {
            if (opts[k] !== undefined && opts[k] !== null && String(opts[k]).trim() !== '') {
                qs.set(k, String(opts[k]).trim());
            }
        });
        const res = await fetch('/api/desktop/erp/cache/search?' + qs.toString());
        const body = await res.json().catch(() => ({}));
        if (!res.ok || !body || !body.success) {
            return { source: 'OFFLINE', offline_mode: res.status >= 500, students: [], guardian_groups: [], status: {} };
        }
        return body.data || { source: 'CACHE', students: [], guardian_groups: [] };
    }

    function clearLocal() {
        _master = null;
        _masterPromise = null;
    }

    return { getMaster, refresh, getStatus, search, clearLocal };
})();

(function init() {
    function setup() {
        _setupDesktopCsrfFetch();
        _injectOverlayIfNeeded();
        _setupNavInterception();   // guarded by _navListenerRegistered — safe to call multiple times
        _initSidebar();
        _hookLegacyPageAlerts();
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
