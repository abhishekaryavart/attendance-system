/* Reusable Student-Specific Supplementary / Additional Charge Modal (Step 14.4G.17B) */
(function () {
    'use strict';

    const state = {
        student: null,
        candidateStudents: [],
        sessions: [],
        periods: [],
        feeHeads: [],
        previewData: null,
        idemKey: null,
        inFlight: false,
        onConfirmed: null,
        showOpenCollectAfterConfirm: false,
    };

    function esc(v) {
        if (window.ErpDocs && typeof window.ErpDocs.escHtml === 'function') {
            return window.ErpDocs.escHtml(v);
        }
        return String(v === null || v === undefined ? '' : v)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function genIdemKey() {
        if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
            return 'supp-' + crypto.randomUUID();
        }
        return 'supp-' + Date.now() + '-' + Math.random().toString(16).slice(2, 10);
    }

    async function apiJson(url, opts) {
        const res = await fetch(url, opts || {});
        const text = await res.text();
        let body = {};
        try { body = text ? JSON.parse(text) : {}; } catch (_) { body = { ok: false, success: false, error: { message: text || 'Unexpected response' } }; }
        return { res, body };
    }

    function getCurrentSchoolMonthPrefix() {
        const tz = (window.ErpDocs && typeof window.ErpDocs.getSchoolTimeZone === 'function')
            ? window.ErpDocs.getSchoolTimeZone(null)
            : 'Asia/Kolkata';
        try {
            const iso = new Intl.DateTimeFormat('en-CA', { timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date());
            return String(iso).slice(0, 7);
        } catch (_) {
            const d = new Date();
            return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0');
        }
    }

    function showModalAlert(msg, isErr) {
        const el = document.getElementById('sup_alert');
        if (!el) return;
        if (!msg) { el.style.display = 'none'; el.textContent = ''; return; }
        el.style.display = 'block';
        el.textContent = msg;
        el.style.background = isErr ? '#fef2f2' : '#f0fdf4';
        el.style.color = isErr ? '#991b1b' : '#166534';
        el.style.border = isErr ? '1px solid #fca5a5' : '1px solid #86efac';
    }

    function invalidatePreview() {
        state.previewData = null;
        state.idemKey = null;
        const pBox = document.getElementById('sup_preview_box');
        if (pBox) { pBox.style.display = 'none'; pBox.innerHTML = ''; }
        const cBtn = document.getElementById('sup_confirm_btn');
        if (cBtn) { cBtn.style.display = 'none'; cBtn.disabled = false; }
    }

    function renderStudentReadonly() {
        const box = document.getElementById('sup_student_readonly');
        const s = state.student;
        if (!box || !s) return;
        const enr = s.current_enrollment || {};
        const name = s.full_name || s.student_name || 'Student';
        const code = s.student_code || '—';
        const adm = s.admission_no || '—';
        const cls = enr.class_name || enr.class_code || s.class_name || '—';
        const sec = enr.section_name || s.section_name || '';
        const roll = enr.roll_no || s.roll_no || '';
        const ses = enr.academic_year_code || s.academic_year_code || '';
        box.innerHTML = `
            <div><strong>${esc(name)}</strong> <span style="margin-left:0.35rem; font-size:0.75rem; background:#dbeafe; color:#1e40af; padding:0.12rem 0.45rem; border-radius:999px; font-weight:700;">${esc(s.status || s.student_status || 'ACTIVE')}</span></div>
            <div style="color:#475569; margin-top:0.2rem;">
                Student ID: <strong>${esc(code)}</strong> · Adm No: <strong>${esc(adm)}</strong>
                · Class: <strong>${esc(cls)} ${esc(sec)}</strong>${roll ? ` · Roll: <strong>${esc(roll)}</strong>` : ''}
                ${ses ? ` · Session: <strong>${esc(ses)}</strong>` : ''}
            </div>
        `;
    }

    function renderSessionsDropdown(preferredAyId) {
        const sel = document.getElementById('sup_ay');
        if (!sel) return;
        const eligible = (state.sessions || []).filter((s) => s && s.id && String(s.status || '').toUpperCase() !== 'CLOSED');
        if (!eligible.length) {
            sel.innerHTML = '<option value="">-- No Open Academic Session --</option>';
            return;
        }
        let targetId = '';
        if (preferredAyId && eligible.some((s) => String(s.id) === String(preferredAyId))) {
            targetId = String(preferredAyId);
        } else {
            const act = eligible.find((s) => String(s.status || '').toUpperCase() === 'ACTIVE' || !!s.is_current) || eligible[0];
            targetId = String(act.id);
        }
        sel.innerHTML = eligible.map((s) => `<option value="${esc(s.id)}" ${String(s.id) === targetId ? 'selected' : ''}>${esc(s.name || s.year_code || 'Session')} (${esc(s.status || '')})</option>`).join('');
    }

    async function ensurePeriodsLoadedForSession(ayId) {
        if (!ayId) return;
        const hasAny = (state.periods || []).some((p) => p && String(p.academic_year_id) === String(ayId));
        if (hasAny) return;
        try {
            const { res, body } = await apiJson(`/api/desktop/erp/billing/billing-periods?academic_year_id=${encodeURIComponent(ayId)}&limit=100`);
            if (res.ok && body.success && Array.isArray(body.data && body.data.billing_periods)) {
                const seen = new Set((state.periods || []).map((x) => String(x.id)));
                body.data.billing_periods.forEach((bp) => {
                    if (bp && bp.id && !seen.has(String(bp.id))) state.periods.push(bp);
                });
            }
        } catch (_) {}
    }

    function renderPeriodsDropdown() {
        const ayEl = document.getElementById('sup_ay');
        const pEl = document.getElementById('sup_period');
        if (!ayEl || !pEl) return;
        const ayId = String(ayEl.value || '');
        const activePeriods = (state.periods || []).filter((p) => p && p.id && p.is_active !== false && String(p.academic_year_id) === ayId);
        if (!activePeriods.length) {
            pEl.innerHTML = '<option value="">-- No Billing Period Configured --</option>';
            return;
        }
        const currPrefix = getCurrentSchoolMonthPrefix();
        const currMatch =
            activePeriods.find((p) => String(p.period_code || '').slice(0, 7) === currPrefix)
            || activePeriods.find((p) => String(p.start_date || '').slice(0, 7) === currPrefix)
            || activePeriods[0];
        const defId = currMatch ? String(currMatch.id) : '';
        pEl.innerHTML = activePeriods
            .map((p) => `<option value="${esc(p.id)}" ${String(p.id) === defId ? 'selected' : ''}>${esc(p.name || p.period_code)} (${esc(p.period_code)})</option>`)
            .join('');
    }

    function renderHeadsDropdown() {
        const hEl = document.getElementById('sup_head');
        if (!hEl) return;
        const eligible = (state.feeHeads || []).filter((h) => h && h.id && h.is_active !== false && String(h.category || '').toUpperCase() !== 'ADMISSION');
        if (!eligible.length) {
            hEl.innerHTML = '<option value="">-- No Eligible Active Fee Head Found --</option>';
            return;
        }
        const sorted = eligible.slice().sort((a, b) => {
            const rank = (x) => {
                const c = String(x.category || '').toUpperCase();
                if (c === 'OTHER' || String(x.frequency || '').toUpperCase() === 'CUSTOM') return 0;
                if (c === 'SPORTS' || c === 'EXAM' || c === 'LAB' || c === 'LIBRARY') return 1;
                return 2;
            };
            const d = rank(a) - rank(b);
            return d !== 0 ? d : String(a.name || '').localeCompare(String(b.name || ''));
        });
        hEl.innerHTML = sorted
            .map((h) => `<option value="${esc(h.id)}">${esc(h.name)} (${esc(h.category)} · ${esc(h.frequency)})</option>`)
            .join('');
    }

    async function ensureMasterDataLoaded(passed) {
        state.sessions = Array.isArray(passed && passed.sessions) ? passed.sessions.slice() : [];
        state.periods = Array.isArray(passed && passed.periods) ? passed.periods.slice() : [];
        state.feeHeads = Array.isArray(passed && passed.feeHeads) ? passed.feeHeads.slice() : [];

        if (!state.sessions.length && window.ErpCentralCache) {
            try {
                const master = await window.ErpCentralCache.getMaster();
                if (master) {
                    if (Array.isArray(master.academic_sessions)) state.sessions = master.academic_sessions.slice();
                    if (Array.isArray(master.billing_periods)) state.periods = master.billing_periods.slice();
                    if (Array.isArray(master.fee_heads)) state.feeHeads = master.fee_heads.slice();
                }
            } catch (_) {}
        }
        const calls = [];
        if (!state.sessions.length) calls.push(apiJson('/api/desktop/erp/academics/sessions?limit=100').then(({ res, body }) => { const d = body && body.data; const list = Array.isArray(d) ? d : ((d && (d.sessions || d.academic_sessions || d.academic_years || d.items)) || []); if (res.ok && body.success && Array.isArray(list)) state.sessions = list; }));
        if (!state.feeHeads.length) calls.push(apiJson('/api/desktop/erp/billing/fee-heads?limit=100').then(({ res, body }) => { if (res.ok && body.success && Array.isArray(body.data && body.data.fee_heads)) state.feeHeads = body.data.fee_heads; }));
        if (!state.periods.length) calls.push(apiJson('/api/desktop/erp/billing/billing-periods?limit=100').then(({ res, body }) => { if (res.ok && body.success && Array.isArray(body.data && body.data.billing_periods)) state.periods = body.data.billing_periods; }));
        if (calls.length) await Promise.all(calls);
    }

    async function open(opts) {
        const cfg = opts || {};
        const candidates = Array.isArray(cfg.candidateStudents) && cfg.candidateStudents.length
            ? cfg.candidateStudents
            : (cfg.student ? [cfg.student] : []);
        if (!candidates.length) {
            return;
        }
        state.candidateStudents = candidates;
        state.student = cfg.student || candidates[0];
        state.onConfirmed = typeof cfg.onConfirmed === 'function' ? cfg.onConfirmed : null;
        state.showOpenCollectAfterConfirm = !!cfg.showOpenCollectAfterConfirm;
        state.inFlight = false;
        invalidatePreview();
        showModalAlert('', false);

        const sBox = document.getElementById('sup_success_box');
        if (sBox) { sBox.style.display = 'none'; sBox.innerHTML = ''; }
        const colBtn = document.getElementById('sup_open_collect_btn');
        if (colBtn) colBtn.style.display = 'none';
        const pBtn = document.getElementById('sup_preview_btn');
        if (pBtn) { pBtn.style.display = 'inline-block'; pBtn.disabled = false; }

        ['sup_desc', 'sup_amount', 'sup_reason'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.value = '';
        });

        const pickWrap = document.getElementById('sup_student_picker_wrap');
        const pickSel = document.getElementById('sup_student_sel');
        if (pickWrap && pickSel) {
            if (candidates.length > 1) {
                pickWrap.style.display = 'block';
                const activeId = String((state.student && (state.student.student_id || state.student.id)) || '');
                pickSel.innerHTML = candidates.map((s) => {
                    const sid = String(s.student_id || s.id || '');
                    const label = `${s.full_name || s.student_name || 'Student'} (${s.admission_no || s.student_code || ''})`;
                    return `<option value="${esc(sid)}" ${sid === activeId ? 'selected' : ''}>${esc(label)}</option>`;
                }).join('');
            } else {
                pickWrap.style.display = 'none';
                pickSel.innerHTML = '';
            }
        }
        renderStudentReadonly();

        const modal = document.getElementById('supp-charge-modal');
        if (modal) modal.style.display = 'flex';

        await ensureMasterDataLoaded(cfg);
        const stuEnr = state.student.current_enrollment || {};
        renderSessionsDropdown(cfg.academicYearId || stuEnr.academic_year_id || '');
        const ayEl = document.getElementById('sup_ay');
        if (ayEl && ayEl.value) await ensurePeriodsLoadedForSession(ayEl.value);
        renderPeriodsDropdown();
        renderHeadsDropdown();
    }

    function onStudentSwitch() {
        const pickSel = document.getElementById('sup_student_sel');
        if (!pickSel) return;
        const sid = String(pickSel.value || '');
        const found = state.candidateStudents.find((s) => String(s.student_id || s.id || '') === sid);
        if (found) {
            state.student = found;
            renderStudentReadonly();
            const stuEnr = found.current_enrollment || {};
            if (stuEnr.academic_year_id) renderSessionsDropdown(stuEnr.academic_year_id);
            invalidatePreview();
        }
    }

    async function onSessionChange() {
        invalidatePreview();
        const ayEl = document.getElementById('sup_ay');
        if (ayEl && ayEl.value) await ensurePeriodsLoadedForSession(ayEl.value);
        renderPeriodsDropdown();
    }

    function close() {
        if (state.inFlight) return;
        invalidatePreview();
        const modal = document.getElementById('supp-charge-modal');
        if (modal) modal.style.display = 'none';
    }

    async function preview(e) {
        if (e && typeof e.preventDefault === 'function') e.preventDefault();
        if (state.inFlight) return;
        showModalAlert('', false);
        const s = state.student;
        const stuId = String((s && (s.student_id || s.id)) || '');
        const ayId = String((document.getElementById('sup_ay') || {}).value || '');
        const bpId = String((document.getElementById('sup_period') || {}).value || '');
        const fhId = String((document.getElementById('sup_head') || {}).value || '');
        const desc = String((document.getElementById('sup_desc') || {}).value || '').trim();
        const amt = String((document.getElementById('sup_amount') || {}).value || '').trim();
        const reason = String((document.getElementById('sup_reason') || {}).value || '').trim();

        if (!stuId) return showModalAlert('Select a student first.', true);
        if (!ayId) return showModalAlert('Select an open Academic Session.', true);
        if (!bpId) return showModalAlert('Select a configured Billing Month.', true);
        if (!fhId) return showModalAlert('Select an approved active Fee Head.', true);
        if (desc.length < 3) return showModalAlert('Enter a charge description (at least 3 characters).', true);
        if (!amt || Number(amt) <= 0) return showModalAlert('Enter an amount greater than 0.00.', true);

        const pBtn = document.getElementById('sup_preview_btn');
        if (pBtn) pBtn.disabled = true;
        state.inFlight = true;
        try {
            const payload = {
                student_id: stuId,
                academic_year_id: ayId,
                billing_period_id: bpId,
                fee_head_id: fhId,
                description: desc,
                amount: amt,
            };
            if (reason) payload.reason = reason;
            const { res, body } = await apiJson('/api/desktop/erp/billing/invoices/supplementary/preview', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });
            if (!res.ok || !body.success) {
                const errCode = (body.error && body.error.code) || '';
                if (res.status === 404 || errCode === 'NOT_FOUND') {
                    return showModalAlert('Additional Charge endpoint is not available on the connected ERP backend yet. No bill was created.', true);
                }
                return showModalAlert((body.error && body.error.message) || 'Could not preview additional charge.', true);
            }
            const d = body.data || {};
            state.previewData = d;
            state.idemKey = genIdemKey();

            const pBox = document.getElementById('sup_preview_box');
            if (pBox) {
                pBox.style.display = 'block';
                pBox.innerHTML = `
                    <div style="font-weight:700; color:#1e3a8a; margin-bottom:0.35rem;">Charge Preview — ${esc(d.billing_period_name || d.billing_period)} (${esc(d.academic_year_code || '')})</div>
                    <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:0.45rem; margin-bottom:0.45rem;">
                        <div><small style="color:#475569; display:block;">Existing Month Due</small><strong>INR ${esc(d.existing_period_outstanding)}</strong></div>
                        <div><small style="color:#475569; display:block;">Additional Charge</small><strong style="color:#1d4ed8;">+ INR ${esc(d.additional_charge_amount)}</strong></div>
                        <div><small style="color:#475569; display:block;">Revised Month Payable</small><strong style="color:#b91c1c;">INR ${esc(d.revised_period_outstanding)}</strong></div>
                        <div><small style="color:#475569; display:block;">Revised Total Outstanding</small><strong>INR ${esc(d.revised_total_outstanding)}</strong></div>
                    </div>
                    <div style="font-size:0.78rem; color:#334155;">
                        <strong>Fee Head:</strong> ${esc((d.fee_head && d.fee_head.name) || '')} · <strong>Description:</strong> ${esc(d.description || '')}
                        ${d.reason ? ` · <strong>Reason:</strong> ${esc(d.reason)}` : ''}
                    </div>
                    <div style="margin-top:0.35rem; font-size:0.76rem; color:#92400e; background:#fffbeb; border:1px solid #fde68a; border-radius:4px; padding:0.35rem 0.5rem;">
                        Note: Confirming creates an official supplementary fee bill under this student and billing month (never advance credit). If fee collection is cancelled later, this bill remains payable until collected or voided by an admin.
                    </div>
                `;
            }
            const cBtn = document.getElementById('sup_confirm_btn');
            if (cBtn) { cBtn.style.display = 'inline-block'; cBtn.disabled = false; }
        } catch (err) {
            showModalAlert((err && err.message) || 'Backend error during charge preview.', true);
        } finally {
            state.inFlight = false;
            if (pBtn) pBtn.disabled = false;
        }
    }

    async function confirm() {
        if (state.inFlight) return;
        if (!state.previewData || !state.previewData.preview_id) {
            return showModalAlert('Preview the additional charge before confirming.', true);
        }
        const cBtn = document.getElementById('sup_confirm_btn');
        const pBtn = document.getElementById('sup_preview_btn');
        if (cBtn) cBtn.disabled = true;
        if (pBtn) pBtn.disabled = true;
        state.inFlight = true;
        showModalAlert('', false);
        try {
            const payload = {
                preview_id: state.previewData.preview_id,
                preview_hash: state.previewData.preview_hash,
                idempotency_key: state.idemKey || genIdemKey(),
            };
            const { res, body } = await apiJson('/api/desktop/erp/billing/invoices/supplementary/generate', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });
            if (!res.ok || !body.success) {
                if (res.status === 404 || ((body.error && body.error.code) === 'NOT_FOUND')) {
                    showModalAlert('Additional Charge endpoint is not available on the connected ERP backend yet. No bill was created.', true);
                    if (cBtn) cBtn.style.display = 'none';
                    return;
                }
                showModalAlert((body.error && body.error.message) || 'Failed to issue supplementary charge.', true);
                if (cBtn) cBtn.disabled = false;
                return;
            }
            const data = body.data || {};
            const inv = data.invoice || (data.invoices && data.invoices[0]) || {};
            const pBox = document.getElementById('sup_preview_box');
            if (pBox) pBox.style.display = 'none';
            if (cBtn) cBtn.style.display = 'none';

            const sBox = document.getElementById('sup_success_box');
            if (sBox) {
                sBox.style.display = 'block';
                sBox.innerHTML = `
                    <strong>Supplementary Bill Issued:</strong> ${esc(inv.invoice_no || 'Created')}
                    · Amount: <strong>INR ${esc(inv.total_amount || state.previewData.amount)}</strong>
                    · Period: <strong>${esc(inv.billing_period || state.previewData.billing_period)}</strong>
                    (${esc(inv.status || 'ISSUED')})
                `;
            }
            if (state.showOpenCollectAfterConfirm) {
                const colBtn = document.getElementById('sup_open_collect_btn');
                if (colBtn) colBtn.style.display = 'inline-block';
            }
            state.previewData = null;
            state.idemKey = null;
            if (state.onConfirmed) {
                try { await state.onConfirmed(data, state.student); } catch (_) {}
            }
        } catch (err) {
            showModalAlert((err && err.message) || 'Failed to confirm additional charge.', true);
            if (cBtn) cBtn.disabled = false;
        } finally {
            state.inFlight = false;
            if (pBtn) pBtn.disabled = false;
        }
    }

    function openInCollect() {
        const s = state.student;
        const sid = s && (s.student_id || s.id);
        if (!sid) return;
        window.location.href = `/erp/payments?student_id=${encodeURIComponent(sid)}`;
    }

    window.ErpSuppChargeModal = {
        open,
        close,
        onStudentSwitch,
        onSessionChange,
        invalidatePreview,
        preview,
        confirm,
        openInCollect,
    };
})();
