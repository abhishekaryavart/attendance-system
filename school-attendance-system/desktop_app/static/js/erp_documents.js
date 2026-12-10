/**
 * erp_documents.js — Client-Side ERP PDF (jsPDF), Excel (SheetJS), Canvas Photo Compression & Print Helpers
 * Strictly runs client-side in the desktop portal; zero server-side PDF/Excel generation.
 */

(function () {
    const _cache = { branding: null, settings: null };

    async function loadSchoolBrandingInfo() {
        if (_cache.branding && _cache.settings) {
            return { branding: _cache.branding, settings: _cache.settings };
        }
        try {
            const [sRes, bRes] = await Promise.all([
                fetch('/api/desktop/erp/school/settings'),
                fetch('/api/desktop/erp/school/settings/report-branding'),
            ]);
            if (sRes.ok) {
                const sBody = await sRes.json();
                _cache.settings = (sBody.data && sBody.data.settings) || {};
            }
            if (bRes.ok) {
                const bBody = await bRes.json();
                _cache.branding = (bBody.data && bBody.data.report_branding) || {};
            }
        } catch (e) {
            console.warn('Branding fetch skipped:', e);
        }
        return { branding: _cache.branding || {}, settings: _cache.settings || {} };
    }

    function applyBrandedHeader(doc, title, subtitle, info) {
        const s = (info && info.settings) || {};
        const b = (info && info.branding) || {};
        const schoolName = s.school_name || b.school_name || 'School ERP Report';
        const line2Parts = [];
        if (s.address_display) line2Parts.push(s.address_display);
        if (b.show_udise_code !== false && s.udise_code) line2Parts.push('UDISE: ' + s.udise_code);
        if (b.show_affiliation_details !== false && s.affiliation_board) {
            line2Parts.push(s.affiliation_board + (s.affiliation_no ? ' (' + s.affiliation_no + ')' : ''));
        }
        if (b.show_contact_info !== false && (s.official_phone || s.official_email)) {
            line2Parts.push([s.official_phone, s.official_email].filter(Boolean).join(' | '));
        }

        doc.setFontSize(14);
        doc.setTextColor(30, 58, 138);
        doc.text(String(schoolName), 14, 15);

        let y = 21;
        if (b.report_header_text) {
            doc.setFontSize(9);
            doc.setTextColor(71, 85, 105);
            doc.text(String(b.report_header_text), 14, y);
            y += 5;
        }
        if (line2Parts.length) {
            doc.setFontSize(8.5);
            doc.setTextColor(100, 116, 139);
            doc.text(line2Parts.join(' · ').slice(0, 130), 14, y);
            y += 6;
        }

        doc.setDrawColor(203, 213, 225);
        doc.line(14, y, doc.internal.pageSize.getWidth() - 14, y);
        y += 7;

        doc.setFontSize(12);
        doc.setTextColor(15, 23, 42);
        doc.text(String(title || 'ERP Document'), 14, y);
        y += 5;
        if (subtitle) {
            doc.setFontSize(9);
            doc.setTextColor(100, 116, 139);
            doc.text(String(subtitle), 14, y);
            y += 5;
        }
        return { startY: y + 2, footerText: b.report_footer_text || '' };
    }

    async function exportBrandedTablePDF(title, subtitle, columns, rows, filename, orientation) {
        if (!window.jspdf || !window.jspdf.jsPDF) {
            alert('jsPDF library is unavailable.');
            return;
        }
        const info = await loadSchoolBrandingInfo();
        const defaultOrient =
            orientation ||
            ((info.branding && info.branding.default_orientation) === 'LANDSCAPE' ? 'l' : 'p');
        const paper = ((info.branding && info.branding.default_paper_size) || 'A4').toLowerCase();
        const doc = new window.jspdf.jsPDF({ orientation: defaultOrient, format: paper });

        const hdr = applyBrandedHeader(doc, title, subtitle, info);
        doc.autoTable({
            head: [columns],
            body: rows,
            startY: hdr.startY,
            styles: { fontSize: 8.5, cellPadding: 2.5 },
            headStyles: { fillColor: [30, 58, 138], textColor: 255 },
        });

        const pageCount = doc.internal.getNumberOfPages();
        for (let i = 1; i <= pageCount; i++) {
            doc.setPage(i);
            const h = doc.internal.pageSize.getHeight();
            doc.setFontSize(8);
            doc.setTextColor(100, 116, 139);
            if (hdr.footerText) doc.text(String(hdr.footerText), 14, h - 8);
            doc.text(`Page ${i} of ${pageCount}`, doc.internal.pageSize.getWidth() - 32, h - 8);
        }

        if (typeof safeDownloadPDF === 'function') {
            await safeDownloadPDF(doc, filename || 'erp_report.pdf');
        } else {
            doc.save(filename || 'erp_report.pdf');
        }
    }

    function formatAddress(addr, fallbackFlat) {
        if (addr && typeof addr === 'object') {
            if (addr.display) return addr.display;
            const parts = [
                addr.address_line_1,
                addr.address_line_2,
                addr.village_or_locality,
                addr.city,
                addr.district,
                addr.state,
                addr.pincode,
                addr.country,
            ].filter(Boolean);
            if (parts.length) return parts.join(', ');
        }
        return fallbackFlat || '—';
    }

    async function exportStudentProfilePDF(studentBundle, filename) {
        if (!window.jspdf || !window.jspdf.jsPDF) {
            alert('jsPDF library is unavailable.');
            return;
        }
        const info = await loadSchoolBrandingInfo();
        const doc = new window.jspdf.jsPDF({ orientation: 'p', format: 'a4' });
        const stu = studentBundle.student || studentBundle || {};
        const hdr = applyBrandedHeader(
            doc,
            `Student Profile — ${stu.full_name || 'Student'}`,
            `Student ID: ${stu.student_code || '—'} | Admission No: ${stu.admission_no || '—'}`,
            info
        );

        const rows = [
            ['Full Name', stu.full_name || '—'],
            ['Student Code', stu.student_code || '—'],
            ['Admission Number', stu.admission_no || '—'],
            ['Status', stu.status || '—'],
            ['Date of Birth / Gender', [stu.date_of_birth, stu.gender].filter(Boolean).join(' / ') || '—'],
            ['Blood Group / Category', [stu.blood_group, stu.category].filter(Boolean).join(' / ') || '—'],
            ['Admission Type', stu.admission_type || 'NEW'],
            ['Previous School / TC No', [stu.previous_school, stu.tc_number].filter(Boolean).join(' | ') || '—'],
            ['Current Address', formatAddress(stu.current_address, stu.address)],
            ['Permanent Address', formatAddress(stu.permanent_address, stu.same_as_current_address ? stu.address : '')],
        ];
        doc.autoTable({
            head: [['Field', 'Value']],
            body: rows,
            startY: hdr.startY,
            styles: { fontSize: 9, cellPadding: 3 },
            headStyles: { fillColor: [30, 58, 138], textColor: 255 },
        });
        if (typeof safeDownloadPDF === 'function') {
            await safeDownloadPDF(doc, filename || `${stu.student_code || 'student'}_profile.pdf`);
        } else {
            doc.save(filename || 'student_profile.pdf');
        }
    }

    async function exportTableXLSX(sheetName, columns, rows, filename) {
        if (!window.XLSX) {
            alert('SheetJS (XLSX) library is unavailable.');
            return;
        }
        const aoa = [columns, ...rows];
        const ws = window.XLSX.utils.aoa_to_sheet(aoa);
        const wb = window.XLSX.utils.book_new();
        window.XLSX.utils.book_append_sheet(wb, ws, String(sheetName || 'Data').slice(0, 31));
        if (typeof safeDownloadXLSX === 'function') {
            await safeDownloadXLSX(wb, filename || 'erp_export.xlsx');
        } else {
            window.XLSX.writeFile(wb, filename || 'erp_export.xlsx');
        }
    }

    /**
     * Compute centered square crop region preserving 1:1 aspect ratio without stretching.
     */
    function computeCenterSquareCrop(srcW, srcH, maxDim) {
        const w = Math.max(0, Number(srcW) || 0);
        const h = Math.max(0, Number(srcH) || 0);
        const cap = Math.max(1, Number(maxDim) || 400);
        if (!w || !h) {
            return { sx: 0, sy: 0, sWidth: 0, sHeight: 0, width: cap, height: cap };
        }
        const side = Math.min(w, h);
        const sx = Math.floor((w - side) / 2);
        const sy = Math.floor((h - side) / 2);
        const target = Math.min(cap, side);
        return { sx, sy, sWidth: side, sHeight: side, width: target, height: target };
    }

    /**
     * Crop center square (passport framing), resize <= 400x400 preserving aspect ratio, and compress JPEG ~30-80 KB.
     */
    async function cropAndCompressSquareCanvas(source, options) {
        const opts = Object.assign({ maxSize: 400, targetMaxBytes: 80 * 1024, filename: 'student_photo.jpg' }, options || {});

        let drawSource = source;
        let srcW = 0;
        let srcH = 0;
        let objUrl = null;
        let baseName = opts.filename || 'student_photo.jpg';

        if (typeof File !== 'undefined' && source instanceof File) {
            if (!source.type || !source.type.startsWith('image/')) return source;
            baseName = (source.name || 'student_photo').replace(/\.[^.]+$/, '') + '.jpg';
            const loaded = await new Promise((resolve, reject) => {
                const img = new Image();
                objUrl = URL.createObjectURL(source);
                img.onload = () => resolve(img);
                img.onerror = () => reject(new Error('Could not decode selected image file.'));
                img.src = objUrl;
            });
            drawSource = loaded;
            srcW = loaded.naturalWidth || loaded.width || 0;
            srcH = loaded.naturalHeight || loaded.height || 0;
        } else if (source) {
            srcW = source.videoWidth || source.naturalWidth || source.width || 0;
            srcH = source.videoHeight || source.naturalHeight || source.height || 0;
        }

        try {
            if (!srcW || !srcH) {
                throw new Error('Source image or camera frame has zero dimensions.');
            }
            const crop = computeCenterSquareCrop(srcW, srcH, opts.maxSize);
            const canvas = document.createElement('canvas');
            canvas.width = crop.width;
            canvas.height = crop.height;
            const ctx = canvas.getContext('2d');
            ctx.fillStyle = '#ffffff';
            ctx.fillRect(0, 0, canvas.width, canvas.height);
            ctx.drawImage(drawSource, crop.sx, crop.sy, crop.sWidth, crop.sHeight, 0, 0, canvas.width, canvas.height);

            let bestBlob = null;
            for (const q of [0.82, 0.72, 0.60, 0.48, 0.36, 0.28]) {
                const blob = await new Promise((r) => canvas.toBlob(r, 'image/jpeg', q));
                if (blob) {
                    bestBlob = blob;
                    if (blob.size <= opts.targetMaxBytes) break;
                }
            }
            if (!bestBlob) {
                throw new Error('Failed to encode compressed JPEG photo.');
            }
            return new File([bestBlob], baseName, { type: 'image/jpeg' });
        } finally {
            if (objUrl) URL.revokeObjectURL(objUrl);
        }
    }

    /**
     * Compress image client-side using HTML5 Canvas targeting targetMaxBytes (~30-80 KB for 400x400 student photo).
     */
    function compressImageCanvas(file, options) {
        const opts = Object.assign({ maxWidth: 400, maxHeight: 400, targetMaxBytes: 80 * 1024 }, options || {});
        return new Promise((resolve) => {
            if (!file || !file.type || !file.type.startsWith('image/')) return resolve(file);
            const img = new Image();
            const objUrl = URL.createObjectURL(file);
            img.onload = async () => {
                URL.revokeObjectURL(objUrl);
                const scale = Math.min(opts.maxWidth / img.width, opts.maxHeight / img.height, 1);
                const canvas = document.createElement('canvas');
                canvas.width = Math.max(1, Math.round(img.width * scale));
                canvas.height = Math.max(1, Math.round(img.height * scale));
                const ctx = canvas.getContext('2d');
                ctx.fillStyle = '#ffffff';
                ctx.fillRect(0, 0, canvas.width, canvas.height);
                ctx.drawImage(img, 0, 0, canvas.width, canvas.height);

                let bestBlob = null;
                for (const q of [0.82, 0.72, 0.60, 0.48, 0.36]) {
                    const blob = await new Promise((r) => canvas.toBlob(r, 'image/jpeg', q));
                    if (blob) {
                        bestBlob = blob;
                        if (blob.size <= opts.targetMaxBytes) break;
                    }
                }
                if (!bestBlob) return resolve(file);
                const base = (file.name || 'photo').replace(/\.[^.]+$/, '');
                resolve(new File([bestBlob], `${base}.jpg`, { type: 'image/jpeg' }));
            };
            img.onerror = () => {
                URL.revokeObjectURL(objUrl);
                resolve(file);
            };
            img.src = objUrl;
        });
    }

    /**
     * Client-side SheetJS preview before backend /import/preview submission.
     */
    async function parseImportSpreadsheetLocal(file, requiredCols, forbiddenCols) {
        if (!window.XLSX) {
            return { ok: false, error: 'SheetJS parser not loaded.' };
        }
        const buf = await file.arrayBuffer();
        const wb = window.XLSX.read(buf, { type: 'array' });
        const firstSheet = wb.SheetNames[0];
        if (!firstSheet) {
            return { ok: false, error: 'Workbook contains no sheets.' };
        }
        const rawRows = window.XLSX.utils.sheet_to_json(wb.Sheets[firstSheet], { header: 1, defval: '' });
        if (!rawRows.length) {
            return { ok: false, error: 'Selected spreadsheet is empty.' };
        }
        const headers = rawRows[0].map((h) => String(h || '').trim().toLowerCase());
        const forbiddenFound = headers.filter((h) => (forbiddenCols || []).includes(h));
        const missingCols = (requiredCols || []).filter((c) => !headers.includes(c));
        const dataRows = rawRows.slice(1).filter((r) => r.some((cell) => String(cell || '').trim() !== ''));

        const seenKeys = new Set();
        const clientIssues = [];
        const admIdx = headers.indexOf('admission_no');
        dataRows.forEach((r, idx) => {
            const rowNum = idx + 2;
            (requiredCols || []).forEach((col) => {
                const cIdx = headers.indexOf(col);
                if (cIdx >= 0 && !String(r[cIdx] || '').trim()) {
                    clientIssues.push({ row: rowNum, field: col, message: `Missing required ${col}` });
                }
            });
            if (admIdx >= 0) {
                const adm = String(r[admIdx] || '').trim().toUpperCase();
                if (adm) {
                    if (seenKeys.has(adm)) {
                        clientIssues.push({ row: rowNum, field: 'admission_no', message: `Duplicate admission_no '${adm}' in file` });
                    }
                    seenKeys.add(adm);
                }
            }
        });

        return {
            ok: forbiddenFound.length === 0 && missingCols.length === 0,
            headers,
            totalRows: dataRows.length,
            previewRows: dataRows.slice(0, 20),
            forbiddenFound,
            missingCols,
            clientIssues,
        };
    }

    function escHtml(val) {
        return String(val === null || val === undefined ? '' : val)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    async function fetchHistoricalLogoDataUrl(logoDownloadUrl) {
        if (!logoDownloadUrl) return null;
        const m = String(logoDownloadUrl).match(/\/api\/erp\/files\/([0-9a-fA-F-]+)\/download/);
        const proxyUrl = m ? `/api/desktop/erp/files/${m[1]}/download` : null;
        if (!proxyUrl) return null;
        try {
            const res = await fetch(proxyUrl);
            if (!res.ok) return null;
            const blob = await res.blob();
            if (!blob || !blob.type || !blob.type.startsWith('image/')) return null;
            return await new Promise((resolve) => {
                const reader = new FileReader();
                reader.onloadend = () => resolve(reader.result);
                reader.onerror = () => resolve(null);
                reader.readAsDataURL(blob);
            });
        } catch (e) {
            return null;
        }
    }

    async function exportInvoicePDF(docData, filename) {
        if (!window.jspdf || !window.jspdf.jsPDF) return alert('jsPDF library is unavailable.');
        const doc = new window.jspdf.jsPDF({ orientation: 'p', format: 'a4' });
        const inv = docData.invoice || docData || {};
        const sch = docData.school || {};
        const stu = docData.student || {};
        const br = sch.branding || {};
        const logoUrl = br.show_logo !== false ? (br.logo_download_url || (br.logo && br.logo.download_url)) : null;
        const logoData = await fetchHistoricalLogoDataUrl(logoUrl);

        let xText = 14;
        if (logoData) {
            try { doc.addImage(logoData, 'PNG', 14, 10, 18, 18); xText = 36; } catch (e) {}
        }
        doc.setFontSize(14); doc.setTextColor(30, 58, 138);
        doc.text(String(sch.school_name || 'Fee Invoice'), xText, 16);
        doc.setFontSize(8.5); doc.setTextColor(100, 116, 139);
        const addr = (sch.address && sch.address.display) || '';
        if (addr) doc.text(addr, xText, 21);
        doc.setFontSize(11); doc.setTextColor(15, 23, 42);
        doc.text(`FEE INVOICE — ${inv.invoice_no || inv.id || ''}`, 14, 34);
        doc.setFontSize(8.5);
        doc.text(`Student: ${stu.student_name || '—'} (${stu.student_code || '—'}) · Class: ${stu.class_name || '—'} ${stu.section_name || ''}`, 14, 40);
        doc.text(`Issue: ${inv.issue_date || '—'} · Due: ${inv.due_date || '—'} · Status: ${inv.status || '—'}`, 14, 45);

        if (String(inv.status || '').toUpperCase() === 'VOID') {
            doc.setFontSize(26); doc.setTextColor(220, 38, 38);
            doc.text('VOID INVOICE', 70, 130, { angle: 25 });
            doc.setTextColor(15, 23, 42);
        }

        const items = docData.items || inv.items || [];
        doc.autoTable({
            head: [['Fee Head', 'Qty', 'Original', 'Discount', 'Net Amount']],
            body: items.map(it => [it.fee_head_name || it.description || '', String(it.quantity ?? 1), String(it.original_amount ?? it.unit_amount ?? '0.00'), String(it.discount_amount ?? '0.00'), String(it.net_amount ?? '0.00')]),
            startY: 51,
            styles: { fontSize: 8.5, cellPadding: 2.5 },
            headStyles: { fillColor: [30, 58, 138], textColor: 255 },
        });
        const y = (doc.lastAutoTable && doc.lastAutoTable.finalY ? doc.lastAutoTable.finalY : 90) + 8;
        doc.setFontSize(9.5);
        doc.text(`Total: INR ${inv.net_amount || inv.total_amount || '0.00'} | Paid: INR ${inv.paid_amount || '0.00'} | Outstanding: INR ${inv.outstanding_amount || '0.00'}`, 14, y);
        if (typeof safeDownloadPDF === 'function') await safeDownloadPDF(doc, filename || `${inv.invoice_no || 'invoice'}.pdf`);
        else doc.save(filename || 'invoice.pdf');
    }

    async function exportReceiptPDF(docData, filename) {
        if (!window.jspdf || !window.jspdf.jsPDF) return alert('jsPDF library is unavailable.');
        const doc = new window.jspdf.jsPDF({ orientation: 'p', format: 'a4' });
        const meta = docData.document_metadata || {};
        const sch = docData.school || {};
        const rct = docData.receipt || {};
        const sp = rct.status_presentation || {};
        const br = sch.branding || {};

        // Never substitute current school branding if historical snapshot is missing
        const logoUrl = (sch.has_historical_branding_snapshot && br.show_logo !== false)
            ? (br.logo_download_url || (br.logo && br.logo.download_url))
            : null;
        const logoData = await fetchHistoricalLogoDataUrl(logoUrl);

        let xText = 14;
        if (logoData) {
            try { doc.addImage(logoData, 'PNG', 14, 10, 18, 18); xText = 36; } catch (e) {}
        }
        doc.setFontSize(14); doc.setTextColor(30, 58, 138);
        doc.text(String(sch.school_name || 'School Receipt'), xText, 16);
        doc.setFontSize(8); doc.setTextColor(100, 116, 139);
        const addr = (sch.address && sch.address.display) || '';
        if (addr) doc.text(String(addr), xText, 21);
        if (!sch.has_historical_branding_snapshot) {
            doc.text('Historical snapshot unavailable — displaying preserved issue metadata only.', xText, 26);
        }

        doc.setFontSize(11); doc.setTextColor(15, 23, 42);
        doc.text(`FEE RECEIPT ${rct.receipt_no || rct.receipt_id || ''} — [${meta.copy_label || 'ORIGINAL'}]`, 14, 34);
        doc.setFontSize(8.5);
        doc.text(`Payment No: ${rct.payment_no || '—'} · Date: ${rct.issued_at || '—'} · Mode: ${rct.payment_mode || '—'} · Receipt Status: ${rct.status || '—'}`, 14, 40);
        const stuName = (rct.student && (rct.student.student_name || rct.student.full_name))
            || (rct.guardian && rct.guardian.full_name)
            || (rct.advance_student && rct.advance_student.student_name)
            || rct.payer_name || '—';
        doc.text(`Student / Payer: ${stuName} (Paid By: ${rct.payer_name || '—'})`, 14, 45);
        if (rct.reference_summary && rct.reference_summary.instrument_ref) {
            doc.text(`Ref: ${rct.reference_summary.instrument_ref} ${rct.reference_summary.bank_name ? '(' + rct.reference_summary.bank_name + ')' : ''}`, 14, 50);
        }

        // Watermark for VOID / BOUNCED / REFUNDED / REPRINT
        if (rct.status === 'VOID' || sp.is_bounced || sp.is_fully_refunded || sp.is_partially_refunded || meta.is_reprint_request) {
            doc.setFontSize(24);
            doc.setTextColor(rct.status === 'VOID' || sp.is_bounced ? 220 : 180, 38, 38);
            const wm = rct.status === 'VOID'
                ? 'VOID RECEIPT'
                : (sp.is_bounced ? 'CHEQUE BOUNCED' : (sp.is_fully_refunded ? 'FULLY REFUNDED' : (sp.is_partially_refunded ? 'PARTIALLY REFUNDED' : 'DUPLICATE / REPRINT')));
            doc.text(wm, 55, 138, { angle: 25 });
            doc.setTextColor(15, 23, 42);
        }

        const allocs = rct.allocations || [];
        const bodyRows = allocs.length
            ? allocs.map(a => [a.student_name || stuName, a.invoice_no || a.invoice_id || 'Advance', a.academic_year_code || '—', `INR ${a.allocated_amount || '0.00'}`])
            : [[stuName, rct.is_advance_only ? 'Advance Credit Collection' : 'Payment Allocation', '—', `INR ${rct.total_received_amount || '0.00'}`]];

        doc.autoTable({
            head: [['Student', 'Invoice / Target', 'Session', 'Original Allocated']],
            body: bodyRows,
            startY: 55,
            styles: { fontSize: 8.5, cellPadding: 2.5 },
            headStyles: { fillColor: [30, 58, 138], textColor: 255 },
        });
        let y = (doc.lastAutoTable && doc.lastAutoTable.finalY ? doc.lastAutoTable.finalY : 95) + 7;
        doc.setFontSize(9.5);
        doc.text(`Original Received: INR ${rct.total_received_amount || '0.00'} | Allocated: INR ${rct.allocated_amount || '0.00'} | Advance: INR ${rct.newly_collected_advance_amount || '0.00'}`, 14, y);
        y += 6;
        const cs = docData.current_status || {};
        if (cs.refund_status && cs.refund_status.net_settled_amount !== undefined) {
            doc.setFontSize(8.5);
            doc.text(`Live Status — Cumulative Refunded: INR ${cs.refund_status.refunded_amount || '0.00'} | Net Settled: INR ${cs.refund_status.net_settled_amount}`, 14, y);
            y += 6;
        }
        if (rct.receipt_declaration) {
            doc.setFontSize(8); doc.setTextColor(71, 85, 105);
            doc.text(String(rct.receipt_declaration).slice(0, 115), 14, y);
            y += 5;
        }
        if (rct.manual_verification_declaration) {
            doc.setFontSize(8);
            doc.text(String(rct.manual_verification_declaration).slice(0, 115), 14, y);
        }
        if (typeof safeDownloadPDF === 'function') await safeDownloadPDF(doc, filename || `${rct.receipt_no || 'receipt'}.pdf`);
        else doc.save(filename || 'receipt.pdf');
    }

    async function exportAdmitCardPDF(docData, filename) {
        if (!window.jspdf || !window.jspdf.jsPDF) return alert('jsPDF library is unavailable.');
        const doc = new window.jspdf.jsPDF({ orientation: 'p', format: 'a4' });
        const sch = docData.school || {};
        const exam = docData.exam || {};
        const meta = docData.document_metadata || {};
        const instructions = docData.instructions || [];
        const cards = docData.admit_cards
            ? docData.admit_cards
            : [{ admit_card: docData.admit_card || {}, schedule: docData.schedule || [] }];

        const logoUrl = sch.logo_download_url || (sch.logo && sch.logo.download_url);
        const logoData = sch.show_logo !== false ? await fetchHistoricalLogoDataUrl(logoUrl) : null;
        const sigUrl = sch.authorized_signature_download_url || sch.principal_signature_download_url;
        const sigData = sigUrl ? await fetchHistoricalLogoDataUrl(sigUrl) : null;

        for (let idx = 0; idx < cards.length; idx++) {
            if (idx > 0) doc.addPage();
            const entry = cards[idx];
            const ac = entry.admit_card || {};
            const sched = entry.schedule || [];
            if (logoData) { try { doc.addImage(logoData, 'JPEG', 14, 10, 18, 18); } catch (e) {} }
            doc.setFontSize(14); doc.setTextColor(30, 58, 138);
            doc.text(sch.school_name || 'School Admit Card', logoData ? 36 : 14, 17);
            doc.setFontSize(8.5); doc.setTextColor(100, 116, 139);
            const contact = [sch.school_address || sch.address, sch.phone || sch.contact_phone].filter(Boolean).join(' | ');
            if (contact) doc.text(contact.slice(0, 100), logoData ? 36 : 14, 23);

            doc.setFontSize(11); doc.setTextColor(15, 23, 42);
            const pres = meta.presentation_mode === 'REPRINT' ? ' (REPRINT)' : '';
            doc.text(`ADMIT CARD${pres} — ${exam.name || 'Examination'} (${exam.exam_code || ''})`, 14, 34);

            const wm = meta.watermark_label || (ac.status === 'REVOKED' ? 'REVOKED ADMIT CARD' : (meta.presentation_mode === 'REPRINT' ? 'REPRINT' : null));
            if (wm) {
                doc.setFontSize(26); doc.setTextColor(ac.status === 'REVOKED' ? 220 : 180, 70, 70);
                doc.text(wm, 55, 135, { angle: 25 });
                doc.setTextColor(15, 23, 42);
            }

            const photoData = ac.photo_download_url ? await fetchHistoricalLogoDataUrl(ac.photo_download_url) : null;
            if (photoData) { try { doc.addImage(photoData, 'JPEG', 168, 36, 26, 26); } catch (e) {} }

            doc.setFontSize(9);
            doc.text(`Admit Card No: ${ac.admit_card_no || '—'}   Status: ${ac.status || '—'}`, 14, 42);
            doc.text(`Student: ${ac.student_name || '—'}   Adm No: ${ac.admission_no || '—'}`, 14, 48);
            doc.text(`Class / Section: ${ac.class_name || '—'} ${ac.section_name || ''}   Roll No: ${ac.roll_no || '—'}`, 14, 54);
            doc.text(`Session: ${exam.academic_year_code || exam.academic_year_name || '—'}   Dates: ${exam.start_date || '—'} to ${exam.end_date || '—'}`, 14, 60);

            doc.autoTable({
                head: [['Subject Code', 'Subject', 'Date', 'Time', 'Room', 'Max / Pass']],
                body: sched.map(s => [
                    s.subject_code || '—',
                    s.subject_name || '—',
                    s.exam_date || '—',
                    [s.start_time, s.end_time].filter(Boolean).join('-') || '—',
                    s.room_no || '—',
                    `${s.max_marks || '—'} / ${s.pass_marks || '—'}`,
                ]),
                startY: 67,
                styles: { fontSize: 8.2, cellPadding: 2.2 },
                headStyles: { fillColor: [30, 58, 138], textColor: 255 },
            });
            let y = (doc.lastAutoTable && doc.lastAutoTable.finalY ? doc.lastAutoTable.finalY : 110) + 7;
            if (instructions.length) {
                doc.setFontSize(8.5); doc.text('Instructions:', 14, y); y += 5;
                instructions.forEach((ins, i) => {
                    doc.setFontSize(7.8); doc.text(`${i + 1}. ${String(ins).slice(0, 110)}`, 14, y); y += 4.2;
                });
            }
            if (sigData) { try { doc.addImage(sigData, 'PNG', 150, y + 2, 34, 12); } catch (e) {} }
            doc.setFontSize(8.2); doc.text('Authorized Signature', 150, y + 18);
        }

        const defName = cards.length > 1
            ? `${exam.exam_code || 'exam'}_admit_cards_bulk.pdf`
            : `${(cards[0].admit_card && cards[0].admit_card.admit_card_no) || 'admit_card'}.pdf`;
        if (typeof safeDownloadPDF === 'function') await safeDownloadPDF(doc, filename || defName);
        else doc.save(filename || defName);
    }

    async function exportReportCardPDF(docData, filename) {
        if (!window.jspdf || !window.jspdf.jsPDF) return alert('jsPDF library is unavailable.');
        const doc = new window.jspdf.jsPDF({ orientation: 'p', format: 'a4' });
        const sch = docData.school || {};
        const exam = docData.exam || {};
        const meta = docData.document_metadata || {};
        const cards = docData.report_cards
            ? docData.report_cards
            : [docData.report_card || {}];

        const logoUrl = sch.logo_download_url || (sch.logo && sch.logo.download_url);
        const logoData = sch.show_logo !== false ? await fetchHistoricalLogoDataUrl(logoUrl) : null;

        for (let idx = 0; idx < cards.length; idx++) {
            if (idx > 0) doc.addPage();
            const card = cards[idx] || {};
            const stu = card.student || {};
            const sum = card.summary || {};
            const subjects = card.subjects || [];

            if (logoData) { try { doc.addImage(logoData, 'JPEG', 14, 10, 18, 18); } catch (e) {} }
            doc.setFontSize(14); doc.setTextColor(30, 58, 138);
            doc.text(sch.school_name || 'Student Report Card', logoData ? 36 : 14, 17);
            doc.setFontSize(8.5); doc.setTextColor(100, 116, 139);
            const contact = [sch.school_address || sch.address, sch.phone || sch.contact_phone].filter(Boolean).join(' | ');
            if (contact) doc.text(contact.slice(0, 100), logoData ? 36 : 14, 23);

            doc.setFontSize(11); doc.setTextColor(15, 23, 42);
            const draftTag = meta.is_published === false ? ` [${meta.publication_status || 'DRAFT'}]` : '';
            doc.text(`REPORT CARD${draftTag} — ${exam.name || 'Examination'} (${exam.exam_code || ''})`, 14, 34);

            if (meta.watermark_label) {
                doc.setFontSize(26); doc.setTextColor(210, 120, 40);
                doc.text(meta.watermark_label, 52, 135, { angle: 25 });
                doc.setTextColor(15, 23, 42);
            }

            doc.setFontSize(9);
            doc.text(`Student: ${stu.student_name || '—'}   Admission No: ${stu.admission_no || '—'}`, 14, 42);
            doc.text(`Class / Section: ${stu.class_name || '—'} ${stu.section_name || ''}   Roll No: ${stu.roll_no || '—'}`, 14, 48);
            doc.text(`Academic Session: ${stu.academic_year_name || stu.academic_year_code || exam.academic_year_code || '—'}`, 14, 54);

            doc.autoTable({
                head: [['Subject', 'Max', 'Pass', 'Obtained / Absent', 'Grade', 'Result']],
                body: subjects.map(s => [
                    s.subject_name || s.subject_code || '—',
                    s.max_marks || '—',
                    s.pass_marks || '—',
                    s.is_absent ? 'ABSENT' : (s.marks_obtained !== null && s.marks_obtained !== undefined ? s.marks_obtained : '—'),
                    s.grade || '—',
                    s.subject_result || s.status || '—',
                ]),
                startY: 61,
                styles: { fontSize: 8.5, cellPadding: 2.3 },
                headStyles: { fillColor: [30, 58, 138], textColor: 255 },
            });
            const y = (doc.lastAutoTable && doc.lastAutoTable.finalY ? doc.lastAutoTable.finalY : 115) + 8;
            doc.setFontSize(9.5);
            doc.text(`Total Marks: ${sum.total_obtained_marks || '0.00'} / ${sum.total_max_marks || '0.00'} | Percentage: ${sum.percentage || '0.00'}% | Grade: ${sum.overall_grade || '—'} | Result: ${sum.result_status || '—'}`, 14, y);
            doc.setFontSize(8.2);
            doc.text('Authorized Signature', 150, y + 18);
        }

        const defName = cards.length > 1
            ? `${exam.exam_code || 'exam'}_report_cards.pdf`
            : `${(cards[0].student && cards[0].student.admission_no) || 'report_card'}.pdf`;
        if (typeof safeDownloadPDF === 'function') await safeDownloadPDF(doc, filename || defName);
        else doc.save(filename || defName);
    }

    window.ErpDocs = {
        escHtml,
        formatAddress,
        loadSchoolBrandingInfo,
        exportBrandedTablePDF,
        exportStudentProfilePDF,
        exportInvoicePDF,
        exportReceiptPDF,
        exportAdmitCardPDF,
        exportReportCardPDF,
        exportTableXLSX,
        computeCenterSquareCrop,
        cropAndCompressSquareCanvas,
        compressImageCanvas,
        parseImportSpreadsheetLocal,
    };
})();
