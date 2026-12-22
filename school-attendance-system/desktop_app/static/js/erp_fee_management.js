/**
 * erp_fee_management.js — Generalized School Fee Management UI & Central Cache Integration
 * Step 14.4G — IndicPro School ERP Phase 1
 *
 * Security & Financial Invariants:
 * - Zero raw JWTs, DB connections, or Base64 files in client state/localStorage.
 * - Desktop cache stores authorized master metadata & directory index ONLY; all
 *   student/family outstanding balances, previews, confirmations, refunds, reversals,
 *   cheques, and closings fetch live from the backend.
 * - Offline / backend-unavailable state explicitly disables financial confirmation.
 * - Never auto-retries payment confirmation; exposes manual status reconciliation with
 *   preserved Idempotency-Key.
 */

(function () {
    'use strict';
    function displayFeeName(value) {
        return String(value || '').replace(/^(?:Monthly Tuition Fee|Tuition Fee)(?=$| \()/i, 'Monthly Fee');
    }



    const BILLING_MONTH_NAMES = [
        'January', 'February', 'March', 'April', 'May', 'June',
        'July', 'August', 'September', 'October', 'November', 'December',
    ];

    const STANDARD_FEE_PRESETS = [
        { code: 'ADMISSION', name: 'Admission Fee', category: 'ADMISSION', frequency: 'ONE_TIME', defaultAmount: '', dueDay: '' },
        { code: 'TUITION', name: 'Monthly Fee', category: 'TUITION', frequency: 'MONTHLY', defaultAmount: '', dueDay: '' },
        { code: 'ANNUAL', name: 'Annual Fee', category: 'ANNUAL', frequency: 'ANNUAL', defaultAmount: '', dueDay: '' },
        { code: 'EXAM', name: 'Examination Fee', category: 'EXAM', frequency: 'EXAM_SPECIFIC', defaultAmount: '', dueDay: '' },
        { code: 'COMPUTER', name: 'Computer Fee', category: 'COMPUTER', frequency: 'MONTHLY', defaultAmount: '', dueDay: '' },
        { code: 'TRANSPORT', name: 'Transport Fee', category: 'TRANSPORT', frequency: 'MONTHLY', defaultAmount: '', dueDay: '', optionalByDefault: true },
        { code: 'HOSTEL', name: 'Hostel Fee', category: 'HOSTEL', frequency: 'MONTHLY', defaultAmount: '', dueDay: '', optionalByDefault: true },
    ];

    const state = {
        master: {},
        cacheStatus: {},
        offline: false,
        searchTimer: null,
        lastSearchResults: { students: [], guardian_groups: [], source: 'CACHE' },

        // Collect Fee active state (live from backend — never cached balances)
        collectMode: 'INDIVIDUAL', // 'INDIVIDUAL' | 'FAMILY'
        selectedStudent: null,
        selectedGuardianGroup: null,
        familyGroups: [],
        siblingIdsSelected: new Set(),
        collectStudents: [], // live student accounts [{ student, summary, statementSummary, availableAdvance, invoices }]
        allocMap: {}, // invoice_id -> string amount ('1200.00')
        rebateMap: {}, // invoice_id -> one-time { amount, reason } for this payment preview
        customSelectedInvIds: new Set(),
        quickSelectMode: 'PAYABLE', // 'PAYABLE' | 'PREV_DUES' | 'CURR_MONTH' | 'ALL' | 'CUSTOM' | 'CLEAR'
        allocScopeMode: 'PAYABLE',
        collectClassificationComplete: true,
        collectCalendarSessionByStu: {},
        expandedCalKeys: new Set(),
        collectLoadSeq: 0,
        zeroOutstandingLocked: false,
        advOnlyPreview: null,
        advOnlyIdemKey: null,
        preview: null,
        pendingIdemKey: null,
        pendingAmbiguousSubmit: false,

        // Shared records for History / Receipts / Dues / Advance / Exceptions / Closing
        invoices: [],
        receipts: [],
        payments: [],
        refunds: [],
        cheques: [],
        closings: [],
        concessions: [],
        assignments: [],
        billPeriods: [],
        lateRules: [],
        billingPolicy: null,
        pickerStudentsById: {},
        genSelectedStudents: {},
        customWizardRows: [],
        expandedCalPeriods: new Set(),
        lastStatementBundle: null,

        // Picker targets for Advance & Discounts
        advStudent: null,
        advCredits: [],
        advInvoices: [],
        advPreview: null,
        concStudent: null,
        histStudent: null,

        lastInvGen: null,
        payRep: { cols: [], rows: [], title: '' },
        dueRep: { cols: [], rows: [], title: '' },
        lastAlertKey: '',
        lastAlertTs: 0,
    };

    function cfg() {
        return window.FEE_MGMT_CFG || {
            billCaps: {},
            payCaps: {},
            graceReadOnly: false,
            initialSection: 'collect',
            paymentModes: [],
        };
    }

    function esc(v) {
        return window.ErpDocs && window.ErpDocs.escHtml
            ? window.ErpDocs.escHtml(v)
            : String(v ?? '')
                  .replace(/&/g, '&amp;')
                  .replace(/</g, '&lt;')
                  .replace(/>/g, '&gt;')
                  .replace(/"/g, '&quot;')
                  .replace(/'/g, '&#39;');
    }

    function newIdemKey() {
        return window.crypto && crypto.randomUUID
            ? crypto.randomUUID()
            : 'idem-' + Date.now() + '-' + Math.random().toString(16).slice(2);
    }

    function toPaise(raw) {
        const clean = String(raw ?? '0').trim().replace(/,/g, '');
        if (!/^-?\d+(?:\.\d{1,4})?$/.test(clean)) return 0;
        const neg = clean.startsWith('-');
        const parts = (neg ? clean.slice(1) : clean).split('.');
        const whole = parseInt(parts[0] || '0', 10) || 0;
        const fracStr = ((parts[1] || '') + '00').slice(0, 2);
        const frac = parseInt(fracStr, 10) || 0;
        const val = whole * 100 + frac;
        return neg ? -val : val;
    }

    function fromPaise(p) {
        const n = Math.round(Number(p) || 0);
        const neg = n < 0;
        const abs = Math.abs(n);
        const whole = Math.floor(abs / 100);
        const frac = String(abs % 100).padStart(2, '0');
        return (neg ? '-' : '') + whole + '.' + frac;
    }

    function formatINR(raw) {
        return 'INR ' + fromPaise(toPaise(raw));
    }

    function isMoneyPresent(raw) {
        return raw !== null && raw !== undefined && typeof raw !== 'object' && String(raw).trim() !== '';
    }

    function fmtAuthINR(raw) {
        if (!isMoneyPresent(raw)) return '—';
        return formatINR(raw);
    }

    function fmtRupeeINR(raw) {
        if (!isMoneyPresent(raw)) return '—';
        const p = toPaise(raw);
        const neg = p < 0;
        const abs = Math.abs(p);
        const wholeNum = Math.floor(abs / 100);
        const frac = String(abs % 100).padStart(2, '0');
        let wholeFormatted = String(wholeNum);
        try {
            wholeFormatted = new Intl.NumberFormat('en-IN').format(wholeNum);
        } catch (_) {}
        return `${neg ? '-' : ''}\u20B9${wholeFormatted}.${frac}`;
    }

    function resolveSettledAmount(paidRaw, adjustedRaw, explicitSettledRaw) {
        if (isMoneyPresent(explicitSettledRaw)) return String(explicitSettledRaw).trim();
        if (isMoneyPresent(paidRaw) && isMoneyPresent(adjustedRaw)) {
            return fromPaise(toPaise(paidRaw) + toPaise(adjustedRaw));
        }
        return null;
    }

    function resolvePaymentReceived(p) {
        if (!p || typeof p !== 'object') return null;
        const orig = (p.original_amounts && typeof p.original_amounts === 'object') ? p.original_amounts : {};
        const candidates = [p.total_received_amount, p.total_amount, orig.total_received_amount, p.amount];
        for (let i = 0; i < candidates.length; i++) {
            if (isMoneyPresent(candidates[i])) return candidates[i];
        }
        return null;
    }

    function resolvePaymentStudentName(p) {
        if (!p || typeof p !== 'object') return '';
        const stu = (p.student && typeof p.student === 'object') ? p.student : null;
        const advStu = (p.advance_student && typeof p.advance_student === 'object') ? p.advance_student : null;
        return p.student_name || (stu && (stu.student_name || stu.full_name)) || (advStu && (advStu.student_name || advStu.full_name)) || '';
    }

    function getSchoolTodayISO() {
        const tz = (window.ErpDocs && typeof window.ErpDocs.getSchoolTimeZone === 'function')
            ? window.ErpDocs.getSchoolTimeZone(null)
            : 'Asia/Kolkata';
        try {
            return new Intl.DateTimeFormat('en-CA', { timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date());
        } catch (e) {
            return new Date().toISOString().slice(0, 10);
        }
    }

    function fmtUiDate(val) {
        if (window.ErpDocs && typeof window.ErpDocs.formatSchoolDate === 'function') {
            return window.ErpDocs.formatSchoolDate(val);
        }
        if (!val) return '—';
        const m = String(val).trim().match(/^(\d{4})-(\d{2})-(\d{2})/);
        return m ? `${m[3]}-${m[2]}-${m[1]}` : String(val);
    }

    function fmtUiDateTime(val) {
        if (window.ErpDocs && typeof window.ErpDocs.formatSchoolDateTime === 'function') {
            return window.ErpDocs.formatSchoolDateTime(val);
        }
        return fmtUiDate(val);
    }

    function showFeeAlert(msg, level) {
        const text = String(msg || '').trim();
        if (!text) return;
        const normLevel =
            level === 'warning' || level === 'warn'
                ? 'warning'
                : level === 'info'
                ? 'info'
                : level === true || level === 'error'
                ? 'error'
                : 'success';
        const now = Date.now();
        const key = normLevel + ':' + text;
        if (state.lastAlertKey === key && (now - state.lastAlertTs) < 1000) return;
        state.lastAlertKey = key;
        state.lastAlertTs = now;

        const el = document.getElementById('fee-alert');
        if (el) {
            el.textContent = text;
        }
        if (typeof window !== 'undefined' && typeof window.showToast === 'function') {
            if (el) el.style.display = 'none';
            window.showToast(text, normLevel);
            return;
        }
        if (el) {
            el.style.display = 'block';
            if (normLevel === 'warning') {
                el.style.background = '#fffbeb';
                el.style.color = '#92400e';
                el.style.border = '1px solid #fde68a';
            } else if (normLevel === 'info') {
                el.style.background = '#eff6ff';
                el.style.color = '#1e3a8a';
                el.style.border = '1px solid #93c5fd';
            } else if (normLevel === 'error') {
                el.style.background = '#fef2f2';
                el.style.color = '#991b1b';
                el.style.border = '1px solid #fecaca';
            } else {
                el.style.background = '#dcfce7';
                el.style.color = '#166534';
                el.style.border = '1px solid #bbf7d0';
            }
        }
    }
    function clearFeeAlert() {
        state.lastAlertKey = null;
        const el = document.getElementById('fee-alert');
        if (el) {
            el.style.display = 'none';
            el.textContent = '';
        }
    }
    window.showFeeAlert = showFeeAlert;

    function setOfflineBanner(offline, detail) {
        state.offline = !!offline;
        const banner = document.getElementById('fee-offline-banner');
        if (banner) {
            banner.style.display = offline ? 'block' : 'none';
            const txt = document.getElementById('fee-offline-detail');
            if (txt) {
                txt.textContent =
                    detail ||
                    'Backend fee server is currently unreachable. Cached student directory search remains read-only; fee recording and settlements are disabled until connection resumes.';
            }
        }
        const confBtn = document.getElementById('cf_confirm_btn');
        if (confBtn) confBtn.disabled = !!offline || !state.preview || !!state.zeroOutstandingLocked;
        const prevBtn = document.getElementById('cf_preview_btn');
        if (prevBtn) prevBtn.disabled = !!offline || !!state.zeroOutstandingLocked;
        const advPrevBtn = document.getElementById('cf_adv_only_preview_btn');
        if (advPrevBtn) advPrevBtn.disabled = !!offline;
        const advConfBtn = document.getElementById('cf_adv_only_confirm_btn');
        if (advConfBtn) advConfBtn.disabled = !!offline || !state.advOnlyPreview;
    }

    function updateCacheBadge(st) {
        state.cacheStatus = st || {};
        const el = document.getElementById('fee-cache-badge');
        if (!el) return;
        if (st.offline_mode) {
            el.textContent = 'Offline / Cached Only';
            el.style.background = '#fee2e2';
            el.style.color = '#991b1b';
            return;
        }
        const stuCnt = (st.counts && st.counts.students) || 0;
        const grdCnt = (st.counts && st.counts.guardians) || 0;
        if (st.stage2_loading || st.stage1_loading) {
            el.textContent = `Syncing Cache (${stuCnt} students)...`;
            el.style.background = '#fef9c3';
            el.style.color = '#854d0e';
        } else if (st.stage2_ready) {
            el.textContent = `Cache Ready (${stuCnt} students, ${grdCnt} guardians)`;
            el.style.background = '#dcfce7';
            el.style.color = '#166534';
        } else if (st.stage1_ready) {
            el.textContent = 'Master Preloaded (Directory Pending)';
            el.style.background = '#eff6ff';
            el.style.color = '#1d4ed8';
        } else {
            el.textContent = 'Cache Not Ready (API Search Active)';
            el.style.background = '#e2e8f0';
            el.style.color = '#334155';
        }
    }

    async function apiJson(url, opts) {
        try {
            const res = await fetch(url, opts);
            const body = await res.json().catch(() => ({}));
            if (res.status >= 500) {
                setOfflineBanner(true, (body.error && body.error.message) || undefined);
            } else if (res.ok) {
                setOfflineBanner(false);
            }
            return { res, body };
        } catch (err) {
            setOfflineBanner(true, 'Network failure connecting to fee server.');
            return {
                res: { ok: false, status: 503 },
                body: { success: false, error: { code: 'NETWORK_ERROR', message: err.message || 'Network error.' } },
            };
        }
    }

    async function _optionalApiJson(url, opts) {
        try {
            const res = await fetch(url, opts);
            const body = await res.json().catch(() => ({}));
            return { res, body };
        } catch (err) {
            return {
                res: { ok: false, status: 503 },
                body: { success: false, error: { code: 'NETWORK_ERROR', message: err.message || 'Optional endpoint unavailable.' } },
            };
        }
    }

    function _extractEnrollmentRows(resObj) {
        if (!resObj || !resObj.res || !resObj.res.ok || !resObj.body || !resObj.body.success) {
            return { loaded: false, rows: [] };
        }
        const d = resObj.body.data || {};
        const rows = Array.isArray(d) ? d : (Array.isArray(d.enrollments) ? d.enrollments : (Array.isArray(d.items) ? d.items : []));
        return { loaded: true, rows };
    }

    function switchFeeSection(sec, btnEl) {
        document.querySelectorAll('.fee-section').forEach((p) => p.classList.remove('active'));
        document.querySelectorAll('.fee-nav-btn').forEach((b) => {
            b.classList.remove('btn-primary');
            b.classList.add('btn-secondary');
        });
        const target = document.getElementById('sec-' + sec);
        if (target) target.classList.add('active');
        const activeBtn = btnEl || document.querySelector(`.fee-nav-btn[data-sec="${sec}"]`);
        if (activeBtn) {
            activeBtn.classList.remove('btn-secondary');
            activeBtn.classList.add('btn-primary');
        }

        // Lazy load section tables on first visit or keep them fresh
        if (sec === 'dashboard') return loadFeeDashboard();
        if (sec === 'setup') return loadSetupData();
        if (sec === 'history') return loadFeeHistory();
        if (sec === 'receipts') return loadReceipts();
        if (sec === 'dues') return loadDueFeesReport();
        if (sec === 'concessions') return loadConcessionsAndAssignments();
        if (sec === 'exceptions') return Promise.all([loadRefunds(), loadCheques(), loadPaymentsForExceptions()]);
        if (sec === 'closing') return loadClosings();
        return Promise.resolve();
    }

    // ------------------------------------------------------------------
    // 1. Initialization & Master Cache Hydration
    // ------------------------------------------------------------------
    function localTodayIso() {
        const d = new Date();
        const y = String(d.getFullYear());
        const m = String(d.getMonth() + 1).padStart(2, '0');
        const day = String(d.getDate()).padStart(2, '0');
        return `${y}-${m}-${day}`;
    }

    async function initFeeManagement() {
        const c = cfg();
        const today = localTodayIso();
            ['cl_date', 'pr_from', 'pr_to', 'cq_date', 'gen_due', 'gen_issue', 'original_fee', 'initial_concession'].forEach((id) => {
            const el = document.getElementById(id);
            if (el && !el.value) el.value = today;
        });

        await loadMasterFromCache(false);
        renderPresetSetupRows();
        onPaymentModeChange();
        let urlStudentId = '';
        if (typeof window !== 'undefined' && window.location && window.location.search) {
            try {
                urlStudentId = String(new URLSearchParams(window.location.search).get('student_id') || '').trim();
            } catch (_) {}
        }
        if (urlStudentId && (!c.initialSection || c.initialSection === 'collect')) {
            await selectStudentForCollect(urlStudentId);
        } else {
            await switchFeeSection(c.initialSection || 'collect');
        }

        // Poll cache readiness briefly if Stage 2 background preload is still running
        if (state.cacheStatus && !state.cacheStatus.stage2_ready && !state.cacheStatus.offline_mode) {
            setTimeout(async () => {
                if (window.ErpCentralCache) {
                    const st = await window.ErpCentralCache.getStatus();
                    updateCacheBadge(st);
                }
            }, 1500);
        }
    }

    function _normalizeSessionList(rawList) {
        if (!Array.isArray(rawList)) return [];
        return rawList.filter((s) => s && s.id).map((s) => Object.assign({}, s));
    }

    function _selectDefaultSession(sessions) {
        const list = Array.isArray(sessions) ? sessions : [];
        return (
            list.find((s) => String(s.status || '').toUpperCase() === 'ACTIVE') ||
            list.find((s) => !!s.is_current) ||
            list.find((s) => String(s.status || '').toUpperCase() === 'UPCOMING') ||
            list[0] ||
            null
        );
    }

    function _populateAllSessionDropdowns() {
        const sessions = _normalizeSessionList((state.master && state.master.academic_sessions) || []);
        const defaultSession = _selectDefaultSession(sessions);
        const defaultAyId = defaultSession ? String(defaultSession.id) : '';
        const eligibleBpSessions = sessions.filter((s) => String(s.status || '').toUpperCase() !== 'CLOSED');
        const bpSource = eligibleBpSessions.length ? eligibleBpSessions : sessions;
        const defaultBpSession = _selectDefaultSession(bpSource);
        const defaultBpAyId = defaultBpSession ? String(defaultBpSession.id) : '';

        const fmtSessionOpt = (s, selId) => {
            const st = String(s.status || '').toUpperCase();
            const statusTag = st === 'CLOSED' ? ' (CLOSED)' : '';
            const label = `${s.name || s.year_code || 'Session'}${statusTag}`;
            return `<option value="${esc(s.id)}" ${selId && String(s.id) === selId ? 'selected' : ''}>${esc(label)}</option>`;
        };
        const allOpt = sessions.map((s) => fmtSessionOpt(s, defaultAyId)).join('');
        const bpOpt = bpSource.map((s) => fmtSessionOpt(s, defaultBpAyId)).join('');

        ['cf_filter_ay', 'inv_ay', 'due_ay', 'hist_ay'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) {
                const prev = el.value;
                el.innerHTML = '<option value="">All Sessions</option>' + allOpt;
                if (prev && sessions.some((s) => String(s.id) === String(prev))) el.value = prev;
                else el.value = '';
            }
        });
        ['wiz_ay', 'gen_ay', 'as_ay', 'co_ay'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) {
                const prev = el.value;
                el.innerHTML = allOpt || '<option value="">-- Session --</option>';
                if (prev && sessions.some((s) => String(s.id) === String(prev))) el.value = prev;
                else if (defaultAyId) el.value = defaultAyId;
            }
        });
        const bpAyEl = document.getElementById('bp_ay');
        if (bpAyEl) {
            const prev = bpAyEl.value;
            bpAyEl.innerHTML = bpOpt || '<option value="">-- Session --</option>';
            if (prev && bpSource.some((s) => String(s.id) === String(prev))) bpAyEl.value = prev;
            else if (defaultBpAyId) bpAyEl.value = defaultBpAyId;
        }
        const dashAyEl = document.getElementById('dash_ay');
        if (dashAyEl) {
            const prevDash = dashAyEl.value;
            dashAyEl.innerHTML = allOpt + '<option value="ALL">All Academic Sessions</option>';
            if (prevDash && (prevDash === 'ALL' || sessions.some((s) => String(s.id) === String(prevDash)))) {
                dashAyEl.value = prevDash;
            } else if (defaultAyId) {
                dashAyEl.value = defaultAyId;
            }
            _syncDashboardMonthsDropdown(null);
        }
        initBillingPeriodFormDefaults();
        populateGenPeriodDropdown();
    }

    async function _ensureSessionsLoaded(forceFetch) {
        if (!state.master) state.master = {};
        const current = _normalizeSessionList(state.master.academic_sessions);
        if (current.length && !forceFetch) {
            state.master.academic_sessions = current;
            _populateAllSessionDropdowns();
            return { loaded: true, sessions: current, error: null };
        }
        const { res, body } = await _optionalApiJson('/api/desktop/erp/academics/sessions?limit=100');
        if (res && res.ok && body && body.success) {
            const d = body.data || {};
            const rawList = Array.isArray(d) ? d : (d.sessions || d.academic_sessions || d.items || []);
            const fetched = _normalizeSessionList(rawList);
            if (fetched.length || !current.length) {
                state.master.academic_sessions = fetched;
                if (window.ErpCentralCache && typeof window.ErpCentralCache.getMaster === 'function' && fetched.length) {
                    try {
                        const cached = await window.ErpCentralCache.getMaster();
                        if (cached && (!Array.isArray(cached.academic_sessions) || !cached.academic_sessions.length)) {
                            cached.academic_sessions = fetched;
                        }
                    } catch (_) {}
                }
            }
            _populateAllSessionDropdowns();
            const hintEl = document.getElementById('bp_bounds_hint');
            if (hintEl && !fetched.length) {
                hintEl.textContent = 'No eligible academic sessions found. Create an academic session first.';
            }
            return { loaded: true, sessions: state.master.academic_sessions, error: null };
        }
        const errMsg = (body && body.error && body.error.message) || 'Could not load academic sessions from server.';
        const hintEl = document.getElementById('bp_bounds_hint');
        if (hintEl && !current.length) {
            hintEl.textContent = `${errMsg} Use Refresh Directory Cache or retry.`;
        }
        return { loaded: false, sessions: current, error: errMsg };
    }

    async function loadMasterFromCache(forceRefresh) {
        let bundle = {};
        if (window.ErpCentralCache) {
            bundle = forceRefresh ? (await window.ErpCentralCache.refresh()).master || {} : await window.ErpCentralCache.getMaster();
        } else {
            const { body } = await apiJson('/api/desktop/erp/cache/master');
            bundle = (body && body.data) || {};
        }
        state.master = bundle || {};
        updateCacheBadge(bundle.status || {});
        state.billPeriods = state.master.billing_periods || state.billPeriods || [];

        if (!Array.isArray(state.master.academic_sessions) || !state.master.academic_sessions.length) {
            await _ensureSessionsLoaded(false);
        } else {
            _populateAllSessionDropdowns();
        }

        const classes = state.master.classes || [];
        const sections = state.master.sections || [];
        const heads = state.master.fee_heads || [];

        const cOpt = classes.map((cl) => `<option value="${esc(cl.id)}">${esc(cl.name)}</option>`).join('');
        const secOpt = sections.map((sc) => `<option value="${esc(sc.id)}">${esc(sc.name)}</option>`).join('');
        const hOpt = heads.map((h) => `<option value="${esc(h.id)}">${esc(h.name)} (${esc(h.frequency)})</option>`).join('');

        ['cf_filter_cls', 'due_cls'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.innerHTML = '<option value="">All Classes</option>' + cOpt;
        });
        ['wiz_cls', 'gen_cls'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.innerHTML = cOpt || '<option value="">-- Class --</option>';
        });
        onWizardContextChange();
        populateGenSectionDropdown();
        const cfSec = document.getElementById('cf_filter_sec');
        if (cfSec) cfSec.innerHTML = '<option value="">All Sections</option>' + secOpt;
        ['as_head'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.innerHTML = hOpt;
        });
    }

    async function manualRefreshCache() {
        const btn = document.getElementById('fee-cache-refresh-btn');
        if (btn) { btn.disabled = true; btn.textContent = 'Refreshing...'; }
        try {
            await loadMasterFromCache(true);
            showFeeAlert('Central student, guardian & fee directory cache refreshed.', false);
        } catch (err) {
            showFeeAlert(err.message || 'Cache refresh failed.', true);
        } finally {
            if (btn) { btn.disabled = false; btn.textContent = 'Refresh Directory Cache'; }
        }
    }

    // ------------------------------------------------------------------
    // 2. Fee Dashboard (Step 14.4G.19 Session/Month Analytics + Fallback)
    // ------------------------------------------------------------------
    function _deriveSessionMonthsFromRange(startIso, endIso) {
        if (!startIso || !endIso) return [];
        const ms = String(startIso).match(/^(\d{4})-(\d{2})/);
        const me = String(endIso).match(/^(\d{4})-(\d{2})/);
        if (!ms || !me) return [];
        let y = parseInt(ms[1], 10);
        let m = parseInt(ms[2], 10);
        const ey = parseInt(me[1], 10);
        const em = parseInt(me[2], 10);
        const out = [];
        let guard = 0;
        while ((y < ey || (y === ey && m <= em)) && guard < 24) {
            const code = `${String(y).padStart(4, '0')}-${String(m).padStart(2, '0')}`;
            out.push({ code, label: `${BILLING_MONTH_NAMES[m - 1]} ${y}` });
            m += 1;
            if (m > 12) { m = 1; y += 1; }
            guard += 1;
        }
        return out;
    }

    function _syncDashboardMonthsDropdown(explicitMonths) {
        const ayEl = document.getElementById('dash_ay');
        const moEl = document.getElementById('dash_month');
        const modeEl = document.getElementById('dash_view_mode');
        const moWrap = document.getElementById('dash_month_wrap');
        const frWrap = document.getElementById('dash_from_wrap');
        const toWrap = document.getElementById('dash_to_wrap');
        const mode = modeEl ? modeEl.value : 'FULL_SESSION';
        if (moWrap) moWrap.style.display = mode === 'MONTH_WISE' ? 'flex' : 'none';
        if (frWrap) frWrap.style.display = mode === 'CUSTOM_RANGE' ? 'flex' : 'none';
        if (toWrap) toWrap.style.display = mode === 'CUSTOM_RANGE' ? 'flex' : 'none';
        if (!moEl) return;

        let months = Array.isArray(explicitMonths) ? explicitMonths : [];
        if (!months.length) {
            const sessions = _normalizeSessionList((state.master && state.master.academic_sessions) || []);
            const ayId = ayEl ? ayEl.value : '';
            const selSess = ayId && ayId !== 'ALL'
                ? sessions.find((s) => String(s.id) === String(ayId))
                : _selectDefaultSession(sessions);
            if (selSess && selSess.start_date && selSess.end_date) {
                months = _deriveSessionMonthsFromRange(selSess.start_date, selSess.end_date);
            }
        }
        const prev = moEl.value;
        moEl.innerHTML = months.length
            ? months.map((x) => `<option value="${esc(x.code)}">${esc(x.label)}</option>`).join('')
            : '<option value="">-- Current Month --</option>';
        if (prev && months.some((x) => x.code === prev)) {
            moEl.value = prev;
        } else if (months.length) {
            const todayYm = getSchoolTodayISO().slice(0, 7);
            const matchToday = months.find((x) => x.code === todayYm);
            moEl.value = matchToday ? matchToday.code : months[0].code;
        }
    }

    function _setDashCardTone(cardId, tone) {
        const el = document.getElementById(cardId);
        if (!el || !el.classList) return;
        ['dash-blue', 'dash-indigo', 'dash-green', 'dash-red', 'dash-amber', 'dash-purple', 'dash-teal', 'dash-slate']
            .forEach((c) => el.classList.remove(c));
        el.classList.add(tone);
    }

    function _destroyDashChart(key) {
        if (state.dashCharts && state.dashCharts[key] && typeof state.dashCharts[key].destroy === 'function') {
            try { state.dashCharts[key].destroy(); } catch (_) {}
        }
        if (!state.dashCharts) state.dashCharts = {};
        state.dashCharts[key] = null;
    }

    function _renderDashboardCharts(chartsData) {
        const charts = chartsData || {};
        const trend = Array.isArray(charts.monthly_trend) ? charts.monthly_trend : [];
        const demand = Array.isArray(charts.monthly_demand_vs_settled) ? charts.monthly_demand_vs_settled : [];
        const modes = Array.isArray(charts.payment_modes) ? charts.payment_modes : [];

        const toggleEmpty = (canvasId, emptyId, isEmpty) => {
            const cv = document.getElementById(canvasId);
            const em = document.getElementById(emptyId);
            if (em) em.style.display = isEmpty ? 'flex' : 'none';
            if (cv && cv.style) cv.style.opacity = isEmpty ? '0' : '1';
        };

        const hasChartLib = typeof window !== 'undefined' && typeof window.Chart === 'function';

        // 1. Monthly Collection Trend
        const hasTrendData = trend.some((r) => toPaise(r.gross_collection) > 0 || toPaise(r.refunds_reversals) > 0);
        toggleEmpty('dash_chart_trend', 'dash_chart_trend_empty', !hasTrendData);
        _destroyDashChart('trend');
        if (hasChartLib && hasTrendData) {
            const ctx1 = document.getElementById('dash_chart_trend');
            if (ctx1) {
                state.dashCharts.trend = new window.Chart(ctx1, {
                    type: 'bar',
                    data: {
                        labels: trend.map((r) => r.label),
                        datasets: [
                            {
                                label: 'Net Collection',
                                data: trend.map((r) => Number(r.net_collection || 0)),
                                backgroundColor: '#15803d',
                                borderRadius: 4,
                            },
                            {
                                label: 'Refunds / Reversals',
                                data: trend.map((r) => Number(r.refunds_reversals || 0)),
                                backgroundColor: '#475569',
                                borderRadius: 4,
                            },
                        ],
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        animation: false,
                        plugins: {
                            legend: { position: 'bottom', labels: { boxWidth: 11, font: { size: 11 } } },
                            tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmtRupeeINR(c.raw)}` } },
                        },
                        scales: { y: { beginAtZero: true } },
                    },
                });
            }
        }

        // 2. Month-wise Fee Demand vs Settled & Outstanding (Stacked)
        const hasDemandData = demand.some(
            (r) => toPaise(r.settled) > 0 || toPaise(r.payable_outstanding) > 0 || toPaise(r.upcoming_outstanding) > 0
        );
        toggleEmpty('dash_chart_demand', 'dash_chart_demand_empty', !hasDemandData);
        _destroyDashChart('demand');
        if (hasChartLib && hasDemandData) {
            const ctx2 = document.getElementById('dash_chart_demand');
            if (ctx2) {
                state.dashCharts.demand = new window.Chart(ctx2, {
                    type: 'bar',
                    data: {
                        labels: demand.map((r) => r.label),
                        datasets: [
                            { label: 'Settled', data: demand.map((r) => Number(r.settled || 0)), backgroundColor: '#15803d' },
                            { label: 'Currently Payable Due', data: demand.map((r) => Number(r.payable_outstanding || 0)), backgroundColor: '#dc2626' },
                            { label: 'Upcoming Due', data: demand.map((r) => Number(r.upcoming_outstanding || 0)), backgroundColor: '#d97706' },
                        ],
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        animation: false,
                        plugins: {
                            legend: { position: 'bottom', labels: { boxWidth: 11, font: { size: 11 } } },
                            tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmtRupeeINR(c.raw)}` } },
                        },
                        scales: { x: { stacked: true }, y: { stacked: true, beginAtZero: true } },
                    },
                });
            }
        }

        // 3. Payment Mode Breakdown Doughnut
        const activeModes = modes.filter((m) => toPaise(m.net_amount) > 0);
        toggleEmpty('dash_chart_modes', 'dash_chart_modes_empty', !activeModes.length);
        _destroyDashChart('modes');
        if (hasChartLib && activeModes.length) {
            const ctx3 = document.getElementById('dash_chart_modes');
            const palette = ['#15803d', '#2563eb', '#7e22ce', '#d97706', '#0e7490', '#475569'];
            if (ctx3) {
                state.dashCharts.modes = new window.Chart(ctx3, {
                    type: 'doughnut',
                    data: {
                        labels: activeModes.map((m) => `${m.label} (${m.share_pct}%)`),
                        datasets: [
                            {
                                data: activeModes.map((m) => Number(m.net_amount || 0)),
                                backgroundColor: activeModes.map((_, idx) => palette[idx % palette.length]),
                                borderWidth: 1,
                            },
                        ],
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        animation: false,
                        plugins: {
                            legend: { position: 'bottom', labels: { boxWidth: 11, font: { size: 11 } } },
                            tooltip: { callbacks: { label: (c) => `${c.label}: ${fmtRupeeINR(c.raw)}` } },
                        },
                    },
                });
            }
        }
    }

    function _renderDashboardRecentList(rows, emptyText) {
        const recentEl = document.getElementById('dash_recent_box');
        if (!recentEl) return;
        recentEl.innerHTML = rows.length
            ? rows
                  .map((p) => {
                      const recvAmt = resolvePaymentReceived(p);
                      const stuNm = resolvePaymentStudentName(p);
                      const whoTxt = stuNm || p.payer_name || 'Family';
                      const typeTag = p.is_advance_only
                          ? ' <small style="color:#7e22ce;">(Advance)</small>'
                          : (p.is_family_payment ? ' <small style="color:#2563eb;">(Family)</small>' : '');
                      const dtTxt = fmtUiDate(p.recognition_date || p.paid_at || p.created_at);
                      const st = String(p.status || '—').toUpperCase();
                      const stColor = st === 'COMPLETED' ? '#15803d' : (st === 'PENDING' ? '#d97706' : '#dc2626');
                      return `<div style="padding:0.48rem 0; border-bottom:1px solid #e2e8f0; display:flex; justify-content:space-between; align-items:center; gap:0.5rem; flex-wrap:wrap;">
                          <span><strong>${esc(p.payment_no || '')}</strong> · ${esc(whoTxt)} (${esc(p.payment_mode || '—')}) <small style="color:#64748b;">${esc(dtTxt)}</small>${typeTag}</span>
                          <span><strong>${esc(fmtRupeeINR(recvAmt))}</strong> · <span class="badge" style="color:${stColor}; border:1px solid ${stColor}; background:#fff;">${esc(st)}</span></span>
                      </div>`;
                  })
                  .join('')
            : `<span style="color:#64748b;">${esc(emptyText || 'No fee collections recorded for the selected filters.')}</span>`;
    }

    function _renderDashboardSummary(data) {
        state.lastDashboardData = data || {};
        const cards = (data && data.cards) || {};
        const fa = (data && data.filters_applied) || {};
        const prog = (data && data.progress_bar) || {};
        const isRestricted = Boolean(data && data.portfolio_restricted);
        const setTxt = (id, v) => { const e = document.getElementById(id); if (e) e.textContent = v; };

        if (Array.isArray(data.available_sessions) && data.available_sessions.length) {
            const dashAyEl = document.getElementById('dash_ay');
            if (dashAyEl && dashAyEl.options && !dashAyEl.options.length) {
                dashAyEl.innerHTML = data.available_sessions
                    .map((s) => `<option value="${esc(s.id)}">${esc(s.name || s.year_code)}</option>`)
                    .join('') + '<option value="ALL">All Academic Sessions</option>';
            }
            if (dashAyEl) dashAyEl.value = fa.academic_year_id || 'ALL';
        }
        if (Array.isArray(data.available_months)) {
            _syncDashboardMonthsDropdown(data.available_months);
            const moEl = document.getElementById('dash_month');
            if (moEl && fa.billing_month) moEl.value = fa.billing_month;
        }

        const roleNotice = document.getElementById('dash_role_notice');
        if (roleNotice) roleNotice.style.display = isRestricted ? 'block' : 'none';
        const demSec = document.getElementById('dash_demand_section');
        if (demSec) demSec.style.display = isRestricted ? 'none' : 'block';
        const outSec = document.getElementById('dash_outstanding_section');
        if (outSec) outSec.style.display = isRestricted ? 'none' : 'block';
        const progWrap = document.getElementById('dash_progress_wrap');
        if (progWrap) progWrap.style.display = isRestricted ? 'none' : 'block';
        const demChartCard = document.getElementById('dash_chart_demand_card');
        if (demChartCard) demChartCard.style.display = isRestricted ? 'none' : 'block';
        const advCard = document.getElementById('dash_card_adv_bal');
        if (advCard) advCard.style.display = isRestricted ? 'none' : 'flex';

        setTxt('dash_demand_scope_tag', fa.demand_scope_label || 'Full Session');
        setTxt('dash_collection_scope_tag', fa.collection_scope_label || 'Period Total');
        setTxt('dash_scope_badges', `${fa.demand_scope_label || ''} · ${fa.collection_scope_label || ''}`);

        let clarifier = 'Demand & Outstanding reflect valid generated bills only (ungenerated future fees & void bills excluded).';
        if (fa.view_mode === 'MONTH_WISE' && fa.billing_month_label && isMoneyPresent(cards.allocated_to_period_invoices)) {
            clarifier = `Billing Month: ${fa.billing_month_label} | Collected on payment dates in ${fa.billing_month_label}: ${fmtRupeeINR(cards.gross_collection)} (Allocated to ${fa.billing_month_label} bills: ${fmtRupeeINR(cards.allocated_to_period_invoices)}).`;
        }
        setTxt('dash_scope_clarifier', clarifier);

        if (!isRestricted) {
            setTxt('dash_gross_demand', fmtRupeeINR(cards.gross_generated_demand));
            setTxt('dash_gross_demand_sub', `${cards.invoice_count ?? 0} valid bill(s) generated`);
            setTxt('dash_concessions', fmtRupeeINR(cards.total_concessions));
            _setDashCardTone('dash_card_concessions', toPaise(cards.total_concessions) > 0 ? 'dash-amber' : 'dash-slate');
            setTxt('dash_net_demand', fmtRupeeINR(cards.net_generated_demand));
            setTxt('dash_fee_settled', fmtRupeeINR(cards.total_fee_settled));
            setTxt(
                'dash_fee_settled_sub',
                `Payments: ${fmtRupeeINR(cards.settled_via_payments)} · Adv Adj: ${fmtRupeeINR(cards.settled_via_advance_utilization)}`
            );

            const totOutP = toPaise(cards.total_outstanding);
            const payOutP = toPaise(cards.currently_payable_dues);
            const upOutP = toPaise(cards.upcoming_outstanding);
            const stuOutCnt = Number(cards.students_with_outstanding || 0);
            const stuPayCnt = Number(cards.students_with_currently_payable_dues || 0);

            setTxt('dash_total_outstanding', fmtRupeeINR(cards.total_outstanding));
            _setDashCardTone('dash_card_total_out', totOutP > 0 ? 'dash-red' : 'dash-green');
            setTxt('dash_total_out_sub', totOutP > 0 ? 'Payable + generated upcoming due' : 'Zero outstanding balance');

            setTxt('dash_payable_dues', fmtRupeeINR(cards.currently_payable_dues));
            _setDashCardTone('dash_card_payable_out', payOutP > 0 ? 'dash-red' : 'dash-green');
            setTxt(
                'dash_payable_sub',
                `Prev Dues: ${fmtRupeeINR(cards.previous_dues_outstanding)} · Current: ${fmtRupeeINR(cards.current_month_payable_outstanding)}`
            );

            setTxt('dash_upcoming_outstanding', fmtRupeeINR(cards.upcoming_outstanding));
            _setDashCardTone('dash_card_upcoming_out', upOutP > 0 ? 'dash-amber' : 'dash-slate');

            setTxt('dash_due_count', String(stuOutCnt));
            _setDashCardTone('dash_card_stu_out', stuOutCnt > 0 ? 'dash-red' : 'dash-green');

            setTxt('dash_payable_students', String(stuPayCnt));
            _setDashCardTone('dash_card_stu_payable', stuPayCnt > 0 ? 'dash-red' : 'dash-green');

            setTxt('dash_avail_advance', fmtRupeeINR(cards.available_advance_balance));

            // Progress Bar
            const setW = (id, pct) => {
                const e = document.getElementById(id);
                if (e && e.style) e.style.width = `${Math.max(0, Math.min(100, Number(pct || 0)))}%`;
            };
            setW('dash_prog_settled', prog.settled_pct);
            setW('dash_prog_payable', prog.payable_pct);
            setW('dash_prog_upcoming', prog.upcoming_pct);
            setTxt('dash_prog_settled_lbl', `${fmtRupeeINR(prog.settled_amount)} (${prog.settled_pct || 0}%)`);
            setTxt('dash_prog_payable_lbl', `${fmtRupeeINR(prog.currently_payable_dues)} (${prog.payable_pct || 0}%)`);
            setTxt('dash_prog_upcoming_lbl', `${fmtRupeeINR(prog.upcoming_outstanding)} (${prog.upcoming_pct || 0}%)`);
            setTxt(
                'dash_progress_summary_txt',
                toPaise(prog.net_demand) > 0
                    ? `Net Demand: ${fmtRupeeINR(prog.net_demand)} (${prog.settled_pct || 0}% recovered)`
                    : 'No generated net fee demand in selected scope yet.'
            );
        }

        setTxt('dash_today_gross', fmtRupeeINR(cards.gross_collection));
        setTxt(
            'dash_gross_col_sub',
            `Bills: ${fmtRupeeINR(cards.fresh_invoice_collections)} · Adv Deposit: ${fmtRupeeINR(cards.advance_deposits_collected)}`
        );
        setTxt('dash_today_net', fmtRupeeINR(cards.net_collection));
        setTxt('dash_today_count', String(cards.receipts_issued ?? 0));
        setTxt('dash_receipts_sub', `${cards.payment_count ?? 0} confirmed transaction(s)`);

        const pChqCnt = Number(cards.pending_cheques_count || 0);
        setTxt('dash_pending_cheques', String(pChqCnt));
        _setDashCardTone('dash_card_cheques', pChqCnt > 0 ? 'dash-amber' : 'dash-slate');
        setTxt('dash_pending_cheques_sub', `Total ${fmtRupeeINR(cards.pending_cheques_amount)} awaiting clearance`);

        setTxt('dash_refunds_reversals', fmtRupeeINR(cards.refunds_reversals_total));
        setTxt(
            'dash_refunds_sub',
            `Refunds: ${fmtRupeeINR(cards.refunds_amount)} · Rev/Bounced: ${fmtRupeeINR(fromPaise(toPaise(cards.reversals_amount) + toPaise(cards.bounced_amount)))}`
        );

        _renderDashboardCharts(data.charts || {});
        _renderDashboardRecentList(data.recent_collections || [], 'No fee collections matched the selected filters.');
    }

    function onDashboardFilterChange(kind) {
        if (kind === 'ay' || kind === 'mode') {
            _syncDashboardMonthsDropdown(null);
        }
        loadFeeDashboard();
    }

    function resetDashboardFilters() {
        const sessions = _normalizeSessionList((state.master && state.master.academic_sessions) || []);
        const def = _selectDefaultSession(sessions);
        const ayEl = document.getElementById('dash_ay');
        const modeEl = document.getElementById('dash_view_mode');
        if (ayEl && def) ayEl.value = String(def.id);
        if (modeEl) modeEl.value = 'FULL_SESSION';
        _syncDashboardMonthsDropdown(null);
        loadFeeDashboard();
    }

    function openDueFeesFromDashboard() {
        const ayEl = document.getElementById('dash_ay');
        const dueAy = document.getElementById('due_ay');
        if (ayEl && dueAy) {
            dueAy.value = ayEl.value && ayEl.value !== 'ALL' ? ayEl.value : '';
        }
        return switchFeeSection('dues');
    }

    async function loadFeeDashboard() {
        const ayEl = document.getElementById('dash_ay');
        const modeEl = document.getElementById('dash_view_mode');
        const moEl = document.getElementById('dash_month');
        const frEl = document.getElementById('dash_from_date');
        const toEl = document.getElementById('dash_to_date');

        const qs = new URLSearchParams();
        if (ayEl && ayEl.value) qs.set('academic_year_id', ayEl.value);
        const mode = modeEl ? modeEl.value : 'FULL_SESSION';
        qs.set('view_mode', mode);
        if (mode === 'MONTH_WISE' && moEl && moEl.value) qs.set('month', moEl.value);
        if (mode === 'CUSTOM_RANGE') {
            if (frEl && frEl.value) qs.set('from_date', frEl.value);
            if (toEl && toEl.value) qs.set('to_date', toEl.value);
        }

        const dashResp = await _optionalApiJson('/api/desktop/erp/payments/dashboard-summary?' + qs.toString());
        if (dashResp.res && dashResp.res.ok && dashResp.body && dashResp.body.success && dashResp.body.data) {
            return _renderDashboardSummary(dashResp.body.data);
        }

        // Legacy fallback when connected to an older backend without /payments/dashboard-summary
        const today = getSchoolTodayISO();
        const [repRes, cqRes, dueRes] = await Promise.all([
            apiJson(`/api/desktop/erp/payments/reports/daily?from_date=${today}&to_date=${today}&limit=20`),
            apiJson('/api/desktop/erp/payments/cheques?status=PENDING&limit=20'),
            cfg().billCaps && cfg().billCaps.reports_finance
                ? apiJson('/api/desktop/erp/billing/reports/outstanding?limit=20')
                : Promise.resolve({ res: { ok: false }, body: {} }),
        ]);

        const repSum = (repRes.body && repRes.body.data && repRes.body.data.summary) || {};
        const pendingCheques = (cqRes.body && cqRes.body.data && (cqRes.body.data.cheques || cqRes.body.data.items)) || [];
        const dueRows = (dueRes.body && dueRes.body.data && (dueRes.body.data.items || dueRes.body.data.rows)) || [];

        const gross = isMoneyPresent(repSum.gross_collection) ? repSum.gross_collection : repSum.total_collected;
        const net = isMoneyPresent(repSum.net_collection) ? repSum.net_collection : gross;
        const cnt = repSum.payment_count ?? repSum.transaction_count ?? (repRes.res && repRes.res.ok ? 0 : '—');

        const setTxt = (id, v) => { const e = document.getElementById(id); if (e) e.textContent = v; };
        setTxt('dash_today_gross', fmtAuthINR(gross));
        setTxt('dash_today_net', fmtAuthINR(net));
        setTxt('dash_today_count', String(cnt));
        setTxt('dash_pending_cheques', String(pendingCheques.length));
        setTxt('dash_due_count', String(dueRows.length));

        const recentEl = document.getElementById('dash_recent_box');
        if (recentEl) {
            const recentRes = await apiJson('/api/desktop/erp/payments?limit=8');
            const rows = (recentRes.body && recentRes.body.data && (recentRes.body.data.payments || recentRes.body.data.items)) || [];
            recentEl.innerHTML = rows.length
                ? rows
                      .map((p) => {
                          const recvAmt = resolvePaymentReceived(p);
                          const stuNm = resolvePaymentStudentName(p);
                          const whoTxt = stuNm || p.payer_name || 'Family';
                          const typeTag = p.is_advance_only
                              ? ' <small style="color:#0369a1;">(Advance)</small>'
                              : (p.is_family_payment ? ' <small style="color:#1d4ed8;">(Family)</small>' : '');
                          const dtTxt = fmtUiDate(p.paid_at || p.created_at);
                          return `<div style="padding:0.45rem 0; border-bottom:1px solid #e2e8f0; display:flex; justify-content:space-between; gap:0.5rem;">
                              <span><strong>${esc(p.payment_no || '')}</strong> · ${esc(whoTxt)} (${esc(p.payment_mode || '—')}) <small style="color:#64748b;">${esc(dtTxt)}</small>${typeTag}</span>
                              <span><strong>${fmtAuthINR(recvAmt)}</strong> · <span class="badge">${esc(p.status || '—')}</span></span>
                          </div>`;
                      })
                      .join('')
                : '<span style="color:#64748b;">No fee collections recorded yet today.</span>';
        }
    }

    async function _refreshDashboardSafe() {
        try { await loadFeeDashboard(); } catch (_) {}
    }

    // ------------------------------------------------------------------
    // 3. Guided First-Time School Fee Setup & Invoices
    // ------------------------------------------------------------------
    function renderPresetSetupRows(prefillMapOpt) {
        const wrap = document.getElementById('wiz_presets_body');
        if (!wrap) return;
        const prefillByCode = prefillMapOpt || null;
        const presetHtml = STANDARD_FEE_PRESETS.map(
            (p, idx) => {
                const pf = prefillByCode ? prefillByCode[p.code] : null;
                const isChecked = prefillByCode ? !!pf : (p.code === 'TUITION' || p.code === 'ADMISSION');
                const amtVal = pf ? pf.amount : p.defaultAmount;
                const dueVal = pf && pf.due_day ? String(pf.due_day) : p.dueDay;
                const isOpt = pf ? !!pf.is_optional : !!p.optionalByDefault;
                return `
            <tr data-wiz-row="${idx}">
                <td style="padding:0.4rem;"><input type="checkbox" class="wiz-chk" data-idx="${idx}" ${isChecked ? 'checked' : ''}></td>
                <td style="padding:0.4rem;"><strong>${esc(p.name)}</strong> <small style="color:#64748b;">(${esc(p.code)})</small></td>
                <td style="padding:0.4rem;">${esc(p.frequency)}</td>
                <td style="padding:0.4rem;"><input type="number" step="0.01" min="0" class="wiz-amt" data-idx="${idx}" value="${esc(amtVal)}" placeholder="0.00" style="width:110px; padding:0.3rem; border:1px solid #cbd5e1; border-radius:4px;"></td>
                <td style="padding:0.4rem;"><input type="number" min="1" max="31" class="wiz-due" data-idx="${idx}" value="${esc(dueVal)}" placeholder="Due day" style="width:75px; padding:0.3rem; border:1px solid #cbd5e1; border-radius:4px;"></td>
                <td style="padding:0.4rem;"><input type="checkbox" class="wiz-opt" data-idx="${idx}" ${isOpt ? 'checked' : ''}> Optional</td>
            </tr>`;
            }
        ).join('');

        const customRows = state.customWizardRows || [];
        const customHtml = customRows
            .map((cr, cidx) => {
                const idx = STANDARD_FEE_PRESETS.length + cidx;
                return `
                <tr data-custom-row="${cidx}" data-wiz-row="${idx}">
                    <td style="padding:0.4rem;"><input type="checkbox" class="wiz-chk" data-idx="${idx}" checked></td>
                    <td style="padding:0.4rem;">
                        <input type="text" class="wiz-cname" data-idx="${idx}" value="${esc(cr.name || '')}" placeholder="Custom fee name" style="width:140px; padding:0.25rem; border:1px solid #cbd5e1; border-radius:4px;">
                        <select class="wiz-ccat" data-idx="${idx}" style="padding:0.25rem; border:1px solid #cbd5e1; border-radius:4px;">
                            ${['OTHER', 'TUITION', 'ADMISSION', 'ANNUAL', 'EXAM', 'TRANSPORT', 'HOSTEL', 'LAB', 'LIBRARY', 'SPORTS', 'DEVELOPMENT']
                                .map((cat) => `<option value="${cat}" ${cr.category === cat ? 'selected' : ''}>${cat}</option>`)
                                .join('')}
                        </select>
                    </td>
                    <td style="padding:0.4rem;">
                        <select class="wiz-cfreq" data-idx="${idx}" style="padding:0.25rem; border:1px solid #cbd5e1; border-radius:4px;">
                            ${['ONE_TIME', 'MONTHLY', 'QUARTERLY', 'HALF_YEARLY', 'ANNUAL', 'EXAM_SPECIFIC', 'CUSTOM']
                                .map((fr) => `<option value="${fr}" ${cr.frequency === fr ? 'selected' : ''}>${fr}</option>`)
                                .join('')}
                        </select>
                    </td>
                    <td style="padding:0.4rem;"><input type="number" step="0.01" min="0" class="wiz-amt" data-idx="${idx}" value="${esc(cr.amount || '')}" placeholder="0.00" style="width:110px; padding:0.3rem; border:1px solid #cbd5e1; border-radius:4px;"></td>
                    <td style="padding:0.4rem;"><input type="number" min="1" max="31" class="wiz-due" data-idx="${idx}" value="${esc(cr.dueDay || '')}" placeholder="Due day" style="width:75px; padding:0.3rem; border:1px solid #cbd5e1; border-radius:4px;"></td>
                    <td style="padding:0.4rem;">
                        <input type="checkbox" class="wiz-opt" data-idx="${idx}" ${cr.isOptional ? 'checked' : ''}> Optional
                        <button type="button" class="btn btn-secondary" style="font-size:0.7rem; padding:0.15rem 0.4rem; margin-left:0.3rem;" onclick="FeeUI.removeCustomWizardRow(${cidx})">×</button>
                    </td>
                </tr>`;
            })
            .join('');
        wrap.innerHTML = presetHtml + customHtml;
    }

    function addCustomWizardRow() {
        if (!Array.isArray(state.customWizardRows)) state.customWizardRows = [];
        state.customWizardRows.push({ name: '', category: 'OTHER', frequency: 'QUARTERLY', amount: '', dueDay: '', isOptional: false });
        renderPresetSetupRows();
    }

    function removeCustomWizardRow(cidx) {
        if (!Array.isArray(state.customWizardRows)) return;
        state.customWizardRows.splice(cidx, 1);
        renderPresetSetupRows();
    }

    function _structuresOverlap(st, efFrom, efTo) {
        if (!st || (st.status !== 'ACTIVE' && st.status !== 'FINALIZED')) return false;
        const aS = st.effective_from || '1900-01-01';
        const aE = st.effective_to || '2999-12-31';
        const bS = efFrom || '1900-01-01';
        const bE = efTo || '2999-12-31';
        return aS <= bE && aE >= bS;
    }

    function _normalizeStructureItems(rawObj) {
        if (!rawObj || typeof rawObj !== 'object') {
            return { hasItemsArray: false, items: [] };
        }
        const rawArr = Array.isArray(rawObj.items)
            ? rawObj.items
            : (Array.isArray(rawObj.lines) ? rawObj.lines : (Array.isArray(rawObj.structure_items) ? rawObj.structure_items : null));
        if (!rawArr) return { hasItemsArray: false, items: [] };
        const headsById = {};
        ((state.master && state.master.fee_heads) || []).forEach((h) => {
            if (h && h.id) headsById[String(h.id)] = h;
        });
        const items = rawArr.map((it) => {
            const hObj = (it && it.fee_head_id && headsById[String(it.fee_head_id)]) || {};
            const normAmt = it && it.amount !== undefined && it.amount !== null ? String(it.amount) : '';
            return Object.assign({}, it, {
                fee_head_id: (it && it.fee_head_id) || hObj.id || '',
                head_code: (it && (it.head_code || it.fee_head_code)) || hObj.head_code || '',
                head_name: (it && (it.head_name || it.fee_head_name || it.name)) || hObj.name || hObj.head_code || 'Fee',
                fee_head_name: (it && (it.fee_head_name || it.head_name || it.name)) || hObj.name || hObj.head_code || 'Fee',
                head_category: (it && (it.head_category || it.category)) || hObj.category || 'OTHER',
                head_frequency: (it && (it.head_frequency || it.frequency)) || hObj.frequency || 'CUSTOM',
                amount: normAmt,
                due_day: (it && it.due_day !== undefined) ? it.due_day : null,
                is_optional: !!(it && it.is_optional),
            });
        });
        return { hasItemsArray: true, items };
    }

    function _syncStructureIntoMaster(updatedSt) {
        if (!updatedSt || !updatedSt.id) return;
        if (!state.master) state.master = {};
        if (!Array.isArray(state.master.fee_structures)) state.master.fee_structures = [];
        const idx = state.master.fee_structures.findIndex((x) => String(x.id) === String(updatedSt.id));
        if (idx >= 0) state.master.fee_structures[idx] = updatedSt;
        else state.master.fee_structures.push(updatedSt);
    }

    async function _hydrateOneStructure(st, forceRefresh) {
        if (!st || !st.id) return { ok: false, structure: st, error: 'Missing fee structure ID.' };
        if (!forceRefresh && st._itemsLoaded === true && Array.isArray(st.items)) {
            return { ok: true, structure: st, error: null };
        }
        const { res, body } = await _optionalApiJson(`/api/desktop/erp/billing/fee-structures/${st.id}`);
        if (!res || !res.ok || !body || !body.success || !body.data || !body.data.fee_structure) {
            const errMsg = (body && body.error && body.error.message) || 'Could not retrieve fee structure items from server.';
            st._itemsLoaded = false;
            st._itemsLoadError = errMsg;
            _syncStructureIntoMaster(st);
            return { ok: false, structure: st, error: errMsg };
        }
        const detailSt = body.data.fee_structure;
        const normSource = (detailSt.items || detailSt.lines || detailSt.structure_items) ? detailSt : body.data;
        const norm = _normalizeStructureItems(normSource);
        const merged = Object.assign({}, st, detailSt);
        if (!norm.hasItemsArray) {
            const errMsg = 'Fee structure details did not include fee items.';
            merged._itemsLoaded = false;
            merged._itemsLoadError = errMsg;
            _syncStructureIntoMaster(merged);
            return { ok: false, structure: merged, error: errMsg };
        }
        merged.items = norm.items;
        merged._itemsLoaded = true;
        merged._itemsLoadError = null;
        _syncStructureIntoMaster(merged);
        return { ok: true, structure: merged, error: null };
    }

    async function _hydrateStructureDetails(structures) {
        const list = Array.isArray(structures) ? structures : [];
        const needHydrate = [];
        const seen = new Set();
        for (const st of list) {
            if (!st || !st.id || seen.has(String(st.id))) continue;
            seen.add(String(st.id));
            const norm = _normalizeStructureItems(st);
            if (norm.hasItemsArray) {
                st.items = norm.items;
                st._itemsLoaded = true;
                st._itemsLoadError = null;
            } else {
                st._itemsLoaded = false;
                st._itemsLoadError = null;
                needHydrate.push(st);
            }
        }
        // Prioritize active/finalized items first, in bounded batches of 3 for VPS efficiency
        needHydrate.sort((a, b) => {
            const rank = (x) => (x.status === 'FINALIZED' ? 0 : (x.status === 'ACTIVE' ? 1 : (x.status === 'DRAFT' ? 2 : 3)));
            return rank(a) - rank(b);
        });
        const toFetch = needHydrate.slice(0, 30);
        for (let i = 0; i < toFetch.length; i += 3) {
            await Promise.all(toFetch.slice(i, i + 3).map((st) => _hydrateOneStructure(st, false)));
        }
        return state.master && Array.isArray(state.master.fee_structures) ? state.master.fee_structures : list;
    }

    function _partitionContextStructures(ayId, clsId) {
        const matching = (state.master && state.master.fee_structures ? state.master.fee_structures : []).filter(
            (st) => String(st.academic_year_id) === String(ayId) && String(st.class_id) === String(clsId) && st.status !== 'ARCHIVED'
        );
        const sortByVerDesc = (a, b) => (Number(b.version_no || 1) - Number(a.version_no || 1));
        const liveList = matching
            .filter((s) => s.status === 'FINALIZED' || s.status === 'ACTIVE')
            .sort((a, b) => {
                const ar = a.status === 'FINALIZED' ? 0 : 1;
                const br = b.status === 'FINALIZED' ? 0 : 1;
                return ar !== br ? ar - br : sortByVerDesc(a, b);
            });
        const draftList = matching.filter((s) => s.status === 'DRAFT').sort(sortByVerDesc);
        return { matching, liveList, draftList, primaryLive: liveList[0] || null };
    }

    function _formatStructureItemsSummary(st) {
        if (!st) return '';
        if (st._itemsLoadError) {
            return `<span style="color:#991b1b;">Error loading fee items: ${esc(st._itemsLoadError)} (Retry via View before editing or revising).</span>`;
        }
        if (st._itemsLoaded !== true || !Array.isArray(st.items)) {
            return '<span style="color:#64748b;">Fee items not loaded yet. Click View to inspect items.</span>';
        }
        if (!st.items.length) {
            return '<span style="color:#991b1b;">No fee items configured on this structure.</span>';
        }
        return esc(
            st.items
                .map((it) => {
                    const nm = displayFeeName(it.head_name || it.fee_head_name || it.head_code || 'Fee');
                    const fr = it.head_frequency ? ` (${it.head_frequency})` : '';
                    const due = it.due_day ? `, Due Day ${it.due_day}` : '';
                    const opt = it.is_optional ? ' [Optional]' : '';
                    return `${nm}${fr}: INR ${it.amount}${due}${opt}`;
                })
                .join(' · ')
        );
    }

    function renderWizardContextBanner() {
        const banner = document.getElementById('wiz_existing_banner');
        const formWrap = document.getElementById('wiz_form_wrap');
        const ayEl = document.getElementById('wiz_ay');
        const clsEl = document.getElementById('wiz_cls');
        const ayId = ayEl ? ayEl.value : '';
        const clsId = clsEl ? clsEl.value : '';
        const canWrite = !!(cfg().billCaps && cfg().billCaps.structures_write && !cfg().graceReadOnly);
        const cancelBtn = document.getElementById('wiz_cancel_edit_btn');
        if (cancelBtn) cancelBtn.style.display = state.wizEditingDraftId ? 'inline-block' : 'none';
        if (!banner || !ayId || !clsId) {
            if (banner) { banner.style.display = 'none'; banner.innerHTML = ''; }
            if (formWrap) formWrap.style.display = 'block';
            return;
        }
        const { matching, draftList, primaryLive } = _partitionContextStructures(ayId, clsId);
        if (!matching.length) {
            if (formWrap) formWrap.style.display = 'block';
            banner.style.display = 'block';
            banner.innerHTML = '<div style="padding:0.55rem 0.75rem; background:#f8fafc; border:1px dashed #cbd5e1; border-radius:6px; font-size:0.81rem; color:#475569;"><strong>First-Time Class Fee Setup:</strong> No active, finalized, or draft fee structure exists for this class and academic session yet. Enter applicable amounts below to create one.</div>';
            return;
        }

        // Only expand setup form on explicit Edit Draft or true first-time setup
        if (formWrap) {
            formWrap.style.display = state.wizEditingDraftId ? 'block' : 'none';
        }

        const sectionsHtml = [];
        if (primaryLive) {
            const liveHasErr = !!primaryLive._itemsLoadError || primaryLive._itemsLoaded !== true;
            const liveDisAttr = liveHasErr ? 'disabled' : '';
            const bg = liveHasErr ? '#fef2f2' : '#f0fdf4';
            const bd = liveHasErr ? '#fecaca' : '#86efac';
            const fg = liveHasErr ? '#991b1b' : '#166534';
            sectionsHtml.push(`
                <div style="padding:0.65rem 0.85rem; background:${bg}; border:1px solid ${bd}; border-radius:8px; color:${fg}; font-size:0.82rem; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.5rem;">
                    <div>
                        <strong>${esc(primaryLive.status)} Fee Structure Found:</strong> ${esc(primaryLive.name)} (v${esc(primaryLive.version_no ?? 1)})
                        <div style="font-size:0.78rem; color:#334155; margin-top:0.2rem;">${_formatStructureItemsSummary(primaryLive)}</div>
                    </div>
                    <div style="display:flex; gap:0.35rem; flex-wrap:wrap;">
                        <button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.24rem 0.55rem;" onclick="FeeUI.openStructureModal('${esc(primaryLive.id)}','view')">View</button>
                        ${canWrite ? `<button type="button" class="btn btn-primary" style="font-size:0.74rem; padding:0.24rem 0.55rem;" ${liveDisAttr} onclick="FeeUI.openStructureModal('${esc(primaryLive.id)}','revision')">Create Revision</button>` : ''}
                        ${canWrite ? `<button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.24rem 0.55rem;" ${liveDisAttr} onclick="FeeUI.openStructureModal('${esc(primaryLive.id)}','copy')">Copy Structure</button>` : ''}
                    </div>
                </div>`);
        }

        if (draftList.length) {
            const draftsRows = draftList.map((d) => {
                const dHasErr = !!d._itemsLoadError || d._itemsLoaded !== true;
                const dDisAttr = dHasErr ? 'disabled' : '';
                const isEditingThis = state.wizEditingDraftId && String(state.wizEditingDraftId) === String(d.id);
                return `
                    <div style="padding:0.45rem 0.65rem; background:#fff; border:1px solid #bfdbfe; border-radius:6px; margin-top:0.35rem; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.4rem;">
                        <div>
                            <strong>${esc(d.name)}</strong> (v${esc(d.version_no ?? 1)}) <span class="badge" style="background:#dbeafe;color:#1d4ed8;">DRAFT</span>
                            ${isEditingThis ? ' <span class="badge" style="background:#dcfce7;color:#166534;">Editing Now</span>' : ''}
                            <div style="font-size:0.76rem; color:#475569; margin-top:0.15rem;">${_formatStructureItemsSummary(d)}</div>
                        </div>
                        <div style="display:flex; gap:0.35rem; flex-wrap:wrap;">
                            <button type="button" class="btn btn-secondary" style="font-size:0.72rem; padding:0.2rem 0.5rem;" onclick="FeeUI.openStructureModal('${esc(d.id)}','view')">View</button>
                            ${canWrite ? `<button type="button" class="btn btn-primary" style="font-size:0.72rem; padding:0.2rem 0.5rem;" ${dDisAttr} onclick="FeeUI.loadDraftIntoWizard('${esc(d.id)}')">Edit Draft</button>` : ''}
                            ${canWrite ? `<button type="button" class="btn btn-primary" style="font-size:0.72rem; padding:0.2rem 0.5rem; background:#16a34a;" ${dDisAttr} onclick="FeeUI.fsAction('${esc(d.id)}','finalize')">Finalize</button>` : ''}
                        </div>
                    </div>`;
            }).join('');
            sectionsHtml.push(`
                <div style="padding:0.55rem 0.75rem; background:#eff6ff; border:1px solid #93c5fd; border-radius:8px; color:#1e3a8a; font-size:0.8rem; margin-top:${primaryLive ? '0.45rem' : '0'};">
                    <strong>Pending Draft Revision${draftList.length > 1 ? 's' : ''} (${draftList.length}):</strong>
                    ${draftsRows}
                </div>`);
        }

        banner.style.display = 'block';
        banner.innerHTML = sectionsHtml.join('');
    }

    async function loadDraftIntoWizard(structureId) {
        clearFeeAlert();
        let st = (state.master && state.master.fee_structures || []).find((x) => String(x.id) === String(structureId));
        if (!st) return showFeeAlert('Draft fee structure not found in current session list.', true);
        if (st._itemsLoaded !== true || !Array.isArray(st.items)) {
            const hyd = await _hydrateOneStructure(st, false);
            st = hyd.structure || st;
            if (!hyd.ok || !Array.isArray(st.items)) {
                renderWizardContextBanner();
                return showFeeAlert(`Could not load draft fee amounts: ${hyd.error || 'Server detail endpoint failed.'}`, true);
            }
        }
        const ayEl = document.getElementById('wiz_ay');
        const clsEl = document.getElementById('wiz_cls');
        const nameEl = document.getElementById('wiz_name');
        const efFromEl = document.getElementById('wiz_ef_from');
        const efToEl = document.getElementById('wiz_ef_to');
        if (ayEl && st.academic_year_id) ayEl.value = st.academic_year_id;
        if (clsEl && st.class_id) clsEl.value = st.class_id;
        if (nameEl) nameEl.value = st.name || '';
        if (efFromEl) efFromEl.value = st.effective_from || '';
        if (efToEl) efToEl.value = st.effective_to || '';
        state.wizEditingDraftId = st.id;

        const prefillByCode = {};
        const customRows = [];
        const presetCodes = new Set(STANDARD_FEE_PRESETS.map((p) => p.code));
        st.items.forEach((it) => {
            const hCode = String(it.head_code || '').toUpperCase();
            if (presetCodes.has(hCode)) {
                prefillByCode[hCode] = { amount: String(it.amount ?? ''), due_day: it.due_day, is_optional: !!it.is_optional };
            } else {
                customRows.push({
                    code: hCode,
                    name: it.head_name || it.fee_head_name || hCode,
                    category: it.head_category || 'OTHER',
                    frequency: it.head_frequency || 'CUSTOM',
                    amount: String(it.amount ?? ''),
                    dueDay: it.due_day ? String(it.due_day) : '',
                    isOptional: !!it.is_optional,
                });
            }
        });
        state.customWizardRows = customRows;
        renderPresetSetupRows(prefillByCode);
        renderWizardContextBanner();
        clearFeeAlert();
    }

    function cancelDraftEdit() {
        state.wizEditingDraftId = null;
        state.customWizardRows = [];
        const nameEl = document.getElementById('wiz_name');
        const efFromEl = document.getElementById('wiz_ef_from');
        const efToEl = document.getElementById('wiz_ef_to');
        if (nameEl) nameEl.value = '';
        if (efFromEl) efFromEl.value = '';
        if (efToEl) efToEl.value = '';
        renderPresetSetupRows();
        renderWizardContextBanner();
        clearFeeAlert();
    }

    function onWizardContextChange() {
        clearFeeAlert();
        const ayEl = document.getElementById('wiz_ay');
        const clsEl = document.getElementById('wiz_cls');
        const ayId = ayEl ? ayEl.value : '';
        const clsId = clsEl ? clsEl.value : '';
        state.wizEditingDraftId = null;
        const nameEl = document.getElementById('wiz_name');
        const efFromEl = document.getElementById('wiz_ef_from');
        const efToEl = document.getElementById('wiz_ef_to');
        if (nameEl) nameEl.value = '';
        if (efFromEl) efFromEl.value = '';
        if (efToEl) efToEl.value = '';
        const wizPrev = document.getElementById('wiz-preview-box');
        if (wizPrev) { wizPrev.style.display = 'none'; wizPrev.innerHTML = ''; }
        state.customWizardRows = [];
        renderPresetSetupRows();
        const { primaryLive, draftList } = _partitionContextStructures(ayId, clsId);
        // Only auto-load a single draft into the editor when no finalized/active structure exists AND items are loaded
        if (!primaryLive && draftList.length === 1 && draftList[0]._itemsLoaded === true && Array.isArray(draftList[0].items) && draftList[0].items.length) {
            loadDraftIntoWizard(draftList[0].id);
            return;
        }
        renderWizardContextBanner();
    }

    function _renderStructureCardHtml(st, canWrite) {
        const hasErr = !!st._itemsLoadError || st._itemsLoaded !== true;
        const disAttr = hasErr ? 'disabled' : '';
        const effTxt = (st.effective_from || st.effective_to)
            ? ` · ${fmtUiDate(st.effective_from || '')} to ${fmtUiDate(st.effective_to || '')}`
            : '';
        const summaryHtml = _formatStructureItemsSummary(st);
        return `
            <div style="padding:0.6rem; border:1px solid ${hasErr ? '#fecaca' : '#e2e8f0'}; background:${hasErr ? '#fef2f2' : '#fff'}; border-radius:8px; margin-bottom:0.5rem;">
                <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.4rem;">
                    <div><strong>${esc(st.name || st.structure_name)}</strong> <small style="color:#64748b;">(${esc(st.academic_year_code || '')} · ${esc(st.class_name || '')} · v${esc(st.version_no ?? 1)}${esc(effTxt)})</small> · <span class="badge">${esc(st.status)}</span></div>
                    <div style="display:flex; gap:0.35rem; flex-wrap:wrap;">
                        <button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.25rem 0.55rem;" onclick="FeeUI.openStructureModal('${esc(st.id)}','view')">View</button>
                        ${canWrite && st.status === 'DRAFT' ? `<button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.25rem 0.55rem;" ${disAttr} onclick="FeeUI.loadDraftIntoWizard('${esc(st.id)}')">Edit Draft</button><button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.25rem 0.55rem;" ${disAttr} onclick="FeeUI.fsAction('${esc(st.id)}','activate')">Activate</button><button type="button" class="btn btn-primary" style="font-size:0.74rem; padding:0.25rem 0.55rem;" ${disAttr} onclick="FeeUI.fsAction('${esc(st.id)}','finalize')">Finalize</button>` : ''}
                        ${canWrite && st.status === 'ACTIVE' ? `<button type="button" class="btn btn-primary" style="font-size:0.74rem; padding:0.25rem 0.55rem;" ${disAttr} onclick="FeeUI.fsAction('${esc(st.id)}','finalize')">Finalize</button><button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.25rem 0.55rem;" ${disAttr} onclick="FeeUI.openStructureModal('${esc(st.id)}','revision')">Create Revision</button>` : ''}
                        ${canWrite && st.status === 'FINALIZED' ? `<button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.25rem 0.55rem;" ${disAttr} onclick="FeeUI.openStructureModal('${esc(st.id)}','revision')">Create Revision</button>` : ''}
                        ${canWrite ? `<button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.25rem 0.55rem;" ${disAttr} onclick="FeeUI.openStructureModal('${esc(st.id)}','copy')">Copy</button>` : ''}
                    </div>
                </div>
                <div style="font-size:0.78rem; color:#475569; margin-top:0.3rem;">${summaryHtml}</div>
            </div>`;
    }

    async function loadSetupData() {
        clearFeeAlert();
        await _ensureSessionsLoaded(false);
        const [hRes, fRes, pRes, rRes, polRes] = await Promise.all([
            apiJson('/api/desktop/erp/billing/fee-heads?limit=100'),
            apiJson('/api/desktop/erp/billing/fee-structures?limit=100&include_items=true'),
            apiJson('/api/desktop/erp/billing/billing-periods?limit=100'),
            apiJson('/api/desktop/erp/billing/late-fee-rules?limit=50'),
            apiJson('/api/desktop/erp/billing/policy'),
        ]);
        const heads = (hRes.body && hRes.body.data && hRes.body.data.fee_heads) || [];
        let structures = (fRes.body && fRes.body.data && fRes.body.data.fee_structures) || [];
        state.billPeriods = (pRes.body && pRes.body.data && pRes.body.data.billing_periods) || [];
        state.lateRules = (rRes.body && rRes.body.data && rRes.body.data.rules) || (rRes.body && rRes.body.data && rRes.body.data.late_fee_rules) || [];
        state.billingPolicy = (polRes.body && polRes.body.data && polRes.body.data.policy) || null;
        renderBillingPolicyUI(state.billingPolicy);

        if (!state.master) state.master = {};
        state.master.fee_heads = heads;
        state.master.fee_structures = structures;
        await _hydrateStructureDetails(structures);
        structures = state.master.fee_structures || structures;
        renderWizardContextBanner();

        const hOpt = heads.map((h) => `<option value="${esc(h.id)}">${esc(h.name)} (${esc(h.frequency)})</option>`).join('');
        ['as_head', 'lfr_head'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.innerHTML = hOpt;
        });

        const optHeadsWrap = document.getElementById('gen_opt_heads');
        if (optHeadsWrap) {
            const optHeads = heads.filter((h) => h.is_optional && h.is_active !== false);
            optHeadsWrap.innerHTML = optHeads.length
                ? optHeads.map((h) => `<label style="font-size:0.78rem; margin-right:0.65rem;"><input type="checkbox" class="gen-opt-chk" value="${esc(h.id)}" onchange="FeeUI.invalidateInvoicePreview()"> ${esc(h.name)}</label>`).join('')
                : '<span style="font-size:0.78rem; color:#64748b;">No optional heads configured.</span>';
        }

        const fhList = document.getElementById('fh-list');
        if (fhList) {
            fhList.innerHTML = heads.length
                ? heads.map((h) => `<div style="padding:0.4rem 0; border-bottom:1px solid #e2e8f0;"><strong>${esc(h.name)}</strong> <small style="color:#64748b;">(${esc(h.head_code)}) · ${esc(h.category)} · ${esc(h.frequency)}${h.is_optional ? ' · Optional' : ''}</small></div>`).join('')
                : '<span style="color:#64748b;">No fee heads created yet. Use Guided Setup above to create standard school fees.</span>';
        }

        const fsList = document.getElementById('fs-list');
        if (fsList) {
            const canWrite = !!(cfg().billCaps && cfg().billCaps.structures_write && !cfg().graceReadOnly);
            if (!structures.length) {
                fsList.innerHTML = '<span style="color:#64748b;">No class-wise fee structures yet.</span>';
            } else {
                const liveList = structures.filter((s) => s.status === 'FINALIZED' || s.status === 'ACTIVE')
                    .sort((a, b) => (a.status === b.status ? Number(b.version_no || 1) - Number(a.version_no || 1) : (a.status === 'FINALIZED' ? -1 : 1)));
                const draftList = structures.filter((s) => s.status === 'DRAFT');
                const otherList = structures.filter((s) => s.status !== 'FINALIZED' && s.status !== 'ACTIVE' && s.status !== 'DRAFT');
                const chunks = [];
                if (liveList.length) {
                    chunks.push(`<div style="font-size:0.76rem; font-weight:700; color:#166534; text-transform:uppercase; margin-bottom:0.35rem;">Applicable Finalized / Active Structures (${liveList.length})</div>`);
                    chunks.push(liveList.map((st) => _renderStructureCardHtml(st, canWrite)).join(''));
                }
                if (draftList.length) {
                    chunks.push(`<div style="font-size:0.76rem; font-weight:700; color:#1d4ed8; text-transform:uppercase; margin:0.55rem 0 0.35rem;">Pending Drafts (${draftList.length})</div>`);
                    chunks.push(draftList.map((st) => _renderStructureCardHtml(st, canWrite)).join(''));
                }
                if (otherList.length) {
                    chunks.push(`<div style="font-size:0.76rem; font-weight:700; color:#64748b; text-transform:uppercase; margin:0.55rem 0 0.35rem;">Archived Structures (${otherList.length})</div>`);
                    chunks.push(otherList.map((st) => _renderStructureCardHtml(st, canWrite)).join(''));
                }
                fsList.innerHTML = chunks.join('');
            }
        }

        const bpList = document.getElementById('bp-list');
        if (bpList) {
            bpList.innerHTML = state.billPeriods.length
                ? state.billPeriods
                      .map(
                          (p) =>
                              `<div style="padding:0.4rem 0; border-bottom:1px solid #e2e8f0;"><strong>${esc(p.period_code)}</strong> · ${esc(p.name)} <small style="color:#64748b;">(${esc(p.academic_year_code || '')} · ${esc(p.period_type || 'MONTHLY')} · ${esc(p.start_date || '—')} to ${esc(p.end_date || '—')} · Due ${esc(p.due_date || '—')})</small>${p.is_active === false ? ' <span class="badge" style="background:#f1f5f9;color:#64748b;">Inactive</span>' : ''}</div>`
                      )
                      .join('')
                : '<span style="color:#64748b;">No billing periods configured yet.</span>';
        }
        populateGenPeriodDropdown();
        onBillingPeriodFieldChange();

        await refreshGenBillingContext();
        await loadInvoices();
    }

    function collectWizardValidation() {
        const items = [];
        const invalidRows = [];
        let selectedCount = 0;
        document.querySelectorAll('.wiz-chk').forEach((chk) => {
            const idx = Number(chk.dataset.idx);
            const rowEl = document.querySelector(`tr[data-wiz-row="${idx}"]`);
            const amtEl = document.querySelector(`.wiz-amt[data-idx="${idx}"]`);
            const nameEl = document.querySelector(`.wiz-cname[data-idx="${idx}"]`);
            if (rowEl && rowEl.style) rowEl.style.background = '';
            if (amtEl && amtEl.style) amtEl.style.borderColor = '#cbd5e1';
            if (nameEl && nameEl.style) nameEl.style.borderColor = '#cbd5e1';

            if (!chk.checked) return;
            selectedCount += 1;
            const preset = STANDARD_FEE_PRESETS[idx];
            const dueEl = document.querySelector(`.wiz-due[data-idx="${idx}"]`);
            const optEl = document.querySelector(`.wiz-opt[data-idx="${idx}"]`);
            const label = preset ? preset.name : (String((nameEl && nameEl.value) || '').trim() || `Custom row #${idx + 1}`);
            const rawAmt = String((amtEl && amtEl.value) || '').trim();
            const amtVal = rawAmt ? parseFloat(rawAmt) : NaN;
            let rowErr = '';

            if (!preset) {
                const cName = String((nameEl && nameEl.value) || '').trim();
                if (!cName) {
                    if (nameEl && nameEl.style) nameEl.style.borderColor = '#dc2626';
                    rowErr = `missing name for custom row #${idx + 1}`;
                }
            }
            if (!rawAmt || !Number.isFinite(amtVal) || amtVal < 0) {
                if (amtEl && amtEl.style) amtEl.style.borderColor = '#dc2626';
                rowErr = rowErr ? `${rowErr} & invalid amount` : `invalid amount for ${label}`;
            }
            if (rowErr) {
                if (rowEl && rowEl.style) rowEl.style.background = '#fef2f2';
                invalidRows.push(rowErr);
                return;
            }
            if (preset) {
                items.push({
                    code: preset.code,
                    name: preset.name,
                    category: preset.category,
                    frequency: preset.frequency,
                    amount: fromPaise(toPaise(amtVal)),
                    due_day: dueEl && dueEl.value ? parseInt(dueEl.value, 10) : null,
                    is_optional: !!(optEl && optEl.checked),
                });
            } else {
                const catEl = document.querySelector(`.wiz-ccat[data-idx="${idx}"]`);
                const freqEl = document.querySelector(`.wiz-cfreq[data-idx="${idx}"]`);
                const cName = String((nameEl && nameEl.value) || '').trim();
                const cCode = cName.toUpperCase().replace(/[^A-Z0-9]+/g, '_').replace(/^_|_$/g, '').slice(0, 28) || ('FEE_' + idx);
                items.push({
                    code: cCode,
                    name: cName,
                    category: (catEl && catEl.value) || 'OTHER',
                    frequency: (freqEl && freqEl.value) || 'CUSTOM',
                    amount: fromPaise(toPaise(amtVal)),
                    due_day: dueEl && dueEl.value ? parseInt(dueEl.value, 10) : null,
                    is_optional: !!(optEl && optEl.checked),
                });
            }
        });
        return { selectedCount, invalidRows, items };
    }

    function collectWizardItems() {
        const res = collectWizardValidation();
        if (res.invalidRows.length) {
            showFeeAlert(`Enter valid fee names and amounts for every selected fee row (${res.invalidRows.join('; ')}).`, true);
            return [];
        }
        return res.items;
    }

    async function previewGuidedSetup() {
        clearFeeAlert();
        const ayId = document.getElementById('wiz_ay').value;
        const clsId = document.getElementById('wiz_cls').value;
        const box = document.getElementById('wiz-preview-box');
        if (!ayId || !clsId) return showFeeAlert('Select Academic Session and Class first.', true);

        const sessions = state.master.academic_sessions || [];
        const selAy = sessions.find((s) => String(s.id) === String(ayId));
        if (selAy && selAy.status === 'CLOSED') {
            return showFeeAlert('Selected academic session is CLOSED. Previous sessions cannot receive new fee structures.', true);
        }

        const v = collectWizardValidation();
        if (v.selectedCount === 0) return showFeeAlert('Select at least one fee head and enter an amount.', true);
        if (v.invalidRows.length) {
            return showFeeAlert(`Enter valid fee names and amounts for selected rows (${v.invalidRows.join('; ')}).`, true);
        }
        const items = v.items;
        const efFrom = (document.getElementById('wiz_ef_from') && document.getElementById('wiz_ef_from').value) || null;
        const efTo = (document.getElementById('wiz_ef_to') && document.getElementById('wiz_ef_to').value) || null;
        if (efFrom && efTo && efTo < efFrom) return showFeeAlert('Effective To date cannot precede Effective From date.', true);

        const existing = (state.master.fee_structures || []).filter(
            (st) => String(st.academic_year_id) === String(ayId) && String(st.class_id) === String(clsId) && st.status !== 'ARCHIVED'
        );
        const overlappingLive = existing.find((st) => _structuresOverlap(st, efFrom, efTo));

        const total = items.reduce((acc, it) => acc + toPaise(it.amount), 0);
        if (box) {
            box.style.display = 'block';
            const warnHtml = overlappingLive
                ? `<div style="color:#991b1b; background:#fef2f2; border:1px solid #fecaca; padding:0.45rem; border-radius:6px; margin-top:0.35rem;"><strong>Conflict Notice:</strong> Existing ${esc(overlappingLive.status)} structure <strong>${esc(overlappingLive.name)}</strong> (v${esc(overlappingLive.version_no ?? 1)}) already covers this class/session effective window. Use <strong>Create Revision</strong> (or set non-overlapping effective dates / archive prior structure first) instead of saving a duplicate finalized structure.</div>`
                : (existing.length ? `<div style="color:#1d4ed8; margin-top:0.25rem;">Existing ${esc(existing[0].status)} structure: ${esc(existing[0].name)}.</div>` : '');
            box.innerHTML = `
                <div style="padding:0.75rem; background:#f0fdf4; border:1px solid #86efac; border-radius:8px; font-size:0.84rem;">
                    <strong>Fee Setup Preview (${items.length} heads · Total INR ${esc(fromPaise(total))})</strong>
                    ${warnHtml}
                    <ul style="margin:0.4rem 0 0 1.2rem;">
                        ${items.map((it) => `<li>${esc(it.name)} (${esc(it.frequency)}): INR ${esc(it.amount)}${it.is_optional ? ' [Optional]' : ''}</li>`).join('')}
                    </ul>
                </div>`;
        }
    }

    async function saveGuidedSetup(finalizeNow) {
        if (state.wizSubmitting) return;
        clearFeeAlert();
        const ayId = document.getElementById('wiz_ay').value;
        const clsId = document.getElementById('wiz_cls').value;
        const nameIn = (document.getElementById('wiz_name').value || '').trim();
        const efFrom = (document.getElementById('wiz_ef_from') && document.getElementById('wiz_ef_from').value) || null;
        const efTo = (document.getElementById('wiz_ef_to') && document.getElementById('wiz_ef_to').value) || null;
        if (!ayId || !clsId) return showFeeAlert('Select Academic Session and Class.', true);
        if (efFrom && efTo && efTo < efFrom) return showFeeAlert('Effective To date cannot precede Effective From date.', true);

        const v = collectWizardValidation();
        if (v.selectedCount === 0) return showFeeAlert('Select at least one fee head.', true);
        if (v.invalidRows.length) {
            return showFeeAlert(`Enter valid fee names and amounts for selected rows (${v.invalidRows.join('; ')}).`, true);
        }
        const items = v.items;

        // Prevent creating duplicate drafts or orphaned drafts
        const ctx = _partitionContextStructures(ayId, clsId);
        if (!state.wizEditingDraftId && ctx.draftList.length) {
            renderWizardContextBanner();
            return showFeeAlert(
                `A pending draft (${ctx.draftList[0].name} v${ctx.draftList[0].version_no ?? 1}) already exists for this class and academic session. Click 'Edit Draft' or 'Finalize' on the existing draft instead of creating a duplicate draft.`,
                true
            );
        }
        if (finalizeNow) {
            const conflictingLive = ctx.liveList.find(
                (st) => String(st.id) !== String(state.wizEditingDraftId || '') && _structuresOverlap(st, efFrom, efTo)
            );
            if (conflictingLive) {
                renderWizardContextBanner();
                return showFeeAlert(
                    `An active/finalized fee structure (${conflictingLive.name} v${conflictingLive.version_no ?? 1}) already covers this class/session effective window. Use 'Create Revision' or 'Copy Structure' above.`,
                    true
                );
            }
        }

        state.wizSubmitting = true;
        const draftBtn = document.getElementById('wiz_save_draft_btn');
        const finBtn = document.getElementById('wiz_save_finalize_btn');
        if (draftBtn) draftBtn.disabled = true;
        if (finBtn) finBtn.disabled = true;
        try {
            await ensureBillingPolicyIfMissing();

            const heads = [...(state.master.fee_heads || [])];
            const headByCode = {};
            heads.forEach((h) => { headByCode[String(h.head_code || '').toUpperCase()] = h; });

            const structItems = [];
            for (const it of items) {
                let head = headByCode[it.code];
                if (!head) {
                    const { res, body } = await apiJson('/api/desktop/erp/billing/fee-heads', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            head_code: it.code,
                            name: it.name,
                            category: it.category,
                            frequency: it.frequency,
                            is_optional: it.is_optional,
                        }),
                    });
                    if (!res.ok || !body.success) {
                        return showFeeAlert((body.error && body.error.message) || `Could not create fee head ${it.name}.`, true);
                    }
                    head = body.data && body.data.fee_head;
                    if (!head || !head.id) {
                        return showFeeAlert(`Server did not return created fee head for ${it.name}.`, true);
                    }
                    headByCode[it.code] = head;
                }
                const line = { fee_head_id: head.id, amount: it.amount, is_optional: it.is_optional };
                if (it.due_day && it.due_day >= 1 && it.due_day <= 31) line.due_day = it.due_day;
                structItems.push(line);
            }

            const clsObj = (state.master.classes || []).find((c) => String(c.id) === String(clsId));
            const ayObj = (state.master.academic_sessions || []).find((s) => String(s.id) === String(ayId));
            const clsCode = ((clsObj && (clsObj.code || clsObj.name)) || 'CLS').replace(/[^A-Za-z0-9]/g, '').toUpperCase().slice(0, 12);
            const ayCode = ((ayObj && (ayObj.year_code || ayObj.name)) || 'AY').replace(/[^A-Za-z0-9]/g, '').toUpperCase().slice(0, 10);
            const sname = nameIn || `${(clsObj && clsObj.name) || 'Class'} Fee Structure (${(ayObj && (ayObj.year_code || ayObj.name)) || 'Session'})`;

            let savedStructure = null;
            if (state.wizEditingDraftId) {
                const patchBody = { name: sname, items: structItems };
                if (efFrom) patchBody.effective_from = efFrom;
                if (efTo) patchBody.effective_to = efTo;
                const { res, body } = await apiJson(`/api/desktop/erp/billing/fee-structures/${state.wizEditingDraftId}`, {
                    method: 'PATCH',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(patchBody),
                });
                if (!res.ok || !body.success) {
                    return showFeeAlert((body.error && body.error.message) || 'Could not update draft fee structure.', true);
                }
                savedStructure = body.data.fee_structure;
            } else {
                const scode = `FS_${clsCode}_${ayCode}_${String(Date.now()).slice(-4)}`.slice(0, 40);
                const postBody = {
                    structure_code: scode,
                    name: sname,
                    academic_year_id: ayId,
                    class_id: clsId,
                    items: structItems,
                };
                if (efFrom) postBody.effective_from = efFrom;
                if (efTo) postBody.effective_to = efTo;
                const { res, body } = await apiJson('/api/desktop/erp/billing/fee-structures', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(postBody),
                });
                if (!res.ok || !body.success) {
                    return showFeeAlert((body.error && body.error.message) || 'Could not create fee structure.', true);
                }
                savedStructure = body.data.fee_structure;
            }

            if (finalizeNow && savedStructure && savedStructure.id) {
                await fsAction(savedStructure.id, 'finalize', false);
                state.wizEditingDraftId = null;
            } else {
                showFeeAlert('Fee structure saved as DRAFT. Preview and finalize when ready.', false);
                if (savedStructure && savedStructure.id) state.wizEditingDraftId = savedStructure.id;
                await loadSetupData();
            }
        } finally {
            state.wizSubmitting = false;
            if (draftBtn) draftBtn.disabled = false;
            if (finBtn) finBtn.disabled = false;
        }
    }

    async function createCustomFeeHead(e) {
        e.preventDefault();
        const name = document.getElementById('fh_name').value.trim();
        const codeRaw = (document.getElementById('fh_code').value || name).trim().toUpperCase().replace(/[^A-Z0-9_]/g, '_').slice(0, 30);
        const payload = {
            head_code: codeRaw || 'FEE_' + Date.now().toString().slice(-4),
            name,
            category: document.getElementById('fh_cat').value,
            frequency: document.getElementById('fh_freq').value,
            is_optional: document.getElementById('fh_optional').checked,
        };
        const { res, body } = await apiJson('/api/desktop/erp/billing/fee-heads', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Failed to add fee head.', true);
        showFeeAlert('Fee head added.', false);
        e.target.reset();
        await loadSetupData();
    }

    async function fsAction(id, act, archiveOverlapping) {
        const bodyReq = (act === 'activate' || act === 'finalize') ? { archive_overlapping: !!archiveOverlapping } : {};
        const { res, body } = await apiJson(`/api/desktop/erp/billing/fee-structures/${id}/${act}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(bodyReq),
        });
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || `Fee structure ${act} failed.`, true);
        showFeeAlert(`Fee structure ${act}d successfully.`, false);
        await loadSetupData();
    }

    function _showFsModalAlert(msg, isErr) {
        const el = document.getElementById('fs_modal_alert');
        if (!el) return;
        if (!msg) { el.style.display = 'none'; el.textContent = ''; return; }
        el.style.display = 'block';
        el.style.background = isErr ? '#fef2f2' : '#dcfce7';
        el.style.color = isErr ? '#991b1b' : '#166534';
        el.style.border = isErr ? '1px solid #fecaca' : '1px solid #bbf7d0';
        el.textContent = msg;
    }

    function closeStructureModal() {
        const m = document.getElementById('fs-modal');
        if (m) m.style.display = 'none';
        _showFsModalAlert('', false);
    }

    async function openStructureModal(id, mode) {
        const modal = document.getElementById('fs-modal');
        const titleEl = document.getElementById('fs_modal_title');
        const bodyEl = document.getElementById('fs_modal_body');
        if (!modal || !bodyEl) return;
        _showFsModalAlert('', false);
        modal.style.display = 'flex';
        bodyEl.innerHTML = 'Loading fee structure...';

        const listSt = (state.master && state.master.fee_structures || []).find((x) => String(x.id) === String(id)) || { id };
        const hyd = await _hydrateOneStructure(listSt, true);
        const st = hyd.structure;
        if (!hyd.ok || !st || !Array.isArray(st.items)) {
            if (titleEl) titleEl.textContent = `Fee Structure — Error Loading Items`;
            const errMsg = hyd.error || 'Could not retrieve fee structure details.';
            _showFsModalAlert(`${errMsg} Revision, copy, and finalization are disabled until items load.`, true);
            bodyEl.innerHTML = `
                <div style="padding:0.75rem; background:#fef2f2; border:1px solid #fecaca; border-radius:6px; color:#991b1b; font-size:0.84rem;">
                    <strong>Unable to load fee structure items:</strong> ${esc(errMsg)}
                    <div style="margin-top:0.55rem; display:flex; gap:0.45rem;">
                        <button type="button" class="btn btn-primary" onclick="FeeUI.retryStructureModalLoad('${esc(id)}','${esc(mode)}')">Retry</button>
                        <button type="button" class="btn btn-secondary" onclick="FeeUI.closeStructureModal()">Close</button>
                    </div>
                </div>`;
            state.activeModalStructure = null;
            renderWizardContextBanner();
            return;
        }
        const items = st.items;
        if (mode === 'view' && !items.length) {
            _showFsModalAlert('This fee structure contains zero fee items.', true);
        }
        const effTxt = (st.effective_from || st.effective_to)
            ? `${fmtUiDate(st.effective_from || '')} to ${fmtUiDate(st.effective_to || '')}`
            : 'Full Academic Session';

        if (mode === 'view') {
            if (titleEl) titleEl.textContent = `View Fee Structure — ${st.name}`;
            bodyEl.innerHTML = `
                <div style="margin-bottom:0.65rem; padding:0.6rem; background:#f8fafc; border:1px solid #cbd5e1; border-radius:6px;">
                    <div><strong>Code:</strong> ${esc(st.structure_code)} · <strong>Version:</strong> v${esc(st.version_no ?? 1)} · <span class="badge">${esc(st.status)}</span></div>
                    <div><strong>Session:</strong> ${esc(st.academic_year_code || '—')} · <strong>Class:</strong> ${esc(st.class_name || '—')} · <strong>Effective Window:</strong> ${esc(effTxt)}</div>
                </div>
                <table class="custom-table" style="width:100%; border-collapse:collapse;">
                    <thead><tr style="background:#eff6ff; text-align:left;"><th style="padding:0.4rem;">Fee Head</th><th style="padding:0.4rem;">Frequency</th><th style="padding:0.4rem;">Amount</th><th style="padding:0.4rem;">Due Day</th><th style="padding:0.4rem;">Eligibility</th><th style="padding:0.4rem;">Optional</th></tr></thead>
                    <tbody>
                        ${items.length ? items.map((it) => `<tr><td style="padding:0.4rem; border-bottom:1px solid #e2e8f0;">${esc(displayFeeName(it.head_name || it.fee_head_name))}</td><td style="padding:0.4rem; border-bottom:1px solid #e2e8f0;">${esc(it.head_frequency)}</td><td style="padding:0.4rem; border-bottom:1px solid #e2e8f0;"><strong>${fmtAuthINR(it.amount)}</strong></td><td style="padding:0.4rem; border-bottom:1px solid #e2e8f0;">${it.due_day ? esc(it.due_day) : 'Policy Default'}</td><td style="padding:0.4rem; border-bottom:1px solid #e2e8f0;">${it.is_optional ? 'Optional' : ((it.head_category === 'ADMISSION' || it.head_frequency === 'ONE_TIME') ? 'New Admission Only' : (it.head_frequency === 'ANNUAL' ? 'Once per Session' : 'Standard'))}</td><td style="padding:0.4rem; border-bottom:1px solid #e2e8f0;">${it.is_optional ? 'Yes' : 'No'}</td></tr>`).join('') : '<tr><td colspan="6" style="padding:0.55rem; color:#991b1b;">No fee items returned for this structure.</td></tr>'}
                    </tbody>
                </table>`;
            return;
        }

        if (mode === 'revision') {
            if (titleEl) titleEl.textContent = `Create Revision — ${st.name} (v${st.version_no ?? 1})`;
            const sessions = (state.master && state.master.academic_sessions) || [];
            const ayObj = sessions.find((s) => String(s.id) === String(st.academic_year_id)) || {};
            const revDisabled = !items.length ? 'disabled' : '';
            if (!items.length) _showFsModalAlert('Cannot create revision: fee structure has no loaded items.', true);
            bodyEl.innerHTML = `
                <p style="font-size:0.81rem; color:#475569; margin-bottom:0.65rem;">Creates a new editable DRAFT revision preserving all existing ${items.length} fee heads and eligibility rules without changing historical invoices.</p>
                <div class="fgrid" style="margin-bottom:0.75rem;">
                    <div class="fg"><label>Revision Title *</label><input id="fs_rev_name" value="${esc(st.name)} (Rev)"></div>
                    <div class="fg"><label>Effective From (Optional)</label><input type="date" id="fs_rev_from" value="${esc(st.effective_from || '')}" min="${esc(ayObj.start_date || '')}" max="${esc(ayObj.end_date || '')}"></div>
                    <div class="fg"><label>Effective To (Optional)</label><input type="date" id="fs_rev_to" value="${esc(st.effective_to || '')}" min="${esc(ayObj.start_date || '')}" max="${esc(ayObj.end_date || '')}"></div>
                </div>
                <div style="margin-bottom:0.75rem; font-size:0.8rem;">Preserved Items: ${items.map((it) => `${esc(displayFeeName(it.head_name))} (INR ${esc(it.amount)}${it.due_day ? ` · Due Day ${esc(it.due_day)}` : ''}${it.is_optional ? ' · Optional' : ''})`).join(' · ')}</div>
                <div style="display:flex; justify-content:flex-end; gap:0.45rem;">
                    <button type="button" class="btn btn-secondary" onclick="FeeUI.closeStructureModal()">Cancel</button>
                    <button type="button" id="fs_rev_btn" class="btn btn-primary" ${revDisabled} onclick="FeeUI.submitStructureRevisionModal('${esc(st.id)}')">Create Draft Revision</button>
                </div>`;
            return;
        }

        if (mode === 'copy') {
            if (titleEl) titleEl.textContent = `Copy Fee Structure — ${st.name}`;
            const sessions = ((state.master && state.master.academic_sessions) || []).filter((s) => s.status !== 'CLOSED');
            const classes = (state.master && state.master.classes) || [];
            const copyDisabled = !items.length ? 'disabled' : '';
            if (!items.length) _showFsModalAlert('Cannot copy structure: no loaded items found.', true);
            bodyEl.innerHTML = `
                <div class="fgrid" style="margin-bottom:0.75rem;">
                    <div class="fg"><label>Target Session *</label><select id="fs_copy_ay" onchange="FeeUI.previewCopyStructureModal('${esc(st.id)}')">${sessions.map((s) => `<option value="${esc(s.id)}" ${String(s.id) === String(st.academic_year_id) ? 'selected' : ''}>${esc(s.name || s.year_code)}</option>`).join('')}</select></div>
                    <div class="fg"><label>Target Class *</label><select id="fs_copy_cls" onchange="FeeUI.previewCopyStructureModal('${esc(st.id)}')">${classes.map((c) => `<option value="${esc(c.id)}">${esc(c.name || c.code)}</option>`).join('')}</select></div>
                    <div class="fg"><label>New Plan Title *</label><input id="fs_copy_name" value="${esc(st.name)} Copy"></div>
                </div>
                <div id="fs_copy_preview" style="margin-bottom:0.75rem;"></div>
                <div style="display:flex; justify-content:flex-end; gap:0.45rem;">
                    <button type="button" class="btn btn-secondary" onclick="FeeUI.closeStructureModal()">Cancel</button>
                    <button type="button" id="fs_copy_draft_btn" class="btn btn-primary" ${copyDisabled} onclick="FeeUI.confirmCopyStructureModal('${esc(st.id)}', false)">Confirm Copy as Draft</button>
                    <button type="button" id="fs_copy_fin_btn" class="btn btn-primary" style="background:#16a34a;" ${copyDisabled} onclick="FeeUI.confirmCopyStructureModal('${esc(st.id)}', true)">Confirm Copy &amp; Finalize</button>
                </div>`;
            state.activeModalStructure = st;
            previewCopyStructureModal(st.id);
        }
    }

    function retryStructureModalLoad(id, mode) {
        return openStructureModal(id, mode);
    }

    async function submitStructureRevisionModal(id) {
        const btn = document.getElementById('fs_rev_btn');
        const name = ((document.getElementById('fs_rev_name') && document.getElementById('fs_rev_name').value) || '').trim();
        const efFrom = (document.getElementById('fs_rev_from') && document.getElementById('fs_rev_from').value) || null;
        const efTo = (document.getElementById('fs_rev_to') && document.getElementById('fs_rev_to').value) || null;
        if (!name) return _showFsModalAlert('Revision title is required.', true);
        if (efFrom && efTo && efTo < efFrom) return _showFsModalAlert('Effective To cannot precede Effective From.', true);
        if (btn) btn.disabled = true;
        try {
            const payload = { name };
            if (efFrom) payload.effective_from = efFrom;
            if (efTo) payload.effective_to = efTo;
            const { res, body } = await apiJson(`/api/desktop/erp/billing/fee-structures/${id}/revisions`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });
            if (!res.ok || !body.success) return _showFsModalAlert((body.error && body.error.message) || 'Could not create revision.', true);
            const rev = body.data && body.data.fee_structure;
            closeStructureModal();
            showFeeAlert(`Draft revision v${(rev && rev.version_no) || ''} created. Loaded into editor.`, false);
            await loadSetupData();
            if (rev && rev.id) await loadDraftIntoWizard(rev.id);
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    function previewCopyStructureModal(id) {
        const st = state.activeModalStructure || (state.master && state.master.fee_structures || []).find((x) => String(x.id) === String(id));
        const box = document.getElementById('fs_copy_preview');
        const ayEl = document.getElementById('fs_copy_ay');
        const clsEl = document.getElementById('fs_copy_cls');
        if (!st || !box || !ayEl || !clsEl) return;
        if (st._itemsLoadError || st._itemsLoaded !== true || !Array.isArray(st.items)) {
            box.innerHTML = `<div style="padding:0.65rem; background:#fef2f2; border:1px solid #fecaca; border-radius:6px; color:#991b1b;">Cannot preview copy: fee structure items could not be retrieved.</div>`;
            return;
        }
        const items = st.items;
        const existingTarget = (state.master && state.master.fee_structures || []).find(
            (x) => String(x.academic_year_id) === String(ayEl.value) && String(x.class_id) === String(clsEl.value) && _structuresOverlap(x, null, null)
        );
        const total = items.reduce((a, it) => a + toPaise(it.amount), 0);
        box.innerHTML = `
            <div style="padding:0.65rem; background:#f8fafc; border:1px solid #cbd5e1; border-radius:6px;">
                <strong>Copy Preview (${items.length} heads · Total INR ${esc(fromPaise(total))})</strong>
                ${existingTarget ? `<div style="margin-top:0.25rem; color:#991b1b;">Warning: Target class/session already has ${esc(existingTarget.status)} structure '${esc(existingTarget.name)}'. Copy as Draft or review before finalizing.</div>` : ''}
                <ul style="margin:0.35rem 0 0 1.2rem; font-size:0.8rem;">
                    ${items.map((it) => `<li>${esc(displayFeeName(it.head_name || it.fee_head_name))} (${esc(it.head_frequency)}): INR ${esc(it.amount)}</li>`).join('')}
                </ul>
            </div>`;
    }

    async function confirmCopyStructureModal(id, finalizeNow) {
        const st = state.activeModalStructure || (state.master && state.master.fee_structures || []).find((x) => String(x.id) === String(id));
        const ayId = document.getElementById('fs_copy_ay') && document.getElementById('fs_copy_ay').value;
        const clsId = document.getElementById('fs_copy_cls') && document.getElementById('fs_copy_cls').value;
        const name = ((document.getElementById('fs_copy_name') && document.getElementById('fs_copy_name').value) || '').trim();
        if (!st || !ayId || !clsId || !name) return _showFsModalAlert('Target session, class, and title are required.', true);
        if (st._itemsLoadError || st._itemsLoaded !== true || !Array.isArray(st.items) || !st.items.length) {
            return _showFsModalAlert('Cannot copy fee structure: valid fee items could not be loaded.', true);
        }

        const existingConflict = finalizeNow && (state.master && state.master.fee_structures || []).find(
            (x) => String(x.academic_year_id) === String(ayId) && String(x.class_id) === String(clsId) && _structuresOverlap(x, null, null)
        );
        if (existingConflict) {
            return _showFsModalAlert(`Target class/session already has an active/finalized structure (${existingConflict.name}). Copy as Draft instead.`, true);
        }

        const btn1 = document.getElementById('fs_copy_draft_btn');
        const btn2 = document.getElementById('fs_copy_fin_btn');
        if (btn1) btn1.disabled = true;
        if (btn2) btn2.disabled = true;
        try {
            const clsObj = (state.master.classes || []).find((c) => String(c.id) === String(clsId));
            const ayObj = (state.master.academic_sessions || []).find((s) => String(s.id) === String(ayId));
            const clsCode = ((clsObj && (clsObj.code || clsObj.name)) || 'CLS').replace(/[^A-Za-z0-9]/g, '').toUpperCase().slice(0, 12);
            const ayCode = ((ayObj && (ayObj.year_code || ayObj.name)) || 'AY').replace(/[^A-Za-z0-9]/g, '').toUpperCase().slice(0, 10);
            const items = (st.items || []).map((it) => {
                const ln = { fee_head_id: it.fee_head_id, amount: it.amount, is_optional: !!it.is_optional };
                if (it.due_day) ln.due_day = it.due_day;
                return ln;
            });
            const { res, body } = await apiJson('/api/desktop/erp/billing/fee-structures', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    structure_code: `CPY_${clsCode}_${ayCode}_${String(Date.now()).slice(-4)}`.slice(0, 40),
                    name,
                    academic_year_id: ayId,
                    class_id: clsId,
                    items,
                    finalize: !!finalizeNow,
                }),
            });
            if (!res.ok || !body.success) return _showFsModalAlert((body.error && body.error.message) || 'Copy failed.', true);
            closeStructureModal();
            showFeeAlert(`Structure copied ${finalizeNow ? 'and finalized' : 'as DRAFT'} cleanly.`, false);
            await loadSetupData();
        } finally {
            if (btn1) btn1.disabled = false;
            if (btn2) btn2.disabled = false;
        }
    }

    function generateAllSessionMonths() {
        clearFeeAlert();
        const ayEl = document.getElementById('bp_ay');
        const dueDayEl = document.getElementById('bp_bulk_due_day');
        const box = document.getElementById('bp_gen_preview_box');
        const ayId = ayEl ? ayEl.value : '';
        const ayObj = _getSessionById(ayId);
        if (!ayObj || !ayObj.start_date || !ayObj.end_date) {
            if (box) { box.style.display = 'none'; box.innerHTML = ''; }
            return showFeeAlert('Select an academic session with valid start/end dates.', true);
        }
        if (String(ayObj.status || '').toUpperCase() === 'CLOSED') {
            if (box) { box.style.display = 'none'; box.innerHTML = ''; }
            return showFeeAlert('Cannot add billing periods to a CLOSED session.', true);
        }
        const dueDay = Math.max(1, Math.min(28, parseInt((dueDayEl && dueDayEl.value) || '10', 10) || 10));
        const months = _enumerateSessionMonths(ayObj.start_date, ayObj.end_date) || [];
        const existingCodes = new Set(
            (state.billPeriods || [])
                .filter((p) => String(p.academic_year_id) === String(ayId))
                .map((p) => String(p.period_code || '').toUpperCase())
        );
        const missing = months.filter((m) => !existingCodes.has(m.period_code));
        const skipped = months.filter((m) => existingCodes.has(m.period_code));
        state.pendingBpBulkPlan = { ayId, sessionLabel: ayObj.year_code || ayObj.name || '', dueDay, missing, skipped };

        if (!box) {
            return confirmGenerateAllSessionMonths();
        }
        box.style.display = 'block';
        if (!missing.length) {
            box.innerHTML = `
                <div style="padding:0.65rem 0.8rem; background:#f0fdf4; border:1px solid #86efac; border-radius:8px; font-size:0.81rem; color:#166534;">
                    <strong>No Missing Months:</strong> All ${months.length} month(s) for session <strong>${esc(ayObj.year_code || ayObj.name)}</strong> (${esc(ayObj.start_date)} to ${esc(ayObj.end_date)}) already exist.
                    <button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.2rem 0.5rem; margin-left:0.5rem;" onclick="FeeUI.cancelGenerateAllSessionMonths()">Close</button>
                </div>`;
            return showFeeAlert(`All ${months.length} session months already exist.`, false);
        }
        const missingItemsHtml = missing.map((m) => {
            const mmLast = parseInt(m.end_date.slice(-2), 10) || 28;
            const dDay = String(Math.min(dueDay, mmLast)).padStart(2, '0');
            return `<li><code>${esc(m.period_code)}</code> · ${esc(m.name)} (Due ${esc(m.period_code)}-${dDay})</li>`;
        }).join('');
        box.innerHTML = `
            <div style="padding:0.7rem 0.85rem; background:#eff6ff; border:1px solid #93c5fd; border-radius:8px; font-size:0.81rem; color:#1e3a8a;">
                <div><strong>Preview Missing Billing Months — ${esc(ayObj.year_code || ayObj.name)}</strong> <small>(${esc(ayObj.start_date)} to ${esc(ayObj.end_date)})</small></div>
                <div style="margin-top:0.25rem; color:#334155;">Existing periods skipped: <strong>${skipped.length}</strong>${skipped.length ? ` (${esc(skipped.map((s) => s.period_code).join(', '))})` : ''} · New periods to create: <strong>${missing.length}</strong></div>
                <div style="margin-top:0.2rem; color:#475569; font-size:0.76rem;">Confirmation creates billing period schedules only. No student invoices are generated automatically.</div>
                <ul style="margin:0.4rem 0 0.55rem 1.2rem; color:#1e293b;">${missingItemsHtml}</ul>
                <div style="display:flex; gap:0.45rem; flex-wrap:wrap;">
                    <button type="button" id="bp_confirm_gen_btn" class="btn btn-primary" style="font-size:0.78rem; padding:0.3rem 0.7rem;" onclick="FeeUI.confirmGenerateAllSessionMonths()">Confirm &amp; Create ${missing.length} Period(s)</button>
                    <button type="button" class="btn btn-secondary" style="font-size:0.78rem; padding:0.3rem 0.65rem;" onclick="FeeUI.cancelGenerateAllSessionMonths()">Cancel</button>
                </div>
            </div>`;
    }

    function cancelGenerateAllSessionMonths() {
        state.pendingBpBulkPlan = null;
        const box = document.getElementById('bp_gen_preview_box');
        if (box) { box.style.display = 'none'; box.innerHTML = ''; }
    }

    async function confirmGenerateAllSessionMonths() {
        if (state.bpGenerating) return;
        clearFeeAlert();
        const ayEl = document.getElementById('bp_ay');
        const dueDayEl = document.getElementById('bp_bulk_due_day');
        const ayId = (ayEl && ayEl.value) || (state.pendingBpBulkPlan && state.pendingBpBulkPlan.ayId) || '';
        const ayObj = _getSessionById(ayId);
        if (!ayObj || !ayObj.start_date || !ayObj.end_date) {
            return showFeeAlert('Select an academic session with valid start/end dates.', true);
        }
        if (String(ayObj.status || '').toUpperCase() === 'CLOSED') {
            return showFeeAlert('Cannot add billing periods to a CLOSED session.', true);
        }
        const dueDay = Math.max(1, Math.min(28, parseInt((dueDayEl && dueDayEl.value) || '10', 10) || 10));
        const months = _enumerateSessionMonths(ayObj.start_date, ayObj.end_date) || [];
        const existingCodes = new Set(
            (state.billPeriods || [])
                .filter((p) => String(p.academic_year_id) === String(ayId))
                .map((p) => String(p.period_code || '').toUpperCase())
        );
        const missing = months.filter((m) => !existingCodes.has(m.period_code));
        if (!missing.length) {
            cancelGenerateAllSessionMonths();
            return showFeeAlert(`All ${months.length} session months already exist.`, false);
        }
        const btn = document.getElementById('bp_confirm_gen_btn');
        const prevBtn = document.getElementById('bp_gen_all_btn');
        state.bpGenerating = true;
        if (btn) btn.disabled = true;
        if (prevBtn) prevBtn.disabled = true;
        let createdCount = 0;
        try {
            for (const m of missing) {
                const mmLast = parseInt(m.end_date.slice(-2), 10) || 28;
                const dDay = String(Math.min(dueDay, mmLast)).padStart(2, '0');
                const { res, body } = await apiJson('/api/desktop/erp/billing/billing-periods', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        academic_year_id: ayId,
                        period_code: m.period_code,
                        name: m.name,
                        period_type: 'MONTHLY',
                        start_date: m.start_date,
                        end_date: m.end_date,
                        due_date: `${m.period_code}-${dDay}`,
                        is_active: true,
                    }),
                });
                if (!res.ok || !body.success) {
                    return showFeeAlert((body.error && body.error.message) || `Stopped after creating ${createdCount} period(s).`, true);
                }
                createdCount += 1;
            }
            cancelGenerateAllSessionMonths();
            showFeeAlert(`Created ${createdCount} missing monthly billing period(s) for ${ayObj.year_code || ayObj.name}.`, false);
            await loadSetupData();
        } finally {
            state.bpGenerating = false;
            if (btn) btn.disabled = false;
            if (prevBtn) prevBtn.disabled = false;
        }
    }

    function _getSessionById(ayId) {
        const sessions = (state.master && state.master.academic_sessions) || [];
        return sessions.find((s) => String(s.id) === String(ayId)) || null;
    }

    function _computeMonthlyPeriodFields(yearNum, monthStr) {
        const mNum = parseInt(monthStr, 10);
        if (!Number.isFinite(yearNum) || !Number.isFinite(mNum) || mNum < 1 || mNum > 12) return null;
        const mm = String(mNum).padStart(2, '0');
        const lastDay = new Date(Date.UTC(yearNum, mNum, 0)).getUTCDate();
        const dueDay = Math.min(10, lastDay);
        return {
            period_code: `${yearNum}-${mm}`,
            name: `${BILLING_MONTH_NAMES[mNum - 1]} ${yearNum}`,
            start_date: `${yearNum}-${mm}-01`,
            end_date: `${yearNum}-${mm}-${String(lastDay).padStart(2, '0')}`,
            default_due_date: `${yearNum}-${mm}-${String(dueDay).padStart(2, '0')}`,
        };
    }

    function _populateBillingPeriodYears(selSession) {
        const yearEl = document.getElementById('bp_year');
        if (!yearEl) return;
        const nowYear = new Date().getUTCFullYear();
        let minY = nowYear - 1;
        let maxY = nowYear + 2;
        if (selSession && selSession.start_date && selSession.end_date) {
            const sy = parseInt(String(selSession.start_date).slice(0, 4), 10);
            const ey = parseInt(String(selSession.end_date).slice(0, 4), 10);
            if (Number.isFinite(sy)) minY = Math.min(minY, sy);
            if (Number.isFinite(ey)) maxY = Math.max(maxY, ey);
        }
        const prev = yearEl.value;
        let opts = '';
        for (let y = minY; y <= maxY; y++) {
            opts += `<option value="${y}">${y}</option>`;
        }
        yearEl.innerHTML = opts;
        if (prev && Number(prev) >= minY && Number(prev) <= maxY) {
            yearEl.value = prev;
        }
    }

    function initBillingPeriodFormDefaults() {
        const ayEl = document.getElementById('bp_ay');
        const monthEl = document.getElementById('bp_month');
        const yearEl = document.getElementById('bp_year');
        const typeEl = document.getElementById('bp_type');
        if (!ayEl || !monthEl || !yearEl || !typeEl) return;

        const selAy = _getSessionById(ayEl.value);
        _populateBillingPeriodYears(selAy);

        const now = new Date();
        let defY = String(now.getFullYear());
        let defM = String(now.getMonth() + 1).padStart(2, '0');
        const todayIso = `${defY}-${defM}-${String(now.getDate()).padStart(2, '0')}`;
        if (selAy && selAy.start_date && selAy.end_date) {
            if (todayIso < selAy.start_date || todayIso > selAy.end_date) {
                defY = String(selAy.start_date).slice(0, 4);
                defM = String(selAy.start_date).slice(5, 7);
            }
        }
        if (Array.from(yearEl.options).some((o) => o.value === defY)) {
            yearEl.value = defY;
        }
        monthEl.value = defM;
        if (!typeEl.value) typeEl.value = 'MONTHLY';
        onBillingPeriodTypeChange(true);
    }

    function onBillingPeriodTypeChange(resetNonMonthly) {
        const typeEl = document.getElementById('bp_type');
        const monthWrap = document.getElementById('bp_month_wrap');
        const yearWrap = document.getElementById('bp_year_wrap');
        const codeEl = document.getElementById('bp_code');
        const nameEl = document.getElementById('bp_name');
        const startEl = document.getElementById('bp_start');
        const endEl = document.getElementById('bp_end');
        const dueEl = document.getElementById('bp_due');
        if (!typeEl || !codeEl || !nameEl || !startEl || !endEl || !dueEl) return;

        const ptype = String(typeEl.value || 'MONTHLY').toUpperCase();
        const isMonthly = ptype === 'MONTHLY';
        if (monthWrap) monthWrap.style.display = isMonthly ? 'flex' : 'none';
        if (yearWrap) yearWrap.style.display = isMonthly ? 'flex' : 'none';

        codeEl.readOnly = isMonthly;
        nameEl.readOnly = isMonthly;
        startEl.readOnly = isMonthly;
        endEl.readOnly = isMonthly;

        if (isMonthly) {
            onBillingPeriodFieldChange();
            return;
        }

        const ayEl = document.getElementById('bp_ay');
        const selAy = ayEl ? _getSessionById(ayEl.value) : null;
        if (ptype === 'ANNUAL' && selAy && selAy.start_date && selAy.end_date) {
            const startYear = String(selAy.start_date).slice(0, 4);
            codeEl.value = `ANNUAL-${startYear}`;
            nameEl.value = `Annual ${selAy.year_code || startYear}`;
            startEl.value = selAy.start_date;
            endEl.value = selAy.end_date;
            dueEl.value = `${String(selAy.start_date).slice(0, 7)}-10`;
        } else if (resetNonMonthly !== false) {
            codeEl.value = '';
            codeEl.placeholder = ptype === 'QUARTERLY' ? 'Q1-2026' : 'CUSTOM-01';
            nameEl.value = '';
            nameEl.placeholder = ptype === 'QUARTERLY' ? 'Quarter 1 (Apr-Jun 2026)' : 'Custom Period Name';
            startEl.value = (selAy && selAy.start_date) || '';
            endEl.value = (selAy && selAy.end_date) || '';
            dueEl.value = (selAy && selAy.start_date) || '';
        }
        onBillingPeriodFieldChange();
    }

    function onBillingPeriodFieldChange() {
        const ayEl = document.getElementById('bp_ay');
        const typeEl = document.getElementById('bp_type');
        const monthEl = document.getElementById('bp_month');
        const yearEl = document.getElementById('bp_year');
        const codeEl = document.getElementById('bp_code');
        const nameEl = document.getElementById('bp_name');
        const startEl = document.getElementById('bp_start');
        const endEl = document.getElementById('bp_end');
        const dueEl = document.getElementById('bp_due');
        const hintEl = document.getElementById('bp_bounds_hint');
        if (!ayEl || !typeEl || !codeEl || !nameEl || !startEl || !endEl || !dueEl) return;

        const curAyId = String(ayEl.value || '');
        const ayChanged = state.lastBpSessionId !== undefined && state.lastBpSessionId !== curAyId;
        state.lastBpSessionId = curAyId;
        if (ayChanged) {
            cancelGenerateAllSessionMonths();
        }

        const selAy = _getSessionById(curAyId);
        _populateBillingPeriodYears(selAy);

        if (ayChanged && selAy && selAy.start_date && selAy.end_date && yearEl && monthEl) {
            const curComp = _computeMonthlyPeriodFields(parseInt(yearEl.value, 10), monthEl.value);
            if (!curComp || curComp.start_date < selAy.start_date || curComp.end_date > selAy.end_date) {
                const sy = String(selAy.start_date).slice(0, 4);
                const sm = String(selAy.start_date).slice(5, 7);
                if (Array.from(yearEl.options).some((o) => o.value === sy)) yearEl.value = sy;
                monthEl.value = sm;
            }
        }

        if (hintEl) {
            if (selAy && selAy.start_date && selAy.end_date) {
                hintEl.textContent = `Session ${selAy.year_code || selAy.name || ''} valid window: ${selAy.start_date} to ${selAy.end_date}`;
            } else if (!((state.master && state.master.academic_sessions) || []).length) {
                hintEl.textContent = 'No academic sessions loaded. Check Academics or refresh cache.';
            } else {
                hintEl.textContent = '';
            }
        }

        if (String(typeEl.value || 'MONTHLY').toUpperCase() === 'MONTHLY' && monthEl && yearEl) {
            const comp = _computeMonthlyPeriodFields(parseInt(yearEl.value, 10), monthEl.value);
            if (comp) {
                codeEl.value = comp.period_code;
                nameEl.value = comp.name;
                startEl.value = comp.start_date;
                endEl.value = comp.end_date;
                dueEl.value = comp.default_due_date;
            }
        }
    }

    function populateGenSectionDropdown() {
        const clsEl = document.getElementById('gen_cls');
        const secEl = document.getElementById('gen_sec');
        if (!secEl) return;
        const clsId = clsEl ? String(clsEl.value || '') : '';
        const allSecs = (state.master && state.master.sections) || [];
        const matched = allSecs.filter((sc) => !clsId || !sc.class_id || String(sc.class_id) === clsId);
        const prev = secEl.value;
        secEl.innerHTML = matched.length
            ? matched.map((sc) => `<option value="${esc(sc.id)}">${esc(sc.name)}</option>`).join('')
            : '<option value="">-- No sections for class --</option>';
        if (prev && matched.some((sc) => String(sc.id) === String(prev))) {
            secEl.value = prev;
        }
    }

    function toggleGenScopeUnified() {
        clearFeeAlert();
        invalidateInvoicePreview();
        const modeEl = document.getElementById('gen_mode');
        const mode = String((modeEl && modeEl.value) || 'single').trim().toLowerCase();
        const stuWrap = document.getElementById('gen_stu_wrap');
        const clsWrap = document.getElementById('gen_cls_wrap');
        const secWrap = document.getElementById('gen_sec_wrap');
        if (stuWrap) stuWrap.style.display = (mode === 'single' || mode === 'selected') ? 'block' : 'none';
        if (clsWrap) clsWrap.style.display = (mode === 'bulk' || mode === 'section') ? 'flex' : 'none';
        if (secWrap) secWrap.style.display = mode === 'section' ? 'flex' : 'none';
        const badge = document.getElementById('gen_stu_selected_badge');
        if (mode === 'selected') renderGenSelectedStudents();
        else if (badge) { badge.innerHTML = ''; badge.style.display = 'none'; }
        const sid = document.getElementById('gen_stu_id');
        const search = document.getElementById('gen_stu_search');
        if (sid) sid.value = '';
        if (search) search.value = '';
        if (mode === 'section') populateGenSectionDropdown();
        refreshGenBillingContext();
    }

    function populateGenPeriodDropdown() {
        const ayEl = document.getElementById('gen_ay');
        const periodEl = document.getElementById('gen_period');
        const multiWrap = document.getElementById('gen_multi_periods');
        if (!periodEl) return;

        const ayId = ayEl ? String(ayEl.value || '') : '';
        const matching = (state.billPeriods || []).filter(
            (p) => p && p.is_active !== false && (!ayId || String(p.academic_year_id) === ayId)
        );
        const prevVal = periodEl.value;
        if (!matching.length) {
            periodEl.innerHTML = '<option value="">-- Configure a billing period above first --</option>';
            if (multiWrap) multiWrap.innerHTML = '<span style="font-size:0.78rem; color:#64748b;">No billing periods configured for this session.</span>';
            refreshGenBillingContext();
            return;
        }
        periodEl.innerHTML = matching
            .map(
                (p) =>
                    `<option value="${esc(p.period_code)}" data-bp-id="${esc(p.id)}" data-due-date="${esc(p.due_date || '')}">${esc(p.period_code)} — ${esc(p.name)} (${esc(p.period_type || 'MONTHLY')} · Due ${esc(p.due_date || '—')})</option>`
            )
            .join('');
        if (prevVal && matching.some((p) => p.period_code === prevVal)) {
            periodEl.value = prevVal;
        }
        if (multiWrap) {
            multiWrap.innerHTML = matching
                .map(
                    (p) =>
                        `<label style="font-size:0.78rem; display:inline-flex; align-items:center; gap:0.25rem; padding:0.2rem 0.45rem; border:1px solid #cbd5e1; border-radius:4px; background:#f8fafc;"><input type="checkbox" class="gen-multi-bp-chk" value="${esc(p.period_code)}" data-bp-id="${esc(p.id)}" data-due-date="${esc(p.due_date || '')}" data-name="${esc(p.name || p.period_code)}" onchange="FeeUI.invalidateInvoicePreview()"> ${esc(p.period_code)} (${esc(p.name || p.period_code)})</label>`
                )
                .join('');
        }
        onGenPeriodChange();
        refreshGenBillingContext();
    }

    function renderBillingPolicyUI(pol) {
        const badge = document.getElementById('pol_status_badge');
        const midEl = document.getElementById('pol_mid_session');
        const rndEl = document.getElementById('pol_rounding');
        const grcEl = document.getElementById('pol_grace');
        if (badge) {
            badge.textContent = pol ? 'Configured' : 'Not Configured';
            badge.style.background = pol ? '#dcfce7' : '#fef3c7';
            badge.style.color = pol ? '#166534' : '#92400e';
        }
        if (pol) {
            if (midEl && pol.mid_session_policy) midEl.value = pol.mid_session_policy;
            if (rndEl && pol.rounding_mode) rndEl.value = pol.rounding_mode;
            if (grcEl && pol.default_grace_days !== undefined) grcEl.value = String(pol.default_grace_days);
        }
    }

    async function ensureBillingPolicyIfMissing() {
        if (state.billingPolicy) return state.billingPolicy;
        const { res, body } = await apiJson('/api/desktop/erp/billing/policy', {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                mid_session_policy: 'FULL_PERIOD',
                allow_discount_stacking: false,
                discount_stacking_mode: 'HIGHEST_ONLY',
                rounding_mode: 'HALF_UP',
                allow_fine_compounding: false,
                max_total_discount_percent: '100.00',
                default_grace_days: 0,
            }),
        });
        if (res.ok && body.success && body.data && body.data.policy) {
            state.billingPolicy = body.data.policy;
            renderBillingPolicyUI(state.billingPolicy);
            return state.billingPolicy;
        }
        return null;
    }

    async function saveBillingPolicy(e) {
        if (e && e.preventDefault) e.preventDefault();
        const btn = document.getElementById('pol_save_btn');
        if (btn) btn.disabled = true;
        try {
            const payload = {
                mid_session_policy: (document.getElementById('pol_mid_session') && document.getElementById('pol_mid_session').value) || 'FULL_PERIOD',
                rounding_mode: (document.getElementById('pol_rounding') && document.getElementById('pol_rounding').value) || 'HALF_UP',
                default_grace_days: parseInt((document.getElementById('pol_grace') && document.getElementById('pol_grace').value) || '0', 10) || 0,
            };
            const { res, body } = await apiJson('/api/desktop/erp/billing/policy', {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });
            if (!res.ok || !body.success) {
                return showFeeAlert((body.error && body.error.message) || 'Could not save billing policy.', true);
            }
            state.billingPolicy = body.data.policy;
            renderBillingPolicyUI(state.billingPolicy);
            showFeeAlert('School billing policy saved.', false);
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    function _syncGenIssueAndDueDates(fromField) {
        const periodEl = document.getElementById('gen_period');
        const issueEl = document.getElementById('gen_issue');
        const dueEl = document.getElementById('gen_due');
        const hintEl = document.getElementById('gen_date_hint');
        if (!dueEl) return;

        const today = localTodayIso();
        const issueDate = (issueEl && issueEl.value) || today;
        if (issueEl && !issueEl.value) issueEl.value = issueDate;

        const opt = periodEl && periodEl.options ? periodEl.options[periodEl.selectedIndex] : null;
        const periodDue = (opt && opt.dataset ? opt.dataset.dueDate : '') || '';

        let hintMsg = '';
        if (fromField === 'period' || fromField === 'issue') {
            if (periodDue) {
                if (periodDue < issueDate) {
                    dueEl.value = issueDate;
                    hintMsg = `Period nominal due date (${periodDue}) precedes Issue Date (${issueDate}). Due Date set to ${issueDate} for previous-month / post-due billing while preserving today's true Issue Date.`;
                } else {
                    dueEl.value = periodDue;
                }
            } else if (!dueEl.value || dueEl.value < issueDate) {
                dueEl.value = issueDate;
            }
        } else if (dueEl.value && dueEl.value < issueDate) {
            hintMsg = `Due Date (${dueEl.value}) cannot precede Issue Date (${issueDate}). Set Due Date >= ${issueDate}.`;
        }

        if (hintEl) {
            hintEl.textContent = hintMsg;
            hintEl.style.display = hintMsg ? 'block' : 'none';
        }
    }

    function onGenPeriodChange() {
        invalidateInvoicePreview();
        _syncGenIssueAndDueDates('period');
    }

    function onGenIssueDateChange() {
        invalidateInvoicePreview();
        _syncGenIssueAndDueDates('issue');
    }

    function onGenDueDateChange() {
        invalidateInvoicePreview();
        _syncGenIssueAndDueDates('due');
    }

    async function createBillingPeriod(e) {
        e.preventDefault();
        const ayId = document.getElementById('bp_ay').value;
        const ptype = String((document.getElementById('bp_type') && document.getElementById('bp_type').value) || 'MONTHLY').toUpperCase();
        const periodCode = document.getElementById('bp_code').value.trim().toUpperCase();
        const periodName = document.getElementById('bp_name').value.trim();
        const startDate = document.getElementById('bp_start').value;
        const endDate = document.getElementById('bp_end').value;
        const dueDate = document.getElementById('bp_due').value;

        const isoDateRe = /^\d{4}-\d{2}-\d{2}$/;
        if (!ayId) return showFeeAlert('Please select an Academic Session.', true);
        if (!periodCode || !periodName) return showFeeAlert('Period code and display name are required.', true);
        if (!isoDateRe.test(startDate) || !isoDateRe.test(endDate) || !isoDateRe.test(dueDate)) {
            return showFeeAlert('Start date, end date, and due date must be valid YYYY-MM-DD dates.', true);
        }
        if (endDate < startDate || dueDate < startDate) {
            return showFeeAlert('End date and due date must be on or after the period start date.', true);
        }

        const selAy = _getSessionById(ayId);
        if (selAy && String(selAy.status || '').toUpperCase() === 'CLOSED') {
            return showFeeAlert('Cannot create a billing period inside a CLOSED academic session.', true);
        }
        if (selAy && selAy.start_date && selAy.end_date) {
            if (startDate < selAy.start_date || endDate > selAy.end_date) {
                return showFeeAlert(
                    `Selected dates (${startDate} to ${endDate}) fall outside session ${selAy.year_code || ''} (${selAy.start_date} to ${selAy.end_date}).`,
                    true
                );
            }
        }

        const sameSessionPeriods = (state.billPeriods || []).filter((p) => String(p.academic_year_id) === String(ayId));
        if (sameSessionPeriods.some((p) => String(p.period_code || '').toUpperCase() === periodCode)) {
            return showFeeAlert(`Billing period '${periodCode}' already exists in this academic session.`, true);
        }
        if (['MONTHLY', 'QUARTERLY', 'HALF_YEARLY', 'ANNUAL'].includes(ptype)) {
            const overlapping = sameSessionPeriods.find(
                (p) =>
                    p.is_active !== false &&
                    String(p.period_type || '').toUpperCase() === ptype &&
                    p.start_date &&
                    p.end_date &&
                    p.start_date <= endDate &&
                    p.end_date >= startDate
            );
            if (overlapping) {
                return showFeeAlert(
                    `An active ${ptype} billing period (${overlapping.period_code}: ${overlapping.start_date} to ${overlapping.end_date}) already overlaps this date range.`,
                    true
                );
            }
        }

        const btn = document.getElementById('bp_submit_btn');
        if (btn) btn.disabled = true;
        try {
            const { res, body } = await apiJson('/api/desktop/erp/billing/billing-periods', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    academic_year_id: ayId,
                    period_code: periodCode,
                    name: periodName,
                    period_type: ptype,
                    start_date: startDate,
                    end_date: endDate,
                    due_date: dueDate,
                    is_active: true,
                }),
            });
            if (!res.ok || !body.success) {
                return showFeeAlert((body.error && body.error.message) || 'Could not save billing period.', true);
            }
            showFeeAlert(`Billing period '${periodCode}' saved.`, false);
            await loadSetupData();
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    function toggleGenScope() {
        const isBulk = document.getElementById('gen_mode').value === 'bulk';
        document.getElementById('gen_stu_wrap').style.display = isBulk ? 'none' : 'flex';
        document.getElementById('gen_cls_wrap').style.display = isBulk ? 'flex' : 'none';
    }

    function onGenStudentSearchInput() {
        invalidateInvoicePreview();
        const sidEl = document.getElementById('gen_stu_id');
        const badgeEl = document.getElementById('gen_stu_selected_badge');
        if (sidEl) sidEl.value = '';
        const mode = (document.getElementById('gen_mode') || {}).value;
        if (badgeEl && mode !== 'selected') {
            badgeEl.textContent = '';
            badgeEl.style.display = 'none';
        }
        return quickSearchPicker('gen_stu_search', 'gen_picker_drop', 'FeeUI.pickGenStudent');
    }

    async function _resolveTypedGenStudent(searchText) {
        const raw = String(searchText || '').trim();
        if (!raw) return null;
        const norm = raw.toLowerCase();
        const uuidRe = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
        if (uuidRe.test(raw)) return raw;

        const cachedList = Object.values(state.pickerStudentsById || {}).concat(
            (state.lastSearchResults && state.lastSearchResults.students) || []
        );
        const exactMatch = (list) =>
            list.find((s) => {
                const code = String(s.student_code || '').trim().toLowerCase();
                const adm = String(s.admission_no || '').trim().toLowerCase();
                const disp = `${String(s.full_name || '').trim()} (${String(s.student_code || s.admission_no || '').trim()})`.toLowerCase();
                const dispAlt = `${String(s.full_name || '').trim()} (${String(s.admission_no || s.student_code || '').trim()})`.toLowerCase();
                return code === norm || adm === norm || disp === norm || dispAlt === norm;
            });

        let found = exactMatch(cachedList);
        if (found) return found;

        const rows = await _fetchPickerStudents(raw);
        found = exactMatch(rows) || (rows.length === 1 ? rows[0] : null);
        return found || null;
    }

    const BILLING_GUIDANCE_ACTIONS = {
        GO_TO_PROMOTION: { label: 'Go to Student Promotion', code: 'NO_STUDENTS_PENDING_PROMOTION' },
        GO_TO_ENROLLMENT: { label: 'Go to Student Enrollment', code: 'NO_STUDENTS_ENROLLED' },
        CHANGE_CLASS: { label: 'Change Class', code: 'NO_STUDENTS_PROMOTED_OTHER_CLASS' },
        CONFIGURE_FEE_STRUCTURE: { label: 'Configure Fee Structure', code: 'NO_ACTIVE_FEE_STRUCTURE' },
        CONFIGURE_BILLING_PERIOD: { label: 'Configure Billing Period', code: 'BILLING_PERIOD_NOT_CONFIGURED' },
        CONFIGURE_BILLING_POLICY: { label: 'Configure Billing Policy', code: 'BILLING_POLICY_NOT_CONFIGURED' },
    };

    function _guidanceFromErrorCode(errCode, errMsg) {
        const code = String(errCode || '').toUpperCase();
        if (code === 'NO_STUDENTS_PENDING_PROMOTION') {
            return {
                action: 'GO_TO_PROMOTION',
                message: 'Please complete student promotion to the new academic session before generating fee bills.',
                tone: 'warning',
            };
        }
        if (code === 'NO_STUDENTS_PROMOTED_OTHER_CLASS') {
            return {
                action: 'CHANGE_CLASS',
                message: 'No students are enrolled in the selected class. Please select the appropriate class.',
                tone: 'warning',
            };
        }
        if (code === 'NO_STUDENTS_ENROLLED') {
            return {
                action: 'GO_TO_ENROLLMENT',
                message: 'Please enroll students in the selected academic session and class.',
                tone: 'warning',
            };
        }
        if (code === 'NO_ACTIVE_FEE_STRUCTURE' || code === 'MISSING_FEE_STRUCTURE') {
            return {
                action: 'CONFIGURE_FEE_STRUCTURE',
                message: 'Please configure the fee structure for the selected class and academic session.',
                tone: 'warning',
            };
        }
        if (code === 'BILLING_PERIOD_NOT_CONFIGURED' || code === 'MISSING_BILLING_PERIOD') {
            return {
                action: 'CONFIGURE_BILLING_PERIOD',
                message: 'Please configure the billing period before generating bills.',
                tone: 'warning',
            };
        }
        if (code === 'BILLING_POLICY_NOT_CONFIGURED' || code === 'MISSING_BILLING_POLICY') {
            return {
                action: 'CONFIGURE_BILLING_POLICY',
                message: (errMsg || 'Save your School Billing Policy under Billing Setup above first.'),
                tone: 'warning',
            };
        }
        if (code === 'SESSION_CLOSED') {
            return {
                action: null,
                message: errMsg || 'Cannot preview or generate invoices for a CLOSED session.',
                tone: 'warning',
            };
        }
        return null;
    }

    function _getGenSelectionContext() {
        const ayId = (document.getElementById('gen_ay') && document.getElementById('gen_ay').value) || '';
        const mode = String((document.getElementById('gen_mode') && document.getElementById('gen_mode').value) || 'single').toLowerCase();
        const clsId = (mode === 'bulk' || mode === 'section') ? ((document.getElementById('gen_cls') && document.getElementById('gen_cls').value) || '') : '';
        const secId = mode === 'section' ? ((document.getElementById('gen_sec') && document.getElementById('gen_sec').value) || '') : '';
        const sesObj = ((state.master && state.master.academic_sessions) || []).find((s) => String(s.id) === String(ayId));
        const clsObj = clsId ? ((state.master && state.master.classes) || []).find((c) => String(c.id) === String(clsId)) : null;
        const secObj = secId ? ((state.master && state.master.sections) || []).find((s) => String(s.id) === String(secId)) : null;
        const sessionLabel = sesObj ? `${sesObj.year_code || sesObj.name}${sesObj.status ? ' (' + sesObj.status + ')' : ''}` : '—';
        let classLabel = 'All Classes';
        if (mode === 'single') classLabel = 'Single Student';
        else if (clsObj) classLabel = `${clsObj.name || clsObj.class_code || 'Class'}${secObj ? ' - ' + secObj.name : ''}`;
        return { ayId, mode, clsId, secId, sessionLabel, classLabel };
    }

    function _renderBillingGuidanceCard(opts) {
        const o = opts || {};
        const isWarn = o.tone !== 'ready' && o.tone !== 'error';
        const isErr = o.tone === 'error';
        const bg = isErr ? '#fef2f2' : (isWarn ? '#fffbeb' : '#eff6ff');
        const bd = isErr ? '#fecaca' : (isWarn ? '#fde68a' : '#bfdbfe');
        const fg = isErr ? '#991b1b' : (isWarn ? '#92400e' : '#1e3a8a');
        const actDef = o.action ? BILLING_GUIDANCE_ACTIONS[o.action] : null;
        const metaParts = [];
        if (o.sessionLabel) metaParts.push(`Session: <strong>${esc(o.sessionLabel)}</strong>`);
        if (o.classLabel) metaParts.push(`Class: <strong>${esc(o.classLabel)}</strong>`);
        if (o.eligibleCount !== undefined && o.eligibleCount !== null) {
            metaParts.push(`Eligible Enrolled Students: <strong>${esc(o.eligibleCount)}</strong>`);
        }
        const actionBtn = actDef
            ? `<button type="button" class="btn btn-secondary" data-guidance-action="${esc(o.action)}" style="font-size:0.79rem; padding:0.28rem 0.7rem; border-color:${bd}; background:#fff; color:${fg}; font-weight:600;" onclick="FeeUI.handleGuidanceAction('${esc(o.action)}','${esc(o.ayId || '')}','${esc(o.clsId || '')}')">${esc(actDef.label)}</button>`
            : '';
        return `
            <div class="gen-guidance-card" style="padding:0.7rem 0.85rem; background:${bg}; border:1px solid ${bd}; border-radius:6px; color:${fg}; font-size:0.84rem; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.55rem;">
                <div>
                    ${metaParts.length ? `<div style="font-size:0.78rem; margin-bottom:0.22rem; opacity:0.95;">${metaParts.join(' · ')}</div>` : ''}
                    <div>${o.title ? `<strong>${esc(o.title)}:</strong> ` : ''}${esc(o.message || '')}</div>
                </div>
                ${actionBtn ? `<div>${actionBtn}</div>` : ''}
            </div>`;
    }

    function handleGuidanceAction(action, ayId, clsId) {
        const ctx = _getGenSelectionContext();
        const effAy = ayId || ctx.ayId || '';
        const effCls = clsId || ctx.clsId || '';
        if (action === 'GO_TO_PROMOTION') {
            let url = '/erp/students?tab=promotion';
            if (effAy) url += `&to_ay=${encodeURIComponent(effAy)}`;
            if (effCls) url += `&from_cls=${encodeURIComponent(effCls)}`;
            if (typeof window !== 'undefined' && window.location) window.location.href = url;
            return url;
        }
        if (action === 'GO_TO_ENROLLMENT') {
            let url = '/erp/students?tab=admission';
            if (effAy) url += `&ay=${encodeURIComponent(effAy)}`;
            if (effCls) url += `&cls=${encodeURIComponent(effCls)}`;
            if (typeof window !== 'undefined' && window.location) window.location.href = url;
            return url;
        }
        if (action === 'CHANGE_CLASS') {
            const modeEl = document.getElementById('gen_mode');
            if (modeEl && modeEl.value === 'all') {
                modeEl.value = 'bulk';
                toggleGenScopeUnified();
            }
            const clsEl = document.getElementById('gen_cls');
            if (clsEl) {
                if (typeof clsEl.scrollIntoView === 'function') clsEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
                if (typeof clsEl.focus === 'function') clsEl.focus();
            }
            return 'CHANGE_CLASS';
        }
        if (action === 'CONFIGURE_FEE_STRUCTURE') {
            switchFeeSection('setup');
            const wizAy = document.getElementById('wiz_ay');
            const wizCls = document.getElementById('wiz_cls');
            if (wizAy && effAy && Array.from(wizAy.options || []).some((o) => String(o.value) === String(effAy))) {
                wizAy.value = effAy;
            }
            if (wizCls && effCls && Array.from(wizCls.options || []).some((o) => String(o.value) === String(effCls))) {
                wizCls.value = effCls;
            }
            onWizardContextChange();
            if (wizAy && typeof wizAy.scrollIntoView === 'function') wizAy.scrollIntoView({ behavior: 'smooth', block: 'center' });
            return 'CONFIGURE_FEE_STRUCTURE';
        }
        if (action === 'CONFIGURE_BILLING_PERIOD') {
            switchFeeSection('setup');
            const bpDetails = document.getElementById('bp_details');
            if (bpDetails) bpDetails.open = true;
            const bpAy = document.getElementById('bp_ay');
            if (bpAy && effAy && Array.from(bpAy.options || []).some((o) => String(o.value) === String(effAy))) {
                bpAy.value = effAy;
            }
            onBillingPeriodFieldChange();
            if (bpDetails && typeof bpDetails.scrollIntoView === 'function') bpDetails.scrollIntoView({ behavior: 'smooth', block: 'center' });
            return 'CONFIGURE_BILLING_PERIOD';
        }
        if (action === 'CONFIGURE_BILLING_POLICY') {
            switchFeeSection('setup');
            const polDetails = document.getElementById('pol_details');
            if (polDetails) {
                polDetails.open = true;
                if (typeof polDetails.scrollIntoView === 'function') polDetails.scrollIntoView({ behavior: 'smooth', block: 'center' });
            }
            return 'CONFIGURE_BILLING_POLICY';
        }
        return null;
    }

    async function refreshGenBillingContext() {
        const banner = document.getElementById('gen_context_banner');
        if (!banner) return null;
        const ctx = _getGenSelectionContext();
        if (!ctx.ayId || ctx.mode === 'single') {
            banner.style.display = 'none';
            banner.innerHTML = '';
            return null;
        }
        const periodEl = document.getElementById('gen_period');
        const selOpt = periodEl && periodEl.options ? periodEl.options[periodEl.selectedIndex] : null;
        const bpId = (selOpt && selOpt.dataset && selOpt.dataset.bpId) || '';
        const sessionPeriods = (state.billPeriods || []).filter(
            (p) => p && p.is_active !== false && String(p.academic_year_id) === String(ctx.ayId)
        );
        const qs = new URLSearchParams({ academic_year_id: ctx.ayId });
        if (ctx.clsId) qs.set('class_id', ctx.clsId);
        if (ctx.secId) qs.set('section_id', ctx.secId);
        if (bpId) qs.set('billing_period_id', bpId);

        let diag = null;
        try {
            const { res, body } = await apiJson('/api/desktop/erp/billing/prerequisites?' + qs.toString());
            if (res.ok && body && body.success && body.data) {
                diag = body.data;
            }
        } catch (_) {}

        if (diag) {
            state.lastPrereqCheck = diag;
            const sesLbl = (diag.academic_year && `${diag.academic_year.year_code} (${diag.academic_year.status})`) || ctx.sessionLabel;
            const clsLbl = (diag.class && `${diag.class.name || diag.class.class_code}${diag.section ? ' - ' + diag.section.name : ''}`) || ctx.classLabel;
            const isReady = diag.status === 'READY';
            banner.style.display = 'block';
            banner.innerHTML = _renderBillingGuidanceCard({
                title: isReady ? 'Billing Scope Ready' : 'Action Required Before Billing',
                message: diag.message,
                action: diag.action,
                ayId: ctx.ayId,
                clsId: ctx.clsId,
                sessionLabel: sesLbl,
                classLabel: clsLbl,
                eligibleCount: diag.eligible_student_count,
                tone: isReady ? 'ready' : 'warning',
            });
            return diag;
        }

        if (!sessionPeriods.length) {
            banner.style.display = 'block';
            banner.innerHTML = _renderBillingGuidanceCard({
                title: 'Action Required Before Billing',
                message: 'Please configure the billing period before generating bills.',
                action: 'CONFIGURE_BILLING_PERIOD',
                ayId: ctx.ayId,
                clsId: ctx.clsId,
                sessionLabel: ctx.sessionLabel,
                classLabel: ctx.classLabel,
                tone: 'warning',
            });
            return null;
        }

        banner.style.display = 'block';
        banner.innerHTML = _renderBillingGuidanceCard({
            title: 'Selected Billing Context',
            message: 'Click "1. Preview Bills" to verify eligible students and fee breakdown.',
            action: null,
            ayId: ctx.ayId,
            clsId: ctx.clsId,
            sessionLabel: ctx.sessionLabel,
            classLabel: ctx.classLabel,
            tone: 'ready',
        });
        return null;
    }

    function _renderInvoicePreviewBox(d, isBulk) {
        const box = document.getElementById('gen-preview-box');
        if (!box) return;
        const cands = Array.isArray(d.candidates) ? d.candidates : [];
        const skipped = Array.isArray(d.skipped) ? d.skipped : [];
        const ctx = _getGenSelectionContext();

        if (!cands.length) {
            const noStruct = skipped.some((s) => String((s && s.reason) || '').toUpperCase() === 'NO_ACTIVE_FEE_STRUCTURE');
            if (noStruct) {
                const msg = 'Please configure the fee structure for the selected class and academic session.';
                box.innerHTML = _renderBillingGuidanceCard({
                    title: 'Fee Structure Missing',
                    message: msg,
                    action: 'CONFIGURE_FEE_STRUCTURE',
                    ayId: (d.request_params && d.request_params.academic_year_id) || ctx.ayId,
                    clsId: (d.request_params && d.request_params.class_id) || ctx.clsId,
                    sessionLabel: ctx.sessionLabel,
                    classLabel: ctx.classLabel,
                    eligibleCount: Number(d.candidate_count || 0) + skipped.length,
                    tone: 'warning',
                });
                showFeeAlert(msg, 'warning');
                return;
            }
            const skipLines = skipped
                .map((s) => `<li><strong>${esc(s.student_code || s.student_id || 'Student')}</strong>: ${esc(s.message || s.reason || 'Skipped')}</li>`)
                .join('');
            box.innerHTML = `
                <div style="padding:0.75rem; background:#fffbeb; border:1px solid #fcd34d; border-radius:6px; font-size:0.84rem; color:#92400e;">
                    <div style="font-size:0.78rem; margin-bottom:0.25rem;">Session: <strong>${esc(ctx.sessionLabel)}</strong> · Class: <strong>${esc(ctx.classLabel)}</strong></div>
                    <strong>No Billable Charges Found</strong> (${esc(skipped.length)} skipped)
                    ${skipLines ? `<ul style="margin:0.4rem 0 0 1.2rem;">${skipLines}</ul>` : ''}
                </div>`;
            return;
        }

        const candHtml = cands
            .slice(0, isBulk ? 15 : 1)
            .map((c) => {
                const items = Array.isArray(c.items) ? c.items : [];
                const advNum = parseFloat(c.available_advance || '0') || 0;
                const prevNum = parseFloat(c.previous_outstanding || '0') || 0;
                const sesEl = document.getElementById('gen_ay');
                const selSesObj = ((state.master && state.master.academic_sessions) || []).find(
                    (s) => String(s.id) === String((sesEl && sesEl.value) || c.academic_year_id || '')
                );
                const sesLabel = c.academic_year_code || (selSesObj && (selSesObj.year_code || selSesObj.name)) || '—';
                const stuObj = (state.pickerStudentsById && state.pickerStudentsById[c.student_id]) || {};
                const stuEnr = stuObj.current_enrollment || {};
                const clsLabel = c.class_code || c.class_name || stuEnr.class_code || stuEnr.class_name || '—';
                const itemRows = items
                    .map(
                        (it) => `
                        <tr>
                            <td style="padding:0.35rem 0.5rem; border-bottom:1px solid #e2e8f0;">${esc(displayFeeName(it.fee_head_name || it.fee_head_code || 'Fee'))}${it.is_one_time_charge ? ' <span class="badge" style="background:#eff6ff;color:#1d4ed8;">One-Time</span>' : ''}</td>
                            <td style="padding:0.35rem 0.5rem; border-bottom:1px solid #e2e8f0;">${esc(it.fee_frequency || '')}</td>
                            <td style="padding:0.35rem 0.5rem; border-bottom:1px solid #e2e8f0; text-align:right;">INR ${esc(it.unit_amount)}</td>
                            <td style="padding:0.35rem 0.5rem; border-bottom:1px solid #e2e8f0; text-align:right;">INR ${esc(it.discount_amount)}</td>
                            <td style="padding:0.35rem 0.5rem; border-bottom:1px solid #e2e8f0; text-align:right; font-weight:600;">INR ${esc(it.net_amount)}</td>
                        </tr>`
                    )
                    .join('');
                return `
                    <div style="margin-top:0.55rem; background:#ffffff; border:1px solid #bbf7d0; border-radius:6px; padding:0.7rem;">
                        <div style="display:flex; justify-content:space-between; flex-wrap:wrap; gap:0.5rem; margin-bottom:0.45rem;">
                            <div>
                                <strong>${esc(c.student_name || stuObj.full_name || '')}</strong> (<code style="color:#1e3a8a;">${esc(c.student_code || stuObj.student_code || '')}</code>)
                                · Session: <strong>${esc(sesLabel)}</strong>
                                · Class: <strong>${esc(clsLabel)}</strong>
                            </div>
                            <div style="font-size:0.8rem; color:#475569;">
                                Period: <strong>${esc(c.billing_period)}</strong> · Issue: <strong>${esc(c.issue_date)}</strong> · Due: <strong>${esc(c.due_date)}</strong>
                            </div>
                        </div>
                        <table style="width:100%; border-collapse:collapse; font-size:0.81rem;">
                            <thead>
                                <tr style="background:#f8fafc; text-align:left; color:#475569;">
                                    <th style="padding:0.35rem 0.5rem;">Fee Head</th>
                                    <th style="padding:0.35rem 0.5rem;">Type</th>
                                    <th style="padding:0.35rem 0.5rem; text-align:right;">Amount</th>
                                    <th style="padding:0.35rem 0.5rem; text-align:right;">Concession</th>
                                    <th style="padding:0.35rem 0.5rem; text-align:right;">Net</th>
                                </tr>
                            </thead>
                            <tbody>${itemRows}</tbody>
                        </table>
                        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.5rem; margin-top:0.5rem; font-size:0.84rem;">
                            <div style="color:#475569;">
                                ${prevNum > 0 ? `Previous Dues: <strong>INR ${esc(c.previous_outstanding)}</strong> · ` : ''}
                                ${advNum > 0 ? `<span style="color:#0369a1;">Available Advance: <strong>INR ${esc(c.available_advance)}</strong> (apply separately in Advance Fees)</span>` : ''}
                            </div>
                            <div>
                                Original Fee: INR ${esc(c.original_fee_amount || c.total_amount)} · Initial Concession: INR ${esc(c.initial_concession_amount || '0.00')} · Existing Fee-Head Concession: INR ${esc(c.discount_amount)} ·
                                <strong style="color:#166534; font-size:0.95rem;">Total Bill: INR ${esc(c.total_amount)}</strong>
                            </div>
                        </div>
                    </div>`;
            })
            .join('');

        const totalAll = cands.reduce((acc, c) => acc + toPaise(c.total_amount), 0);
        const hdrCtx = _getGenSelectionContext();
        box.innerHTML = `
            <div style="padding:0.75rem; background:#f0fdf4; border:1px solid #86efac; border-radius:6px; font-size:0.84rem;">
                <div><strong>Ready to Bill:</strong> Session: <strong>${esc(hdrCtx.sessionLabel)}</strong> · Class: <strong>${esc(hdrCtx.classLabel)}</strong> · Eligible Enrolled Students: <strong>${esc(d.candidate_count)}</strong> · Combined Total: <strong>INR ${esc(fromPaise(totalAll))}</strong> · ${esc(d.skipped_count || 0)} skipped.</div>
                ${candHtml}
                ${isBulk && cands.length > 15 ? `<div style="margin-top:0.4rem; color:#475569;">Showing first 15 of ${esc(cands.length)} eligible students.</div>` : ''}
            </div>`;
    }

    function _setGenProgress(html, show) {
        const el = document.getElementById('gen_progress_box');
        if (!el) return;
        el.style.display = show ? 'block' : 'none';
        if (html !== undefined) el.innerHTML = html;
    }

    function _renderMultiBatchPreviewSummary(batches) {
        const box = document.getElementById('gen-preview-box');
        if (!box) return;
        const ctx = _getGenSelectionContext();
        let totEligible = 0;
        let totSkipped = 0;
        let totAmtPaise = 0;
        let firstAction = null;
        let firstClsId = '';
        let firstMsg = '';
        const rowsHtml = batches
            .map((b) => {
                if (!b.ok) {
                    const guided = _guidanceFromErrorCode(b.errorCode, b.errorMsg);
                    const cellFg = guided ? '#92400e' : '#991b1b';
                    const cellMsg = guided ? guided.message : (b.errorMsg || 'Failed');
                    if (guided && !firstAction && guided.action) {
                        firstAction = guided.action;
                        firstClsId = b.classId || '';
                        firstMsg = guided.message;
                    }
                    const actBtn = (guided && guided.action && BILLING_GUIDANCE_ACTIONS[guided.action])
                        ? ` <button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.15rem 0.45rem; margin-left:0.35rem;" onclick="FeeUI.handleGuidanceAction('${esc(guided.action)}','${esc(ctx.ayId || '')}','${esc(b.classId || '')}')">${esc(BILLING_GUIDANCE_ACTIONS[guided.action].label)}</button>`
                        : '';
                    return `<tr>
                        <td style="padding:0.35rem 0.5rem; border-bottom:1px solid #e2e8f0;"><strong>${esc(b.label)}</strong> · ${esc(b.periodCode)}</td>
                        <td colspan="3" style="padding:0.35rem 0.5rem; border-bottom:1px solid #e2e8f0; color:${cellFg};">${esc(cellMsg)}${actBtn}</td>
                    </tr>`;
                }
                const d = b.data || {};
                const cands = Array.isArray(d.candidates) ? d.candidates : [];
                const skipped = Array.isArray(d.skipped) ? d.skipped : [];
                const batchPaise = cands.reduce((acc, c) => acc + toPaise(c.total_amount), 0);
                totEligible += Number(d.candidate_count || cands.length || 0);
                totSkipped += Number(d.skipped_count || skipped.length);
                totAmtPaise += batchPaise;
                const noStruct = !cands.length && skipped.some((s) => String((s && s.reason) || '').toUpperCase() === 'NO_ACTIVE_FEE_STRUCTURE');
                if (noStruct && !firstAction) {
                    firstAction = 'CONFIGURE_FEE_STRUCTURE';
                    firstClsId = b.classId || '';
                    firstMsg = 'Please configure the fee structure for the selected class and academic session.';
                }
                return `<tr>
                    <td style="padding:0.35rem 0.5rem; border-bottom:1px solid #e2e8f0;"><strong>${esc(b.label)}</strong> · ${esc(b.periodCode)}</td>
                    <td style="padding:0.35rem 0.5rem; border-bottom:1px solid #e2e8f0;">${esc(d.candidate_count || 0)} bill(s)</td>
                    <td style="padding:0.35rem 0.5rem; border-bottom:1px solid #e2e8f0;">${noStruct ? '<span style="color:#92400e;">Fee structure missing</span>' : `${esc(d.skipped_count || 0)} skipped`}</td>
                    <td style="padding:0.35rem 0.5rem; border-bottom:1px solid #e2e8f0; text-align:right; font-weight:600;">INR ${esc(fromPaise(batchPaise))}</td>
                </tr>`;
            })
            .join('');

        const hasBills = totEligible > 0;
        const wrapBg = hasBills ? '#f0fdf4' : '#fffbeb';
        const wrapBd = hasBills ? '#86efac' : '#fde68a';
        const hdrText = hasBills
            ? `<strong>Multi-Batch Bill Preview Ready:</strong> Session: <strong>${esc(ctx.sessionLabel)}</strong> · Class: <strong>${esc(ctx.classLabel)}</strong> · Eligible Bills: <strong>${esc(totEligible)}</strong> across ${esc(batches.length)} batch(es) · Combined Total: <strong>INR ${esc(fromPaise(totAmtPaise))}</strong> · ${esc(totSkipped)} skipped duplicate/exempt.`
            : `<strong>Action Required Before Billing:</strong> Session: <strong>${esc(ctx.sessionLabel)}</strong> · Class: <strong>${esc(ctx.classLabel)}</strong> · ${esc(firstMsg || 'No billable batches ready.')}`;
        const topActBtn = (!hasBills && firstAction && BILLING_GUIDANCE_ACTIONS[firstAction])
            ? `<div style="margin-top:0.45rem;"><button type="button" class="btn btn-secondary" style="font-size:0.78rem; padding:0.25rem 0.65rem;" onclick="FeeUI.handleGuidanceAction('${esc(firstAction)}','${esc(ctx.ayId || '')}','${esc(firstClsId || ctx.clsId || '')}')">${esc(BILLING_GUIDANCE_ACTIONS[firstAction].label)}</button></div>`
            : '';

        box.innerHTML = `
            <div style="padding:0.75rem; background:${wrapBg}; border:1px solid ${wrapBd}; border-radius:6px; font-size:0.84rem;">
                <div>${hdrText}</div>
                ${topActBtn}
                <table style="width:100%; border-collapse:collapse; margin-top:0.55rem; background:#fff; font-size:0.81rem;">
                    <thead><tr style="background:#f8fafc; text-align:left;"><th style="padding:0.35rem 0.5rem;">Scope / Period</th><th style="padding:0.35rem 0.5rem;">New Bills</th><th style="padding:0.35rem 0.5rem;">Status / Skipped</th><th style="padding:0.35rem 0.5rem; text-align:right;">Batch Total</th></tr></thead>
                    <tbody>${rowsHtml}</tbody>
                </table>
            </div>`;
        if (!hasBills && firstMsg) {
            showFeeAlert(firstMsg, 'warning');
        }
    }

    async function previewInvoiceGen() {
        const modeEl = document.getElementById('gen_mode');
        const scope = String((modeEl && modeEl.value) || 'single').trim().toLowerCase();
        const periodEl = document.getElementById('gen_period');
        const singleCode = (periodEl ? periodEl.value : '').trim().toUpperCase();
        const selOpt = periodEl && periodEl.options ? periodEl.options[periodEl.selectedIndex] : null;
        const singleBpId = selOpt && selOpt.dataset ? selOpt.dataset.bpId : '';
        const singleDue = selOpt && selOpt.dataset ? selOpt.dataset.dueDate : '';
        const ayId = document.getElementById('gen_ay').value;
        const issueEl = document.getElementById('gen_issue');
        const issueDate = (issueEl && issueEl.value) || localTodayIso();
        const dueDate = document.getElementById('gen_due').value;
        const previewBox = document.getElementById('gen-preview-box');
        const confBtn = document.getElementById('gen_confirm_btn');
        if (confBtn) confBtn.style.display = 'none';
        _setGenProgress('', false);

        const multiChecked = Array.from(document.querySelectorAll('.gen-multi-bp-chk:checked')).map((el) => ({
            periodCode: String(el.value || '').trim().toUpperCase(),
            bpId: el.dataset ? el.dataset.bpId : '',
            dueDate: el.dataset ? el.dataset.dueDate : '',
        })).filter((p) => p.periodCode);

        const selectedPeriods = multiChecked.length
            ? multiChecked
            : (singleCode ? [{ periodCode: singleCode, bpId: singleBpId, dueDate: singleDue || dueDate }] : []);

        const sessionPeriods = (state.billPeriods || []).filter(
            (p) => p && p.is_active !== false && (!ayId || String(p.academic_year_id) === String(ayId))
        );
        const selCtx = _getGenSelectionContext();
        if (ayId && !sessionPeriods.length && !selectedPeriods.length) {
            const msg = 'Please configure the billing period before generating bills.';
            if (previewBox) {
                previewBox.innerHTML = _renderBillingGuidanceCard({
                    title: 'Billing Period Missing',
                    message: msg,
                    action: 'CONFIGURE_BILLING_PERIOD',
                    ayId,
                    clsId: selCtx.clsId,
                    sessionLabel: selCtx.sessionLabel,
                    classLabel: selCtx.classLabel,
                    tone: 'warning',
                });
            }
            return showFeeAlert(msg, 'warning');
        }
        if (!ayId || !selectedPeriods.length || !dueDate) {
            return showFeeAlert('Session, billing period, and due date are required.', 'warning');
        }
        const isoDateRe = /^\d{4}-\d{2}-\d{2}$/;
        if (!isoDateRe.test(issueDate) || !isoDateRe.test(dueDate)) {
            return showFeeAlert('Issue date and due date must be valid YYYY-MM-DD dates.', true);
        }
        if (dueDate < issueDate) {
            const msg = `Due date (${dueDate}) cannot precede Issue date (${issueDate}). Please select a due date on or after ${issueDate}.`;
            if (previewBox) {
                previewBox.innerHTML = `<div style="padding:0.65rem; background:#fef2f2; border:1px solid #fecaca; border-radius:6px; font-size:0.84rem; color:#991b1b;">${esc(msg)}</div>`;
            }
            return showFeeAlert(msg, true);
        }

        const optHeadIds = Array.from(document.querySelectorAll('.gen-opt-chk:checked')).map((el) => el.value);
        const initialConcessionAmount = String((document.getElementById('gen_initial_concession') && document.getElementById('gen_initial_concession').value) || '').trim();
        const initialConcessionReason = String((document.getElementById('gen_initial_concession_reason') && document.getElementById('gen_initial_concession_reason').value) || '').trim();
        if (initialConcessionAmount) {
            if (document.body.dataset.erpRole !== 'TEACHER_ADMIN') return showFeeAlert('Only a Teacher Admin may grant an initial concession.', true);
            if (!initialConcessionReason) return showFeeAlert('Enter a reason for the initial concession.', true);
            if (selectedPeriods.length !== 1) return showFeeAlert('A one-time concession requires exactly one billing period.', true);
        }
        const targets = [];
        if (scope === 'single') {
            let sid = (document.getElementById('gen_stu_id') && document.getElementById('gen_stu_id').value) || '';
            if (!sid) {
                const resolved = await _resolveTypedGenStudent(document.getElementById('gen_stu_search') && document.getElementById('gen_stu_search').value);
                if (typeof resolved === 'string' && resolved) sid = resolved;
                else if (resolved && resolved.id) {
                    pickGenStudent(resolved.id);
                    sid = resolved.id;
                }
            }
            if (!sid) return showFeeAlert('Pick a student first for individual bill generation.', true);
            targets.push({ label: 'Selected Student', isBulk: false, extra: { student_id: sid } });
        } else if (scope === 'selected') {
            const ids = Object.keys(state.genSelectedStudents);
            if (!ids.length) return showFeeAlert('Select at least one student for bill generation.', true);
            targets.push({ label: `${ids.length} Selected Student(s)`, isBulk: true, extra: { student_ids: ids } });
        } else if (scope === 'bulk') {
            const clsId = document.getElementById('gen_cls').value;
            if (!clsId) return showFeeAlert('Select a Class for Class-Wise bulk generation.', true);
            const clsObj = (state.master.classes || []).find((c) => String(c.id) === String(clsId));
            targets.push({ label: (clsObj && clsObj.name) || 'Selected Class', isBulk: true, extra: { class_id: clsId } });
        } else if (scope === 'section') {
            const clsId = document.getElementById('gen_cls').value;
            const secEl = document.getElementById('gen_sec');
            const secId = secEl ? secEl.value : '';
            if (!clsId || !secId) return showFeeAlert('Select both Class and Section for Section-Wise bulk generation.', true);
            const clsObj = (state.master.classes || []).find((c) => String(c.id) === String(clsId));
            const secObj = (state.master.sections || []).find((s) => String(s.id) === String(secId));
            targets.push({ label: `${(clsObj && clsObj.name) || 'Class'} - ${(secObj && secObj.name) || 'Section'}`, isBulk: true,
                extra: { class_id: clsId, section_id: secId } });
        } else if (scope === 'all') {
            if (initialConcessionAmount) return showFeeAlert('For one-time concessions, select explicit students through the class or section scope; school-wide concession is not allowed.', true);
            const classes = state.master.classes || [];
            if (classes.length) {
                classes.forEach((cl) => {
                    targets.push({ label: cl.name || cl.code || 'Class', isBulk: true, extra: { class_id: cl.id } });
                });
            } else {
                targets.push({ label: 'All Students', isBulk: true, extra: { all_students: true } });
            }
        }

        if (initialConcessionAmount && scope !== 'single') {
            const targetLabel = targets[0] && targets[0].label;
            const names = scope === 'selected' ? `: ${Object.values(state.genSelectedStudents).join(', ')}` : '';
            if (!window.confirm(`Apply this one-time concession to every eligible bill in ${targetLabel}${names}? Fee defaults will not change.`)) return;
        }

        // Compatibility single-batch path when only 1 target & 1 period
        if (selectedPeriods.length === 1 && targets.length === 1) {
            const p = selectedPeriods[0];
            const t = targets[0];
            const payload = Object.assign(
                { academic_year_id: ayId, billing_period: p.periodCode, issue_date: issueDate, due_date: dueDate },
                t.extra
            );
            if (p.bpId) payload.billing_period_id = p.bpId;
            if (optHeadIds.length) payload.selected_optional_head_ids = optHeadIds;
            if (initialConcessionAmount) {
                payload.initial_concession_amount = initialConcessionAmount;
                payload.initial_concession_reason = initialConcessionReason;
            }

            const url = t.isBulk ? '/api/desktop/erp/billing/invoices/bulk-preview' : '/api/desktop/erp/billing/invoices/preview';
            const { res, body } = await apiJson(url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });
            if (!res.ok || !body.success) {
                const errCode = body && body.error && body.error.code;
                let errMsg = (body.error && body.error.message) || 'Bill preview failed.';
                let guided = _guidanceFromErrorCode(errCode, errMsg);
                if (!guided && /no eligible active enrolled students/i.test(errMsg)) {
                    const prereq = await refreshGenBillingContext();
                    if (prereq && prereq.status && prereq.status !== 'READY') {
                        guided = { action: prereq.action, message: prereq.message, tone: 'warning' };
                    } else {
                        guided = {
                            action: 'GO_TO_ENROLLMENT',
                            message: 'Please enroll students in the selected academic session and class.',
                            tone: 'warning',
                        };
                    }
                }
                if (guided) {
                    if (previewBox) {
                        previewBox.innerHTML = _renderBillingGuidanceCard({
                            title: 'Action Required Before Billing',
                            message: guided.message,
                            action: guided.action,
                            ayId,
                            clsId: (t.extra && t.extra.class_id) || selCtx.clsId,
                            sessionLabel: selCtx.sessionLabel,
                            classLabel: t.label || selCtx.classLabel,
                            eligibleCount: 0,
                            tone: 'warning',
                        });
                    }
                    return showFeeAlert(guided.message, 'warning');
                }
                if (previewBox) {
                    previewBox.innerHTML = `<div style="padding:0.65rem; background:#fef2f2; border:1px solid #fecaca; border-radius:6px; font-size:0.84rem; color:#991b1b;"><strong>Preview Error${errCode ? ' (' + esc(errCode) + ')' : ''}:</strong> ${esc(errMsg)}</div>`;
                }
                return showFeeAlert(errMsg, true);
            }

            const d = body.data || {};
            state.lastInvGen = { isBulk: t.isBulk, isMultiBatch: false, data: d, idemKey: newIdemKey() };
            if (confBtn) confBtn.style.display = d.candidate_count > 0 ? 'inline-block' : 'none';
            _renderInvoicePreviewBox(d, t.isBulk);
            return;
        }

        // Bounded sequential multi-period / school-wide preview
        const queue = [];
        selectedPeriods.forEach((p) => {
            targets.forEach((t) => {
                const effDue = (p.dueDate && p.dueDate >= issueDate) ? p.dueDate : dueDate;
                const payload = Object.assign(
                    { academic_year_id: ayId, billing_period: p.periodCode, issue_date: issueDate, due_date: effDue },
                    t.extra
                );
                if (p.bpId) payload.billing_period_id = p.bpId;
                if (optHeadIds.length) payload.selected_optional_head_ids = optHeadIds;
                queue.push({ label: t.label, periodCode: p.periodCode, isBulk: t.isBulk, payload });
            });
        });

        const batches = [];
        let hasCandidates = false;
        for (let i = 0; i < queue.length; i++) {
            const job = queue[i];
            _setGenProgress(`Previewing batch ${i + 1} of ${queue.length}: <strong>${esc(job.label)}</strong> (${esc(job.periodCode)})...`, true);
            const url = job.isBulk ? '/api/desktop/erp/billing/invoices/bulk-preview' : '/api/desktop/erp/billing/invoices/preview';
            const { res, body } = await apiJson(url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(job.payload),
            });
            if (res.ok && body.success) {
                const d = body.data || {};
                if ((d.candidate_count || 0) > 0) hasCandidates = true;
                batches.push({
                    label: job.label,
                    periodCode: job.periodCode,
                    classId: (job.payload && job.payload.class_id) || '',
                    isBulk: job.isBulk,
                    ok: true,
                    data: d,
                    idemKey: newIdemKey(),
                    status: (d.candidate_count || 0) > 0 ? 'READY' : 'SKIPPED',
                    generatedCount: 0,
                });
            } else {
                batches.push({
                    label: job.label,
                    periodCode: job.periodCode,
                    classId: (job.payload && job.payload.class_id) || '',
                    isBulk: job.isBulk,
                    ok: false,
                    errorCode: (body.error && body.error.code) || '',
                    errorMsg: (body.error && body.error.message) || `HTTP ${res.status}`,
                    status: 'PREVIEW_ERROR',
                });
            }
        }
        _setGenProgress(`Preview completed across ${queue.length} batch(es).`, true);
        state.lastInvGen = { isBulk: true, isMultiBatch: true, batches };
        if (confBtn) confBtn.style.display = hasCandidates ? 'inline-block' : 'none';
        _renderMultiBatchPreviewSummary(batches);
    }

    async function executeInvoiceGen(retryOnly) {
        if (!state.lastInvGen) return;
        const btn = document.getElementById('gen_confirm_btn');
        if (btn) btn.disabled = true;
        try {
            if (!state.lastInvGen.isMultiBatch) {
                if (!state.lastInvGen.data) return;
                const url = state.lastInvGen.isBulk ? '/api/desktop/erp/billing/invoices/bulk-generate' : '/api/desktop/erp/billing/invoices/generate';
                const execPayload = {
                    preview_id: state.lastInvGen.data.preview_id,
                    preview_hash: state.lastInvGen.data.preview_hash,
                    idempotency_key: state.lastInvGen.idemKey,
                };
                const { res, body } = await apiJson(url, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'Idempotency-Key': state.lastInvGen.idemKey },
                    body: JSON.stringify(execPayload),
                });
                if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Bill generation failed.', true);
                const cnt = (body.data && body.data.generated_count) ?? 1;
                const preservedAy = (document.getElementById('gen_ay') && document.getElementById('gen_ay').value) || '';
                showFeeAlert(`Generated ${cnt} official fee bill(s) without duplicates.`, false);
                state.lastInvGen = null;
                if (btn) btn.style.display = 'none';
                await loadInvoices();
                if (preservedAy && document.getElementById('gen_ay')) {
                    document.getElementById('gen_ay').value = preservedAy;
                    populateGenPeriodDropdown();
                }
                return;
            }

            // Sequential bounded multi-batch execution preserving per-batch Idempotency-Key
            const batches = state.lastInvGen.batches || [];
            const actionable = batches.filter((b) => b.ok && b.data && b.data.candidate_count > 0 && b.status !== 'DONE' && (!retryOnly || b.status === 'FAILED'));
            if (!actionable.length) return showFeeAlert('No pending batches to generate.', false);

            let totalGenerated = 0;
            let failedCount = 0;
            for (let i = 0; i < actionable.length; i++) {
                const b = actionable[i];
                _setGenProgress(`Generating batch ${i + 1} of ${actionable.length}: <strong>${esc(b.label)}</strong> (${esc(b.periodCode)})...`, true);
                const url = b.isBulk ? '/api/desktop/erp/billing/invoices/bulk-generate' : '/api/desktop/erp/billing/invoices/generate';
                const { res, body } = await apiJson(url, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'Idempotency-Key': b.idemKey },
                    body: JSON.stringify({
                        preview_id: b.data.preview_id,
                        preview_hash: b.data.preview_hash,
                        idempotency_key: b.idemKey,
                    }),
                });
                if (res.ok && body.success) {
                    b.status = 'DONE';
                    b.generatedCount = (body.data && body.data.generated_count) ?? (b.isBulk ? b.data.candidate_count : 1);
                    totalGenerated += Number(b.generatedCount || 0);
                } else {
                    b.status = 'FAILED';
                    b.execError = (body.error && body.error.message) || `HTTP ${res.status}`;
                    failedCount += 1;
                }
            }

            const preservedAy = (document.getElementById('gen_ay') && document.getElementById('gen_ay').value) || '';
            if (failedCount > 0) {
                _setGenProgress(
                    `Generated ${totalGenerated} bill(s), but ${failedCount} batch(es) failed. ` +
                    `<button type="button" class="btn btn-secondary" style="font-size:0.78rem; padding:0.2rem 0.55rem; margin-left:0.4rem;" onclick="FeeUI.retryFailedInvoiceBatches()">Retry Failed Batches (Safe Idempotent)</button>`,
                    true
                );
                showFeeAlert(`Generated ${totalGenerated} bill(s); ${failedCount} batch(es) need retry.`, true);
            } else {
                _setGenProgress(`Completed: generated ${totalGenerated} official fee bill(s) across ${actionable.length} batch(es) with zero duplicates.`, true);
                showFeeAlert(`Generated ${totalGenerated} official fee bill(s) without duplicates.`, false);
                state.lastInvGen = null;
                if (btn) btn.style.display = 'none';
            }
            await loadInvoices();
            if (preservedAy && document.getElementById('gen_ay')) {
                document.getElementById('gen_ay').value = preservedAy;
                populateGenPeriodDropdown();
            }
            await _refreshDashboardSafe();
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    async function retryFailedInvoiceBatches() {
        return executeInvoiceGen(true);
    }

    async function loadInvoices() {
        const qs = new URLSearchParams({ limit: '100', offset: '0' });
        const ayEl = document.getElementById('inv_ay');
        const stEl = document.getElementById('inv_status');
        const perEl = document.getElementById('inv_period');
        if (ayEl && ayEl.value) qs.set('academic_year_id', ayEl.value);
        if (stEl && stEl.value) qs.set('status', stEl.value);
        if (perEl && perEl.value.trim()) qs.set('billing_period', perEl.value.trim().toUpperCase());

        const { res, body } = await apiJson('/api/desktop/erp/billing/invoices?' + qs.toString());
        if (!res.ok || !body.success) return;
        state.invoices = (body.data && body.data.invoices) || [];
        const tbody = document.getElementById('inv-tbody');
        if (!tbody) return;
        tbody.innerHTML = state.invoices.length
            ? state.invoices
                  .map(
                      (i) => {
                          const settledStr = resolveSettledAmount(i.paid_amount, i.adjusted_amount, i.total_settled_amount);
                          return `
                  <tr>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;"><strong>${esc(i.invoice_no)}</strong></td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${esc(i.student_name)} <small style="color:#64748b;">(${esc(i.student_code)})</small></td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${esc(i.academic_year_code || '')} · ${esc(i.billing_period || '—')} <small style="color:#64748b;">(Due ${esc(i.due_date || '—')})</small></td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${fmtAuthINR(i.total_amount)}</td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${fmtAuthINR(i.paid_amount)}</td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${fmtAuthINR(i.adjusted_amount)}</td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${fmtAuthINR(settledStr)}</td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;"><strong>${fmtAuthINR(i.outstanding_amount)}</strong></td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;"><span class="badge">${esc(i.status)}</span></td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0; text-align:right;">
                          <button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.25rem 0.5rem;" onclick="FeeUI.downloadInvoicePDF('${esc(i.id)}')">PDF</button>
                          ${cfg().billCaps.invoices_void && !cfg().graceReadOnly && i.status !== 'VOID' && i.status !== 'PAID' ? `<button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.25rem 0.5rem; color:#b91c1c;" onclick="FeeUI.voidInvoice('${esc(i.id)}')">Cancel Bill</button>` : ''}
                      </td>
                  </tr>`;
                      }
                  )
                  .join('')
            : '<tr><td colspan="10" style="padding:1rem; text-align:center; color:#64748b;">No fee bills found for selected filters.</td></tr>';
    }

    async function downloadInvoicePDF(invId) {
        const { res, body } = await apiJson(`/api/desktop/erp/billing/invoices/${invId}/document-data`);
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Cannot fetch bill document.', true);
        await window.ErpDocs.exportInvoicePDF(body.data);
    }

    async function voidInvoice(invId) {
        const reason = prompt('Mandatory reason to void unpaid bill:');
        if (!reason || !reason.trim()) return;
        const { res, body } = await apiJson(`/api/desktop/erp/billing/invoices/${invId}/void`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ reason: reason.trim() }),
        });
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Cancel failed.', true);
        showFeeAlert('Unpaid fee bill voided safely.', false);
        await loadInvoices();
    }

    // ------------------------------------------------------------------
    // 4. Unified Student & Guardian Search (Cache-First, Debounced, Fallback)
    // ------------------------------------------------------------------
    function scheduleCollectSearch(immediate) {
        if (state.searchTimer) clearTimeout(state.searchTimer);
        if (immediate) return runCollectSearch(false);
        state.searchTimer = setTimeout(() => runCollectSearch(false), 280);
    }

    async function runCollectSearch(forceApi) {
        const q = (document.getElementById('cf_search_q').value || '').trim();
        const ay = document.getElementById('cf_filter_ay').value;
        const cls = document.getElementById('cf_filter_cls').value;
        const sec = document.getElementById('cf_filter_sec').value;
        const roll = (document.getElementById('cf_filter_roll').value || '').trim();
        const status = document.getElementById('cf_filter_status').value;

        const params = { q, academic_year_id: ay, class_id: cls, section_id: sec, roll_no: roll, status, limit: 35 };
        if (forceApi) params.source = 'api';

        const data = window.ErpCentralCache
            ? await window.ErpCentralCache.search(params)
            : (await apiJson('/api/desktop/erp/cache/search?' + new URLSearchParams(params))).body.data || {};

        state.lastSearchResults = data;
        if (data.status) updateCacheBadge(data.status);
        setOfflineBanner(!!data.offline_mode);

        const srcLabel = document.getElementById('cf_search_source');
        if (srcLabel) {
            srcLabel.textContent =
                data.source === 'CACHE'
                    ? `Instant Local Cache Match (${(data.students || []).length} students)`
                    : data.source === 'API_FALLBACK'
                    ? `Live Server Search (${(data.students || []).length} students)`
                    : 'Offline / Incomplete Search';
        }
        renderSearchResults(data);
    }

    function renderSearchResults(data) {
        const stuWrap = document.getElementById('cf_search_results');
        const grdWrap = document.getElementById('cf_guardian_matches');
        const students = data.students || [];
        const groups = data.guardian_groups || [];

        if (grdWrap) {
            if (groups.length) {
                grdWrap.style.display = 'block';
                grdWrap.innerHTML =
                    `<div style="font-size:0.78rem; font-weight:700; color:#1e3a8a; margin-bottom:0.35rem;">Guardian Family Matches (Verified Guardian ID Groups — Shared Mobile Numbers Shown Separately)</div>` +
                    groups
                        .map(
                            (g) => `
                        <div style="display:flex; justify-content:space-between; align-items:center; padding:0.45rem 0.65rem; background:#eff6ff; border:1px solid #bfdbfe; border-radius:6px; margin-bottom:0.35rem; gap:0.5rem;">
                            <div>
                                <strong>${esc(g.full_name)}</strong> · ${esc(g.mobile || '—')}
                                <div style="font-size:0.76rem; color:#475569;">Linked Students (${(g.linked_students || []).length}): ${(g.linked_students || []).map((ls) => `${ls.full_name || ls.student_name} (${ls.admission_no || ls.student_code})`).join(', ') || 'None'}</div>
                            </div>
                            ${(g.linked_students || []).length ? `<button type="button" class="btn btn-primary" style="font-size:0.75rem; padding:0.3rem 0.65rem;" onclick="FeeUI.selectGuardianGroup('${esc(g.guardian_id)}')">Load Family Fees</button>` : ''}
                        </div>`
                        )
                        .join('');
            } else {
                grdWrap.style.display = 'none';
                grdWrap.innerHTML = '';
            }
        }

        if (stuWrap) {
            if (!students.length) {
                stuWrap.innerHTML = '<div style="padding:0.65rem; color:#64748b; font-size:0.84rem;">No students matched. Try Student ID, Admission No, Student/Guardian Name, Mobile (+91 / 10 digits), or Roll No.</div>';
                return;
            }
            stuWrap.innerHTML = students
                .slice(0, 25)
                .map((s) => {
                    const enr = s.current_enrollment || {};
                    const grd = (s.guardians || [])[0];
                    const sibCnt = grd && grd.linked_student_count > 1 ? ` · ${grd.linked_student_count - 1} sibling(s)` : '';
                    return `
                    <div style="display:flex; justify-content:space-between; align-items:center; padding:0.45rem 0.6rem; border-bottom:1px solid #e2e8f0; gap:0.5rem;">
                        <div>
                            <strong>${esc(s.full_name)}</strong>
                            <small style="color:#475569;"> · Adm: ${esc(s.admission_no || '—')} · ID: ${esc(s.student_code)}</small>
                            <div style="font-size:0.76rem; color:#64748b;">
                                ${esc(enr.class_name || 'Unassigned')} ${esc(enr.section_name || '')} ${enr.roll_no ? '· Roll ' + esc(enr.roll_no) : ''}
                                ${grd ? ` · Guardian: ${esc(grd.guardian_name)} (${esc(grd.guardian_mobile || '')})${esc(sibCnt)}` : ''}
                            </div>
                        </div>
                        <button type="button" class="btn btn-primary" style="font-size:0.76rem; padding:0.3rem 0.7rem; white-space:nowrap;" onclick="FeeUI.selectStudentForCollect('${esc(s.id)}')">Select</button>
                    </div>`;
                })
                .join('');
        }
    }

    async function _fetchPickerStudents(q) {
        let rows = [];
        const data = window.ErpCentralCache
            ? await window.ErpCentralCache.search({ q, limit: 15 })
            : ((await apiJson('/api/desktop/erp/cache/search?' + new URLSearchParams({ q, limit: 15 }))).body.data || {});
        rows = Array.isArray(data.students) ? data.students : [];
        if (!rows.length && q) {
            const qs = new URLSearchParams({ search: q, limit: '15' });
            const apiRes = await apiJson('/api/desktop/erp/students?' + qs.toString());
            const apiRows = (apiRes.body && apiRes.body.data && apiRes.body.data.students) || [];
            if (Array.isArray(apiRows) && apiRows.length) {
                rows = apiRows;
            }
        }
        rows.forEach((s) => {
            if (s && s.id) {
                state.pickerStudentsById[s.id] = s;
            }
        });
        const existingMap = {};
        ((state.lastSearchResults && state.lastSearchResults.students) || []).forEach((s) => {
            if (s && s.id) existingMap[s.id] = s;
        });
        rows.forEach((s) => {
            if (s && s.id) existingMap[s.id] = s;
        });
        state.lastSearchResults.students = Object.values(existingMap);
        return rows;
    }

    // Shared quick search picker for Generator / Advance / Concessions / History
    async function quickSearchPicker(inputId, listId, onPickGlobalName) {
        const q = (document.getElementById(inputId).value || '').trim();
        const box = document.getElementById(listId);
        if (!box) return;
        const rows = await _fetchPickerStudents(q);
        box.style.display = 'block';
        box.innerHTML = rows.length
            ? rows
                  .slice(0, 12)
                  .map((s) => {
                      const enr = s.current_enrollment || {};
                      const codeLabel = s.student_code || s.admission_no || '';
                      return `<div style="padding:0.35rem 0.55rem; border-bottom:1px solid #e2e8f0; cursor:pointer; display:flex; justify-content:space-between;" onclick="${onPickGlobalName}('${esc(s.id)}')"><span><strong>${esc(s.full_name)}</strong> (${esc(codeLabel)})</span><small style="color:#64748b;">${esc(enr.class_code || enr.class_name || '')} ${esc(enr.section_name || '')}</small></div>`;
                  })
                  .join('')
            : '<div style="padding:0.45rem; color:#64748b; font-size:0.8rem;">No matching students.</div>';
    }

    // ------------------------------------------------------------------
    // 5. Collect Fee — Live Student/Family Financial Fetch & Selection
    // ------------------------------------------------------------------
    function invalidatePaymentPreview() {
        state.preview = null;
        state.pendingIdemKey = null;
        state.pendingAmbiguousSubmit = false;
        const confBtn = document.getElementById('cf_confirm_btn');
        if (confBtn) confBtn.style.display = 'none';
        const recBtn = document.getElementById('cf_reconcile_btn');
        if (recBtn) recBtn.style.display = 'none';
        const pBox = document.getElementById('cf-preview-box');
        if (pBox) pBox.innerHTML = '';
        updateExcessAdvanceNotice();
    }

    function onRebateInput() {
        invalidatePaymentPreview();
    }

    function invoicePayablePaise(inv) {
        return Math.max(0, toPaise(inv.remaining_amount) - toPaise(((state.rebateMap || {})[inv.invoice_id] || {}).amount || 0));
    }

    function applyRebateToSelectedInvoice() {
        if (String((document.body && document.body.dataset && document.body.dataset.erpRole) || '').toUpperCase() !== 'TEACHER_ADMIN') {
            return showFeeAlert('Only a Teacher Admin can authorize an invoice rebate.', true);
        }
        const amountEl = document.getElementById('cf_rebate_amount');
        const reasonEl = document.getElementById('cf_rebate_reason');
        const amount = String((amountEl && amountEl.value) || '').trim();
        const reason = String((reasonEl && reasonEl.value) || '').trim();
        const amountPaise = toPaise(amount);
        if (!/^\d+(?:\.\d{1,2})?$/.test(amount)) return showFeeAlert('Enter a valid positive rebate amount with at most two decimal places.', true);
        if (!Number.isFinite(amountPaise) || amountPaise <= 0) return showFeeAlert('Enter a valid positive rebate amount.', true);
        if (!reason) return showFeeAlert('A reason is required for each rebate.', true);
        const activeStudents = state.collectStudents.filter((s) => state.siblingIdsSelected.has(s.student_id));
        const selected = [];
        activeStudents.forEach((s) => (s.invoices || []).forEach((inv) => {
            if (toPaise(state.allocMap[inv.invoice_id] || 0) > 0) selected.push({ student: s, invoice: inv });
        }));
        if (!selected.length) return showFeeAlert('Select one or more invoice allocations before applying this rebate.', true);
        const invoiceEl = document.getElementById('cf_rebate_invoice');
        const chosen = selected.find(({ invoice }) => invoice.invoice_id === (invoiceEl && invoiceEl.value));
        if (!chosen) return showFeeAlert('Choose a selected invoice for this rebate.', true);
        const invoice = chosen.invoice;
        if (amountPaise >= invoicePayablePaise(invoice)) return showFeeAlert('The rebate must leave a positive amount payable on the selected invoice.', true);
        const previous = (state.rebateMap || {})[invoice.invoice_id];
        const combinedReason = previous && previous.reason !== reason ? `${previous.reason}; ${reason}` : reason;
        if (combinedReason.length > 500) return showFeeAlert('Combined rebate reasons cannot exceed 500 characters.', true);
        state.rebateMap[invoice.invoice_id] = { amount: fromPaise(amountPaise + (previous ? toPaise(previous.amount) : 0)), reason: combinedReason };
        const payable = invoicePayablePaise(invoice);
        if (toPaise(state.allocMap[invoice.invoice_id]) > payable) {
            state.allocMap[invoice.invoice_id] = fromPaise(payable);
            const inp = document.querySelector(`.cf-alloc-input[data-inv="${invoice.invoice_id}"]`);
            if (inp) inp.value = state.allocMap[invoice.invoice_id];
        }
        if (amountEl) amountEl.value = '';
        if (reasonEl) reasonEl.value = '';
        invalidatePaymentPreview();
        updateExcessAdvanceNotice();
        updateCollectSummaryBar();
        return true;
    }

    function invalidateAdvanceOnlyPreview() {
        state.advOnlyPreview = null;
        state.advOnlyIdemKey = null;
        const b = document.getElementById('cf_adv_only_confirm_btn');
        if (b) b.style.display = 'none';
        const box = document.getElementById('cf_adv_only_preview_box');
        if (box) box.innerHTML = '';
    }

    function resetCollectUiState() {
        state.allocMap = {};
        state.rebateMap = {};
        state.customSelectedInvIds = new Set();
        state.quickSelectMode = 'ALL';
        state.collectCalendarSessionByStu = {};
        state.expandedCalKeys = new Set();
        state.zeroOutstandingLocked = false;
        invalidatePaymentPreview();
        invalidateAdvanceOnlyPreview();
        const totEl = document.getElementById('cf_total_received');
        if (totEl) { totEl.value = ''; totEl.disabled = false; }
        const advChk = document.getElementById('cf_advance_confirm');
        if (advChk) advChk.checked = false;
        const manChk = document.getElementById('cf_manual_verified');
        if (manChk) manChk.checked = false;
        const customBar = document.getElementById('cf_custom_months_bar');
        if (customBar) { customBar.style.display = 'none'; customBar.innerHTML = ''; }
        const zeroPanel = document.getElementById('cf_zero_due_panel');
        if (zeroPanel) { zeroPanel.style.display = 'none'; zeroPanel.innerHTML = ''; }
        const expAdvBox = document.getElementById('cf_explicit_advance_box');
        if (expAdvBox) expAdvBox.style.display = 'none';
    }

    async function selectStudentForCollect(studentId) {
        resetCollectUiState();
        const cachedStu = (state.lastSearchResults.students || []).find((s) => s.id === studentId);
        state.collectMode = 'INDIVIDUAL';
        state.selectedGuardianGroup = null;
        state.selectedStudent = cachedStu || { id: studentId };

        switchFeeSection('collect');
        await loadLiveCollectFinancials(studentId, null);
    }

    async function selectGuardianGroup(guardianId) {
        resetCollectUiState();
        const grp = (state.lastSearchResults.guardian_groups || []).find((g) => g.guardian_id === guardianId);
        state.collectMode = 'FAMILY';
        state.selectedGuardianGroup = grp || { guardian_id: guardianId, full_name: 'Guardian', linked_students: [] };
        state.selectedStudent = (grp && grp.linked_students && grp.linked_students[0])
            ? { id: grp.linked_students[0].student_id, full_name: grp.linked_students[0].full_name, student_code: grp.linked_students[0].student_code, admission_no: grp.linked_students[0].admission_no }
            : null;
        switchFeeSection('collect');
        await loadLiveCollectFinancials(null, guardianId);
    }

    function _getMonthBoundsForIso(isoDateStr) {
        const m = String(isoDateStr || '').match(/^(\d{4})-(\d{2})-/);
        if (!m) return null;
        const yr = parseInt(m[1], 10);
        const mo = parseInt(m[2], 10);
        if (!Number.isFinite(yr) || !Number.isFinite(mo) || mo < 1 || mo > 12) return null;
        const lastDay = new Date(Date.UTC(yr, mo, 0)).getUTCDate();
        const mm = String(mo).padStart(2, '0');
        return { ym: `${yr}-${mm}`, start: `${yr}-${mm}-01`, end: `${yr}-${mm}-${String(lastDay).padStart(2, '0')}` };
    }

    function _getYmBounds(bpCode) {
        const m = String(bpCode || '').trim().match(/^(\d{4})-(\d{2})$/);
        if (!m) return null;
        const yr = parseInt(m[1], 10);
        const mo = parseInt(m[2], 10);
        if (mo < 1 || mo > 12) return null;
        const lastDay = new Date(Date.UTC(yr, mo, 0)).getUTCDate();
        return { start: `${m[1]}-${m[2]}-01`, end: `${m[1]}-${m[2]}-${String(lastDay).padStart(2, '0')}` };
    }

    function _resolveInvoicePeriodMeta(inv, stuCtx) {
        const sessions = (state.master && state.master.academic_sessions) || [];
        const allPeriods = (state.billPeriods && state.billPeriods.length ? state.billPeriods : ((state.master && state.master.billing_periods) || [])).filter((p) => p && p.is_active !== false);
        const bpCode = String(inv.billing_period || '').trim().toUpperCase();
        const bpObj = allPeriods.find((p) => (inv.billing_period_id && String(p.id) === String(inv.billing_period_id)) || (String(p.academic_year_id || '') === String(inv.academic_year_id || '') && String(p.period_code || '').toUpperCase() === bpCode))
            || allPeriods.find((p) => !inv.academic_year_id && String(p.period_code || '').toUpperCase() === bpCode)
            || null;
        const ayObj = sessions.find((x) => (inv.academic_year_id && String(x.id) === String(inv.academic_year_id)) || (inv.academic_year_code && String(x.year_code || '') === String(inv.academic_year_code))) || null;
        const curAy = sessions.find((x) => String(x.status || '').toUpperCase() === 'ACTIVE') || sessions.find((x) => !!x.is_current) || null;
        const effStart = inv.billing_period_start_date || (bpObj && bpObj.start_date) || null;
        const effEnd = inv.billing_period_end_date || (bpObj && bpObj.end_date) || null;
        return { bpObj, ayObj, curAy, effStart, effEnd };
    }

    function _classifyInvoiceBucket(inv, stuCtx, schoolTodayArg) {
        if (!inv) return { bucket: 'UNKNOWN', metadataComplete: false, startDate: null, endDate: null };
        const schoolToday = schoolTodayArg || getSchoolTodayISO();
        const monthInfo = _getMonthBoundsForIso(schoolToday);
        const monthStart = monthInfo ? monthInfo.start : schoolToday;
        const monthEnd = monthInfo ? monthInfo.end : schoolToday;
        const { ayObj, curAy, effStart: bpS, effEnd: bpE } = _resolveInvoicePeriodMeta(inv, stuCtx);
        const ymBounds = (!bpS || !bpE) ? _getYmBounds(inv.billing_period) : null;
        const effStart = bpS || (ymBounds && ymBounds.start) || null;
        const effEnd = bpE || (ymBounds && ymBounds.end) || null;

        // Honor authoritative backend period_bucket when available for the same school-local day
        const srvAsOf = (stuCtx && stuCtx.asOfDate) || null;
        const srvBucket = String(inv.period_bucket || '').toUpperCase();
        if (srvAsOf === schoolToday && (srvBucket === 'PREVIOUS_DUES' || srvBucket === 'CURRENT_MONTH' || srvBucket === 'UPCOMING')) {
            return { bucket: srvBucket, metadataComplete: inv.classification_metadata_complete !== false, startDate: effStart, endDate: effEnd };
        }

        const ayStatus = String((ayObj && ayObj.status) || '').toUpperCase();
        const ayStart = (ayObj && ayObj.start_date) || null;
        const ayEnd = (ayObj && ayObj.end_date) || null;
        const curAyId = (curAy && curAy.id) || (stuCtx && stuCtx.current_enrollment && stuCtx.current_enrollment.academic_year_id) || null;
        const curAyStart = (curAy && curAy.start_date) || null;
        const diffSession = Boolean((curAyId && inv.academic_year_id && String(inv.academic_year_id) !== String(curAyId)) || inv.is_previous_session);
        const isFutureSession = Boolean(ayStatus === 'UPCOMING' || (ayStart && ayStart > monthEnd));
        const isPastSession = Boolean(!isFutureSession && (inv.is_previous_session || ayStatus === 'CLOSED' || (ayEnd && ayEnd < monthStart) || (diffSession && (!curAyStart || !ayStart || ayStart <= curAyStart))));

        if (isFutureSession) {
            const b = (effEnd && effEnd < monthStart) ? 'PREVIOUS_DUES' : 'UPCOMING';
            return { bucket: b, metadataComplete: true, startDate: effStart, endDate: effEnd };
        }
        if (isPastSession) {
            const b = (effStart && effStart > monthEnd) ? 'UPCOMING' : 'PREVIOUS_DUES';
            return { bucket: b, metadataComplete: true, startDate: effStart, endDate: effEnd };
        }
        if (effStart && effEnd) {
            let b = 'CURRENT_MONTH';
            if (effEnd < monthStart) b = 'PREVIOUS_DUES';
            else if (effStart > monthEnd) b = 'UPCOMING';
            return { bucket: b, metadataComplete: true, startDate: effStart, endDate: effEnd };
        }
        return { bucket: 'UNKNOWN', metadataComplete: false, startDate: null, endDate: null };
    }

    function _bucketSortRank(bucket) {
        if (bucket === 'PREVIOUS_DUES') return 0;
        if (bucket === 'CURRENT_MONTH') return 1;
        if (bucket === 'UNKNOWN') return 2;
        if (bucket === 'UPCOMING') return 3;
        return 4;
    }

    function _compareCollectInvoices(a, b, stuMap, schoolTodayIso) {
        const ba = _classifyInvoiceBucket(a, stuMap[a.student_id] || null, schoolTodayIso);
        const bb = _classifyInvoiceBucket(b, stuMap[b.student_id] || null, schoolTodayIso);
        const ra = _bucketSortRank(ba.bucket);
        const rb = _bucketSortRank(bb.bucket);
        if (ra !== rb) return ra - rb;
        if (Boolean(a.is_previous_session) !== Boolean(b.is_previous_session)) return a.is_previous_session ? -1 : 1;
        const psa = String(ba.startDate || a.due_date || '9999-12-31');
        const psb = String(bb.startDate || b.due_date || '9999-12-31');
        if (psa !== psb) return psa < psb ? -1 : 1;
        const da = String(a.due_date || '9999-12-31');
        const db = String(b.due_date || '9999-12-31');
        if (da !== db) return da < db ? -1 : 1;
        const ia = String(a.issue_date || '9999-12-31');
        const ib = String(b.issue_date || '9999-12-31');
        if (ia !== ib) return ia < ib ? -1 : 1;
        return String(a.invoice_no || '').localeCompare(String(b.invoice_no || ''));
    }

    async function loadLiveCollectFinancials(studentId, guardianId) {
        const reqSeq = ++state.collectLoadSeq;
        state.allocMap = {};
        state.rebateMap = {};
        state.customSelectedInvIds = new Set();
        state.quickSelectMode = 'PAYABLE';
        state.allocScopeMode = 'PAYABLE';
        invalidatePaymentPreview();
        invalidateAdvanceOnlyPreview();
        const box = document.getElementById('cf-live-area');
        if (box) box.style.opacity = '0.65';
        try {
            if (guardianId) {
                const [famOutRes, stuFamRes] = await Promise.all([
                    apiJson(`/api/desktop/erp/payments/guardians/${guardianId}/outstanding?limit=100&invoice_limit=100`),
                    state.selectedStudent && state.selectedStudent.id
                        ? apiJson(`/api/desktop/erp/payments/students/${state.selectedStudent.id}/family?limit=100`)
                        : Promise.resolve({ res: { ok: false }, body: {} }),
                ]);
                if (reqSeq !== state.collectLoadSeq) return;
                if (!famOutRes.res.ok || !famOutRes.body.success) {
                    return showFeeAlert((famOutRes.body.error && famOutRes.body.error.message) || 'Could not load family fee balances from server.', true);
                }
                const d = famOutRes.body.data || {};
                const gInfo = d.guardian || state.selectedGuardianGroup || { guardian_id: guardianId };
                state.selectedGuardianGroup = Object.assign({}, state.selectedGuardianGroup || {}, gInfo);
                if (stuFamRes.res.ok && stuFamRes.body.success) {
                    state.familyGroups = (stuFamRes.body.data && stuFamRes.body.data.guardian_groups) || [];
                } else {
                    state.familyGroups = [
                        {
                            guardian: gInfo,
                            family_payment_eligible: !!d.family_payment_eligible,
                            linked_students: (d.students || []).map((s) => ({
                                student_id: s.student_id,
                                student_code: s.student_code,
                                admission_no: s.admission_no,
                                student_name: s.student_name,
                                current_enrollment: s.current_enrollment,
                            })),
                        },
                    ];
                }

                // Fetch live advances, statements & optional enrollments per sibling
                const famStudents = d.students || [];
                const advAndStmt = await Promise.all(
                    famStudents.map((fs) =>
                        Promise.all([
                            apiJson(`/api/desktop/erp/payments/students/${fs.student_id}/advances?limit=20`),
                            apiJson(`/api/desktop/erp/billing/students/${fs.student_id}/statement?all_sessions=true&include_items=true`),
                            _optionalApiJson(`/api/desktop/erp/students/${fs.student_id}/enrollments?limit=100`),
                        ])
                    )
                );
                if (reqSeq !== state.collectLoadSeq) return;

                state.collectStudents = famStudents.map((fs, idx) => {
                    const advEntry = advAndStmt[idx][0];
                    const stmtEntry = advAndStmt[idx][1];
                    const enrEntry = _extractEnrollmentRows(advAndStmt[idx][2]);
                    const advD = (advEntry.res.ok && advEntry.body && advEntry.body.data) || {};
                    const stD = (stmtEntry.res.ok && stmtEntry.body && stmtEntry.body.data) || {};
                    const hasOutSummary = !!(fs.summary && isMoneyPresent(fs.summary.total_outstanding));
                    return {
                        student_id: fs.student_id,
                        student_code: fs.student_code,
                        admission_no: fs.admission_no,
                        admission_date: fs.admission_date || (stD.student && stD.student.admission_date) || null,
                        student_name: fs.student_name,
                        student_status: fs.student_status,
                        current_enrollment: fs.current_enrollment,
                        enrollments: enrEntry.rows,
                        enrollmentsLoaded: enrEntry.loaded,
                        photo_download_url: (state.selectedStudent && state.selectedStudent.id === fs.student_id ? state.selectedStudent.photo_download_url : null),
                        summary: fs.summary || {},
                        statementSummary: stD.summary || {},
                        statementInvoices: stD.invoices || [],
                        statementLoaded: !!(stmtEntry.res.ok && stmtEntry.body && stmtEntry.body.success),
                        financialDataComplete: hasOutSummary,
                        asOfDate: d.as_of_date || null,
                        paginationHasMore: !!(fs.invoice_pagination && fs.invoice_pagination.has_more),
                        availableAdvance: advD.available_advance_balance || (advD.summary && advD.summary.available_amount) || (stD.summary && stD.summary.advance_credit) || '0.00',
                        invoices: fs.invoices || [],
                    };
                });

                state.siblingIdsSelected = new Set(state.collectStudents.map((s) => s.student_id));
                const payerIn = document.getElementById('cf_payer');
                if (payerIn && gInfo.full_name) payerIn.value = gInfo.full_name;
                const advPayerIn = document.getElementById('cf_adv_only_payer');
                if (advPayerIn && gInfo.full_name) advPayerIn.value = gInfo.full_name;
                quickSelectFees('PAYABLE');
                return;
            }

            const sid = studentId || (state.selectedStudent && state.selectedStudent.id);
            if (!sid) return;

            const [outRes, famRes, advRes, stmtRes, enrRes] = await Promise.all([
                apiJson(`/api/desktop/erp/payments/students/${sid}/outstanding?limit=100`),
                apiJson(`/api/desktop/erp/payments/students/${sid}/family?limit=100`),
                apiJson(`/api/desktop/erp/payments/students/${sid}/advances?limit=20`),
                apiJson(`/api/desktop/erp/billing/students/${sid}/statement?all_sessions=true&include_items=true`),
                _optionalApiJson(`/api/desktop/erp/students/${sid}/enrollments?limit=100`),
            ]);
            if (reqSeq !== state.collectLoadSeq) return;

            if (!outRes.res.ok || !outRes.body.success) {
                state.collectStudents = [];
                renderCollectPanel();
                return showFeeAlert((outRes.body.error && outRes.body.error.message) || 'Failed to retrieve student fee balance from backend.', true);
            }

            const outD = outRes.body.data || {};
            const famD = (famRes.res.ok && famRes.body.data) || {};
            const advD = (advRes.res.ok && advRes.body.data) || {};
            const stmtD = (stmtRes.res.ok && stmtRes.body.data) || {};
            const enrInfo = _extractEnrollmentRows(enrRes);
            const hasOutSummary = !!(outD.summary && isMoneyPresent(outD.summary.total_outstanding));

            const stuMeta = Object.assign({}, state.selectedStudent || {}, outD.student || {}, stmtD.student || {});
            state.selectedStudent = stuMeta;
            state.familyGroups = famD.guardian_groups || [];
            const availAdv = advD.available_advance_balance || (advD.summary && advD.summary.available_amount) || (stmtD.summary && stmtD.summary.advance_credit) || '0.00';

            state.collectStudents = [
                {
                    student_id: stuMeta.student_id || sid,
                    student_code: stuMeta.student_code,
                    admission_no: stuMeta.admission_no,
                    admission_date: stuMeta.admission_date || null,
                    student_name: stuMeta.student_name || stuMeta.full_name,
                    student_status: stuMeta.student_status || stuMeta.status || 'ACTIVE',
                    current_enrollment: stuMeta.current_enrollment || (stuMeta.class_name ? {
                        academic_year_id: stuMeta.academic_year_id,
                        academic_year_code: stuMeta.academic_year_code,
                        class_name: stuMeta.class_name,
                        section_name: stuMeta.section_name,
                        roll_no: stuMeta.roll_no,
                    } : null),
                    enrollments: enrInfo.rows,
                    enrollmentsLoaded: enrInfo.loaded,
                    photo_download_url: stuMeta.photo_download_url || null,
                    summary: outD.summary || {},
                    statementSummary: stmtD.summary || {},
                    statementInvoices: stmtD.invoices || [],
                    statementLoaded: !!(stmtRes.res.ok && stmtRes.body.success),
                    financialDataComplete: hasOutSummary,
                    asOfDate: outD.as_of_date || null,
                    paginationHasMore: !!(outD.pagination && outD.pagination.has_more),
                    availableAdvance: availAdv,
                    invoices: outD.invoices || [],
                },
            ];
            state.siblingIdsSelected = new Set([sid]);

            const primGrp = state.familyGroups[0];
            const payerNameDef = (primGrp && primGrp.guardian && primGrp.guardian.full_name) || stuMeta.student_name || stuMeta.full_name || '';
            const payerIn = document.getElementById('cf_payer');
            if (payerIn) payerIn.value = payerNameDef;
            const advPayerIn = document.getElementById('cf_adv_only_payer');
            if (advPayerIn) advPayerIn.value = payerNameDef;

            quickSelectFees('PAYABLE');
        } finally {
            if (box && reqSeq === state.collectLoadSeq) box.style.opacity = '1';
        }
    }

    async function switchCollectScope(mode) {
        invalidatePaymentPreview();
        state.collectMode = mode;
        if (mode === 'FAMILY') {
            const eligGrp =
                state.selectedGuardianGroup ||
                state.familyGroups.find((g) => g.family_payment_eligible) ||
                state.familyGroups[0];
            if (!eligGrp || !eligGrp.guardian) {
                showFeeAlert('No verified guardian family group found for this student.', true);
                state.collectMode = 'INDIVIDUAL';
                return renderCollectPanel();
            }
            const gid = eligGrp.guardian.guardian_id || eligGrp.guardian_id;
            await loadLiveCollectFinancials(null, gid);
        } else if (state.selectedStudent && state.selectedStudent.id) {
            await loadLiveCollectFinancials(state.selectedStudent.id || state.selectedStudent.student_id, null);
        }
    }

    function toggleSiblingCheck(sid, checked) {
        invalidatePaymentPreview();
        if (checked) state.siblingIdsSelected.add(sid);
        else state.siblingIdsSelected.delete(sid);
        // Zero out unchecked sibling allocations
        if (!checked) {
            const stu = state.collectStudents.find((s) => s.student_id === sid);
            if (stu) {
                (stu.invoices || []).forEach((inv) => {
                    delete state.allocMap[inv.invoice_id];
                    if (state.customSelectedInvIds) state.customSelectedInvIds.delete(inv.invoice_id);
                });
            }
        }
        renderCollectPanel();
        recalcSelectedTotal();
    }

    function _computeCollectBreakdown(activeStudents, schoolTodayIso) {
        let sumPrevDues = 0, sumCurrMonth = 0, sumUpcoming = 0, sumTotalPayable = 0;
        let classificationComplete = activeStudents.length > 0;
        const perStudent = {};

        activeStudents.forEach((s) => {
            const su = s.summary || {};
            const hasBackendCls = Boolean(
                isMoneyPresent(su.total_payable_outstanding) &&
                isMoneyPresent(su.previous_dues_outstanding) &&
                isMoneyPresent(su.current_month_outstanding) &&
                isMoneyPresent(su.upcoming_outstanding) &&
                (!s.asOfDate || s.asOfDate === schoolTodayIso)
            );
            if (hasBackendCls) {
                const pP = toPaise(su.previous_dues_outstanding);
                const cP = toPaise(su.current_month_outstanding);
                const tpP = toPaise(su.total_payable_outstanding);
                const uP = toPaise(su.upcoming_outstanding);
                const stuComplete = (s.financialDataComplete !== false) && (su.classification_complete !== false);
                if (!stuComplete) classificationComplete = false;
                sumPrevDues += pP;
                sumCurrMonth += cP;
                sumTotalPayable += tpP;
                sumUpcoming += uP;
                perStudent[s.student_id] = { prevDuesP: pP, currMonthP: cP, totalPayableP: tpP, upcomingP: uP, complete: stuComplete };
                return;
            }

            let pP = 0, cP = 0, uP = 0, unkCnt = 0;
            const seenInvIds = new Set();
            (s.invoices || []).forEach((inv) => {
                if (!inv || seenInvIds.has(inv.invoice_id)) return;
                seenInvIds.add(inv.invoice_id);
                const remP = toPaise(inv.remaining_amount);
                if (remP <= 0) return;
                const info = _classifyInvoiceBucket(inv, s, schoolTodayIso);
                if (info.bucket === 'PREVIOUS_DUES') pP += remP;
                else if (info.bucket === 'CURRENT_MONTH') cP += remP;
                else if (info.bucket === 'UPCOMING') uP += remP;
                else unkCnt += 1;
            });
            const stuComplete = (s.financialDataComplete !== false) && !s.paginationHasMore && unkCnt === 0;
            if (!stuComplete) classificationComplete = false;
            const tpP = pP + cP;
            sumPrevDues += pP;
            sumCurrMonth += cP;
            sumTotalPayable += tpP;
            sumUpcoming += uP;
            perStudent[s.student_id] = { prevDuesP: pP, currMonthP: cP, totalPayableP: tpP, upcomingP: uP, complete: stuComplete };
        });

        return {
            sumPrevDues,
            sumCurrMonth,
            sumTotalPayable,
            sumUpcoming,
            classificationComplete,
            perStudent,
        };
    }

    function renderCollectPanel() {
        const panel = document.getElementById('cf-selected-card');
        if (!panel) return;
        if (!state.collectStudents.length) {
            panel.style.display = 'none';
            return;
        }
        panel.style.display = 'block';

        const primary = state.collectStudents[0];
        const enr = primary.current_enrollment || {};
        const stuMeta = state.selectedStudent || primary;
        const canPhoto = !!cfg().payCaps.files_read;

        // Photo handling: never fetch restricted private file without files:read permission
        const photoEl = document.getElementById('cf_stu_photo');
        const photoFallbackEl = document.getElementById('cf_stu_photo_fallback');
        if (photoEl && photoFallbackEl) {
            const rawUrl = stuMeta.photo_download_url || primary.photo_download_url || (stuMeta.photo_file_id ? `/api/desktop/erp/files/${stuMeta.photo_file_id}/download` : null);
            const proxyUrl = rawUrl ? rawUrl.replace('/api/erp/files/', '/api/desktop/erp/files/') : null;
            if (canPhoto && proxyUrl) {
                photoEl.src = proxyUrl;
                photoEl.style.display = 'block';
                photoFallbackEl.style.display = 'none';
            } else {
                photoEl.removeAttribute('src');
                photoEl.style.display = 'none';
                photoFallbackEl.style.display = 'flex';
                photoFallbackEl.textContent = canPhoto ? 'No Photo' : 'Restricted';
            }
        }

        // Guardian & siblings summary
        const primGroup = state.familyGroups.find((g) => g.family_payment_eligible) || state.familyGroups[0];
        const primGuardian = (primGroup && primGroup.guardian) || state.selectedGuardianGroup || {};
        const cachedLinks = [];
        if (window.ErpCentralCache && state.lastSearchResults.students) {
            const cStu = state.lastSearchResults.students.find((x) => x.id === primary.student_id);
            if (cStu && cStu.guardians) cachedLinks.push(...cStu.guardians);
        }
        const gMobile = primGuardian.mobile || (cachedLinks[0] && cachedLinks[0].guardian_mobile) || '—';
        const siblingsAll = [];
        state.familyGroups.forEach((grp) => {
            (grp.linked_students || []).forEach((ls) => {
                if (!siblingsAll.some((x) => x.student_id === ls.student_id)) siblingsAll.push(ls);
            });
        });

        const hdrInfo = document.getElementById('cf_stu_summary');
        if (hdrInfo) {
            const sibNames = siblingsAll.filter((s) => s.student_id !== primary.student_id).map((s) => `${s.student_name || s.full_name} (${s.admission_no || s.student_code})`);
            hdrInfo.innerHTML = `
                <div style="display:flex; justify-content:space-between; flex-wrap:wrap; gap:0.5rem; align-items:start;">
                    <div>
                        <strong style="font-size:1.05rem; color:#0f172a;">${esc(primary.student_name)}</strong>
                        <span class="badge" style="margin-left:0.4rem;">${esc(primary.student_status || 'ACTIVE')}</span>
                        <div style="font-size:0.82rem; color:#475569; margin-top:0.2rem;">
                            Student ID: <strong>${esc(primary.student_code)}</strong> · Admission No: <strong>${esc(primary.admission_no || '—')}</strong>
                            · Class: <strong>${esc(enr.class_name || '—')} ${esc(enr.section_name || '')}</strong>
                            ${enr.roll_no ? `· Roll: <strong>${esc(enr.roll_no)}</strong>` : ''}
                            ${enr.academic_year_code ? `· Session: <strong>${esc(enr.academic_year_code)}</strong>` : ''}
                        </div>
                        <div style="font-size:0.82rem; color:#334155; margin-top:0.2rem;">
                            Guardian: <strong>${esc(primGuardian.full_name || (cachedLinks[0] && cachedLinks[0].guardian_name) || '—')}</strong> (${esc(gMobile)})
                            ${sibNames.length ? ` · Linked Siblings: <strong>${esc(sibNames.join(', '))}</strong>` : ''}
                        </div>
                    </div>
                    <div style="display:flex; gap:0.4rem; align-items:center; flex-wrap:wrap;">
                        <button type="button" class="btn ${state.collectMode === 'INDIVIDUAL' ? 'btn-primary' : 'btn-secondary'}" style="font-size:0.78rem; padding:0.32rem 0.65rem;" onclick="FeeUI.switchCollectScope('INDIVIDUAL')">Individual Fee</button>
                        ${siblingsAll.length >= 2 || state.collectMode === 'FAMILY' ? `<button type="button" class="btn ${state.collectMode === 'FAMILY' ? 'btn-primary' : 'btn-secondary'}" style="font-size:0.78rem; padding:0.32rem 0.65rem;" onclick="FeeUI.switchCollectScope('FAMILY')">Family / Siblings (${siblingsAll.length})</button>` : ''}
                        ${cfg().billCaps.supplementary_charges && !cfg().graceReadOnly ? `<button type="button" id="cf_add_supp_btn" class="btn btn-secondary" style="font-size:0.78rem; padding:0.32rem 0.65rem; border-color:#2563eb; color:#1d4ed8;" onclick="FeeUI.openAddSupplementaryCharge()">+ Add Additional Charge</button>` : ''}
                    </div>
                </div>`;
        }

        // Guardian group selector & sibling checkboxes for Family Mode
        const famCtrl = document.getElementById('cf_family_controls');
        if (famCtrl) {
            if (state.collectMode === 'FAMILY') {
                famCtrl.style.display = 'block';
                const grpOpts = state.familyGroups
                    .map((g) => `<option value="${esc(g.guardian.guardian_id)}" ${state.selectedGuardianGroup && state.selectedGuardianGroup.guardian_id === g.guardian.guardian_id ? 'selected' : ''}>${esc(g.guardian.full_name)} (${esc(g.linked_students.length)} linked)</option>`)
                    .join('');
                const checksHtml = state.collectStudents
                    .map((s) => {
                        const checked = state.siblingIdsSelected.has(s.student_id) ? 'checked' : '';
                        return `<label style="display:inline-flex; align-items:center; gap:0.35rem; padding:0.3rem 0.6rem; border:1px solid #cbd5e1; border-radius:6px; background:#fff; font-size:0.82rem;">
                            <input type="checkbox" ${checked} onchange="FeeUI.toggleSiblingCheck('${esc(s.student_id)}', this.checked)">
                            <strong>${esc(s.student_name)}</strong> (${esc(s.admission_no || s.student_code)}) · Due ${formatINR(s.summary.total_outstanding || '0.00')}
                        </label>`;
                    })
                    .join('');
                famCtrl.innerHTML = `
                    <div style="display:flex; gap:0.75rem; flex-wrap:wrap; align-items:center; margin-bottom:0.5rem;">
                        ${grpOpts ? `<label style="font-size:0.8rem; font-weight:600;">Paying Guardian: <select id="cf_fam_gid_sel" onchange="FeeUI.loadFamilyByGuardianId(this.value)" style="padding:0.3rem; border:1px solid #cbd5e1; border-radius:4px;">${grpOpts}</select></label>` : ''}
                        <span style="font-size:0.78rem; color:#475569;">Select siblings to include in this payment (each retains independent balance):</span>
                    </div>
                    <div style="display:flex; gap:0.5rem; flex-wrap:wrap;">${checksHtml}</div>`;
            } else {
                famCtrl.style.display = 'none';
                famCtrl.innerHTML = '';
            }
        }

        // Compute Selected-Session and Classified Period metrics per active checked student
        const activeStudents = state.collectStudents.filter((s) => state.siblingIdsSelected.has(s.student_id));
        let sumBilled = 0, sumPaid = 0, sumAdvAdjusted = 0, sumTotalSettled = 0, sumSessionOut = 0, sumOut = 0, sumAdv = 0;
        let sessionFinComplete = activeStudents.length > 0;
        const schoolTodayIso = getSchoolTodayISO();
        const currYM = schoolTodayIso.slice(0, 7);
        const calByStudentId = {};
        const selectedSessionLabels = [];

        activeStudents.forEach((s) => {
            const cal = _buildStudentCalendarSlots(s, schoolTodayIso);
            calByStudentId[s.student_id] = cal;
            if (cal.ayLabel && !selectedSessionLabels.includes(cal.ayLabel)) selectedSessionLabels.push(cal.ayLabel);
            const st = s.statementSummary || {};
            const su = s.summary || {};

            if (!cal.sessionFinancialsAvailable) {
                sessionFinComplete = false;
            } else {
                sumBilled += cal.sessionBilledP;
                sumPaid += cal.sessionPaidP;
                sumAdvAdjusted += cal.sessionAdvAdjP;
                sumTotalSettled += cal.sessionSettledP;
                sumSessionOut += cal.sessionOutP;
            }
            sumOut += toPaise(su.total_outstanding || st.total_outstanding || 0);
            sumAdv += toPaise(s.availableAdvance || st.advance_credit || 0);
        });

        const brk = _computeCollectBreakdown(activeStudents, schoolTodayIso);
        state.collectClassificationComplete = brk.classificationComplete;
        const stuMap = {};
        activeStudents.forEach((s) => { stuMap[s.student_id] = s; });

        const kpiEl = document.getElementById('cf_dues_kpis');
        if (kpiEl) {
            const sessHdr = selectedSessionLabels.length === 1 ? selectedSessionLabels[0] : (selectedSessionLabels.length > 1 ? selectedSessionLabels.join(', ') : 'Selected Session');
            const fmtSess = (paise) => (sessionFinComplete ? formatINR(fromPaise(paise)) : '<span style="color:#991b1b;">Unavailable</span>');
            const fmtCls = (paise) => (brk.classificationComplete ? formatINR(fromPaise(paise)) : '<span style="color:#991b1b;">Unavailable</span>');
            kpiEl.innerHTML = `
                <div style="grid-column:1 / -1; display:flex; justify-content:space-between; align-items:center; padding:0.2rem 0 0.1rem; border-bottom:1px solid #e2e8f0;">
                    <strong style="font-size:0.78rem; color:#1e3a8a;">Overall Account &amp; Upcoming Breakdown</strong>
                    ${!brk.classificationComplete ? '<span style="font-size:0.74rem; color:#991b1b;">Period metadata incomplete or paginated — auto-allocation paused</span>' : `<span style="font-size:0.74rem; color:#64748b;">As of ${esc(currYM)} (School Local)</span>`}
                </div>
                <div class="cf-kpi"><small>Previous Dues</small><strong>${fmtCls(brk.sumPrevDues)}</strong></div>
                <div class="cf-kpi"><small>Current Month Fee (${esc(currYM)})</small><strong>${fmtCls(brk.sumCurrMonth)}</strong></div>
                <div class="cf-kpi" style="border-color:#93c5fd; background:#eff6ff;"><small>Total Payable</small><strong style="color:#1e3a8a;">${fmtCls(brk.sumTotalPayable)}</strong></div>
                <div class="cf-kpi" style="border-color:#c7d2fe; background:#eef2ff;"><small>Upcoming Fees</small><strong style="color:#3730a3;">${fmtCls(brk.sumUpcoming)}</strong></div>
                <div class="cf-kpi" style="border-color:#fca5a5; background:#fef2f2;"><small>Total Outstanding</small><strong style="color:#b91c1c;">${formatINR(fromPaise(sumOut))}</strong></div>
                <div class="cf-kpi" style="border-color:#86efac; background:#f0fdf4;"><small>Available Advance</small><strong style="color:#166534;">${formatINR(fromPaise(sumAdv))}</strong></div>
                <div style="grid-column:1 / -1; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.4rem; padding:0.25rem 0 0.1rem; border-bottom:1px solid #e2e8f0; margin-top:0.2rem;">
                    <strong style="font-size:0.76rem; color:#475569;">Selected Session (${esc(sessHdr)}) Summary</strong>
                    <span style="font-size:0.72rem; color:#64748b;">Switch session tabs in the Fee Calendar below to inspect another session</span>
                </div>
                <div class="cf-kpi"><small>Session Billed</small><strong>${fmtSess(sumBilled)}</strong></div>
                <div class="cf-kpi"><small>Cash/Online Paid</small><strong>${fmtSess(sumPaid)}</strong></div>
                <div class="cf-kpi"><small>Advance Adjusted</small><strong>${fmtSess(sumAdvAdjusted)}</strong></div>
                <div class="cf-kpi"><small>Total Settled</small><strong>${fmtSess(sumTotalSettled)}</strong></div>
                <div class="cf-kpi"><small>Session Outstanding</small><strong>${fmtSess(sumSessionOut)}</strong></div>
            `;
        }
        renderCollectFeeCalendar(activeStudents, calByStudentId);
        updateCollectSummaryBar();

        // Render invoice table (Previous Dues -> Current Month -> Upcoming, oldest due first inside each)
        const invBox = document.getElementById('cf_invoices_box');
        if (invBox) {
            const flatRows = [];
            activeStudents.forEach((s) => {
                (s.invoices || []).forEach((inv) => flatRows.push({ stu: s, inv }));
            });
            flatRows.sort((x, y) => _compareCollectInvoices(x.inv, y.inv, stuMap, schoolTodayIso));

            const rowsHtml = flatRows.map(({ stu: s, inv }) => {
                const invId = inv.invoice_id;
                const allocVal = state.allocMap[invId] !== undefined ? state.allocMap[invId] : '0.00';
                const headSummary = Array.isArray(inv.items) && inv.items.length
                    ? inv.items.map((it) => `${displayFeeName(it.fee_head_name || it.fee_head_code)}: ${formatINR(it.net_amount)}`).join(', ')
                    : 'Fee Bill';
                const settledStr = resolveSettledAmount(inv.paid_amount, inv.adjusted_amount, inv.total_settled_amount);
                const clsInfo = _classifyInvoiceBucket(inv, s, schoolTodayIso);
                const isUpcomingInv = clsInfo.bucket === 'UPCOMING';
                const statusBadge = (inv.is_overdue && !isUpcomingInv)
                    ? '<span class="badge" style="background:#fee2e2; color:#991b1b;">Overdue</span>'
                    : (inv.status === 'PARTIAL' || inv.status === 'PARTIALLY_PAID'
                        ? '<span class="badge" style="background:#fef9c3; color:#854d0e;">Partial</span>'
                        : (inv.status === 'PAID'
                            ? '<span class="badge" style="background:#dcfce7; color:#166534;">Paid</span>'
                            : '<span class="badge" style="background:#e0f2fe; color:#0369a1;">Unpaid</span>'));
                const horizonBadge = isUpcomingInv
                    ? ' <span class="badge" style="background:#e0e7ff; color:#3730a3;">Upcoming</span>'
                    : (clsInfo.bucket === 'CURRENT_MONTH'
                        ? ' <span class="badge" style="background:#f1f5f9; color:#334155;">Current Month</span>'
                        : (clsInfo.bucket === 'PREVIOUS_DUES'
                            ? ' <span class="badge" style="background:#fef3c7; color:#92400e;">Previous Due</span>'
                            : ' <span class="badge" style="background:#fee2e2; color:#991b1b;">Period Unknown</span>'));
                return `
                    <tr style="${isUpcomingInv ? 'background:#f8fafc;' : ''}">
                        <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">
                            <input type="checkbox" class="cf-inv-chk" data-inv="${esc(invId)}" ${toPaise(allocVal) > 0 ? 'checked' : ''} onchange="FeeUI.toggleInvoiceAlloc('${esc(invId)}', '${esc(inv.remaining_amount)}', this.checked)">
                        </td>
                        <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;"><strong>${esc(s.student_name)}</strong><br><small style="color:#64748b;">${esc(s.admission_no || s.student_code)}</small></td>
                        <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${esc(inv.academic_year_code || '—')} ${inv.is_previous_session ? '<span class="badge" style="background:#fef3c7; color:#92400e;">Prev Session</span>' : ''}<br><small style="color:#475569;">${esc(inv.billing_period || '—')} · ${esc(inv.invoice_no)}</small></td>
                        <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0; max-width:200px; font-size:0.78rem;">${esc(headSummary)}</td>
                        <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${esc(inv.due_date || '—')}</td>
                        <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${fmtAuthINR(inv.total_amount)}</td>
                        <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${fmtAuthINR(inv.paid_amount)}</td>
                        <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${fmtAuthINR(inv.adjusted_amount)}</td>
                        <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${fmtAuthINR(settledStr)}</td>
                        <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;"><strong>${fmtAuthINR(inv.remaining_amount)}</strong></td>
                        <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${statusBadge}${horizonBadge}</td>
                        <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">
                            <input type="text" class="cf-alloc-input" data-inv="${esc(invId)}" data-stu="${esc(s.student_id)}" data-max="${esc(inv.remaining_amount)}" value="${esc(allocVal)}" inputmode="decimal" oninput="FeeUI.onAllocInputChange('${esc(invId)}', this.value)" style="width:95px; padding:0.32rem; border:1px solid #cbd5e1; border-radius:4px;">
                        </td>
                    </tr>`;
            });

            if (!invBox.innerHTML || rowsHtml.length) {
                /* handled below */
            }
            const hasIncompleteBalance = activeStudents.some((s) => s.financialDataComplete === false);
            const hasAnyBills = activeStudents.some((s) => (s.statementInvoices || []).some((i) => String(i.status || '').toUpperCase() !== 'VOID'));
            invBox.innerHTML = rowsHtml.length
                ? `<table class="custom-table" style="width:100%; border-collapse:collapse;">
                    <thead><tr style="background:#f8fafc; text-align:left;">
                        <th style="padding:0.45rem;">Pick</th><th style="padding:0.45rem;">Student</th><th style="padding:0.45rem;">Session / Period</th><th style="padding:0.45rem;">Fee Heads</th><th style="padding:0.45rem;">Due Date</th><th style="padding:0.45rem;">Total Bill</th><th style="padding:0.45rem;">Cash/Online Paid</th><th style="padding:0.45rem;">Adv Adjusted</th><th style="padding:0.45rem;">Total Settled</th><th style="padding:0.45rem;">Outstanding</th><th style="padding:0.45rem;">Status</th><th style="padding:0.45rem;">Pay Now</th>
                    </tr></thead>
                    <tbody>${rowsHtml.join('')}</tbody>
                   </table>`
                : (hasIncompleteBalance
                    ? `<div style="padding:0.85rem; background:#fef2f2; border:1px solid #fecaca; border-radius:6px; color:#991b1b; font-size:0.85rem;">
                        <strong>Balance Verification Incomplete:</strong> Unable to verify outstanding bills from server response. Retry before collecting fees.
                       </div>`
                    : (hasAnyBills
                        ? `<div style="padding:0.85rem; background:#f0fdf4; border:1px solid #86efac; border-radius:6px; color:#166534; font-size:0.85rem;">
                            <strong>Zero Unpaid Bills (All Fees Paid):</strong> All generated fee bills for the selected student(s) are settled cleanly.
                           </div>`
                        : `<div style="padding:0.85rem; background:#f8fafc; border:1px dashed #cbd5e1; border-radius:6px; color:#475569; font-size:0.85rem;">
                            <strong>Not Yet Billed:</strong> No fee bills have been generated for the selected student(s) yet. Generate bills in Fee Setup first, or record a separate Advance Fee deposit if requested.
                           </div>`));
        }

        // Populate Advance recipient dropdowns (both excess-advance and standalone zero-due advance)
        const stuOptsHtml =
            '<option value="">-- Choose Student for Advance --</option>' +
            activeStudents
                .map((s) => `<option value="${esc(s.student_id)}" ${activeStudents.length === 1 ? 'selected' : ''}>${esc(s.student_name)} (${esc(s.admission_no || s.student_code)})</option>`)
                .join('');
        ['cf_advance_student', 'cf_adv_only_student'].forEach((id) => {
            const sel = document.getElementById(id);
            if (sel) {
                sel.innerHTML = stuOptsHtml;
                if (activeStudents.length === 1) sel.value = activeStudents[0].student_id;
            }
        });

        applyZeroOutstandingUiState(activeStudents, sumBilled, sumTotalSettled, sumOut, sumAdv, brk.sumTotalPayable, brk.sumUpcoming, brk.classificationComplete);
        renderCustomMonthsBar(activeStudents);
        updateExcessAdvanceNotice();
    }

    function toggleInvoiceAlloc(invId, remAmt, checked) {
        if (state.zeroOutstandingLocked) return;
        invalidatePaymentPreview();
        state.allocScopeMode = 'CUSTOM';
        if (!state.customSelectedInvIds) state.customSelectedInvIds = new Set();
        if (checked) state.customSelectedInvIds.add(invId);
        else state.customSelectedInvIds.delete(invId);
        const rebatePaise = toPaise(((state.rebateMap || {})[invId] || {}).amount || 0);
        state.allocMap[invId] = checked ? fromPaise(Math.max(0, toPaise(remAmt) - rebatePaise)) : '0.00';
        const inp = document.querySelector(`.cf-alloc-input[data-inv="${invId}"]`);
        if (inp) inp.value = state.allocMap[invId];
        recalcSelectedTotal();
        renderCustomMonthsBar();
    }

    function onAllocInputChange(invId, val) {
        if (state.zeroOutstandingLocked) return;
        invalidatePaymentPreview();
        state.allocScopeMode = 'CUSTOM';
        const normVal = String(val || '0.00').trim();
        state.allocMap[invId] = normVal;
        if (!state.customSelectedInvIds) state.customSelectedInvIds = new Set();
        if (toPaise(normVal) > 0) state.customSelectedInvIds.add(invId);
        else state.customSelectedInvIds.delete(invId);
        const chk = document.querySelector(`.cf-inv-chk[data-inv="${invId}"]`);
        if (chk) chk.checked = toPaise(normVal) > 0;
        updateExcessAdvanceNotice();
        updateCollectSummaryBar();
        renderCustomMonthsBar();
    }

    function recalcSelectedTotal() {
        let tot = 0;
        const activeStudents = state.collectStudents.filter((s) => state.siblingIdsSelected.has(s.student_id));
        activeStudents.forEach((s) => {
            (s.invoices || []).forEach((inv) => {
                tot += Math.max(0, toPaise(state.allocMap[inv.invoice_id] || 0));
            });
        });
        const amtEl = document.getElementById('cf_total_received');
        if (amtEl) amtEl.value = fromPaise(tot);
        updateExcessAdvanceNotice();
        updateCollectSummaryBar();
    }

    function toggleCustomMonthCheck(invId, remAmt, checked) {
        if (state.zeroOutstandingLocked) return;
        state.quickSelectMode = 'CUSTOM';
        toggleInvoiceAlloc(invId, remAmt, checked);
        const chk = document.querySelector(`.cf-inv-chk[data-inv="${invId}"]`);
        if (chk) chk.checked = !!checked;
        renderCollectFeeCalendar(state.collectStudents.filter((s) => state.siblingIdsSelected.has(s.student_id)));
    }

    function renderCustomMonthsBar(activeStudentsArg) {
        const bar = document.getElementById('cf_custom_months_bar');
        if (!bar) return;
        if (state.quickSelectMode !== 'CUSTOM' || state.zeroOutstandingLocked) {
            bar.style.display = 'none';
            bar.innerHTML = '';
            return;
        }
        const activeStudents = activeStudentsArg || (state.collectStudents || []).filter((s) => state.siblingIdsSelected.has(s.student_id));
        if (!activeStudents.length) {
            bar.style.display = 'none';
            return;
        }

        const schoolTodayIso = getSchoolTodayISO();
        const blocks = activeStudents.map((s) => {
            const slots = _buildStudentCalendarSlots(s, schoolTodayIso).slots;
            const payableOrInfo = slots.map((slot) => {
                const slotKey = `${s.student_id}_${slot.period_code}`;
                const detailId = `cf_cmonth_detail_${slotKey.replace(/[^A-Za-z0-9_-]/g, '_')}`;
                const isOpen = !!(state.expandedCalKeys && state.expandedCalKeys.has(detailId));
                if (slot.status === 'UNPAID' || slot.status === 'PARTIAL') {
                    const firstInv = slot.invoices[0];
                    const allChecked = slot.invoices.every((inv) => toPaise(state.allocMap[inv.invoice_id]) > 0);
                    const totalRem = fromPaise(slot.remPaise);
                    const multiHandler = slot.invoices.length === 1
                        ? `FeeUI.toggleCustomMonthCheck('${esc(firstInv.invoice_id)}', '${esc(firstInv.remaining_amount)}', this.checked)`
                        : `FeeUI.toggleCustomPeriodMultiInvoices('${esc(s.student_id)}', '${esc(slot.period_code)}', this.checked)`;
                    const upcTag = slot.isUpcoming ? ' <span class="badge" style="font-size:0.65rem; background:#e0e7ff; color:#3730a3;">Upcoming</span>' : '';
                    return `<div style="border:${allChecked ? '2px solid #2563eb' : (slot.isUpcoming ? '1px solid #a5b4fc' : '1px solid #cbd5e1')}; background:${slot.isUpcoming ? '#eef2ff' : '#fff'}; border-radius:6px; padding:0.4rem 0.55rem; min-width:210px; flex:1 1 215px;">
                        <div style="display:flex; justify-content:space-between; align-items:center; gap:0.4rem;">
                            <label style="display:flex; align-items:center; gap:0.35rem; cursor:pointer; font-size:0.8rem; font-weight:600; color:#0f172a;">
                                <input type="checkbox" class="cf-custom-month-chk" data-period="${esc(slot.period_code)}" ${allChecked ? 'checked' : ''} onchange="${multiHandler}">
                                <span>${esc(slot.name)} (${esc(slot.period_code)})</span>
                            </label>
                            <span><span class="badge" style="font-size:0.68rem;">${esc(slot.status)}</span>${upcTag}</span>
                        </div>
                        <div style="display:flex; justify-content:space-between; align-items:center; margin-top:0.25rem; font-size:0.75rem;">
                            <span>Due: <strong>INR ${esc(totalRem)}</strong></span>
                            <button type="button" class="btn btn-secondary" style="font-size:0.68rem; padding:0.12rem 0.4rem;" onclick="FeeUI.toggleCalendarPeriodDetail('${esc(detailId)}', '${esc(detailId)}', event)">${isOpen ? 'Hide' : 'Fee Heads'}</button>
                        </div>
                        <div id="${esc(detailId)}" style="display:${isOpen ? 'block' : 'none'}; margin-top:0.3rem; padding-top:0.25rem; border-top:1px dashed #e2e8f0; font-size:0.72rem;">${slot.headsSummaryHtml}</div>
                    </div>`;
                }
                const infoReason = slot.status === 'PAID'
                    ? 'Paid (INR 0.00 due)'
                    : (slot.status === 'NOT APPLICABLE' ? 'Before admission' : (slot.isConfiguredPeriod ? 'Not yet billed' : 'Period not configured'));
                return `<div style="border:1px dashed #cbd5e1; background:#f1f5f9; color:#64748b; border-radius:6px; padding:0.4rem 0.55rem; min-width:210px; flex:1 1 215px;">
                    <div style="display:flex; justify-content:space-between; align-items:center; gap:0.4rem;">
                        <label style="display:flex; align-items:center; gap:0.35rem; font-size:0.78rem; color:#64748b;">
                            <input type="checkbox" class="cf-custom-month-chk" data-period="${esc(slot.period_code)}" disabled>
                            <span>${esc(slot.name)} (${esc(slot.period_code)})</span>
                        </label>
                        <span class="badge" style="font-size:0.66rem; background:#e2e8f0; color:#475569;">${esc(slot.status)}</span>
                    </div>
                    <div style="display:flex; justify-content:space-between; align-items:center; margin-top:0.25rem; font-size:0.72rem;">
                        <span>${esc(infoReason)}</span>
                        ${slot.invoices.length ? `<button type="button" class="btn btn-secondary" style="font-size:0.68rem; padding:0.12rem 0.4rem;" onclick="FeeUI.toggleCalendarPeriodDetail('${esc(detailId)}', '${esc(detailId)}', event)">${isOpen ? 'Hide' : 'Fee Heads'}</button>` : ''}
                    </div>
                    ${slot.invoices.length ? `<div id="${esc(detailId)}" style="display:${isOpen ? 'block' : 'none'}; margin-top:0.3rem; padding-top:0.25rem; border-top:1px dashed #cbd5e1; font-size:0.72rem;">${slot.headsSummaryHtml}</div>` : ''}
                </div>`;
            }).join('');

            return `<div style="margin-bottom:0.45rem;">
                <div style="font-size:0.8rem; font-weight:700; color:#1e3a8a; margin-bottom:0.35rem;">Select Months / Periods to Pay — ${esc(s.student_name)} <small style="font-weight:400; color:#64748b;">(Only UNPAID / PARTIAL periods can be selected; Paid and Not Yet Billed remain informational)</small></div>
                <div style="display:flex; gap:0.45rem; flex-wrap:wrap;">${payableOrInfo}</div>
            </div>`;
        });

        bar.style.display = 'block';
        bar.innerHTML = blocks.join('');
    }

    function toggleCustomPeriodMultiInvoices(stuId, periodCode, checked) {
        const s = (state.collectStudents || []).find((x) => x.student_id === stuId);
        if (!s) return;
        invalidatePaymentPreview();
        state.quickSelectMode = 'CUSTOM';
        state.allocScopeMode = 'CUSTOM';
        if (!state.customSelectedInvIds) state.customSelectedInvIds = new Set();
        (s.invoices || []).forEach((inv) => {
            if (String(inv.billing_period || '').toUpperCase() === String(periodCode || '').toUpperCase() && toPaise(inv.remaining_amount) > 0) {
                state.allocMap[inv.invoice_id] = checked ? fromPaise(invoicePayablePaise(inv)) : '0.00';
                if (checked) state.customSelectedInvIds.add(inv.invoice_id);
                else state.customSelectedInvIds.delete(inv.invoice_id);
            }
        });
        renderCollectPanel();
        recalcSelectedTotal();
    }

    function quickSelectFees(preset) {
        invalidatePaymentPreview();
        if (preset === 'AUTO_OLDEST') {
            return autoAllocateFromAmount(false);
        }
        const mode = preset || 'PAYABLE';
        state.quickSelectMode = mode;
        state.allocScopeMode = mode;
        const schoolTodayIso = getSchoolTodayISO();
        const activeStudents = state.collectStudents.filter((s) => state.siblingIdsSelected.has(s.student_id));
        state.customSelectedInvIds = new Set();

        activeStudents.forEach((s) => {
            (s.invoices || []).forEach((inv) => {
                const remP = invoicePayablePaise(inv);
                const clsInfo = _classifyInvoiceBucket(inv, s, schoolTodayIso);
                let take = false;
                if (mode === 'ALL') take = true;
                else if (mode === 'PAYABLE') take = (clsInfo.bucket === 'PREVIOUS_DUES' || clsInfo.bucket === 'CURRENT_MONTH');
                else if (mode === 'PREV_DUES') take = (clsInfo.bucket === 'PREVIOUS_DUES');
                else if (mode === 'CURR_MONTH') take = (clsInfo.bucket === 'CURRENT_MONTH');
                else if (mode === 'CUSTOM' || mode === 'CLEAR') take = false;
                state.allocMap[inv.invoice_id] = (take && remP > 0) ? fromPaise(remP) : '0.00';
                if (take && remP > 0) state.customSelectedInvIds.add(inv.invoice_id);
            });
        });

        document.querySelectorAll('.cf-qs-btn').forEach((btn) => {
            const match = btn.dataset && btn.dataset.qs === state.quickSelectMode;
            btn.classList.remove(match ? 'btn-secondary' : 'btn-primary');
            btn.classList.add(match ? 'btn-primary' : 'btn-secondary');
        });

        renderCollectPanel();
        recalcSelectedTotal();
    }

    function updateExcessAdvanceNotice() {
        const activeStudents = state.collectStudents.filter((s) => state.siblingIdsSelected.has(s.student_id));
        let allocPaise = 0;
        activeStudents.forEach((s) => {
            (s.invoices || []).forEach((inv) => {
                allocPaise += Math.max(0, toPaise(state.allocMap[inv.invoice_id] || 0));
            });
        });
        const recPaise = toPaise((document.getElementById('cf_total_received') && document.getElementById('cf_total_received').value) || 0);
        const diff = recPaise - allocPaise;
        const advWrap = document.getElementById('cf_advance_wrap');
        const advDisp = document.getElementById('cf_advance_amount_display');
        if (advWrap && advDisp) {
            if (diff > 0) {
                advWrap.style.display = 'flex';
                advDisp.textContent = formatINR(fromPaise(diff));
            } else {
                advWrap.style.display = 'none';
                advDisp.textContent = 'INR 0.00';
            }
        }
    }

    function onPaymentModeChange() {
        invalidatePaymentPreview();
        const mode = (document.getElementById('cf_mode') && document.getElementById('cf_mode').value) || 'CASH';
        const isCheque = mode === 'CHEQUE';
        const needsRef = mode !== 'CASH' && !isCheque;
        const refWrap = document.getElementById('cf_ref_wrap');
        const bankWrap = document.getElementById('cf_bank_wrap');
        const chqWrap = document.getElementById('cf_cheque_wrap');
        const otherWrap = document.getElementById('cf_other_wrap');
        if (refWrap) refWrap.style.display = needsRef ? 'flex' : 'none';
        if (bankWrap) bankWrap.style.display = (isCheque || mode === 'BANK_TRANSFER' || mode === 'NEFT' || mode === 'RTGS' || mode === 'IMPS') ? 'flex' : 'none';
        if (chqWrap) chqWrap.style.display = isCheque ? 'grid' : 'none';
        if (otherWrap) otherWrap.style.display = mode === 'OTHER' ? 'flex' : 'none';
    }

    async function previewManualPayment() {
        if (state.offline) return showFeeAlert('Offline mode: fee recording is paused until backend connection resumes.', true);
        const activeStudents = state.collectStudents.filter((s) => state.siblingIdsSelected.has(s.student_id));
        if (!activeStudents.length) return showFeeAlert('Select at least one student to collect fees.', true);

        const mode = ((document.getElementById('cf_mode') && document.getElementById('cf_mode').value) || 'CASH').trim() || 'CASH';
        const totalPaise = toPaise(document.getElementById('cf_total_received').value);
        if (totalPaise <= 0) return showFeeAlert('Enter a valid positive Amount Received.', true);

        const payerName = (document.getElementById('cf_payer').value || '').trim();
        if (!payerName) return showFeeAlert('Enter Payer / Guardian Name.', true);

        const allocs = [];
        const allocStuSet = new Set();
        let allocPaise = 0;
        activeStudents.forEach((s) => {
            (s.invoices || []).forEach((inv) => {
                const p = toPaise(state.allocMap[inv.invoice_id] || 0);
                if (p > 0) {
                    if (p > invoicePayablePaise(inv)) {
                        throw new Error(`Allocation for ${inv.invoice_no} exceeds remaining due (${formatINR(inv.remaining_amount)}).`);
                    }
                    allocs.push({ student_id: s.student_id, invoice_id: inv.invoice_id, amount: fromPaise(p) });
                    allocStuSet.add(s.student_id);
                    allocPaise += p;
                }
            });
        });

        const advPaise = totalPaise - allocPaise;
        if (advPaise < 0) {
            return showFeeAlert(`Selected fee allocations (${formatINR(fromPaise(allocPaise))}) exceed Total Amount Received (${formatINR(fromPaise(totalPaise))}).`, true);
        }
        const advStudentId = advPaise > 0 ? document.getElementById('cf_advance_student').value : null;
        if (advPaise > 0 && !advStudentId) {
            return showFeeAlert('Excess / Advance amount detected: please choose the student receiving this advance balance.', true);
        }

        // Cheque uses pending cheque workflow (no immediate settled receipt)
        if (mode === 'CHEQUE') {
            if (Object.keys(state.rebateMap || {}).length) return showFeeAlert('Remove the rebate or use a different payment mode before recording a cheque.', true);
            const chqNum = (document.getElementById('cf_chq_num').value || '').trim();
            const bankName = (document.getElementById('cf_bank_name').value || '').trim();
            const chqDate = document.getElementById('cf_chq_date').value;
            const depDate = document.getElementById('cf_chq_dep_date').value || null;
            if (!chqNum || !bankName || !chqDate) return showFeeAlert('Cheque Number, Bank Name, and Cheque Date are required.', true);
            if (allocStuSet.size > 1 || (activeStudents.length > 1 && advStudentId && allocStuSet.size && !allocStuSet.has(advStudentId))) {
                return showFeeAlert('Pending cheque recording applies to one student at a time. Select a single student for cheque collection.', true);
            }
            const targetSid = Array.from(allocStuSet)[0] || advStudentId || activeStudents[0].student_id;
            const chequePayload = {
                student_id: targetSid,
                cheque_number: chqNum,
                bank_name: bankName,
                cheque_date: chqDate,
                amount: fromPaise(totalPaise),
                allocations: allocs.map((a) => ({ invoice_id: a.invoice_id, amount: a.amount })),
                payer_name: payerName,
            };
            if (depDate) chequePayload.deposit_date = depDate;
            if (advPaise > 0) chequePayload.advance_amount = fromPaise(advPaise);

            state.preview = { isCheque: true, payload: chequePayload, totalPaise, allocPaise, advPaise };
            state.pendingIdemKey = newIdemKey();
            document.getElementById('cf_confirm_btn').style.display = 'inline-block';
            document.getElementById('cf_confirm_btn').disabled = false;
            document.getElementById('cf-preview-box').innerHTML = `
                <div style="padding:0.75rem; background:#eff6ff; border:1px solid #93c5fd; border-radius:6px; font-size:0.84rem;">
                    <strong>Pending Cheque Summary:</strong> Cheque #${esc(chqNum)} (${esc(bankName)}) · Amount <strong>${formatINR(fromPaise(totalPaise))}</strong> (Invoices: ${formatINR(fromPaise(allocPaise))}, Advance: ${formatINR(fromPaise(advPaise))}).
                    <div style="color:#1e40af; margin-top:0.2rem;">Note: Cheque will be recorded as <strong>PENDING</strong> and will not mark fees paid or generate an active receipt until cleared by School Admin.</div>
                </div>`;
            return;
        }

        const instRef = (document.getElementById('cf_ref').value || '').trim();
        const bankNameOpt = (document.getElementById('cf_bank_name').value || '').trim();
        const otherDesc = (document.getElementById('cf_other_desc').value || '').trim();
        const remarks = (document.getElementById('cf_remarks').value || '').trim();
        if (mode !== 'CASH' && !instRef) return showFeeAlert(`Reference / UTR / Transaction ID is required for ${mode}.`, true);
        if (mode === 'OTHER' && !otherDesc) return showFeeAlert('Describe the manual payment mode.', true);

        const isFamily = state.collectMode === 'FAMILY' && allocStuSet.size >= 2;
        let payload;
        if (isFamily) {
            const gid = (document.getElementById('cf_fam_gid_sel') && document.getElementById('cf_fam_gid_sel').value) ||
                (state.selectedGuardianGroup && state.selectedGuardianGroup.guardian_id);
            if (!gid) return showFeeAlert('Select a verified guardian for combined family payment.', true);
            payload = {
                is_family_payment: true,
                payer_guardian_id: gid,
                payment_mode: mode,
                total_amount: fromPaise(totalPaise),
                allocations: allocs,
                payer_name: payerName,
            };
        } else {
            const singleSid = Array.from(allocStuSet)[0] || advStudentId || activeStudents[0].student_id;
            payload = {
                student_id: singleSid,
                payment_mode: mode,
                total_amount: fromPaise(totalPaise),
                allocations: allocs.map((a) => ({ invoice_id: a.invoice_id, amount: a.amount })),
                payer_name: payerName,
            };
        }
        if (instRef) payload.instrument_ref = instRef;
        if (bankNameOpt) payload.bank_name = bankNameOpt;
        if (otherDesc) payload.other_mode_description = otherDesc;
        if (remarks) payload.remarks = remarks;
        if (advPaise > 0) {
            payload.advance_amount = fromPaise(advPaise);
            payload.advance_student_id = advStudentId;
        }
        const rebateEntries = Object.entries(state.rebateMap || {}).map(([invoiceId, rebate]) => ({
            invoice_id: invoiceId,
            amount: String(rebate.amount || '').trim(),
            reason: String(rebate.reason || '').trim(),
        }));
        if (rebateEntries.length) {
            if (String((document.body && document.body.dataset && document.body.dataset.erpRole) || '').toUpperCase() !== 'TEACHER_ADMIN') {
                return showFeeAlert('Only a Teacher Admin can submit invoice rebates.', true);
            }
            const allocationIds = new Set(allocs.map((a) => a.invoice_id));
            if (rebateEntries.some((r) => !allocationIds.has(r.invoice_id))) {
                return showFeeAlert('Each rebate must apply to an invoice selected for this collection.', true);
            }
            payload.rebate_entries = rebateEntries;
        }

        const { res, body } = await apiJson('/api/desktop/erp/payments/preview', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Payment preview validation failed.', true);

        const pd = body.data || {};
        state.preview = { isCheque: false, data: pd, isFamily };
        state.pendingIdemKey = newIdemKey();
        document.getElementById('cf_confirm_btn').style.display = 'inline-block';
        document.getElementById('cf_confirm_btn').disabled = false;

        const outBefore = pd.total_outstanding_before || (pd.summary && pd.summary.total_outstanding_before) || '—';
        const outAfter = pd.projected_outstanding_after || (pd.summary && pd.summary.projected_outstanding_after) || '—';
        const rebateTotal = pd.total_rebate_amount || '0.00';
        const rebateDetails = (pd.rebate_entries || []).map((r) => `${esc(r.invoice_id)}: INR ${esc(r.amount)} — ${esc(r.reason)}`).join('<br>');
        document.getElementById('cf-preview-box').innerHTML = `
            <div style="padding:0.75rem; background:#f0fdf4; border:1px solid #86efac; border-radius:6px; font-size:0.84rem;">
                <strong>Payment Preview Confirmed by Server:</strong>
                ${isFamily ? 'Combined Family Payment (Single Official Receipt)' : 'Individual Student Payment'} ·
                Amount Received: <strong>${formatINR(pd.total_received_amount || fromPaise(totalPaise))}</strong> ·
                Applied to Fees: <strong>${formatINR(pd.total_allocated_amount || fromPaise(allocPaise))}</strong> ·
                Authorized Rebate: <strong>${formatINR(rebateTotal)}</strong> ·
                Advance Added: <strong>${formatINR(pd.advance_amount || fromPaise(advPaise))}</strong><br>
                Previous Due: <strong>${formatINR(outBefore)}</strong> → Projected Remaining Due: <strong>${formatINR(outAfter)}</strong>
                ${rebateDetails ? `<div style="margin-top:0.25rem; color:#92400e;">${rebateDetails}</div>` : ''}
                <div style="font-size:0.78rem; color:#166534; margin-top:0.25rem;">Verify the manual confirmation checkbox below, then click Confirm &amp; Issue Receipt.</div>
            </div>`;
    }

    async function confirmManualPayment() {
        if (state.offline) return showFeeAlert('Offline mode: cannot record fee payment.', true);
        if (!state.preview) return showFeeAlert('Click 1. Review & Preview first.', true);
        const chk = document.getElementById('cf_manual_verified');
        if (!chk || !chk.checked) {
            return showFeeAlert('Please check the manual payment confirmation box before submitting.', true);
        }
        const btn = document.getElementById('cf_confirm_btn');
        if (!btn || btn.disabled) return;
        btn.disabled = true;

        try {
            if (state.preview.isCheque) {
                const cqReq = Object.assign({}, state.preview.payload, { idempotency_key: state.pendingIdemKey });
                const { res, body } = await apiJson('/api/desktop/erp/payments/cheques', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'Idempotency-Key': state.pendingIdemKey },
                    body: JSON.stringify(cqReq),
                });
                if (!res.ok || !body.success) {
                    if (res.status >= 500 || (body.error && body.error.code === 'AUTH_RENEWED_PLEASE_RETRY')) {
                        document.getElementById('cf_reconcile_btn').style.display = 'inline-block';
                    }
                    return showFeeAlert((body.error && body.error.message) || 'Cheque recording failed.', true);
                }
                showFeeAlert('Pending cheque recorded cleanly. Receipt issues automatically once cleared.', false);
                chk.checked = false;
                invalidatePaymentPreview();
                await loadCheques();
                return;
            }

            const confirmBody = {
                preview_id: state.preview.data.preview_id,
                preview_hash: state.preview.data.preview_hash,
                idempotency_key: state.pendingIdemKey,
                confirmed_received: true,
            };
            const { res, body } = await apiJson('/api/desktop/erp/payments', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'Idempotency-Key': state.pendingIdemKey },
                body: JSON.stringify(confirmBody),
            });
            if (!res.ok || !body.success) {
                if (res.status >= 500 || (res.status === 409 && body.error && body.error.code === 'AUTH_RENEWED_PLEASE_RETRY')) {
                    document.getElementById('cf_reconcile_btn').style.display = 'inline-block';
                }
                return showFeeAlert((body.error && body.error.message) || 'Payment confirmation failed.', true);
            }
            const d = body.data || {};
            const pNo = (d.payment && d.payment.payment_no) || '';
            const rId = (d.receipt && (d.receipt.receipt_id || d.receipt.id)) || '';
            const rNo = (d.receipt && d.receipt.receipt_no) || '';
            showFeeAlert(`Payment ${pNo} recorded! Receipt ${rNo} ready.`, false);
            chk.checked = false;
            const advConfirmEl = document.getElementById('cf_advance_confirm');
            if (advConfirmEl) advConfirmEl.checked = false;
            invalidatePaymentPreview();
            if (rId) {
                const pBox = document.getElementById('cf-preview-box');
                if (pBox) {
                    pBox.innerHTML = `<div style="padding:0.75rem; background:#dcfce7; border:1px solid #86efac; border-radius:6px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.5rem;">
                        <span><strong>Receipt Issued:</strong> ${esc(rNo || pNo)}</span>
                        <div style="display:flex; gap:0.4rem; flex-wrap:wrap;">
                            <button type="button" class="btn btn-primary" style="font-size:0.8rem;" onclick="FeeUI.downloadReceiptPDF('${esc(rId)}', false)">Print / Download Official Receipt PDF</button>
                            <button type="button" class="btn btn-secondary" style="font-size:0.8rem; background:#15803d; color:#fff; border-color:#15803d;" onclick="FeeUI.openShareModal('${esc(rId)}', false)">Share Receipt</button>
                        </div>
                    </div>`;
                }
            }
            // Reload authoritative live balances
            const gid = state.collectMode === 'FAMILY' && state.selectedGuardianGroup ? state.selectedGuardianGroup.guardian_id : null;
            const sid = state.selectedStudent ? (state.selectedStudent.id || state.selectedStudent.student_id) : null;
            if (gid) await loadLiveCollectFinancials(null, gid);
            else if (sid) await loadLiveCollectFinancials(sid, null);
            await _refreshDashboardSafe();
        } finally {
            if (btn && state.preview) btn.disabled = false;
        }
    }

    async function reconcilePaymentStatus() {
        const sid = (state.collectStudents[0] && state.collectStudents[0].student_id) || (state.selectedStudent && state.selectedStudent.id);
        if (!sid) return;
        const { res, body } = await apiJson(`/api/desktop/erp/payments/students/${sid}/history?limit=10`);
        if (res.ok && body.success) {
            const list = (body.data && (body.data.payments || body.data.items)) || [];
            showFeeAlert(`Checked ${list.length} recent transaction(s) on server. Original Idempotency Key remains active to prevent duplicate charge if you retry.`, false);
        }
    }

    async function previewManualPaymentWithAdvanceCheck() {
        const activeStudents = state.collectStudents.filter((s) => state.siblingIdsSelected.has(s.student_id));
        const allInvs = [];
        activeStudents.forEach((s) => (s.invoices || []).forEach((inv) => allInvs.push(inv)));
        const totOutPaise = allInvs.reduce((acc, inv) => acc + invoicePayablePaise(inv), 0);
        const allocPaise = Object.values(state.allocMap || {}).reduce((acc, v) => acc + toPaise(v), 0);
        const totEl = document.getElementById('cf_total_received');
        const enteredPaise = totEl ? toPaise(totEl.value || 0) : allocPaise;
        const remainAfter = Math.max(0, totOutPaise - allocPaise);
        const excessPaise = Math.max(0, enteredPaise - allocPaise);
        const advConfirmEl = document.getElementById('cf_advance_confirm');
        if (excessPaise > 0 && advConfirmEl && !advConfirmEl.checked) {
            return showFeeAlert('Please confirm recording the excess payment as student advance credit.', true);
        }
        if (enteredPaise > 0 && allocPaise === 0 && excessPaise > 0 && remainAfter > 0 && totOutPaise > 0) {
            autoAllocateFromAmount(true);
        }
        return previewManualPayment();
    }

    function updateCollectSummaryBar() {
        const bar = document.getElementById('cf_alloc_summary_bar');
        const activeStudents = (state.collectStudents || []).filter((s) => state.siblingIdsSelected.has(s.student_id));
        let selOutstandingPaise = 0;
        activeStudents.forEach((s) => {
            (s.invoices || []).forEach((inv) => {
                selOutstandingPaise += invoicePayablePaise(inv);
            });
        });
        const allocPaise = Object.values(state.allocMap || {}).reduce((acc, v) => acc + toPaise(v), 0);
        const totEl = document.getElementById('cf_total_received');
        const enteredPaise = totEl && String(totEl.value || '').trim() !== '' ? toPaise(totEl.value) : 0;
        const remainingAfterPaise = Math.max(0, selOutstandingPaise - allocPaise);
        const excessPaise = Math.max(0, enteredPaise - allocPaise);
        const rebateSelect = document.getElementById('cf_rebate_invoice');
        if (rebateSelect) {
            const selected = [];
            activeStudents.forEach((s) => (s.invoices || []).forEach((inv) => {
                if (toPaise(state.allocMap[inv.invoice_id] || 0) > 0) selected.push({ student: s, invoice: inv });
            }));
            const previous = rebateSelect.value;
            rebateSelect.innerHTML = '<option value="">Select an invoice allocation</option>' + selected.map(({student, invoice}) =>
                `<option value="${esc(invoice.invoice_id)}">${esc(student.student_name || student.student_code || '')} — ${esc(invoice.invoice_no)}</option>`).join('');
            rebateSelect.value = selected.some(({invoice}) => invoice.invoice_id === previous) ? previous : (selected.length === 1 ? selected[0].invoice.invoice_id : '');
        }
        if (bar) {
            const rebatePaise = activeStudents.reduce((sum, s) => sum + (s.invoices || []).reduce((total, inv) => total + toPaise(((state.rebateMap || {})[inv.invoice_id] || {}).amount || 0), 0), 0);
            bar.innerHTML = `Entered: <strong>INR ${esc(fromPaise(enteredPaise))}</strong> · Applied to Bills: <strong>INR ${esc(fromPaise(allocPaise))}</strong> · Remaining Due: <strong style="color:${remainingAfterPaise > 0 ? '#b91c1c' : '#166534'};">INR ${esc(fromPaise(remainingAfterPaise))}</strong>` +
                (rebatePaise > 0 ? ` · Rebate: <strong>INR ${esc(fromPaise(rebatePaise))}</strong>` : '') +
                (excessPaise > 0 ? ` · <span style="color:#0369a1;">Excess Advance: <strong>INR ${esc(fromPaise(excessPaise))}</strong></span>` : '');
        }
    }

    function autoAllocateFromAmount(silent) {
        if (state.zeroOutstandingLocked) {
            if (!silent) showFeeAlert('No outstanding fee bills exist. Use Record Advance Fee Deposit if collecting an advance.', true);
            return;
        }
        if (state.collectClassificationComplete === false) {
            if (!silent) showFeeAlert('Billing period metadata is incomplete; automatic allocation is disabled. Select invoices manually.', true);
            return;
        }
        const totEl = document.getElementById('cf_total_received');
        const enteredRaw = totEl ? String(totEl.value || '').trim() : '';
        const enteredPaise = toPaise(enteredRaw);
        if (!silent && (!enteredRaw || enteredPaise <= 0)) {
            return showFeeAlert('Enter a positive Amount Received first.', true);
        }
        const schoolTodayIso = getSchoolTodayISO();
        const activeStudents = (state.collectStudents || []).filter((s) => state.siblingIdsSelected.has(s.student_id));
        const stuMap = {};
        const allPayableInvs = [];
        activeStudents.forEach((s) => {
            stuMap[s.student_id] = s;
            (s.invoices || []).forEach((inv) => {
                if (toPaise(inv.remaining_amount) > 0) allPayableInvs.push(inv);
            });
        });

        // Strict scope enforcement: NEVER fall back to all invoices when explicit scope selection is empty
        const scopeMode = state.allocScopeMode || state.quickSelectMode || 'PAYABLE';
        let eligibleInvs;
        if (scopeMode === 'ALL') {
            eligibleInvs = allPayableInvs.slice();
        } else if (scopeMode === 'CUSTOM' || scopeMode === 'CLEAR' || scopeMode === 'PREV_DUES' || scopeMode === 'CURR_MONTH' || scopeMode === 'PAYABLE') {
            const explicitSet = state.customSelectedInvIds instanceof Set ? state.customSelectedInvIds : new Set();
            eligibleInvs = allPayableInvs.filter((inv) => explicitSet.has(inv.invoice_id));
        } else {
            eligibleInvs = allPayableInvs.filter((inv) => {
                const b = _classifyInvoiceBucket(inv, stuMap[inv.student_id] || null, schoolTodayIso).bucket;
                return b === 'PREVIOUS_DUES' || b === 'CURRENT_MONTH';
            });
        }

        eligibleInvs.sort((a, b) => _compareCollectInvoices(a, b, stuMap, schoolTodayIso));

        let budget = Math.max(0, enteredPaise);
        state.allocMap = {};
        allPayableInvs.forEach((inv) => {
            state.allocMap[inv.invoice_id] = '0.00';
        });
        eligibleInvs.forEach((inv) => {
            const remP = invoicePayablePaise(inv);
            const takeP = Math.min(remP, budget);
            if (takeP > 0) {
                state.allocMap[inv.invoice_id] = fromPaise(takeP);
                budget -= takeP;
            } else {
                state.allocMap[inv.invoice_id] = '0.00';
            }
        });

        document.querySelectorAll('.cf-alloc-input').forEach((inp) => {
            const iid = inp.dataset.inv;
            inp.value = state.allocMap[iid] || '0.00';
        });
        document.querySelectorAll('.cf-inv-chk').forEach((chk) => {
            chk.checked = toPaise(state.allocMap[chk.dataset.inv]) > 0;
        });
        updateExcessAdvanceNotice();
        updateCollectSummaryBar();
        renderCustomMonthsBar(activeStudents);
    }

    function onPrimaryAmountInput() {
        invalidatePaymentPreview();
        if (state.zeroOutstandingLocked) return;
        const totEl = document.getElementById('cf_total_received');
        const enteredRaw = totEl ? String(totEl.value || '').trim() : '';
        if (enteredRaw === '' || toPaise(enteredRaw) >= 0) {
            autoAllocateFromAmount(true);
        } else {
            updateCollectSummaryBar();
        }
    }

    function toggleCalendarPeriodDetail(detailId, stateKey, evt) {
        if (evt && typeof evt.stopPropagation === 'function') evt.stopPropagation();
        const key = stateKey || detailId;
        if (!state.expandedCalKeys) state.expandedCalKeys = new Set();
        const el = document.getElementById(detailId);
        const curOpen = state.expandedCalKeys.has(key) || (el && el.style.display === 'block');
        if (curOpen) state.expandedCalKeys.delete(key);
        else state.expandedCalKeys.add(key);
        if (el) el.style.display = curOpen ? 'none' : 'block';
    }

    function toggleCalendarInvoiceAlloc(invId, maxAmt) {
        if (state.zeroOutstandingLocked) return;
        const curPaise = toPaise(state.allocMap[invId] || '0.00');
        state.quickSelectMode = 'CUSTOM';
        state.allocScopeMode = 'CUSTOM';
        toggleInvoiceAlloc(invId, maxAmt, curPaise <= 0);
        renderCollectPanel();
    }

    function switchCalendarSession(studentId, ayId) {
        if (!state.collectCalendarSessionByStu) state.collectCalendarSessionByStu = {};
        state.collectCalendarSessionByStu[studentId] = ayId;
        renderCollectPanel();
    }

    function _enumerateSessionMonths(startIso, endIso) {
        const ms = String(startIso || '').match(/^(\d{4})-(\d{2})-\d{2}$/);
        const me = String(endIso || '').match(/^(\d{4})-(\d{2})-\d{2}$/);
        if (!ms || !me) return null;
        let y = parseInt(ms[1], 10);
        let m = parseInt(ms[2], 10);
        const ey = parseInt(me[1], 10);
        const em = parseInt(me[2], 10);
        if (y > ey || (y === ey && m > em)) return null;
        const out = [];
        for (let step = 0; step < 24; step++) {
            const mm = String(m).padStart(2, '0');
            const lastDay = new Date(Date.UTC(y, m, 0)).getUTCDate();
            out.push({
                period_code: `${y}-${mm}`,
                name: `${BILLING_MONTH_NAMES[m - 1]} ${y}`,
                start_date: `${y}-${mm}-01`,
                end_date: `${y}-${mm}-${String(lastDay).padStart(2, '0')}`,
                isConfiguredPeriod: false,
            });
            if (y === ey && m === em) break;
            m += 1;
            if (m > 12) { m = 1; y += 1; }
        }
        return out;
    }

    function _buildStudentCalendarSlots(s, schoolTodayArg) {
        const schoolTodayIso = schoolTodayArg || getSchoolTodayISO();
        const sessions = (state.master && state.master.academic_sessions) || [];
        const activeSession = sessions.find((x) => String(x.status || '').toUpperCase() === 'ACTIVE') || sessions.find((x) => !!x.is_current) || sessions[0] || null;
        const enr = s.current_enrollment || {};
        const mergedInvById = {};
        const addInv = (inv) => {
            if (!inv) return;
            const iid = inv.invoice_id || inv.id;
            const prev = mergedInvById[iid] || {};
            const remVal = isMoneyPresent(inv.remaining_amount) ? inv.remaining_amount : (isMoneyPresent(inv.outstanding_amount) ? inv.outstanding_amount : prev.remaining_amount);
            mergedInvById[iid] = Object.assign({}, prev, inv, {
                invoice_id: iid,
                remaining_amount: remVal,
                items: (Array.isArray(inv.items) && inv.items.length) ? inv.items : (prev.items || []),
            });
        };
        (s.statementInvoices || []).forEach(addInv);
        (s.invoices || []).forEach(addInv);
        const allInvList = Object.values(mergedInvById).filter((inv) => String(inv.status || '').toUpperCase() !== 'VOID');

        // Determine available sessions for switcher
        const seenSessions = {};
        sessions.forEach((x) => { if (x && x.id) seenSessions[String(x.id)] = x; });
        allInvList.forEach((inv) => {
            if (inv.academic_year_id && !seenSessions[String(inv.academic_year_id)]) {
                seenSessions[String(inv.academic_year_id)] = {
                    id: String(inv.academic_year_id),
                    year_code: inv.academic_year_code || String(inv.academic_year_id).slice(0, 8),
                    name: inv.academic_year_code || 'Session',
                };
            }
        });
        const sessionOptions = Object.values(seenSessions);

        let targetAyId = (state.collectCalendarSessionByStu && state.collectCalendarSessionByStu[s.student_id]) || '';
        if (!targetAyId || !seenSessions[String(targetAyId)]) {
            targetAyId = String(enr.academic_year_id || (activeSession && activeSession.id) || (sessionOptions[0] && sessionOptions[0].id) || '');
        }
        const targetAyObj = seenSessions[targetAyId] || activeSession || null;
        const ayLabel = (targetAyObj && (targetAyObj.year_code || targetAyObj.name)) || enr.academic_year_code || 'Current Session';
        const ayName = (targetAyObj && (targetAyObj.name || targetAyObj.year_code)) || ayLabel;
        const ayStart = (targetAyObj && targetAyObj.start_date) || '';
        const ayEnd = (targetAyObj && targetAyObj.end_date) || '';
        const ayStatus = String((targetAyObj && targetAyObj.status) || (targetAyObj && targetAyObj.is_current ? 'ACTIVE' : '') || '').toUpperCase();
        let ayDurationDays = (targetAyObj && targetAyObj.duration_days) || null;
        if (!ayDurationDays && ayStart && ayEnd) {
            const dS = Date.parse(ayStart + 'T00:00:00Z');
            const dE = Date.parse(ayEnd + 'T00:00:00Z');
            if (!Number.isNaN(dS) && !Number.isNaN(dE) && dE >= dS) ayDurationDays = Math.round((dE - dS) / 86400000) + 1;
        }
        const admDate = s.admission_date || (state.selectedStudent && state.selectedStudent.admission_date) || null;

        const defaultAyId = String(enr.academic_year_id || (activeSession && activeSession.id) || '');
        const isDefaultSession = !targetAyId || (defaultAyId && String(targetAyId) === defaultAyId) || (!!(enr.academic_year_code && targetAyObj && targetAyObj.year_code && enr.academic_year_code === targetAyObj.year_code));
        const invMatchesTargetAy = (inv) => {
            if (!targetAyId) return true;
            if (inv.academic_year_id) return String(inv.academic_year_id) === String(targetAyId);
            if (inv.academic_year_code && targetAyObj && targetAyObj.year_code) return String(inv.academic_year_code) === String(targetAyObj.year_code);
            return isDefaultSession && !inv.is_previous_session;
        };

        const prevDueInvs = allInvList.filter((inv) => toPaise(inv.remaining_amount) > 0 && !invMatchesTargetAy(inv));
        const curSessionInvs = allInvList.filter(invMatchesTargetAy);

        // Enrollment verification for selected session (never assume enrollment in an UPCOMING session)
        const enrRows = Array.isArray(s.enrollments) ? s.enrollments : [];
        const enrRecord = enrRows.find((e) => e && String(e.academic_year_id || '') === String(targetAyId) && String(e.enrollment_status || e.status || 'ENROLLED').toUpperCase() !== 'CANCELLED') || null;
        const curEnrMatches = !!(enr && targetAyId && ((enr.academic_year_id && String(enr.academic_year_id) === String(targetAyId)) || (enr.academic_year_code && targetAyObj && targetAyObj.year_code && enr.academic_year_code === targetAyObj.year_code)));
        const curEnrUnspecifiedAy = !!(enr && (enr.class_name || enr.section_name) && !enr.academic_year_id && !enr.academic_year_code);
        const enrollmentForSession = enrRecord || (curEnrMatches ? enr : null);
        let isEnrolledInSession = curSessionInvs.length > 0 || !!enrRecord || curEnrMatches;
        if (!isEnrolledInSession) {
            if (s.enrollmentsLoaded) {
                isEnrolledInSession = false;
            } else if (ayStatus === 'UPCOMING') {
                isEnrolledInSession = false;
            } else {
                isEnrolledInSession = curEnrUnspecifiedAy || (isDefaultSession && (!enr.academic_year_id || !sessions.length));
            }
        }

        // Session-specific financial figures (authoritative from selected-session invoices when statementLoaded; never show current-session demand under another session)
        const stSum = s.statementSummary || {};
        let sessionFinancialsAvailable = !!(s.statementLoaded || curSessionInvs.length > 0);
        let sessionBilledP = 0, sessionPaidP = 0, sessionAdvAdjP = 0, sessionSettledP = 0, sessionOutP = 0;
        let prevMonthsDueP = 0, currMonthDueP = 0;
        if (curSessionInvs.length > 0) {
            curSessionInvs.forEach((inv) => {
                sessionBilledP += toPaise(inv.total_amount);
                const pP = toPaise(inv.paid_amount || 0);
                const aP = toPaise(inv.adjusted_amount || 0);
                sessionPaidP += pP;
                sessionAdvAdjP += aP;
                sessionSettledP += isMoneyPresent(inv.total_settled_amount) ? toPaise(inv.total_settled_amount) : (pP + aP);
                const remP = toPaise(inv.remaining_amount);
                sessionOutP += remP;
                if (remP > 0) {
                    const bInfo = _classifyInvoiceBucket(inv, s, schoolTodayIso);
                    if (bInfo.bucket === 'CURRENT_MONTH') currMonthDueP += remP;
                    else if (bInfo.bucket === 'PREVIOUS_DUES') prevMonthsDueP += remP;
                }
            });
        } else if (isDefaultSession && s.statementLoaded && s.statementSummary) {
            sessionBilledP = toPaise(stSum.current_demand || 0);
            sessionPaidP = toPaise(stSum.total_collected || 0);
            sessionAdvAdjP = toPaise(stSum.total_adjusted || 0);
            sessionSettledP = isMoneyPresent(stSum.total_settled) ? toPaise(stSum.total_settled) : (sessionPaidP + sessionAdvAdjP);
            sessionOutP = toPaise(stSum.total_outstanding || 0);
        }

        const invsByPeriod = {};
        curSessionInvs.forEach((inv) => {
            const code = String(inv.billing_period || 'OTHER').toUpperCase();
            if (!invsByPeriod[code]) invsByPeriod[code] = [];
            invsByPeriod[code].push(inv);
        });

        const allPeriods = (state.billPeriods && state.billPeriods.length ? state.billPeriods : ((state.master && state.master.billing_periods) || [])).filter((p) => p && p.is_active !== false);
        const sessionPeriods = allPeriods.filter((p) => !targetAyId || !p.academic_year_id || String(p.academic_year_id) === String(targetAyId));

        // 1. Authoritative session start_date..end_date month enumeration
        const enumMonths = targetAyObj ? _enumerateSessionMonths(targetAyObj.start_date, targetAyObj.end_date) : null;
        const sessionDatesMissing = !enumMonths;
        const slotMap = {};
        const orderedKeys = [];
        if (enumMonths) {
            enumMonths.forEach((mObj) => {
                slotMap[mObj.period_code] = mObj;
                orderedKeys.push(mObj.period_code);
            });
        }
        // 2. Overlay configured billing_periods (matching monthly codes or start_date YYYY-MM, plus non-monthly)
        sessionPeriods
            .slice()
            .sort((a, b) => String(a.start_date || a.period_code).localeCompare(String(b.start_date || b.period_code)))
            .forEach((p) => {
                const rawCode = String(p.period_code || '').toUpperCase();
                const ymMatch = rawCode.match(/^\d{4}-\d{2}$/) ? rawCode : (String(p.period_type || 'MONTHLY').toUpperCase() === 'MONTHLY' && p.start_date ? String(p.start_date).slice(0, 7) : '');
                if (ymMatch && slotMap[ymMatch] && rawCode === ymMatch) {
                    slotMap[ymMatch] = Object.assign({}, slotMap[ymMatch], {
                        id: p.id,
                        name: p.name || slotMap[ymMatch].name,
                        due_date: p.due_date || '',
                        start_date: p.start_date || slotMap[ymMatch].start_date,
                        end_date: p.end_date || slotMap[ymMatch].end_date,
                        period_type: p.period_type || 'MONTHLY',
                        isConfiguredPeriod: true,
                    });
                } else {
                    if (!slotMap[rawCode]) orderedKeys.push(rawCode);
                    slotMap[rawCode] = {
                        id: p.id,
                        period_code: rawCode,
                        name: p.name || rawCode,
                        start_date: p.start_date || '',
                        end_date: p.end_date || '',
                        due_date: p.due_date || '',
                        period_type: p.period_type || 'MONTHLY',
                        isConfiguredPeriod: true,
                    };
                }
            });
        // 3. Append any billed invoice period missing from timeline
        Object.keys(invsByPeriod).forEach((code) => {
            if (!slotMap[code]) {
                slotMap[code] = { period_code: code, name: code, start_date: '', end_date: '', due_date: '', isConfiguredPeriod: false };
                orderedKeys.push(code);
            }
        });

        const slots = orderedKeys.map((code) => {
            const p = slotMap[code];
            const invs = invsByPeriod[code] || [];
            if (!invs.length) {
                const isPreAdm = !!(admDate && p.end_date && String(p.end_date) < String(admDate));
                return {
                    period_code: code,
                    name: p.name || code,
                    start_date: p.start_date,
                    end_date: p.end_date,
                    isConfiguredPeriod: !!p.isConfiguredPeriod,
                    status: isPreAdm ? 'NOT APPLICABLE' : 'NOT YET BILLED',
                    invoices: [],
                    billedPaise: 0,
                    remPaise: 0,
                    headsSummaryHtml: '',
                };
            }
            let billedP = 0, remP = 0, settledP = 0, hasOverdue = false;
            let unpaidUpcomingCnt = 0, unpaidNonUpcomingCnt = 0;
            const headsLines = [];
            invs.forEach((inv) => {
                billedP += toPaise(inv.total_amount);
                const invRemP = toPaise(inv.remaining_amount);
                remP += invRemP;
                settledP += toPaise(inv.paid_amount || 0) + toPaise(inv.adjusted_amount || 0);
                const bInfo = _classifyInvoiceBucket(inv, s, schoolTodayIso);
                const isUpc = bInfo.bucket === 'UPCOMING';
                if (invRemP > 0) {
                    if (isUpc) unpaidUpcomingCnt += 1;
                    else unpaidNonUpcomingCnt += 1;
                } else if (isUpc) {
                    unpaidUpcomingCnt += 1;
                }
                if (inv.is_overdue && !isUpc) hasOverdue = true;
                if (Array.isArray(inv.items) && inv.items.length) {
                    inv.items.forEach((it) => {
                        const freq = it.fee_frequency || (it.is_one_time_charge ? 'ONE_TIME' : 'MONTHLY');
                        headsLines.push(`<div style="font-size:0.7rem; color:#334155;">• ${esc(displayFeeName(it.fee_head_name || it.fee_head_code || 'Fee'))} (${esc(freq)} · ${esc(code)}): <strong>${fmtAuthINR(it.net_amount)}</strong></div>`);
                    });
                } else {
                    headsLines.push(`<div style="font-size:0.7rem; color:#64748b;">Bill: ${esc(inv.invoice_no)} (${esc(code)}) · Net ${fmtAuthINR(inv.total_amount)}</div>`);
                }
            });
            let stTxt = 'UNPAID';
            if (remP === 0 || invs.every((i) => String(i.status || '').toUpperCase() === 'PAID')) stTxt = 'PAID';
            else if (settledP > 0 || invs.some((i) => String(i.status || '').toUpperCase().startsWith('PARTIAL'))) stTxt = 'PARTIAL';
            const isUpcomingSlot = stTxt !== 'PAID' && unpaidUpcomingCnt > 0 && unpaidNonUpcomingCnt === 0;

            return {
                period_code: code,
                name: p.name || code,
                start_date: p.start_date,
                end_date: p.end_date,
                isConfiguredPeriod: !!p.isConfiguredPeriod,
                status: stTxt,
                isUpcoming: isUpcomingSlot,
                hasOverdue: hasOverdue && !isUpcomingSlot,
                invoices: invs,
                billedPaise: billedP,
                remPaise: remP,
                headsSummaryHtml: headsLines.join(''),
            };
        });

        return {
            ayId: targetAyId,
            ayLabel,
            ayName,
            ayStart,
            ayEnd,
            ayStatus,
            ayDurationDays,
            enrollmentForSession,
            isEnrolledInSession,
            isDefaultSession,
            sessionFinancialsAvailable,
            sessionBilledP,
            sessionPaidP,
            sessionAdvAdjP,
            sessionSettledP,
            sessionOutP,
            prevMonthsDueP,
            currMonthDueP,
            admDate,
            prevDueInvs,
            slots,
            sessionOptions,
            sessionDatesMissing,
        };
    }

    function applyZeroOutstandingUiState(activeStudents, sumBilled, sumTotalSettled, sumOut, sumAdv, sumPayable, sumUpcoming, classificationComplete) {
        const panel = document.getElementById('cf_zero_due_panel');
        const normCollectWrap = document.getElementById('cf_normal_collect_wrap');
        const totEl = document.getElementById('cf_total_received');
        const autoBtn = document.getElementById('cf_auto_alloc_btn');
        const prevBtn = document.getElementById('cf_preview_btn');
        const confBtn = document.getElementById('cf_confirm_btn');
        const normForm = document.getElementById('cf_normal_pay_form');
        const allComplete = activeStudents.length > 0 && activeStudents.every((s) => s.financialDataComplete !== false);
        const hasAnyBills = activeStudents.some((s) => (s.statementInvoices || []).some((i) => String(i.status || '').toUpperCase() !== 'VOID'));

        if (!activeStudents.length || !allComplete) {
            state.zeroOutstandingLocked = false;
            if (panel) {
                if (activeStudents.length && !allComplete) {
                    panel.style.display = 'block';
                    panel.innerHTML = `<div style="padding:0.65rem 0.85rem; background:#fef2f2; border:1px solid #fecaca; border-radius:8px; color:#991b1b; font-size:0.84rem;">
                        <strong>Live Fee Balance Incomplete:</strong> Server did not return authoritative balance fields. Missing data is never treated as zero dues.
                    </div>`;
                } else {
                    panel.style.display = 'none';
                    panel.innerHTML = '';
                }
            }
            if (normCollectWrap) normCollectWrap.style.display = 'block';
            if (totEl) totEl.disabled = false;
            if (autoBtn) autoBtn.disabled = false;
            if (prevBtn) prevBtn.disabled = !!state.offline;
            if (confBtn) confBtn.disabled = !!state.offline || !state.preview;
            document.querySelectorAll('.cf-qs-btn').forEach((b) => { b.disabled = false; });
            if (normForm) { normForm.style.display = 'block'; normForm.style.opacity = '1'; }
            return;
        }

        if (sumOut === 0) {
            state.zeroOutstandingLocked = true;
            if (totEl) { totEl.value = '0.00'; totEl.disabled = true; }
            if (autoBtn) autoBtn.disabled = true;
            if (prevBtn) prevBtn.disabled = true;
            if (confBtn) { confBtn.style.display = 'none'; confBtn.disabled = true; }
            document.querySelectorAll('.cf-qs-btn').forEach((b) => { b.disabled = true; });
            if (normCollectWrap) normCollectWrap.style.display = 'none';
            if (normForm) { normForm.style.display = 'none'; normForm.style.opacity = '0.55'; }

            if (panel) {
                const detailTxt = hasAnyBills
                    ? `All generated fee bills are settled (${formatINR(fromPaise(sumTotalSettled))} settled, INR 0.00 outstanding).`
                    : 'No fee bills have been generated yet (Not Yet Billed).';
                panel.style.display = 'block';
                panel.innerHTML = `
                    <div style="padding:0.75rem 0.9rem; background:#f0fdf4; border:1px solid #86efac; border-radius:8px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.6rem;">
                        <div>
                            <strong style="color:#166534; font-size:0.95rem;">No Outstanding Fee Bills</strong>
                            <div style="font-size:0.82rem; color:#334155; margin-top:0.15rem;">${esc(detailTxt)} Normal invoice payment allocation is hidden.</div>
                        </div>
                        <div style="display:flex; gap:0.45rem; flex-wrap:wrap;">
                            ${cfg().billCaps.supplementary_charges && !cfg().graceReadOnly ? `<button type="button" id="cf_zero_add_supp_btn" class="btn btn-primary" style="font-size:0.78rem;" onclick="FeeUI.openAddSupplementaryCharge()">+ Add Additional Charge</button>` : ''}
                            <button type="button" id="cf_open_advance_btn" class="btn btn-primary" style="font-size:0.78rem; background:#d97706;" onclick="FeeUI.toggleZeroDueAdvanceForm(true)">+ Collect Separate Advance Fee</button>
                            ${sumAdv > 0 ? `<button type="button" class="btn btn-secondary" style="font-size:0.78rem;" onclick="FeeUI.switchFeeSection('advance')">View Advance (${formatINR(fromPaise(sumAdv))})</button>` : ''}
                        </div>
                    </div>`;
            }
        } else {
            state.zeroOutstandingLocked = false;
            if (panel) {
                if (classificationComplete !== false && Number(sumPayable || 0) === 0 && Number(sumUpcoming || 0) > 0) {
                    panel.style.display = 'block';
                    panel.innerHTML = `
                        <div style="padding:0.7rem 0.85rem; background:#eef2ff; border:1px solid #a5b4fc; border-radius:8px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.6rem;">
                            <div>
                                <strong style="color:#3730a3; font-size:0.9rem;">No Current Payable Dues — Upcoming Future Bills Only (${formatINR(fromPaise(sumUpcoming))})</strong>
                                <div style="font-size:0.8rem; color:#334155; margin-top:0.15rem;">Past and current-month fees are settled. Select an <strong>Upcoming</strong> month in the calendar or table (or click <strong>Include Upcoming (All)</strong>) if the parent wishes to pay early, or record a separate Advance Deposit.</div>
                            </div>
                            <div style="display:flex; gap:0.45rem; flex-wrap:wrap;">
                                ${cfg().billCaps.supplementary_charges && !cfg().graceReadOnly ? `<button type="button" id="cf_zero_add_supp_btn" class="btn btn-primary" style="font-size:0.78rem;" onclick="FeeUI.openAddSupplementaryCharge()">+ Add Additional Charge</button>` : ''}
                                <button type="button" id="cf_open_advance_btn" class="btn btn-secondary" style="font-size:0.78rem;" onclick="FeeUI.toggleZeroDueAdvanceForm(true)">+ Collect Separate Advance Fee</button>
                            </div>
                        </div>`;
                } else {
                    panel.style.display = 'none';
                    panel.innerHTML = '';
                }
            }
            if (!(Number(sumPayable || 0) === 0 && Number(sumUpcoming || 0) > 0)) {
                const expAdvBox = document.getElementById('cf_explicit_advance_box');
                if (expAdvBox) expAdvBox.style.display = 'none';
            }
            if (normCollectWrap) normCollectWrap.style.display = 'block';
            if (normForm) { normForm.style.display = 'block'; normForm.style.opacity = '1'; }
            if (totEl) totEl.disabled = false;
            if (autoBtn) autoBtn.disabled = false;
            if (prevBtn) prevBtn.disabled = !!state.offline;
            if (confBtn) confBtn.disabled = !!state.offline || !state.preview;
            document.querySelectorAll('.cf-qs-btn').forEach((b) => { b.disabled = false; });
        }
    }

    async function openAddSupplementaryCharge() {
        if (state.offline) return showFeeAlert('Offline mode: additional charges are paused until backend resumes.', true);
        if (!window.ErpSuppChargeModal) return showFeeAlert('Additional charge modal is unavailable.', true);
        const candidates = (state.collectMode === 'FAMILY' && state.collectStudents.length)
            ? state.collectStudents
            : (state.collectStudents.length ? state.collectStudents : (state.selectedStudent ? [state.selectedStudent] : []));
        if (!candidates.length) return showFeeAlert('Select a student first.', true);
        const primary = candidates[0];
        const enr = primary.enrollment || primary.current_enrollment || {};
        await window.ErpSuppChargeModal.open({
            student: primary,
            candidateStudents: candidates,
            sessions: (state.master && state.master.academic_sessions) || [],
            periods: (state.master && state.master.billing_periods) || [],
            feeHeads: (state.master && state.master.fee_heads) || [],
            academicYearId: enr.academic_year_id || '',
            showOpenCollectAfterConfirm: false,
            onConfirmed: async (data) => {
                invalidatePaymentPreview();
                invalidateAdvanceOnlyPreview();
                const inv = (data && (data.invoice || (data.invoices && data.invoices[0]))) || {};
                showFeeAlert(`Additional charge bill ${inv.invoice_no || ''} issued (INR ${inv.total_amount || '0.00'}). Totals refreshed below.`, false);
                if (state.collectMode === 'FAMILY' && state.selectedGuardianGroup) {
                    await loadLiveCollectFinancials(null, state.selectedGuardianGroup.guardian_id);
                } else {
                    const stuId = (state.selectedStudent && (state.selectedStudent.id || state.selectedStudent.student_id))
                        || primary.student_id || primary.id;
                    if (stuId) await loadLiveCollectFinancials(stuId, null);
                }
            },
        });
    }

    function toggleZeroDueAdvanceForm(open) {
        const box = document.getElementById('cf_explicit_advance_box');
        if (!box) return;
        const show = open !== undefined ? !!open : box.style.display === 'none';
        box.style.display = show ? 'block' : 'none';
        if (!show) invalidateAdvanceOnlyPreview();
    }

    async function previewAdvanceOnlyDeposit() {
        if (state.offline) return showFeeAlert('Offline mode: advance recording is paused until backend resumes.', true);
        const stuId = (document.getElementById('cf_adv_only_student') && document.getElementById('cf_adv_only_student').value) || '';
        const amtPaise = toPaise((document.getElementById('cf_adv_only_amount') && document.getElementById('cf_adv_only_amount').value) || '0');
        const mode = (document.getElementById('cf_adv_only_mode') && document.getElementById('cf_adv_only_mode').value) || 'CASH';
        const payer = ((document.getElementById('cf_adv_only_payer') && document.getElementById('cf_adv_only_payer').value) || '').trim();
        const refTxt = ((document.getElementById('cf_adv_only_ref') && document.getElementById('cf_adv_only_ref').value) || '').trim();
        const confirmChk = document.getElementById('cf_adv_only_confirm');

        if (!stuId) return showFeeAlert('Choose the student to credit Advance Fee.', true);
        if (amtPaise <= 0) return showFeeAlert('Enter a positive Advance Amount.', true);
        if (!payer) return showFeeAlert('Enter Payer Name for Advance receipt.', true);
        if (confirmChk && !confirmChk.checked) {
            return showFeeAlert('Please confirm recording this deposit strictly as Student Advance Credit.', true);
        }

        const payload = {
            student_id: stuId,
            payment_mode: mode,
            total_amount: fromPaise(amtPaise),
            payer_name: payer,
            allocations: [],
            create_advance_for_excess: true,
            excess_advance_student_id: stuId,
            advance_student_id: stuId,
        };
        if (refTxt) payload.remarks = refTxt;

        const { res, body } = await apiJson('/api/desktop/erp/payments/preview', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (!res.ok || !body.success) {
            return showFeeAlert((body.error && body.error.message) || 'Advance preview failed.', true);
        }
        state.advOnlyPreview = { data: body.data || {}, payload };
        state.advOnlyIdemKey = newIdemKey();
        const cBtn = document.getElementById('cf_adv_only_confirm_btn');
        if (cBtn) cBtn.style.display = 'inline-block';
        const pBox = document.getElementById('cf_adv_only_preview_box');
        if (pBox) {
            pBox.innerHTML = `<div style="padding:0.55rem; background:#dcfce7; border:1px solid #86efac; border-radius:6px; font-size:0.82rem; color:#166534;">
                <strong>Advance Preview Verified:</strong> INR ${esc(fromPaise(amtPaise))} will be recorded strictly as Student Advance Credit (INR 0.00 applied to invoices). Click <strong>2. Confirm Advance Deposit</strong> to issue receipt.
            </div>`;
        }
    }

    async function confirmAdvanceOnlyDeposit() {
        if (!state.advOnlyPreview || !state.advOnlyPreview.data) return;
        const verChk = document.getElementById('cf_adv_only_verified');
        if (verChk && !verChk.checked) {
            return showFeeAlert('Tick manual receipt verification before confirming Advance Deposit.', true);
        }
        const { res, body } = await apiJson('/api/desktop/erp/payments', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Idempotency-Key': state.advOnlyIdemKey },
            body: JSON.stringify({
                preview_id: state.advOnlyPreview.data.preview_id,
                preview_hash: state.advOnlyPreview.data.preview_hash,
                idempotency_key: state.advOnlyIdemKey,
                confirmed_received: true,
            }),
        });
        if (!res.ok || !body.success) {
            return showFeeAlert((body.error && body.error.message) || 'Advance deposit confirmation failed.', true);
        }
        const d = body.data || {};
        const rId = (d.receipt && (d.receipt.receipt_id || d.receipt.id)) || '';
        const rNo = (d.receipt && d.receipt.receipt_no) || '';
        showFeeAlert(`Advance deposit recorded! Receipt ${rNo} issued.`, false);
        if (verChk) verChk.checked = false;
        const confChk = document.getElementById('cf_adv_only_confirm');
        if (confChk) confChk.checked = false;
        invalidateAdvanceOnlyPreview();
        if (rId) {
            const pBox = document.getElementById('cf_adv_only_preview_box');
            if (pBox) {
                pBox.innerHTML = `<div style="padding:0.55rem; background:#dcfce7; border:1px solid #86efac; border-radius:6px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.45rem;">
                    <span><strong>Advance Receipt Issued:</strong> ${esc(rNo)}</span>
                    <div style="display:flex; gap:0.4rem; flex-wrap:wrap;">
                        <button type="button" class="btn btn-primary" style="font-size:0.78rem;" onclick="FeeUI.downloadReceiptPDF('${esc(rId)}', false)">Download Advance Receipt PDF</button>
                        <button type="button" class="btn btn-secondary" style="font-size:0.78rem; background:#15803d; color:#fff; border-color:#15803d;" onclick="FeeUI.openShareModal('${esc(rId)}', false)">Share Receipt</button>
                    </div>
                </div>`;
            }
        }
        const gid = state.collectMode === 'FAMILY' && state.selectedGuardianGroup ? state.selectedGuardianGroup.guardian_id : null;
        const sid = state.selectedStudent ? (state.selectedStudent.id || state.selectedStudent.student_id) : null;
        if (gid) await loadLiveCollectFinancials(null, gid);
        else if (sid) await loadLiveCollectFinancials(sid, null);
        await _refreshDashboardSafe();
    }

    function renderCollectFeeCalendar(activeStudents, calByStudentIdArg) {
        const calBox = document.getElementById('cf_fee_calendar');
        if (!calBox) return;
        if (!activeStudents || !activeStudents.length) {
            calBox.innerHTML = '';
            return;
        }

        const blocks = activeStudents.map((s) => {
            const cal = (calByStudentIdArg && calByStudentIdArg[s.student_id]) || _buildStudentCalendarSlots(s);
            const prevDueBanner = cal.prevDueInvs.length
                ? `<div style="padding:0.45rem 0.65rem; background:#fffbeb; border:1px solid #fcd34d; border-radius:6px; margin-bottom:0.5rem; font-size:0.8rem; color:#92400e;">
                    <strong>Previous Session Dues (${cal.prevDueInvs.length} bill(s)):</strong> ${cal.prevDueInvs.map((inv) => `${esc(inv.academic_year_code || 'Prev')} ${esc(inv.billing_period || inv.invoice_no)}: <strong>${fmtAuthINR(inv.remaining_amount)}</strong>`).join(' · ')}
                   </div>`
                : '';

            const sessionTabs = cal.sessionOptions.length > 1
                ? `<div style="display:flex; gap:0.3rem; flex-wrap:wrap; margin-bottom:0.45rem;">
                    ${cal.sessionOptions.map((sess) => {
                        const isCur = String(sess.id) === String(cal.ayId);
                        const stLbl = sess.status ? ` (${String(sess.status).toUpperCase()})` : '';
                        return `<button type="button" class="btn ${isCur ? 'btn-primary' : 'btn-secondary'}" style="font-size:0.72rem; padding:0.2rem 0.55rem;" onclick="FeeUI.switchCalendarSession('${esc(s.student_id)}', '${esc(sess.id)}')">${esc(sess.year_code || sess.name)}${esc(stLbl)}</button>`;
                    }).join('')}
                   </div>`
                : '';

            const notEnrolledBanner = !cal.isEnrolledInSession
                ? `<div style="padding:0.4rem 0.6rem; background:#f1f5f9; border:1px solid #cbd5e1; border-radius:6px; margin-bottom:0.45rem; font-size:0.78rem; color:#334155;">
                    <strong>Not Enrolled in ${esc(cal.ayLabel)}:</strong> No active student enrollment found for this academic session${cal.ayStatus === 'UPCOMING' ? ' (Upcoming Session)' : ''}.
                   </div>`
                : '';

            const warnHtml = [
                !s.statementLoaded ? '<div style="padding:0.35rem 0.55rem; background:#fef2f2; border:1px solid #fecaca; border-radius:5px; font-size:0.75rem; color:#991b1b; margin-bottom:0.45rem;">Notice: Full statement endpoint unavailable — calendar may omit already paid history.</div>' : '',
                cal.sessionDatesMissing ? '<div style="padding:0.35rem 0.55rem; background:#fffbeb; border:1px solid #fde68a; border-radius:5px; font-size:0.75rem; color:#92400e; margin-bottom:0.45rem;">Academic session start/end dates not configured — showing configured periods and generated bills only.</div>' : '',
            ].join('');

            const tilesHtml = cal.slots.length
                ? cal.slots.map((slot) => {
                      const detailKey = `cal_${s.student_id}_${slot.period_code}`.replace(/[^A-Za-z0-9_-]/g, '_');
                      const detailId = `cf_cal_detail_${detailKey}`;
                      const isOpen = !!(state.expandedCalKeys && state.expandedCalKeys.has(detailKey));

                      if (slot.status === 'NOT YET BILLED' || slot.status === 'NOT APPLICABLE') {
                          const isPreAdm = slot.status === 'NOT APPLICABLE';
                          const noteTxt = isPreAdm
                              ? `Before admission (${fmtUiDate(cal.admDate)})`
                              : (!cal.isEnrolledInSession
                                  ? 'Not enrolled in selected session'
                                  : (slot.isConfiguredPeriod ? 'Period configured · bill not generated' : 'Billing period not configured yet'));
                          return `<div style="border:1px ${isPreAdm ? 'solid #cbd5e1; background:#f1f5f9; color:#64748b;' : 'dashed #cbd5e1; background:#f8fafc; color:#475569;'} border-radius:6px; padding:0.45rem 0.55rem; min-width:142px; flex:1 1 148px;">
                              <div style="font-size:0.78rem; font-weight:700;">${esc(slot.name)}</div>
                              <div style="font-size:0.71rem;">${esc(slot.period_code)}</div>
                              <span class="badge" style="margin-top:0.25rem; background:#e2e8f0; color:#475569;">${esc(slot.status)}</span>
                              <div style="font-size:0.69rem; margin-top:0.2rem;">${esc(noteTxt)}</div>
                          </div>`;
                      }

                      let bg = '#fef2f2', bd = '#fca5a5', fg = '#991b1b', badgeBg = '#fee2e2';
                      if (slot.status === 'PAID') {
                          bg = '#f0fdf4'; bd = '#86efac'; fg = '#166534'; badgeBg = '#dcfce7';
                      } else if (slot.isUpcoming) {
                          bg = '#eef2ff'; bd = '#a5b4fc'; fg = '#3730a3'; badgeBg = '#e0e7ff';
                      } else if (slot.status === 'PARTIAL') {
                          bg = '#fffbeb'; bd = '#fcd34d'; fg = '#92400e'; badgeBg = '#fef3c7';
                      }
                      const firstInv = slot.invoices[0];
                      const isPayable = slot.remPaise > 0;
                      const isChecked = isPayable && slot.invoices.some((inv) => toPaise(state.allocMap[inv.invoice_id]) > 0);
                      const clickAttr = isPayable
                          ? (slot.invoices.length === 1
                              ? `onclick="FeeUI.toggleCalendarInvoiceAlloc('${esc(firstInv.invoice_id)}', '${esc(firstInv.remaining_amount)}')"`
                              : `onclick="FeeUI.toggleCustomPeriodMultiInvoices('${esc(s.student_id)}', '${esc(slot.period_code)}', ${isChecked ? 'false' : 'true'})"`)
                          : '';
                      const invNumsTxt = slot.invoices.map((i) => i.invoice_no).filter(Boolean).join(', ');
                      const horizonPill = slot.isUpcoming
                          ? ' · <span class="badge" style="background:#c7d2fe; color:#312e81; font-size:0.65rem;">Upcoming</span>'
                          : (slot.hasOverdue && slot.status !== 'PAID' ? ' · Overdue' : '');
                      return `<div style="border:${isChecked ? '2px solid #2563eb' : '1px solid ' + bd}; background:${bg}; color:${fg}; border-radius:6px; padding:0.45rem 0.55rem; min-width:152px; flex:1 1 158px; ${isPayable ? 'cursor:pointer;' : ''}" ${clickAttr}>
                          <div style="display:flex; justify-content:space-between; align-items:center; gap:0.25rem;">
                              <strong style="font-size:0.78rem;">${esc(slot.name)}</strong>
                              <span class="badge" style="background:${badgeBg}; color:${fg}; font-size:0.68rem;">${esc(slot.status)}${horizonPill}</span>
                          </div>
                          <div style="font-size:0.71rem; color:#475569;">${esc(slot.period_code)}${invNumsTxt ? ' · ' + esc(invNumsTxt) : ''}</div>
                          <div style="display:flex; justify-content:space-between; align-items:center; gap:0.3rem; margin-top:0.22rem;">
                              <span style="font-size:0.75rem;">Due: <strong>${fmtAuthINR(fromPaise(slot.remPaise))}</strong> / ${fmtAuthINR(fromPaise(slot.billedPaise))}</span>
                              <button type="button" class="btn btn-secondary" style="font-size:0.67rem; padding:0.1rem 0.35rem;" onclick="FeeUI.toggleCalendarPeriodDetail('${esc(detailId)}', '${esc(detailKey)}', event)">${isOpen ? 'Hide' : 'Heads'}</button>
                          </div>
                          <div id="${esc(detailId)}" style="display:${isOpen ? 'block' : 'none'}; margin-top:0.35rem; padding-top:0.3rem; border-top:1px dashed ${bd};">${slot.headsSummaryHtml}</div>
                      </div>`;
                  }).join('')
                : '<span style="font-size:0.8rem; color:#64748b;">No session months or billing periods found for this session.</span>';

            const rangeMeta = (cal.ayStart && cal.ayEnd)
                ? ` · ${fmtUiDate(cal.ayStart)} → ${fmtUiDate(cal.ayEnd)}${cal.ayDurationDays ? ` (${cal.ayDurationDays} days)` : ''}`
                : '';
            const statusPill = cal.ayStatus
                ? ` <span class="badge" style="font-size:0.68rem; margin-left:0.25rem;">${esc(cal.ayStatus)}</span>`
                : '';
            const titleName = cal.ayName && cal.ayName !== cal.ayLabel ? `${cal.ayName} (${cal.ayLabel})` : cal.ayLabel;

            return `<div style="border:1px solid #cbd5e1; border-radius:8px; padding:0.65rem; background:#fff; margin-bottom:0.55rem;">
                <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.4rem; margin-bottom:0.4rem;">
                    <div style="font-size:0.83rem; font-weight:700; color:#1e3a8a;">Fee Calendar — ${esc(s.student_name)} · ${esc(titleName)}${esc(rangeMeta)}${statusPill} <small style="font-weight:400; color:#64748b;">(Click Heads to view breakdown · Click due month to toggle payment)</small></div>
                </div>
                ${sessionTabs}${notEnrolledBanner}${warnHtml}${prevDueBanner}
                <div style="display:flex; gap:0.45rem; flex-wrap:wrap;">${tilesHtml}</div>
            </div>`;
        });
        calBox.innerHTML = blocks.join('');
    }

    // ------------------------------------------------------------------
    // 6. Fee History & Annual Student Statements
    // ------------------------------------------------------------------
    function clearHistoryStudent() {
        state.histStudent = null;
        state.lastStatementBundle = null;
        const sIn = document.getElementById('hist_stu_search');
        if (sIn) sIn.value = '';
        const box = document.getElementById('hist_statement_box');
        if (box) box.innerHTML = '';
        loadFeeHistory('');
    }

    function onHistDateFilterChange() {
        const chk = document.getElementById('hist_since_admission');
        if (chk) chk.checked = false;
        loadFeeHistory();
    }

    function onHistSinceAdmissionToggle() {
        const chk = document.getElementById('hist_since_admission');
        if (chk && chk.checked) {
            const ayEl = document.getElementById('hist_ay');
            if (ayEl) ayEl.value = '';
            const fEl = document.getElementById('hist_from');
            if (fEl) fEl.value = '';
            const tEl = document.getElementById('hist_to');
            if (tEl) tEl.value = '';
        }
        loadFeeHistory();
    }

    async function pickHistoryStudent(sid) {
        const drop = document.getElementById('hist_picker_drop');
        if (drop) drop.style.display = 'none';
        const stu =
            (state.pickerStudentsById && state.pickerStudentsById[sid]) ||
            (state.lastSearchResults.students || []).find((s) => s.id === sid) ||
            { id: sid };
        state.histStudent = stu;
        const sIn = document.getElementById('hist_stu_search');
        if (sIn && stu.full_name) {
            sIn.value = `${stu.full_name} (${stu.admission_no || stu.student_code || ''})`;
        }
        await loadFeeHistory(sid);
    }

    async function loadFeeHistory(studentIdOpt) {
        const sid = studentIdOpt !== undefined ? studentIdOpt : ((state.histStudent && state.histStudent.id) || '');
        const ayEl = document.getElementById('hist_ay');
        const fEl = document.getElementById('hist_from');
        const tEl = document.getElementById('hist_to');
        const saEl = document.getElementById('hist_since_admission');
        const sinceAdm = !!(saEl && saEl.checked);
        const ayId = (!sinceAdm && ayEl && ayEl.value) || '';
        const fromDate = (!sinceAdm && fEl && fEl.value) || '';
        const toDate = (!sinceAdm && tEl && tEl.value) || '';

        const payQs = new URLSearchParams({ limit: '100' });
        if (fromDate) payQs.set('from_date', fromDate);
        if (toDate) payQs.set('to_date', toDate);

        const url = sid
            ? `/api/desktop/erp/payments/students/${sid}/history?${payQs.toString()}`
            : `/api/desktop/erp/payments?${payQs.toString()}`;
        const colHdr = document.getElementById('hist_amt_col');
        if (colHdr) colHdr.textContent = sid ? 'Student Share (Alloc / Adv)' : 'Total Received';

        const stmtBox = document.getElementById('hist_statement_box');
        let stmtPromise = Promise.resolve(null);
        let advPromise = Promise.resolve(null);
        if (sid) {
            const stQs = new URLSearchParams({ include_items: 'true' });
            if (sinceAdm || !ayId) stQs.set('all_sessions', 'true');
            else stQs.set('academic_year_id', ayId);
            if (fromDate) stQs.set('from_date', fromDate);
            if (toDate) stQs.set('to_date', toDate);
            stmtPromise = apiJson(`/api/desktop/erp/billing/students/${sid}/statement?${stQs.toString()}`);
            advPromise = apiJson(`/api/desktop/erp/payments/students/${sid}/advances?limit=50`);
        } else {
            state.lastStatementBundle = null;
            if (stmtBox) {
                stmtBox.innerHTML = '<div style="padding:0.55rem 0.75rem; background:#f8fafc; border:1px dashed #cbd5e1; border-radius:6px; font-size:0.82rem; color:#475569;">Search and select a student above to view their full Month-Wise Annual Fee Statement &amp; export PDF/Excel.</div>';
            }
        }

        const [payRes, stmtRes, advRes] = await Promise.all([apiJson(url), stmtPromise, advPromise]);
        if (!payRes.res.ok || !payRes.body.success) return;
        let rows = (payRes.body.data && (payRes.body.data.payments || payRes.body.data.items)) || [];
        if (fromDate || toDate) {
            rows = rows.filter((p) => {
                const dt = String(p.paid_at || p.created_at || '').slice(0, 10);
                if (fromDate && dt && dt < fromDate) return false;
                if (toDate && dt && dt > toDate) return false;
                return true;
            });
        }

        if (sid && stmtRes && stmtRes.res.ok && stmtRes.body.success && stmtBox) {
            const stD = stmtRes.body.data || {};
            const advD = (advRes && advRes.res.ok && advRes.body && advRes.body.data) || {};
            const stuMeta = Object.assign({}, state.histStudent || {}, stD.student || {});
            let invs = Array.isArray(stD.invoices) ? stD.invoices : [];
            if (ayId && !sinceAdm) invs = invs.filter((i) => !i.academic_year_id || String(i.academic_year_id) === String(ayId));
            if (fromDate || toDate) {
                invs = invs.filter((i) => {
                    const idt = String(i.issue_date || '').slice(0, 10);
                    if (fromDate && idt && idt < fromDate) return false;
                    if (toDate && idt && idt > toDate) return false;
                    return true;
                });
            }

            // Chronologically sort student invoices & resolve authoritative receipt allocations
            const _bpDateSortKey = (inv) => {
                const startDt = String(inv.billing_period_start_date || '').slice(0, 10);
                if (startDt) return startDt;
                const mBp = String(inv.billing_period || '').match(/^(\d{4})-(\d{2})$/);
                if (mBp) return `${mBp[1]}-${mBp[2]}-01`;
                return String(inv.issue_date || '9999-12-31').slice(0, 10);
            };
            invs = invs.slice().sort((a, b) => {
                const ka = _bpDateSortKey(a);
                const kb = _bpDateSortKey(b);
                if (ka !== kb) return ka.localeCompare(kb);
                const ia = String(a.issue_date || '');
                const ib = String(b.issue_date || '');
                if (ia !== ib) return ia.localeCompare(ib);
                return String(a.invoice_no || '').localeCompare(String(b.invoice_no || ''));
            });

            const payByInv = {};
            const paySeenByInv = {};
            const _addReceiptRef = (invId, rNo, dtStr, amtStr) => {
                if (!invId || !rNo) return;
                const dedupKey = `${rNo}|${dtStr}|${amtStr || ''}`;
                if (!paySeenByInv[invId]) paySeenByInv[invId] = new Set();
                if (paySeenByInv[invId].has(dedupKey)) return;
                paySeenByInv[invId].add(dedupKey);
                if (!payByInv[invId]) payByInv[invId] = [];
                payByInv[invId].push(amtStr ? `${rNo} (${dtStr} · INR ${amtStr})` : `${rNo} (${dtStr})`);
            };

            invs.forEach((inv) => {
                const invId = inv.invoice_id || inv.id;
                (inv.receipt_allocations || []).forEach((ra) => {
                    const pst = String(ra.payment_status || '').toUpperCase();
                    if (pst === 'FAILED') return;
                    const rNo = ra.receipt_no || ra.payment_no || '';
                    const dt = fmtUiDate(ra.paid_at);
                    _addReceiptRef(invId, rNo, dt, ra.allocated_amount);
                });
            });

            let cashOnlinePaise = 0;
            let advDepositPaise = 0;
            let refundReversalPaise = 0;
            rows.forEach((p) => {
                const stUp = String(p.status || '').toUpperCase();
                const isFam = Boolean(p.is_family_payment || p.is_shared_family_collection);
                const stuShareP = isMoneyPresent(p.student_total_attributed_amount)
                    ? toPaise(p.student_total_attributed_amount)
                    : (!isFam ? toPaise(resolvePaymentReceived(p) || 0) : toPaise(p.student_allocated_amount || 0));
                const stuAdvP = isMoneyPresent(p.student_advance_amount)
                    ? toPaise(p.student_advance_amount)
                    : (!isFam ? toPaise(p.advance_amount || 0) : 0);
                if (stUp === 'REVERSED' || stUp === 'BOUNCED' || stUp === 'REFUNDED' || stUp === 'PARTIALLY_REFUNDED') {
                    refundReversalPaise += isMoneyPresent(p.refunded_amount) ? toPaise(p.refunded_amount) : stuShareP;
                }
                if (stUp !== 'BOUNCED' && stUp !== 'REVERSED' && stUp !== 'FAILED') {
                    cashOnlinePaise += stuShareP;
                    advDepositPaise += stuAdvP;
                }
                const rNo = p.receipt_no || (p.receipt && p.receipt.receipt_no) || p.payment_no || '';
                const dt = fmtUiDate(p.paid_at || p.created_at);
                (p.allocations || []).forEach((a) => {
                    if (!a || !a.invoice_id) return;
                    _addReceiptRef(a.invoice_id, rNo, dt, a.allocated_amount);
                });
            });

            const nonVoid = invs.filter((i) => String(i.status || '').toUpperCase() !== 'VOID');
            const totGrossP = nonVoid.reduce((a, i) => {
                if (isMoneyPresent(i.gross_amount)) return a + toPaise(i.gross_amount);
                if (isMoneyPresent(i.subtotal_amount)) return a + toPaise(i.subtotal_amount) + toPaise(i.fine_amount || 0);
                return a + toPaise(i.total_amount) + toPaise(i.discount_amount || 0);
            }, 0);
            const totDiscP = nonVoid.reduce((a, i) => a + toPaise(i.discount_amount || 0) + toPaise(i.rebate_amount || 0), 0);
            const totBilledP = nonVoid.reduce((a, i) => a + (isMoneyPresent(i.net_fee_amount) ? toPaise(i.net_fee_amount) : toPaise(i.total_amount) - toPaise(i.rebate_amount || 0)), 0);
            const totPaidP = nonVoid.reduce((a, i) => a + toPaise(i.paid_amount), 0);
            const totAdjP = nonVoid.reduce((a, i) => a + toPaise(i.adjusted_amount) - toPaise(i.rebate_amount || 0), 0);
            const totInitialConcessionP = nonVoid.reduce((a, i) => a + toPaise(i.initial_concession_amount ?? i.discount_amount ?? 0), 0);
            const totalRebatesP = nonVoid.reduce((a, i) => a + toPaise(i.rebate_amount || 0), 0);
            const totSettledP = totPaidP + totAdjP;
            const totOutP = nonVoid.reduce((a, i) => a + toPaise(i.outstanding_amount ?? i.remaining_amount ?? 0), 0);
            const advCredits = Array.isArray(advD.advance_credits) ? advD.advance_credits : (Array.isArray(advD.credits) ? advD.credits : []);
            const ledgerAdvDep = advCredits.length
                ? advCredits.reduce((a, c) => a + toPaise(c.original_amount || 0), 0)
                : advDepositPaise;

            const _fmtFreqWord = (f) => (window.ErpDocs && typeof window.ErpDocs.formatReadableFrequency === 'function')
                ? window.ErpDocs.formatReadableFrequency(f)
                : String(f || '');
            const _fmtPeriod = (code, nm) => (window.ErpDocs && typeof window.ErpDocs.formatBillingPeriodLabel === 'function')
                ? window.ErpDocs.formatBillingPeriodLabel(code, nm)
                : (nm || code || '—');

            const stmtRows = invs.map((inv) => {
                const invId = inv.invoice_id || inv.id;
                const paidP = toPaise(inv.paid_amount);
                const rebateP = toPaise(inv.rebate_amount || '0.00');
                const adjP = toPaise(inv.adjusted_amount) - rebateP;
                const grossP = isMoneyPresent(inv.gross_amount)
                    ? toPaise(inv.gross_amount)
                    : (isMoneyPresent(inv.subtotal_amount) ? toPaise(inv.subtotal_amount) + toPaise(inv.fine_amount || 0) : toPaise(inv.total_amount) + toPaise(inv.discount_amount || 0));
                const items = Array.isArray(inv.items) ? inv.items : [];
                const seenItems = new Set();
                const headsParts = [];
                items.forEach((it) => {
                    const hName = displayFeeName(it.fee_head_name || it.fee_head_code || 'Fee').trim();
                    const dTxt = displayFeeName(it.description || '').trim();
                    const sameDesc = dTxt && hName && dTxt.toLowerCase() === hName.toLowerCase();
                    const freqLbl = _fmtFreqWord(it.fee_frequency || 'MONTHLY');
                    const nameWithDesc = (dTxt && !sameDesc) ? `${hName} — ${dTxt}` : hName;
                    const rowStr = freqLbl ? `${nameWithDesc} (${freqLbl})` : nameWithDesc;
                    const key = rowStr.toLowerCase();
                    if (!seenItems.has(key)) {
                        seenItems.add(key);
                        headsParts.push(rowStr);
                    }
                });
                const headsLabel = headsParts.length ? headsParts.join(', ') : 'Fee Bill';
                const refs = (payByInv[invId] || []).slice();
                if (adjP > 0) refs.push(`Advance Adjusted (INR ${fromPaise(adjP)})`);
                const rRefs = refs.join('; ') || '—';
                const bpDisplay = _fmtPeriod(inv.billing_period, inv.billing_period_name);
                return {
                    billing_period: bpDisplay,
                    billing_period_code: inv.billing_period || '—',
                    billing_period_display: bpDisplay,
                    academic_year_code: inv.academic_year_code || '—',
                    invoice_no: inv.invoice_no || '—',
                    issue_date: inv.issue_date || '',
                    fee_heads_label: headsLabel,
                    gross_amount: fromPaise(grossP),
                    billed_amount: isMoneyPresent(inv.net_fee_amount) ? inv.net_fee_amount : fromPaise(toPaise(inv.total_amount || 0) - rebateP),
                    concession_amount: inv.total_concession_and_rebates ?? fromPaise(toPaise(inv.discount_amount || 0) + rebateP),
                    initial_concession_amount: inv.initial_concession_amount || inv.discount_amount || '0.00',
                    rebate_amount: fromPaise(rebateP),
                    total_concession_and_rebates: inv.total_concession_and_rebates || fromPaise(toPaise(inv.discount_amount || '0.00') + rebateP),
                    rebate_details: Array.isArray(inv.applied_rebates) ? inv.applied_rebates : [],
                    paid_amount: inv.paid_amount || '0.00',
                    adjusted_amount: fromPaise(adjP),
                    settled_amount: fromPaise(paidP + adjP),
                    outstanding_amount: inv.outstanding_amount ?? inv.remaining_amount ?? '0.00',
                    receipt_dates_label: rRefs,
                    status: inv.status || '—',
                };
            });

            const ayNameObj = ((state.master && state.master.academic_sessions) || []).find((s) => String(s.id) === String(ayId));
            const filterLabel = sinceAdm
                ? 'Complete History Since Admission'
                : (ayNameObj ? `Session ${ayNameObj.year_code || ayNameObj.name}` : 'All Sessions') + (fromDate || toDate ? ` (${fromDate || '...'} to ${toDate || '...'})` : '');

            state.lastStatementBundle = {
                student: stuMeta,
                filter_label: filterLabel,
                totals: {
                    gross_demand: fromPaise(totGrossP),
                    total_concessions: fromPaise(totDiscP),
                    net_demand: fromPaise(totBilledP),
                    total_billed: fromPaise(totBilledP),
                    cash_online_paid: fromPaise(totPaidP),
                    advance_deposited: fromPaise(ledgerAdvDep),
                    advance_adjusted: fromPaise(totAdjP),
                    initial_concessions: fromPaise(totInitialConcessionP),
                    rebates: fromPaise(totalRebatesP),
                    refunds_reversals: fromPaise(refundReversalPaise),
                    total_settled: fromPaise(totSettledP),
                    outstanding_balance: fromPaise(totOutP),
                },
                rows: stmtRows,
            };

            stmtBox.innerHTML = `
                <div style="border:1px solid #93c5fd; border-radius:8px; padding:0.75rem; background:#fcfdff;">
                    <div style="display:flex; justify-content:space-between; flex-wrap:wrap; gap:0.5rem; margin-bottom:0.55rem;">
                        <div><strong style="color:#1e3a8a;">Statement: ${esc(stuMeta.full_name || 'Student')}</strong> <small style="color:#475569;">(${esc(stuMeta.admission_no || stuMeta.student_code || '')}) · ${esc(filterLabel)}</small></div>
                    </div>
                    <div class="cf-kpi-grid" style="margin-bottom:0.6rem;">
                        <div class="cf-kpi"><small>Gross Fee Demand</small><strong>${formatINR(fromPaise(totGrossP))}</strong></div>
                        <div class="cf-kpi"><small>Initial Concession</small><strong>${formatINR(fromPaise(totInitialConcessionP))}</strong></div>
                        <div class="cf-kpi"><small>Additional Rebates</small><strong>${formatINR(fromPaise(totalRebatesP))}</strong></div>
                        <div class="cf-kpi"><small>Net Fee Demand</small><strong>${formatINR(fromPaise(totBilledP))}</strong></div>
                        <div class="cf-kpi"><small>Total Paid</small><strong>${formatINR(fromPaise(totPaidP))}</strong></div>
                        <div class="cf-kpi"><small>Advance Deposited</small><strong>${formatINR(fromPaise(ledgerAdvDep))}</strong></div>
                        <div class="cf-kpi"><small>Advance Adjusted</small><strong>${formatINR(fromPaise(totAdjP))}</strong></div>
                        <div class="cf-kpi"><small>Refunds / Reversals</small><strong>${formatINR(fromPaise(refundReversalPaise))}</strong></div>
                        <div class="cf-kpi"><small>Total Settled</small><strong>${formatINR(fromPaise(totSettledP))}</strong></div>
                        <div class="cf-kpi" style="border-color:#fca5a5; background:#fef2f2;"><small>Outstanding Due</small><strong style="color:#b91c1c;">${formatINR(fromPaise(totOutP))}</strong></div>
                    </div>
                    <div style="overflow-x:auto;">
                        <table class="custom-table" style="width:100%; border-collapse:collapse; font-size:0.8rem;">
                            <thead><tr style="background:#eff6ff; text-align:left;">
                                <th style="padding:0.4rem;">Month/Year</th><th style="padding:0.4rem;">Session</th><th style="padding:0.4rem;">Bill &amp; Date</th><th style="padding:0.4rem;">Fee Particulars</th>
                                <th style="padding:0.4rem;">Gross</th><th style="padding:0.4rem;">Concess.</th><th style="padding:0.4rem;">Net Bill</th><th style="padding:0.4rem;">Paid</th><th style="padding:0.4rem;">Adv Adj</th>
                                <th style="padding:0.4rem;">Settled</th><th style="padding:0.4rem;">Balance</th><th style="padding:0.4rem;">Receipts / Dates</th><th style="padding:0.4rem;">Status</th>
                            </tr></thead>
                            <tbody>${stmtRows.length ? stmtRows.map((r) => `
                                <tr>
                                    <td style="padding:0.35rem; border-bottom:1px solid #e2e8f0;"><strong>${esc(r.billing_period)}</strong></td>
                                    <td style="padding:0.35rem; border-bottom:1px solid #e2e8f0;">${esc(r.academic_year_code)}</td>
                                    <td style="padding:0.35rem; border-bottom:1px solid #e2e8f0;">${esc(r.invoice_no)}<br><small style="color:#64748b;">${esc(fmtUiDate(r.issue_date))}</small></td>
                                    <td style="padding:0.35rem; border-bottom:1px solid #e2e8f0; max-width:210px;">${esc(r.fee_heads_label)}</td>
                                    <td style="padding:0.35rem; border-bottom:1px solid #e2e8f0;">${fmtAuthINR(r.gross_amount)}</td>
                                    <td style="padding:0.35rem; border-bottom:1px solid #e2e8f0;">${fmtAuthINR(r.concession_amount)}</td>
                                    <td style="padding:0.35rem; border-bottom:1px solid #e2e8f0;">${fmtAuthINR(r.billed_amount)}</td>
                                    <td style="padding:0.35rem; border-bottom:1px solid #e2e8f0;">${fmtAuthINR(r.paid_amount)}</td>
                                    <td style="padding:0.35rem; border-bottom:1px solid #e2e8f0;">${fmtAuthINR(r.adjusted_amount)}</td>
                                    <td style="padding:0.35rem; border-bottom:1px solid #e2e8f0;"><strong>${fmtAuthINR(r.settled_amount)}</strong></td>
                                    <td style="padding:0.35rem; border-bottom:1px solid #e2e8f0;"><strong style="color:#b91c1c;">${fmtAuthINR(r.outstanding_amount)}</strong></td>
                                    <td style="padding:0.35rem; border-bottom:1px solid #e2e8f0; font-size:0.74rem;">${esc(r.receipt_dates_label)}</td>
                                    <td style="padding:0.35rem; border-bottom:1px solid #e2e8f0;"><span class="badge">${esc(r.status)}</span></td>
                                </tr>`).join('') : '<tr><td colspan="13" style="padding:0.75rem; text-align:center; color:#64748b;">No billing periods match selected filters.</td></tr>'}
                            </tbody>
                        </table>
                    </div>
                </div>`;
        }

        const tbody = document.getElementById('hist-tbody');
        if (!tbody) return;
        tbody.innerHTML = rows.length
            ? rows
                  .map((p) => {
                      const allocSummary = p.allocation_summary || {};
                      const totalRecvRaw = resolvePaymentReceived(p);
                      const isFamily = Boolean(p.is_family_payment || p.is_shared_family_collection);
                      const hasStuAttr = isMoneyPresent(p.student_total_attributed_amount);
                      const advPortion = sid
                          ? (isMoneyPresent(p.student_advance_amount) ? p.student_advance_amount : null)
                          : (isMoneyPresent(p.advance_amount) ? p.advance_amount : allocSummary.advance_amount);
                      const allocPortion = sid
                          ? (isMoneyPresent(p.student_allocated_amount) ? p.student_allocated_amount : null)
                          : (isMoneyPresent(p.allocated_amount) ? p.allocated_amount : allocSummary.total_allocated_amount);
                      const displayAmt = sid
                          ? (hasStuAttr ? p.student_total_attributed_amount : (!isFamily ? totalRecvRaw : null))
                          : totalRecvRaw;
                      const isAdvOnly = p.is_advance_only
                          || (isMoneyPresent(allocPortion) && isMoneyPresent(advPortion) && toPaise(allocPortion) === 0 && toPaise(advPortion) > 0);
                      let amtNote = '';
                      if (sid) {
                          if (isAdvOnly) {
                              amtNote = ` <small style="color:#0369a1;">(Advance Deposit: ${fmtAuthINR(advPortion ?? displayAmt)})</small>`;
                          } else if (isMoneyPresent(allocPortion) || isMoneyPresent(advPortion)) {
                              const parts = [];
                              if (isMoneyPresent(allocPortion)) parts.push(`Allocated: ${fmtAuthINR(allocPortion)}`);
                              if (isMoneyPresent(advPortion) && toPaise(advPortion) > 0) parts.push(`Advance: ${fmtAuthINR(advPortion)}`);
                              if (parts.length) amtNote = ` <small style="color:#0369a1;">(${parts.join(' · ')})</small>`;
                          }
                      } else {
                          if (isAdvOnly) {
                              amtNote = ' <small style="color:#0369a1;">(Advance Deposit)</small>';
                          } else if (isMoneyPresent(advPortion) && toPaise(advPortion) > 0 && isMoneyPresent(allocPortion)) {
                              amtNote = ` <small style="color:#0369a1;">(Applied: ${fmtAuthINR(allocPortion)} · Advance: ${fmtAuthINR(advPortion)})</small>`;
                          }
                      }
                      const combNote = isFamily
                          ? ` <small style="color:#1d4ed8;">(${sid ? 'Combined Family Receipt' : 'Family Payment'}: ${fmtAuthINR(totalRecvRaw)})</small>`
                          : '';
                      const stuNm = resolvePaymentStudentName(p);
                      const payerCol = p.payer_name
                          ? `${esc(p.payer_name)}${stuNm && stuNm !== p.payer_name ? `<div style="font-size:0.74rem; color:#64748b;">Student: ${esc(stuNm)}</div>` : ''}`
                          : esc(stuNm || '—');
                      const rctNo = p.receipt_no || (p.receipt && p.receipt.receipt_no) || '—';
                      const rctId = p.receipt_id || (p.receipt && p.receipt.receipt_id) || '';
                      return `<tr>
                          <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;"><strong>${esc(p.payment_no || '—')}</strong></td>
                          <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${esc(fmtUiDate(p.paid_at || p.created_at))}</td>
                          <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${payerCol}</td>
                          <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${esc(p.payment_mode || '—')}</td>
                          <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;"><strong>${fmtAuthINR(displayAmt)}</strong>${amtNote}${combNote}</td>
                          <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${esc(rctNo)}</td>
                          <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;"><span class="badge">${esc(p.status || '—')}</span></td>
                          <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0; text-align:right; white-space:nowrap;">
                              ${rctId ? `<button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.25rem 0.5rem;" onclick="FeeUI.downloadReceiptPDF('${esc(rctId)}', false)">Receipt PDF</button> <button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.25rem 0.5rem; background:#ecfdf5; color:#166534; border-color:#86efac;" onclick="FeeUI.openShareModal('${esc(rctId)}', false)">Share</button>` : ''}
                          </td>
                      </tr>`;
                  })
                  .join('')
            : '<tr><td colspan="8" style="padding:1rem; text-align:center; color:#64748b;">No payment history found.</td></tr>';
    }

    // ------------------------------------------------------------------
    // 7. Fee Receipts
    // ------------------------------------------------------------------
    async function loadReceipts() {
        const qs = new URLSearchParams({ limit: '50' });
        const q = (document.getElementById('rct_search') && document.getElementById('rct_search').value.trim()) || '';
        if (q) {
            if (q.toUpperCase().includes('-PAY-')) qs.set('payment_no', q);
            else qs.set('receipt_no', q);
        }
        const { res, body } = await apiJson('/api/desktop/erp/payments/receipts?' + qs.toString());
        if (!res.ok || !body.success) return;
        const rows = (body.data && (body.data.receipts || body.data.items)) || [];
        state.receipts = rows;
        const tbody = document.getElementById('rct-tbody');
        if (!tbody) return;
        tbody.innerHTML = rows.length
            ? rows
                  .map((r) => {
                      const orig = (r.original_receipt_data && typeof r.original_receipt_data === 'object') ? r.original_receipt_data : {};
                      const curSt = (r.current_payment_status && typeof r.current_payment_status === 'object') ? r.current_payment_status : {};
                      const rId = r.id || r.receipt_id || '';
                      const payNo = r.payment_no || orig.payment_no || curSt.payment_no || '—';
                      const payMode = r.payment_mode || orig.payment_mode || curSt.payment_mode || '—';
                      const rawTotal = isMoneyPresent(r.total_amount)
                          ? r.total_amount
                          : (isMoneyPresent(r.received_amount)
                              ? r.received_amount
                              : (isMoneyPresent(orig.total_amount) ? orig.total_amount : curSt.original_receipt_amount));
                      const rawAlloc = isMoneyPresent(r.allocated_amount) ? r.allocated_amount : orig.allocated_amount;
                      const rawAdv = isMoneyPresent(r.advance_amount) ? r.advance_amount : orig.advance_amount;
                      const stuObj = r.student || r.advance_student || null;
                      const stuName = r.student_name || (stuObj && (stuObj.student_name || stuObj.full_name)) || '';
                      const stuCode = stuObj && (stuObj.admission_no || stuObj.student_code) ? ` (${stuObj.admission_no || stuObj.student_code})` : '';
                      const payerDisplay = r.payer_name || orig.payer_name || stuName || '—';
                      const rType = r.receipt_type || (r.is_advance_only ? 'ADVANCE_ONLY' : 'INVOICE_PAYMENT');
                      const typeLabel = rType === 'ADVANCE_ONLY'
                          ? 'Advance Collection'
                          : (rType === 'INVOICE_AND_ADVANCE' || rType === 'FAMILY_INVOICE_AND_ADVANCE'
                              ? 'Fee + Advance'
                              : (r.is_family_payment ? 'Family Payment' : 'Fee Payment'));
                      const stuSub = stuName
                          ? `<div style="font-size:0.74rem; color:#64748b;">Student: ${esc(stuName)}${esc(stuCode)}</div>`
                          : '';
                      let amtMeta = '';
                      if (rType === 'ADVANCE_ONLY') {
                          amtMeta = `<div style="font-size:0.74rem; color:#1d4ed8;">Advance Credit</div>`;
                      } else if (isMoneyPresent(rawAdv) && toPaise(rawAdv) > 0 && isMoneyPresent(rawAlloc)) {
                          amtMeta = `<div style="font-size:0.74rem; color:#64748b;">Applied: ${fmtAuthINR(rawAlloc)} · Adv: ${fmtAuthINR(rawAdv)}</div>`;
                      }
                      const refP = isMoneyPresent(curSt.refunded_amount) ? toPaise(curSt.refunded_amount) : 0;
                      const refNote = refP > 0
                          ? `<div style="font-size:0.72rem; color:#b45309;">Refunded: ${fmtAuthINR(curSt.refunded_amount)} · Net: ${fmtAuthINR(curSt.net_settled_amount)}</div>`
                          : '';
                      const badgeCls = r.status === 'VOID' ? 'badge badge-danger' : 'badge';
                      return `
                  <tr>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">
                          <strong>${esc(r.receipt_no || orig.receipt_no || '—')}</strong>
                          <div style="font-size:0.72rem; color:#475569;">${esc(typeLabel)}</div>
                      </td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${esc(payNo)}</td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${esc(fmtUiDate(r.issued_at || orig.issued_at))}</td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${esc(payerDisplay)}${stuSub}</td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${esc(payMode)}</td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;"><strong>${fmtAuthINR(rawTotal)}</strong>${amtMeta}${refNote}</td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;"><span class="${badgeCls}">${esc(r.status || '—')}</span></td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0; text-align:right; white-space:nowrap;">
                          <button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.25rem 0.5rem;" onclick="FeeUI.downloadReceiptPDF('${esc(rId)}', false)">Original PDF</button>
                          <button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.25rem 0.5rem;" onclick="FeeUI.downloadReceiptPDF('${esc(rId)}', true)">Reprint PDF</button>
                          <button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.25rem 0.5rem; background:#ecfdf5; color:#166534; border-color:#86efac;" onclick="FeeUI.openShareModal('${esc(rId)}', false)">Share</button>
                      </td>
                  </tr>`;
                  })
                  .join('')
            : '<tr><td colspan="8" style="padding:1rem; text-align:center; color:#64748b;">No fee receipts found.</td></tr>';
    }

    async function downloadReceiptPDF(receiptId, isReprint) {
        const { res, body } = await apiJson(`/api/desktop/erp/payments/receipts/${receiptId}/document-data?reprint=${isReprint ? 'true' : 'false'}`);
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Could not retrieve receipt details.', true);
        await window.ErpDocs.exportReceiptPDF(body.data);
    }

    // ------------------------------------------------------------------
    // 7B. Receipt Smart Sharing with Automatic Guardian Detection
    // ------------------------------------------------------------------
    function _setShareResultBox(msgHtml, isError, isWarning) {
        const box = document.getElementById('rct_share_result');
        if (!box) return;
        box.style.display = 'block';
        if (isError) {
            box.style.background = '#fef2f2';
            box.style.border = '1px solid #fecaca';
            box.style.color = '#991b1b';
        } else if (isWarning) {
            box.style.background = '#fffbeb';
            box.style.border = '1px solid #fcd34d';
            box.style.color = '#92400e';
        } else {
            box.style.background = '#ecfdf5';
            box.style.border = '1px solid #86efac';
            box.style.color = '#14532d';
        }
        box.innerHTML = msgHtml;
    }

    async function _resolveFallbackGuardianContacts(docData) {
        const rct = (docData && docData.receipt) || {};
        const stuIds = [];
        const seenStu = new Set();
        const pushSid = (id) => {
            const s = id ? String(id).trim() : '';
            if (s && !seenStu.has(s)) { seenStu.add(s); stuIds.push(s); }
        };
        if (rct.student) pushSid(rct.student.student_id || rct.student.id);
        if (rct.advance_student) pushSid(rct.advance_student.student_id || rct.advance_student.id);
        (rct.family_students || []).forEach((s) => pushSid(s && (s.student_id || s.id)));
        (rct.allocations || []).forEach((a) => pushSid(a && a.student_id));

        const links = [];
        const seenGid = new Set();
        for (const sid of stuIds) {
            try {
                const { res, body } = await apiJson(`/api/desktop/erp/students/${encodeURIComponent(sid)}/guardians`);
                if (res.ok && body.success && body.data) {
                    const rows = body.data.guardians || body.data.items || body.data.links || [];
                    rows.forEach((g) => {
                        const gid = g.guardian_id ? String(g.guardian_id) : '';
                        if (gid && seenGid.has(gid)) return;
                        if (gid) seenGid.add(gid);
                        links.push(Object.assign({}, g));
                    });
                }
            } catch (e) {}
        }
        // Enrich explicit linked guardians with full profile email / alternate_mobile when permitted
        for (const g of links) {
            if (!g.guardian_id) continue;
            if (g.email && g.alternate_mobile) continue;
            try {
                const { res, body } = await apiJson(`/api/desktop/erp/guardians/${encodeURIComponent(g.guardian_id)}`);
                if (res.ok && body.success && body.data && body.data.guardian) {
                    const det = body.data.guardian;
                    if (!g.mobile && !g.guardian_mobile && det.mobile) g.mobile = det.mobile;
                    if (!g.alternate_mobile && det.alternate_mobile) g.alternate_mobile = det.alternate_mobile;
                    if (!g.email && !g.guardian_email && det.email) g.email = det.email;
                }
            } catch (e) {}
        }
        return links;
    }

    function updateSharePhonePreview() {
        const inp = document.getElementById('rct_share_phone');
        const hint = document.getElementById('rct_share_phone_hint');
        if (!inp || !hint) return { ok: false };
        const raw = inp.value.trim();
        if (!raw) {
            hint.style.color = '#64748b';
            hint.textContent = 'No mobile number entered yet (needed for WhatsApp / SMS).';
            return { ok: false, e164: null };
        }
        const norm = window.ErpDocs.normalizePhoneE164(raw);
        if (norm.ok) {
            hint.style.color = '#15803d';
            hint.textContent = `Formatted: ${norm.e164}${norm.is_indian ? ' (India +91)' : ' (International)'}`;
        } else {
            hint.style.color = '#b91c1c';
            hint.textContent = norm.error || 'Invalid mobile number.';
        }
        return norm;
    }

    function _renderShareDefaultMessageForName(gName) {
        if (!state.shareSession || !state.shareSession.docData) return;
        const msgEl = document.getElementById('rct_share_message');
        if (!msgEl) return;
        const cleanMsg = window.ErpDocs.buildReceiptShareMessage(state.shareSession.docData, { guardianName: gName });
        msgEl.value = cleanMsg;
        state.shareSession.lastAutoMessage = cleanMsg;
    }

    function onShareGuardianNameEdit() {
        const nameEl = document.getElementById('rct_share_guardian_name');
        const msgEl = document.getElementById('rct_share_message');
        if (!nameEl || !msgEl || !state.shareSession) return;
        if (!state.shareSession.lastAutoMessage || msgEl.value === state.shareSession.lastAutoMessage) {
            _renderShareDefaultMessageForName(nameEl.value.trim());
        }
    }

    function onShareRecipientPick() {
        const sel = document.getElementById('rct_share_recipient_select');
        const nameEl = document.getElementById('rct_share_guardian_name');
        const phoneEl = document.getElementById('rct_share_phone');
        const emailEl = document.getElementById('rct_share_email');
        if (!sel || !state.shareSession) return;
        const val = sel.value;
        const cand = (state.shareSession.candidates || []).find((c) => c.key === val);
        if (cand) {
            if (nameEl) nameEl.value = cand.guardian_name || '';
            if (phoneEl) phoneEl.value = (cand.phone_norm && cand.phone_norm.ok ? cand.phone_norm.e164 : cand.phone) || '';
            if (emailEl) emailEl.value = cand.email || '';
            _renderShareDefaultMessageForName(cand.guardian_name || '');
        } else {
            const rct = (state.shareSession.docData && state.shareSession.docData.receipt) || {};
            if (nameEl && !nameEl.value) nameEl.value = rct.payer_name || '';
            if (phoneEl) phoneEl.value = '';
            if (emailEl) emailEl.value = '';
            _renderShareDefaultMessageForName((nameEl && nameEl.value.trim()) || '');
        }
        updateSharePhonePreview();
    }

    function resetShareDefaultMessage() {
        const nameEl = document.getElementById('rct_share_guardian_name');
        _renderShareDefaultMessageForName((nameEl && nameEl.value.trim()) || '');
    }

    async function copyShareMessage() {
        const msgEl = document.getElementById('rct_share_message');
        const txt = msgEl ? msgEl.value : '';
        if (!txt) return;
        let ok = false;
        if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
            try { await navigator.clipboard.writeText(txt); ok = true; } catch (e) {}
        }
        if (!ok && msgEl && typeof msgEl.select === 'function' && typeof document.execCommand === 'function') {
            try { msgEl.select(); ok = document.execCommand('copy'); } catch (e) {}
        }
        _setShareResultBox(
            ok ? 'Payment confirmation message copied to clipboard.' : 'Select and copy the message text manually (Ctrl+C).',
            !ok,
            false
        );
    }

    function closeShareModal() {
        const modal = document.getElementById('rct-share-modal');
        if (modal) modal.style.display = 'none';
        state.shareSession = null;
    }

    async function openShareModal(receiptId, isReprint) {
        if (!receiptId) return showFeeAlert('Receipt ID is missing.', true);
        const modal = document.getElementById('rct-share-modal');
        const resBox = document.getElementById('rct_share_result');
        if (resBox) { resBox.style.display = 'none'; resBox.innerHTML = ''; }
        if (modal) modal.style.display = 'flex';

        const [docResp, contactsResp, capsResp] = await Promise.all([
            apiJson(`/api/desktop/erp/payments/receipts/${encodeURIComponent(receiptId)}/document-data?reprint=${isReprint ? 'true' : 'false'}`),
            apiJson(`/api/desktop/erp/payments/receipts/${encodeURIComponent(receiptId)}/share-contacts`).catch(() => ({ res: { ok: false }, body: {} })),
            apiJson('/api/desktop/erp/receipts/share-capabilities').catch(() => ({ res: { ok: false }, body: {} })),
        ]);
        if (!docResp.res.ok || !docResp.body.success || !docResp.body.data) {
            closeShareModal();
            return showFeeAlert((docResp.body.error && docResp.body.error.message) || 'Could not retrieve receipt details for sharing.', true);
        }

        const docData = docResp.body.data;
        const rct = docData.receipt || {};
        const rctNo = String(rct.receipt_no || rct.receipt_id || 'RECEIPT');
        const sp = rct.status_presentation || {};

        let rawContacts = [];
        if (contactsResp.res && contactsResp.res.ok && contactsResp.body && contactsResp.body.success && contactsResp.body.data) {
            rawContacts = contactsResp.body.data.guardian_contacts || [];
        } else {
            rawContacts = await _resolveFallbackGuardianContacts(docData);
        }

        const candidates = window.ErpDocs.resolveReceiptGuardianCandidates(docData, rawContacts);
        const caps = (capsResp.res && capsResp.res.ok && capsResp.body && capsResp.body.data) || {
            whatsapp_desktop_installed: false,
            whatsapp_web_supported: true,
            email_client_available: false,
            sms_client_available: false,
        };
        state.shareSession = {
            receiptId,
            receiptNo: rctNo,
            docData,
            candidates,
            caps,
            pdfFilename: window.ErpDocs.buildReceiptSharePdfFilename(rctNo),
            lastAutoMessage: '',
        };

        const stuObj = rct.student || rct.advance_student || (Array.isArray(rct.family_students) && rct.family_students[0]) || null;
        const stuName = (stuObj && (stuObj.student_name || stuObj.full_name)) || rct.payer_name || 'Student';
        const hdrMeta = document.getElementById('rct_share_hdr_meta');
        if (hdrMeta) {
            hdrMeta.textContent = `${rctNo} · ${stuName} · INR ${rct.total_received_amount || rct.total_amount || '0.00'}`;
        }

        const warnEl = document.getElementById('rct_share_warn');
        if (warnEl) {
            if (rct.status === 'VOID' || sp.is_bounced || sp.is_fully_refunded) {
                warnEl.style.display = 'block';
                warnEl.textContent = `Warning: This receipt is marked as ${(docData.document_metadata && docData.document_metadata.copy_label) || rct.status}. Review status carefully before sharing.`;
            } else {
                warnEl.style.display = 'none';
            }
        }

        const sel = document.getElementById('rct_share_recipient_select');
        const detectNote = document.getElementById('rct_share_detect_note');
        if (sel) {
            const optsHtml = candidates.map((c) => `<option value="${esc(c.key)}">${esc(c.label)}</option>`);
            optsHtml.push('<option value="MANUAL">-- Enter Manual Guardian / Override for This Share --</option>');
            sel.innerHTML = optsHtml.join('');
            sel.value = candidates.length ? candidates[0].key : 'MANUAL';
        }
        if (detectNote) {
            detectNote.textContent = candidates.length
                ? `${candidates.length} guardian contact option(s) linked to this student`
                : 'No linked guardian contact found — enter details manually below';
        }

        const subjEl = document.getElementById('rct_share_email_subject');
        if (subjEl) subjEl.value = window.ErpDocs.buildReceiptShareEmailSubject(docData);

        const pdfFnEl = document.getElementById('rct_share_pdf_filename');
        if (pdfFnEl) pdfFnEl.textContent = state.shareSession.pdfFilename;

        const capsBar = document.getElementById('rct_share_caps_bar');
        if (capsBar) {
            capsBar.textContent = [
                `WhatsApp Desktop: ${caps.whatsapp_desktop_installed ? 'Detected' : 'Not Detected (use Web)'}`,
                `WhatsApp Web: Ready`,
                `Mail App: ${caps.email_client_available ? 'Detected' : 'Manual Attach'}`,
                `SMS App: ${caps.sms_client_available ? 'Detected' : 'Copy Only'}`,
            ].join(' · ');
        }

        const chk = document.getElementById('rct_share_confirm_chk');
        if (chk) chk.checked = false;

        onShareRecipientPick();
    }

    async function triggerShareChannel(channel) {
        if (!state.shareSession || !state.shareSession.docData) return;
        const ss = state.shareSession;
        const ch = String(channel || '').toUpperCase();
        const chk = document.getElementById('rct_share_confirm_chk');
        const phoneEl = document.getElementById('rct_share_phone');
        const emailEl = document.getElementById('rct_share_email');
        const msgEl = document.getElementById('rct_share_message');
        const subjEl = document.getElementById('rct_share_email_subject');
        const revealChk = document.getElementById('rct_share_reveal_chk');

        if (ch !== 'SAVE_ONLY' && (!chk || !chk.checked)) {
            return _setShareResultBox('Please tick the recipient confirmation checkbox before sharing.', true, false);
        }

        let recipientVal = '';
        if (ch === 'WHATSAPP_DESKTOP' || ch === 'WHATSAPP_WEB' || ch === 'SMS') {
            const pNorm = updateSharePhonePreview();
            if (!pNorm.ok) {
                return _setShareResultBox(esc(pNorm.error || 'Enter a valid guardian mobile number before sharing.'), true, false);
            }
            recipientVal = pNorm.e164;
        } else if (ch === 'EMAIL') {
            const eVal = emailEl ? emailEl.value.trim() : '';
            const eCheck = window.ErpDocs.validateEmailSimple(eVal);
            if (!eCheck.ok) {
                return _setShareResultBox(esc(eCheck.error || 'Enter a valid guardian email address.'), true, false);
            }
            recipientVal = eCheck.email;
        }

        _setShareResultBox(`Generating local receipt PDF (${esc(ss.pdfFilename)})...`, false, false);
        const built = await window.ErpDocs.exportReceiptPDF(ss.docData, ss.pdfFilename, { buildOnly: true });
        if (!built || !built.pdfBase64) {
            return _setShareResultBox('Could not generate local receipt PDF payload in desktop portal.', true, false);
        }

        const { res, body } = await apiJson('/api/desktop/erp/receipts/prepare-share', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                channel: ch,
                receipt_no: ss.receiptNo,
                pdf_base64: built.pdfBase64,
                recipient: recipientVal,
                message: msgEl ? msgEl.value : '',
                subject: subjEl ? subjEl.value : '',
                confirm_recipient: Boolean(chk && chk.checked),
                reveal_file: Boolean(revealChk && revealChk.checked),
            }),
        });
        if (!res.ok || !body.success || !body.data) {
            return _setShareResultBox(esc((body.error && body.error.message) || 'Could not prepare receipt sharing.'), true, false);
        }

        const out = body.data;
        const status = out.launch_status || '';
        const isWarn = status.includes('UNAVAILABLE') || status.includes('FAILED');
        let html = `<div><strong>${esc(out.message || 'Ready.')}</strong></div>`;
        if (out.staged_pdf_path) {
            html += `<div style="margin-top:0.25rem; font-size:0.75rem;">Saved PDF: <code>${esc(out.staged_pdf_path)}</code></div>`;
        }
        if (out.fallback_channel === 'WHATSAPP_WEB' && out.launch_uri) {
            html += `<div style="margin-top:0.35rem;"><button type="button" class="btn btn-primary" style="font-size:0.76rem; padding:0.25rem 0.6rem; background:#166534; border-color:#166534;" onclick="FeeUI.triggerShareChannel('WHATSAPP_WEB')">Open WhatsApp Web Instead</button></div>`;
        }
        _setShareResultBox(html, false, isWarn);
    }

    // ------------------------------------------------------------------
    // 8. Due Fees Overview
    // ------------------------------------------------------------------
    async function loadDueFeesReport() {
        const qs = new URLSearchParams({ limit: '100' });
        const ay = document.getElementById('due_ay') && document.getElementById('due_ay').value;
        const cls = document.getElementById('due_cls') && document.getElementById('due_cls').value;
        if (ay) qs.set('academic_year_id', ay);
        if (cls) qs.set('class_id', cls);

        const { res, body } = await apiJson('/api/desktop/erp/payments/reports/outstanding?' + qs.toString());
        if (!res.ok || !body.success) return;
        const items = (body.data && (body.data.items || body.data.rows)) || [];
        const tbody = document.getElementById('due-tbody');
        if (!tbody) return;
        state.dueRep = {
            cols: ['Student', 'Admission No', 'Class', 'Initial Concession', 'Rebates', 'Total Outstanding'],
            rows: items.map((r) => [r.student_name || '', r.admission_no || r.student_code || '', r.class_name || '—', r.initial_concession_amount || '0.00', r.rebate_amount || '0.00', r.outstanding_amount || r.total_outstanding || '0.00']),
            title: 'Student Due Fees Report',
        };
        tbody.innerHTML = items.length
            ? items
                  .map(
                      (r) => `
                  <tr>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;"><strong>${esc(r.student_name || '—')}</strong> <small style="color:#64748b;">(${esc(r.admission_no || r.student_code || '')})</small></td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">${esc(r.class_name || '—')} ${esc(r.section_name || '')}</td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;"><strong style="color:#b91c1c;">${fmtAuthINR(r.outstanding_amount ?? r.total_outstanding)}</strong></td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">INR ${fmtAuthINR(r.initial_concession_amount || '0.00')}</td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0;">INR ${fmtAuthINR(r.rebate_amount || '0.00')}</td>
                      <td style="padding:0.45rem; border-bottom:1px solid #e2e8f0; text-align:right;">
                          ${r.student_id ? `<button type="button" class="btn btn-primary" style="font-size:0.74rem; padding:0.25rem 0.6rem;" onclick="FeeUI.selectStudentForCollect('${esc(r.student_id)}')">Collect Fee</button>` : ''}
                      </td>
                  </tr>`
                  )
                  .join('')
            : '<tr><td colspan="4" style="padding:1rem; text-align:center; color:#64748b;">No pending student dues found.</td></tr>';
    }

    // ------------------------------------------------------------------
    // 9. Discount, Concession & Student Fee Assignment (Contract Fixed!)
    // ------------------------------------------------------------------
    async function pickConcStudent(sid) {
        const drop = document.getElementById('co_picker_drop');
        if (drop) drop.style.display = 'none';
        const data = window.ErpCentralCache ? await window.ErpCentralCache.search({ q: '', limit: 100 }) : {};
        const stu = (data.students || []).find((s) => s.id === sid) || { id: sid, full_name: sid };
        state.concStudent = stu;
        document.getElementById('as_stu_id').value = sid;
        document.getElementById('co_stu_id').value = sid;
        document.getElementById('co_stu_label').textContent = `${stu.full_name || ''} (${stu.admission_no || stu.student_code || ''})`;
    }

    async function loadConcessionsAndAssignments() {
        const [cRes, aRes] = await Promise.all([
            apiJson('/api/desktop/erp/billing/concessions?limit=50'),
            apiJson('/api/desktop/erp/billing/student-fee-assignments?limit=50'),
        ]);
        const concs = (cRes.body && cRes.body.data && cRes.body.data.concessions) || [];
        const assigns = (aRes.body && aRes.body.data && aRes.body.data.assignments) || [];
        const cEl = document.getElementById('conc-list');
        if (cEl) {
            cEl.innerHTML = concs.length
                ? concs
                      .map(
                          (c) => `
                      <div style="padding:0.45rem 0; border-bottom:1px solid #e2e8f0; display:flex; justify-content:space-between; align-items:center; gap:0.5rem;">
                          <span><strong>${esc(c.student_name || c.student_code)}</strong> · ${esc(c.concession_category)} (${esc(c.discount_type)} ${esc(c.discount_value)}) · <em>${esc(c.reason || '')}</em> · <span class="badge">${esc(c.status)}</span></span>
                          <span>
                              ${cfg().billCaps.concessions_approve && !cfg().graceReadOnly && c.status === 'PENDING' ? `<button type="button" class="btn btn-primary" style="font-size:0.74rem; padding:0.25rem 0.55rem;" onclick="FeeUI.concAction('${esc(c.id)}','approve')">Approve</button> <button type="button" class="btn btn-secondary" style="font-size:0.74rem; padding:0.25rem 0.55rem;" onclick="FeeUI.concAction('${esc(c.id)}','reject')">Reject</button>` : ''}
                          </span>
                      </div>`
                      )
                      .join('')
                : '<span style="color:#64748b;">No discounts or concessions recorded.</span>';
        }
        const aEl = document.getElementById('assign-list');
        if (aEl) {
            aEl.innerHTML = assigns.length
                ? assigns.map((a) => `<div style="padding:0.4rem 0; border-bottom:1px solid #e2e8f0;"><strong>${esc(a.student_name || a.student_code)}</strong> · ${esc(displayFeeName(a.head_name))} · <span class="badge">${esc(a.assignment_type)}</span> ${a.override_amount !== null ? formatINR(a.override_amount) : ''}</div>`).join('')
                : '<span style="color:#64748b;">No student-specific overrides recorded.</span>';
        }
    }

    async function saveStudentAssignment(e) {
        e.preventDefault();
        const sid = document.getElementById('as_stu_id').value;
        if (!sid) return showFeeAlert('Pick a student first.', true);
        const amt = document.getElementById('as_amt').value.trim();
        const payload = {
            student_id: sid,
            academic_year_id: document.getElementById('as_ay').value,
            fee_head_id: document.getElementById('as_head').value,
            assignment_type: document.getElementById('as_type').value,
        };
        if (amt) payload.override_amount = amt;
        const { res, body } = await apiJson('/api/desktop/erp/billing/student-fee-assignments', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Assignment failed.', true);
        showFeeAlert('Student fee assignment saved.', false);
        await loadConcessionsAndAssignments();
    }

    async function saveConcession(e) {
        e.preventDefault();
        const sid = document.getElementById('co_stu_id').value;
        if (!sid) return showFeeAlert('Pick a student first.', true);
        const payload = {
            student_id: sid,
            academic_year_id: document.getElementById('co_ay').value,
            concession_category: document.getElementById('co_cat').value,
            discount_type: document.getElementById('co_type').value,
            discount_value: document.getElementById('co_val').value.trim(),
            reason: document.getElementById('co_reason').value.trim(),
        };
        const { res, body } = await apiJson('/api/desktop/erp/billing/concessions', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Concession save failed.', true);
        showFeeAlert('Discount / concession recorded.', false);
        await loadConcessionsAndAssignments();
    }

    async function concAction(id, act) {
        const bodyReq = act === 'reject' ? { reason: prompt('Reason for rejection:') || 'Declined by admin' } : {};
        const { res, body } = await apiJson(`/api/desktop/erp/billing/concessions/${id}/${act}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(bodyReq),
        });
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || `Concession ${act} failed.`, true);
        showFeeAlert(`Concession ${act}d.`, false);
        await loadConcessionsAndAssignments();
    }

    // ------------------------------------------------------------------
    // 10. Advance Fees Utilization (Zero Raw UUIDs!)
    // ------------------------------------------------------------------
    async function pickAdvStudent(sid) {
        const drop = document.getElementById('adv_picker_drop');
        if (drop) drop.style.display = 'none';
        state.advStudent = { id: sid };
        state.advPreview = null;
        document.getElementById('adv_confirm_btn').style.display = 'none';

        const [aR, oR] = await Promise.all([
            apiJson(`/api/desktop/erp/payments/students/${sid}/advances?limit=50`),
            apiJson(`/api/desktop/erp/payments/students/${sid}/outstanding?limit=50`),
        ]);
        const advData = (aR.body && aR.body.data) || {};
        const outData = (oR.body && oR.body.data) || {};
        state.advCredits = (advData.credits || advData.advances || []).filter((c) => toPaise(c.available_amount) > 0);
        state.advInvoices = outData.invoices || [];

        const crSel = document.getElementById('adv_credit_sel');
        const invSel = document.getElementById('adv_inv_sel');
        if (crSel) {
            crSel.innerHTML = state.advCredits.length
                ? state.advCredits.map((c) => `<option value="${esc(c.credit_id || c.id)}">${esc(c.source_payment_no || 'Advance Credit')} — Available ${formatINR(c.available_amount)}</option>`).join('')
                : '<option value="">No available advance credits</option>';
        }
        if (invSel) {
            invSel.innerHTML = state.advInvoices.length
                ? state.advInvoices.map((i) => `<option value="${esc(i.invoice_id)}">${esc(i.invoice_no)} (${esc(i.billing_period || '')}) — Due ${formatINR(i.remaining_amount)}</option>`).join('')
                : '<option value="">No unpaid bills found</option>';
        }
        const stuMeta = outData.student || {};
        document.getElementById('adv_stu_label').textContent = `${stuMeta.student_name || stuMeta.full_name || ''} · Available Advance: ${formatINR(advData.available_advance_balance || '0.00')}`;
    }

    async function previewAdvanceUtil() {
        if (!state.advStudent) return showFeeAlert('Pick a student first.', true);
        const creditId = document.getElementById('adv_credit_sel').value;
        const invoiceId = document.getElementById('adv_inv_sel').value;
        const amt = (document.getElementById('adv_amt').value || '').trim();
        if (!creditId || !invoiceId || toPaise(amt) <= 0) return showFeeAlert('Choose credit, unpaid bill, and positive amount.', true);

        const payload = {
            student_id: state.advStudent.id,
            allocations: [{ advance_credit_id: creditId, invoice_id: invoiceId, amount: fromPaise(toPaise(amt)) }],
        };
        const { res, body } = await apiJson('/api/desktop/erp/payments/advances/preview', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Advance preview failed.', true);

        state.advPreview = { data: body.data || {}, idemKey: newIdemKey() };
        document.getElementById('adv_confirm_btn').style.display = 'inline-block';
        showFeeAlert('Advance credit utilization preview ready. Click Apply Advance Credit.', false);
    }

    async function confirmAdvanceUtil() {
        if (!state.advPreview) return;
        const btn = document.getElementById('adv_confirm_btn');
        btn.disabled = true;
        try {
            const reqBody = {
                preview_id: state.advPreview.data.preview_id,
                preview_hash: state.advPreview.data.preview_hash,
                idempotency_key: state.advPreview.idemKey,
                confirmed_utilization: true,
            };
            const { res, body } = await apiJson('/api/desktop/erp/payments/advances/utilize', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'Idempotency-Key': state.advPreview.idemKey },
                body: JSON.stringify(reqBody),
            });
            if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Advance utilization failed.', true);
            showFeeAlert('Advance balance applied to fee bill successfully (zero new cash collected).', false);
            state.advPreview = null;
            btn.style.display = 'none';
            await pickAdvStudent(state.advStudent.id);
            await _refreshDashboardSafe();
        } finally {
            btn.disabled = false;
        }
    }

    // ------------------------------------------------------------------
    // 11. Refund, Cancellation & Cheques (Fixed Payloads!)
    // ------------------------------------------------------------------
    async function loadPaymentsForExceptions() {
        const { res, body } = await apiJson('/api/desktop/erp/payments?limit=30');
        if (!res.ok || !body.success) return;
        const rows = (body.data && (body.data.payments || body.data.items)) || [];
        const sel = document.getElementById('exc_pay_sel');
        if (sel) {
            const eligible = rows.filter((p) => p.status === 'COMPLETED' || p.status === 'PARTIALLY_REFUNDED');
            sel.innerHTML = eligible.length
                ? eligible.map((p) => {
                    const pid = p.payment_id || p.id || '';
                    const pAmt = resolvePaymentReceived(p);
                    const pWho = p.payer_name || resolvePaymentStudentName(p) || '';
                    return `<option value="${esc(pid)}">${esc(p.payment_no)} · ${esc(pWho)} · ${fmtAuthINR(pAmt)} (${esc(p.status)})</option>`;
                }).join('')
                : '<option value="">No eligible completed payments</option>';
        }
    }

    async function loadRefunds() {
        const { res, body } = await apiJson('/api/desktop/erp/payments/refunds?limit=30');
        if (!res.ok || !body.success) return;
        const rows = (body.data && (body.data.refunds || body.data.items)) || [];
        const el = document.getElementById('rf-list');
        if (!el) return;
        el.innerHTML = rows.length
            ? rows
                  .map(
                      (r) => `
                  <div style="padding:0.45rem 0; border-bottom:1px solid #e2e8f0;">
                      <strong>${esc(r.refund_no || r.id)}</strong> · ${fmtAuthINR(r.amount ?? r.refund_amount)} · <span class="badge">${esc(r.status)}</span>
                      <div style="margin-top:0.25rem; display:flex; gap:0.35rem; flex-wrap:wrap;">
                          ${cfg().payCaps.refund_approve && !cfg().graceReadOnly && r.status === 'REQUESTED' ? `<button type="button" class="btn btn-primary" style="font-size:0.72rem; padding:0.2rem 0.5rem;" onclick="FeeUI.rfAction('${esc(r.id)}','approve')">Approve</button><button type="button" class="btn btn-secondary" style="font-size:0.72rem; padding:0.2rem 0.5rem;" onclick="FeeUI.rfAction('${esc(r.id)}','reject')">Reject</button>` : ''}
                          ${r.status === 'REQUESTED' && !cfg().graceReadOnly ? `<button type="button" class="btn btn-secondary" style="font-size:0.72rem; padding:0.2rem 0.5rem;" onclick="FeeUI.rfAction('${esc(r.id)}','cancel')">Cancel</button>` : ''}
                          ${cfg().payCaps.refund_complete && !cfg().graceReadOnly && r.status === 'APPROVED' ? `<button type="button" class="btn btn-primary" style="font-size:0.72rem; padding:0.2rem 0.5rem;" onclick="FeeUI.rfComplete('${esc(r.id)}')">Mark Returned Outside ERP</button>` : ''}
                      </div>
                  </div>`
                  )
                  .join('')
            : '<span style="color:#64748b;">No refund requests found.</span>';
    }

    async function submitRefundRequest(e) {
        e.preventDefault();
        const pid = document.getElementById('exc_pay_sel').value;
        if (!pid) return showFeeAlert('Select a payment record first.', true);
        const { res, body } = await apiJson('/api/desktop/erp/payments/refunds', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                payment_id: pid,
                amount: document.getElementById('rf_amt').value.trim(),
                refund_mode: document.getElementById('rf_mode').value,
                reason: document.getElementById('rf_reason').value.trim(),
                idempotency_key: newIdemKey(),
            }),
        });
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Refund request failed.', true);
        showFeeAlert('Refund request submitted (approval required before adjustment).', false);
        e.target.reset();
        await loadRefunds();
    }

    async function rfAction(id, act) {
        const bodyReq = (act === 'reject' || act === 'cancel') ? { reason: prompt(`Reason to ${act} refund:`) || `${act} requested` } : {};
        const { res, body } = await apiJson(`/api/desktop/erp/payments/refunds/${id}/${act}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(bodyReq),
        });
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || `Refund ${act} failed.`, true);
        showFeeAlert(`Refund ${act} completed.`, false);
        await loadRefunds();
    }

    async function rfComplete(id) {
        if (!confirm('Confirm manual refund money was already returned outside ERP?')) return;
        const { res, body } = await apiJson(`/api/desktop/erp/payments/refunds/${id}/complete`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                refund_mode: 'CASH',
                confirmed_refund_paid: true,
                idempotency_key: newIdemKey(),
            }),
        });
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Refund completion failed.', true);
        showFeeAlert('Manual refund recorded and student fee balance adjusted.', false);
        await loadRefunds();
        await _refreshDashboardSafe();
    }

    async function reversePaymentAction(e) {
        e.preventDefault();
        const pid = document.getElementById('exc_pay_sel').value;
        if (!pid) return showFeeAlert('Select a payment record above.', true);
        if (!document.getElementById('rv_confirm').checked) return showFeeAlert('Confirm accounting reversal checkbox first.', true);
        const { res, body } = await apiJson(`/api/desktop/erp/payments/${pid}/reverse`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                reason: document.getElementById('rv_reason').value.trim(),
                confirmed_accounting_reversal: true,
                idempotency_key: newIdemKey(),
            }),
        });
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Reversal failed.', true);
        showFeeAlert('Payment cancelled / reversed and original receipt marked VOID.', false);
        e.target.reset();
        await Promise.all([loadPaymentsForExceptions(), loadReceipts()]);
        await _refreshDashboardSafe();
    }

    async function loadCheques() {
        const { res, body } = await apiJson('/api/desktop/erp/payments/cheques?limit=30');
        if (!res.ok || !body.success) return;
        const rows = (body.data && (body.data.cheques || body.data.items)) || [];
        const el = document.getElementById('cq-list');
        if (!el) return;
        el.innerHTML = rows.length
            ? rows
                  .map(
                      (c) => `
                  <div style="padding:0.45rem 0; border-bottom:1px solid #e2e8f0;">
                      <strong>#${esc(c.cheque_number || c.instrument_ref)}</strong> (${esc(c.bank_name || '')}) · ${fmtAuthINR(c.total_amount ?? c.amount)} · <span class="badge">${esc(c.cheque_status || c.status)}</span>
                      <div style="margin-top:0.25rem; display:flex; gap:0.35rem;">
                          ${cfg().payCaps.cheque_manage && !cfg().graceReadOnly && (c.status === 'PENDING' || c.cheque_status === 'PENDING') ? `<button type="button" class="btn btn-primary" style="font-size:0.72rem; padding:0.2rem 0.5rem;" onclick="FeeUI.cqClear('${esc(c.id || c.payment_id)}')">Confirm Cleared</button> <button type="button" class="btn btn-secondary" style="font-size:0.72rem; padding:0.2rem 0.5rem;" onclick="FeeUI.cqBounce('${esc(c.id || c.payment_id)}')">Mark Bounced</button>` : ''}
                          ${cfg().payCaps.cheque_manage && !cfg().graceReadOnly && (c.status === 'COMPLETED' || c.cheque_status === 'CLEARED') ? `<button type="button" class="btn btn-secondary" style="font-size:0.72rem; padding:0.2rem 0.5rem; color:#b91c1c;" onclick="FeeUI.cqBounce('${esc(c.id || c.payment_id)}')">Post-Clearance Bounce</button>` : ''}
                      </div>
                  </div>`
                  )
                  .join('')
            : '<span style="color:#64748b;">No cheques recorded.</span>';
    }

    async function cqClear(pid) {
        const { res, body } = await apiJson(`/api/desktop/erp/payments/cheques/${pid}/clear`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ idempotency_key: newIdemKey() }),
        });
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Cheque clearance failed.', true);
        showFeeAlert('Cheque cleared and official fee receipt issued.', false);
        await loadCheques();
        await _refreshDashboardSafe();
    }

    async function cqBounce(pid) {
        const rsn = prompt('Mandatory cheque bounce reason:');
        if (!rsn || !rsn.trim()) return;
        const { res, body } = await apiJson(`/api/desktop/erp/payments/cheques/${pid}/bounce`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ reason: rsn.trim(), idempotency_key: newIdemKey() }),
        });
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Cheque bounce failed.', true);
        showFeeAlert('Cheque bounce recorded.', false);
        await loadCheques();
        await _refreshDashboardSafe();
    }

    // ------------------------------------------------------------------
    // 12. Daily Collection & Cashier Closing
    // ------------------------------------------------------------------
    async function previewClosing() {
        const dt = document.getElementById('cl_date').value;
        const { res, body } = await apiJson(`/api/desktop/erp/payments/cashier-closings/preview?business_date=${encodeURIComponent(dt)}`);
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Preview failed.', true);
        const d = body.data || {};
        const cashRecv = d.confirmed_cash_collections ?? d.cash_received ?? d.cash_collected;
        const nonCash = (d.non_cash_summary && d.non_cash_summary.non_cash_total) ?? d.non_cash_received;
        const netDayCash = d.net_day_cash_movement ?? d.expected_closing_cash;
        document.getElementById('cl-preview-box').innerHTML = `Physical Cash Received: <strong>${fmtAuthINR(cashRecv)}</strong> · Non-Cash (UPI/Bank/Cheque): <strong>${fmtAuthINR(nonCash)}</strong> · Net Day Cash Movement: <strong>${fmtAuthINR(netDayCash)}</strong>`;
    }

    async function submitClosing(e) {
        e.preventDefault();
        const op = document.getElementById('cl_opening').value.trim();
        const payload = {
            business_date: document.getElementById('cl_date').value,
            actual_counted_cash: document.getElementById('cl_actual').value.trim(),
            remarks: document.getElementById('cl_remarks').value.trim() || null,
            idempotency_key: newIdemKey(),
        };
        if (op) payload.opening_cash_amount = op;
        const { res, body } = await apiJson('/api/desktop/erp/payments/cashier-closings', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Daily closing submission failed.', true);
        showFeeAlert('Daily cash closing submitted.', false);
        await loadClosings();
    }

    async function loadClosings() {
        const { res, body } = await apiJson('/api/desktop/erp/payments/cashier-closings?limit=20');
        if (!res.ok || !body.success) return;
        const rows = (body.data && (body.data.closings || body.data.items)) || [];
        state.closings = rows;
        const el = document.getElementById('cl-list');
        if (!el) return;
        el.innerHTML = rows.length
            ? rows
                  .map((c) => {
                      const cid = c.closing_id || c.id || '';
                      const openTxt = isMoneyPresent(c.opening_cash_amount) ? fmtAuthINR(c.opening_cash_amount) : 'Not tracked';
                      const cashInTxt = isMoneyPresent(c.confirmed_cash_collections) ? fmtAuthINR(c.confirmed_cash_collections) : 'INR 0.00';
                      const cashRefTxt = isMoneyPresent(c.cash_refunds_outflow) ? fmtAuthINR(c.cash_refunds_outflow) : 'INR 0.00';
                      const expTxt = isMoneyPresent(c.expected_closing_cash) ? fmtAuthINR(c.expected_closing_cash) : 'Not tracked';
                      const actTxt = fmtAuthINR(c.actual_counted_cash);

                      const diffPresent = isMoneyPresent(c.difference_amount);
                      const diffPaise = diffPresent ? toPaise(c.difference_amount) : 0;
                      let diffColor = '#15803d';
                      let diffTag = 'Matched';
                      if (!diffPresent) {
                          diffColor = '#475569';
                          diffTag = 'Not tracked';
                      } else if (diffPaise < 0) {
                          diffColor = '#dc2626';
                          diffTag = `Shortage (${fmtAuthINR(c.difference_amount)})`;
                      } else if (diffPaise > 0) {
                          diffColor = '#d97706';
                          diffTag = `Excess (+${fmtAuthINR(c.difference_amount)})`;
                      } else {
                          diffTag = `Matched (${fmtAuthINR(c.difference_amount)})`;
                      }

                      const reasonTxt = c.closing_remarks || c.approval_remarks || '—';
                      const isSubmitted = String(c.status || '').toUpperCase() === 'SUBMITTED';
                      const stBg = isSubmitted ? '#fef3c7' : '#dcfce7';
                      const stFg = isSubmitted ? '#92400e' : '#15803d';
                      const ownTag = c.is_own_closing ? ' <span class="badge" style="background:#eff6ff; color:#1d4ed8;">Own Closing</span>' : '';
                      const selfAppTag = c.is_self_approved ? ' <span class="badge" style="background:#f3e8ff; color:#6b21a8;">Self-Approved</span>' : '';
                      const appMeta = c.approved_by_name
                          ? ` · Approved By: <strong>${esc(c.approved_by_name)}</strong> (${esc(fmtUiDateTime(c.approved_at))})`
                          : '';
                      const canApprove = Boolean(cfg().payCaps && cfg().payCaps.closings_approve && !cfg().graceReadOnly && isSubmitted);
                      const approveLabel = c.is_own_closing ? 'Approve Own Closing' : 'Approve';

                      return `
                  <div style="padding:0.65rem 0.75rem; border:1px solid #e2e8f0; border-radius:8px; margin-bottom:0.5rem; background:#fff;">
                      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.4rem; margin-bottom:0.35rem;">
                          <span><strong>${esc(c.closing_no || 'Closing')}</strong> · Business Date: <strong>${esc(fmtUiDate(c.business_date))}</strong> · Submitted By: <strong>${esc(c.cashier_name || c.cashier_code || 'Counter')}</strong>${ownTag}</span>
                          <span style="display:flex; gap:0.35rem; align-items:center;">
                              <span class="badge" style="background:${stBg}; color:${stFg}; font-weight:700;">${esc(c.status || '—')}</span>${selfAppTag}
                              ${canApprove ? `<button type="button" class="btn btn-primary" style="font-size:0.75rem; padding:0.25rem 0.65rem;" onclick="FeeUI.approveClosing('${esc(cid)}')">${approveLabel}</button>` : ''}
                          </span>
                      </div>
                      <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:0.35rem 0.65rem; font-size:0.78rem; color:#334155;">
                          <div>Opening Cash: <strong>${esc(openTxt)}</strong></div>
                          <div>Cash Collected: <strong style="color:#15803d;">${esc(cashInTxt)}</strong></div>
                          <div>Cash Refunds: <strong style="color:#475569;">${esc(cashRefTxt)}</strong></div>
                          <div>Expected Closing Cash: <strong>${esc(expTxt)}</strong></div>
                          <div>Actual Counted Cash: <strong>${esc(actTxt)}</strong></div>
                          <div>Shortage / Excess: <strong style="color:${diffColor};">${esc(diffTag)}</strong></div>
                      </div>
                      <div style="font-size:0.76rem; color:#475569; margin-top:0.3rem;">
                          Difference Reason: <strong>${esc(reasonTxt)}</strong>${appMeta}
                      </div>
                  </div>`;
                  })
                  .join('')
            : '<span style="color:#64748b;">No daily closings submitted yet.</span>';
    }

    async function approveClosing(id) {
        const row = (state.closings || []).find((x) => String(x.closing_id || x.id) === String(id)) || null;
        const isOwn = Boolean(row && row.is_own_closing);
        const payload = { confirmed: true, idempotency_key: newIdemKey() };

        if (isOwn) {
            if (typeof confirm === 'function' && !confirm('You submitted this daily closing yourself. Confirm self-approval of your own daily cash closing?')) {
                return;
            }
            payload.self_approval_confirmed = true;
        }
        if (row && isMoneyPresent(row.difference_amount) && toPaise(row.difference_amount) !== 0 && !row.closing_remarks) {
            const rsn = typeof prompt === 'function' ? prompt('Mandatory reason required for cash shortage / excess:') : '';
            if (!rsn || !rsn.trim()) return showFeeAlert('Difference reason is required before approving a non-zero cash variance.', true);
            payload.approval_remarks = rsn.trim();
        }

        let { res, body } = await apiJson(`/api/desktop/erp/payments/cashier-closings/${id}/approve`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (!res.ok && body && body.error && body.error.code === 'SELF_APPROVAL_CONFIRMATION_REQUIRED') {
            if (typeof confirm === 'function' && !confirm('You submitted this daily closing yourself. Confirm self-approval of your own daily cash closing?')) {
                return;
            }
            payload.self_approval_confirmed = true;
            ({ res, body } = await apiJson(`/api/desktop/erp/payments/cashier-closings/${id}/approve`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            }));
        }
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Closing approval failed.', true);
        showFeeAlert(isOwn ? 'Own daily cash closing self-approved.' : 'Daily cash closing approved.', false);
        await loadClosings();
        await _refreshDashboardSafe();
    }

    async function runCollectionReport() {
        const name = document.getElementById('pr_name').value;
        const qs = new URLSearchParams({
            limit: '100',
            from_date: document.getElementById('pr_from').value,
            to_date: document.getElementById('pr_to').value,
        });
        const { res, body } = await apiJson(`/api/desktop/erp/payments/reports/${name}?` + qs.toString());
        if (!res.ok || !body.success) return showFeeAlert((body.error && body.error.message) || 'Report failed.', true);
        const d = body.data || {};
        document.getElementById('pr-summary').innerHTML = Object.entries(d.summary || {})
            .filter(([, v]) => typeof v !== 'object')
            .map(([k, v]) => `<span class="badge" style="margin-right:0.4rem;">${esc(k.replace(/_/g, ' '))}: ${esc(v)}</span>`)
            .join('');
        const items = d.items || d.rows || [];
        if (!items.length) {
            document.getElementById('pr-tbody').innerHTML = '<tr><td>No collection entries for selected dates.</td></tr>';
            return;
        }
        const cols = Object.keys(items[0]).filter((k) => typeof items[0][k] !== 'object');
        const rows = items.map((it) => cols.map((c) => String(it[c] ?? '')));
        state.payRep = { cols, rows, title: `Collection Report — ${name.toUpperCase()}` };
        document.getElementById('pr-thead').innerHTML = `<tr>${cols.map((c) => `<th style="padding:0.45rem;">${esc(c.replace(/_/g, ' ').toUpperCase())}</th>`).join('')}</tr>`;
        document.getElementById('pr-tbody').innerHTML = rows
            .map((r) => `<tr>${r.map((v) => `<td style="padding:0.42rem; border-bottom:1px solid #e2e8f0;">${esc(v)}</td>`).join('')}</tr>`)
            .join('');
    }

    function exportCollectionReport(fmt) {
        if (!state.payRep.cols.length) return showFeeAlert('Run report first.', true);
        return fmt === 'xlsx'
            ? window.ErpDocs.exportTableXLSX('CollectionReport', state.payRep.cols, state.payRep.rows, 'collection_report.xlsx')
            : window.ErpDocs.exportBrandedTablePDF(state.payRep.title, 'Daily & Date-Range Collection', state.payRep.cols, state.payRep.rows, 'collection_report.pdf');
    }

    function exportDueReport(fmt) {
        if (!state.dueRep.cols.length) return showFeeAlert('Load due fees list first.', true);
        return fmt === 'xlsx'
            ? window.ErpDocs.exportTableXLSX('DueFees', state.dueRep.cols, state.dueRep.rows, 'due_fees.xlsx')
            : window.ErpDocs.exportBrandedTablePDF(state.dueRep.title, 'Pending Fee Balances', state.dueRep.cols, state.dueRep.rows, 'due_fees.pdf');
    }

    function pickGenStudent(sid) {
        invalidateInvoicePreview();
        const sidEl = document.getElementById('gen_stu_id');
        const dropEl = document.getElementById('gen_picker_drop');
        const searchEl = document.getElementById('gen_stu_search');
        const badgeEl = document.getElementById('gen_stu_selected_badge');
        if (sidEl) sidEl.value = sid;
        if (dropEl) dropEl.style.display = 'none';
        const stu =
            (state.pickerStudentsById && state.pickerStudentsById[sid]) ||
            (state.lastSearchResults.students || []).find((s) => s.id === sid);
        if ((document.getElementById('gen_mode') || {}).value === 'selected') {
            state.genSelectedStudents[sid] = stu ? (stu.full_name || stu.student_code || sid) : sid;
            if (sidEl) sidEl.value = '';
            if (searchEl) searchEl.value = '';
            renderGenSelectedStudents();
            return;
        }
        if (stu) {
            const codeLabel = stu.student_code || stu.admission_no || '';
            if (searchEl) searchEl.value = `${stu.full_name} (${codeLabel})`;
            if (badgeEl) {
                const enr = stu.current_enrollment || {};
                const clsTxt = enr.class_code || enr.class_name || '';
                badgeEl.textContent = `Selected: ${codeLabel}${clsTxt ? ' · ' + clsTxt : ''}`;
                badgeEl.style.display = 'block';
            }
        }
    }

    function renderGenSelectedStudents() {
        const badge = document.getElementById('gen_stu_selected_badge');
        if (!badge) return;
        const entries = Object.entries(state.genSelectedStudents);
        badge.style.display = entries.length ? 'block' : 'none';
        badge.innerHTML = entries.map(([sid, name]) => `<span>${esc(name)} <button type="button" onclick="FeeUI.removeGenSelectedStudent('${esc(sid)}')" aria-label="Remove ${esc(name)}">&times;</button></span>`).join(' ');
    }

    function removeGenSelectedStudent(sid) {
        invalidateInvoicePreview();
        delete state.genSelectedStudents[sid];
        renderGenSelectedStudents();
    }

    function invalidateInvoicePreview() {
        state.lastInvGen = null;
        const button = document.getElementById('gen_confirm_btn');
        if (button) button.style.display = 'none';
    }

    function exportStudentStatement(fmt) {
        if (!state.lastStatementBundle) {
            return showFeeAlert('Select a student in Fee History first to export their statement.', true);
        }
        const b = state.lastStatementBundle;
        const code = (b.student && (b.student.admission_no || b.student.student_code)) || 'student';
        if (fmt === 'xlsx') {
            return window.ErpDocs.exportTableXLSX(
                'StudentStatement',
                ['Month/Year', 'Session', 'Bill No', 'Issue Date', 'Fee Particulars', 'Gross Demand', 'Initial Concession', 'Additional Rebates', 'Total Discounts', 'Net Bill', 'Actual Paid', 'Adv Adjusted', 'Total Settled', 'Balance', 'Receipts & Dates', 'Status'],
                (b.rows || []).map((r) => [
                    r.billing_period, r.academic_year_code, r.invoice_no, r.issue_date, r.fee_heads_label,
                    r.gross_amount ?? r.billed_amount, r.initial_concession_amount, r.rebate_amount, r.total_concession_and_rebates,
                    r.billed_amount, r.paid_amount, r.adjusted_amount, r.settled_amount,
                    r.outstanding_amount, r.receipt_dates_label, r.status,
                ]),
                `fee_statement_${code}.xlsx`
            );
        }
        return window.ErpDocs.exportStudentStatementPDF(
            b,
            `fee_statement_${code}.pdf`,
            { printPreview: fmt === 'print' }
        );
    }

    window.FeeUI = {
        initFeeManagement,
        switchFeeSection,
        loadFeeDashboard,
        loadPaymentsForExceptions,
        loadRefunds,
        loadCheques,
        loadClosings,
        loadFeeDashboard,
        onDashboardFilterChange,
        resetDashboardFilters,
        openDueFeesFromDashboard,
        manualRefreshCache,
        scheduleCollectSearch,
        runCollectSearch,
        selectStudentForCollect,
        selectGuardianGroup,
        switchCollectScope,
        openAddSupplementaryCharge,
        loadFamilyByGuardianId: (gid) => loadLiveCollectFinancials(null, gid),
        toggleSiblingCheck,
        toggleInvoiceAlloc,
        onAllocInputChange,
        onPrimaryAmountInput,
        autoAllocateFromAmount,
        updateCollectSummaryBar,
        toggleCalendarPeriodDetail,
        toggleCalendarInvoiceAlloc,
        toggleCustomMonthCheck,
        toggleCustomPeriodMultiInvoices,
        switchCalendarSession,
        toggleZeroDueAdvanceForm,
        invalidateAdvanceOnlyPreview,
        previewAdvanceOnlyDeposit,
        confirmAdvanceOnlyDeposit,
        renderCollectFeeCalendar,
        quickSelectFees,
        updateExcessAdvanceNotice,
        invalidatePaymentPreview,
        invalidateInvoicePreview,
        onRebateInput,
        applyRebateToSelectedInvoice,
        onPaymentModeChange,
        previewManualPayment: previewManualPaymentWithAdvanceCheck,
        confirmManualPayment,
        reconcilePaymentStatus,
        quickSearchPicker,
        pickHistoryStudent,
        clearHistoryStudent,
        onHistDateFilterChange,
        onHistSinceAdmissionToggle,
        loadFeeHistory,
        exportStudentStatement,
        loadReceipts,
        downloadReceiptPDF,
        openShareModal,
        closeShareModal,
        onShareRecipientPick,
        onShareGuardianNameEdit,
        updateSharePhonePreview,
        resetShareDefaultMessage,
        copyShareMessage,
        triggerShareChannel,
        loadDueFeesReport,
        exportDueReport,
        addCustomWizardRow,
        removeCustomWizardRow,
        previewGuidedSetup,
        saveGuidedSetup,
        onWizardContextChange,
        loadDraftIntoWizard,
        cancelDraftEdit,
        createCustomFeeHead,
        fsAction,
        openStructureModal,
        retryStructureModalLoad,
        closeStructureModal,
        submitStructureRevisionModal,
        previewCopyStructureModal,
        confirmCopyStructureModal,
        generateAllSessionMonths,
        confirmGenerateAllSessionMonths,
        cancelGenerateAllSessionMonths,
        clearFeeAlert,
        createBillingPeriod,
        onBillingPeriodTypeChange,
        onBillingPeriodFieldChange,
        populateGenPeriodDropdown,
        populateGenSectionDropdown,
        onGenPeriodChange,
        onGenIssueDateChange,
        onGenDueDateChange,
        onGenStudentSearchInput,
        saveBillingPolicy,
        toggleGenScope: toggleGenScopeUnified,
        refreshGenBillingContext,
        handleGuidanceAction,
        previewInvoiceGen,
        executeInvoiceGen,
        retryFailedInvoiceBatches,
        loadInvoices,
        downloadInvoicePDF,
        voidInvoice,
        pickGenStudent,
        removeGenSelectedStudent,
        pickConcStudent,
        saveStudentAssignment,
        saveConcession,
        concAction,
        pickAdvStudent,
        previewAdvanceUtil,
        confirmAdvanceUtil,
        submitRefundRequest,
        rfAction,
        rfComplete,
        reversePaymentAction,
        cqClear,
        cqBounce,
        previewClosing,
        submitClosing,
        approveClosing,
        runCollectionReport,
        exportCollectionReport,
        state,
    };

    if (typeof document !== 'undefined') {
        document.addEventListener('DOMContentLoaded', initFeeManagement);
    }
})();
