/**
 * erp_documents.js — Client-Side ERP PDF (jsPDF), Excel (SheetJS), Canvas Photo Compression & Print Helpers
 * Strictly runs client-side in the desktop portal; zero server-side PDF/Excel generation.
 */

(function () {
    function displayFeeName(value) {
        return String(value || '').replace(/^(?:Monthly Tuition Fee|Tuition Fee)(?=$| \()/i, 'Monthly Fee');
    }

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
            return { ok: false, photoEmbedded: false, photoWarning: 'jsPDF unavailable.' };
        }
        const info = await loadSchoolBrandingInfo();
        const doc = new window.jspdf.jsPDF({ orientation: 'p', format: 'a4' });
        const stu = studentBundle.student || studentBundle || {};
        const br = (info && info.branding) || {};
        const logoUrl = br.show_logo !== false ? (br.logo_download_url || (br.logo && br.logo.download_url)) : null;
        const hdr = applyBrandedHeader(
            doc,
            `Student Profile — ${stu.full_name || 'Student'}`,
            `Student ID: ${stu.student_code || '—'} | Admission No: ${stu.admission_no || '—'}`,
            info
        );

        // Fetch school logo & student photo in parallel before table rendering
        const rawPhotoUrl = stu.photo_download_url
            || (stu.photo_file_id ? `/api/erp/files/${encodeURIComponent(stu.photo_file_id)}/download` : null)
            || (((studentBundle.documents || []).find(d => d && d.category === 'PHOTO') || {}).download_url)
            || null;

        const [logoMeta, photoMeta] = await Promise.all([
            logoUrl ? fetchAuthenticatedImageDetails(logoUrl) : Promise.resolve({ ok: false, missing: true }),
            rawPhotoUrl ? fetchAuthenticatedImageDetails(rawPhotoUrl) : Promise.resolve({ ok: false, missing: true }),
        ]);

        if (logoMeta.ok && logoMeta.dataUrl) {
            try {
                const lFmt = logoMeta.format || 'PNG';
                doc.addImage(logoMeta.dataUrl, lFmt, doc.internal.pageSize.getWidth() - 32, 10, 16, 16);
            } catch (e) {}
        }

        // Fixed passport frame on the right without stretching
        const boxX = 166;
        const boxY = hdr.startY;
        const boxW = 28;
        const boxH = 32;
        doc.setDrawColor(148, 163, 184);
        doc.setFillColor(248, 250, 252);
        doc.rect(boxX, boxY, boxW, boxH, 'FD');

        let photoEmbedded = false;
        let photoWarning = null;
        if (rawPhotoUrl && photoMeta.ok && photoMeta.dataUrl) {
            const iw = photoMeta.width || 400;
            const ih = photoMeta.height || 400;
            const scale = Math.min((boxW - 2) / iw, (boxH - 2) / ih);
            const drawW = Math.max(4, iw * scale);
            const drawH = Math.max(4, ih * scale);
            const dx = boxX + (boxW - drawW) / 2;
            const dy = boxY + (boxH - drawH) / 2;
            try {
                doc.addImage(photoMeta.dataUrl, photoMeta.format || 'JPEG', dx, dy, drawW, drawH);
                photoEmbedded = true;
            } catch (e) {
                photoWarning = 'Student photograph could not be encoded into PDF.';
            }
        } else if (rawPhotoUrl) {
            photoWarning = photoMeta.error || 'Saved student photograph could not be retrieved.';
            doc.setFontSize(7.5);
            doc.setTextColor(185, 28, 28);
            doc.text('Photo', boxX + 8, boxY + 14);
            doc.text('Unavailable', boxX + 5, boxY + 19);
        } else {
            doc.setFontSize(7.5);
            doc.setTextColor(100, 116, 139);
            doc.text('No Photo', boxX + 6, boxY + 17);
        }

        let summaryY = hdr.startY + 4;
        doc.setFontSize(9.5);
        doc.setTextColor(15, 23, 42);
        const enr = stu.current_enrollment || (studentBundle.enrollments && studentBundle.enrollments[0]) || null;
        const enrTxt = enr
            ? `${enr.class_name || enr.class_code || ''}${enr.section_name ? ' - ' + enr.section_name : ''}${enr.roll_no ? ' (Roll ' + enr.roll_no + ')' : ''}${enr.academic_year_code ? ' [' + enr.academic_year_code + ']' : ''}`.trim()
            : '—';
        doc.text(`Name: ${stu.full_name || '—'}`, 14, summaryY);
        summaryY += 6;
        doc.text(`Student Code: ${stu.student_code || '—'}   |   Admission No: ${stu.admission_no || '—'}`, 14, summaryY);
        summaryY += 6;
        doc.text(`Class / Enrollment: ${enrTxt}`, 14, summaryY);
        summaryY += 6;
        doc.text(`Status: ${stu.status || '—'}   |   Admission Date: ${stu.admission_date || '—'}`, 14, summaryY);
        summaryY += 6;
        if (photoWarning) {
            doc.setFontSize(8.2);
            doc.setTextColor(180, 83, 9);
            doc.text(`Warning: ${photoWarning}`, 14, summaryY);
            summaryY += 5;
        }

        const guardians = Array.isArray(studentBundle.guardians) ? studentBundle.guardians : [];
        const guardText = guardians.length
            ? guardians.map(g => `${g.full_name || 'Guardian'} (${g.relationship || 'GUARDIAN'}) — ${g.mobile || ''}`).join('; ')
            : '—';

        const rows = [
            ['Full Name', stu.full_name || '—'],
            ['Student Code', stu.student_code || '—'],
            ['Admission Number', stu.admission_no || '—'],
            ['Admission Date', stu.admission_date || '—'],
            ['Status', stu.status || '—'],
            ['Current / Latest Enrollment', enrTxt],
            ['Date of Birth / Gender', [stu.date_of_birth, stu.gender].filter(Boolean).join(' / ') || '—'],
            ['Blood Group / Category / Religion', [stu.blood_group, stu.category, stu.religion].filter(Boolean).join(' / ') || '—'],
            ['Nationality / ID Mark', [stu.nationality, stu.identification_mark].filter(Boolean).join(' / ') || '—'],
            ['Mobile / Email', [stu.mobile, stu.email].filter(Boolean).join(' | ') || '—'],
            ['Guardians', guardText],
            ['Admission Type', stu.admission_type || 'NEW'],
            ['Previous School / Board / TC No', [stu.previous_school, stu.previous_education_board, stu.tc_number].filter(Boolean).join(' | ') || '—'],
            ['Current Address', formatAddress(stu.current_address, stu.address)],
            ['Permanent Address', formatAddress(stu.permanent_address, stu.same_as_current_address ? stu.address : '')],
        ];
        doc.autoTable({
            head: [['Field', 'Value']],
            body: rows,
            startY: Math.max(boxY + boxH + 4, summaryY + 2),
            styles: { fontSize: 9, cellPadding: 3 },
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
            await safeDownloadPDF(doc, filename || `${stu.student_code || 'student'}_profile.pdf`);
        } else {
            doc.save(filename || 'student_profile.pdf');
        }
        return { ok: true, photoEmbedded, photoWarning };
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
     * Compute full-document dimensions scaled cleanly so longest side <= maxLongSide (1600-2000 px),
     * accounting cleanly for 0/90/180/270 degree rotation without cropping or stretching.
     */
    function computeFullDocumentDimensions(srcW, srcH, maxLongSide, rotationDeg) {
        const w = Math.max(0, Number(srcW) || 0);
        const h = Math.max(0, Number(srcH) || 0);
        const rot = (((Number(rotationDeg) || 0) % 360) + 360) % 360;
        const swap = (rot === 90 || rot === 270);
        const effW = swap ? h : w;
        const effH = swap ? w : h;
        const cap = Math.max(400, Number(maxLongSide) || 1800);
        if (!effW || !effH) {
            return { width: 0, height: 0, effW: 0, effH: 0, rotationDeg: rot };
        }
        const longSide = Math.max(effW, effH);
        const scale = longSide > cap ? (cap / longSide) : 1.0;
        return {
            width: Math.max(1, Math.round(effW * scale)),
            height: Math.max(1, Math.round(effH * scale)),
            effW,
            effH,
            rotationDeg: rot,
        };
    }

    /**
     * Compress a full rectangular supporting document scan (preserving aspect ratio, longest side <= 1800px,
     * keeping legible JPEG quality typically 150-500 KB). Never applies square photo crop.
     */
    async function captureAndCompressDocumentCanvas(source, options) {
        const opts = Object.assign(
            {
                maxLongSide: 1800,
                targetMaxBytes: 480 * 1024,
                maxAllowedBytes: 9 * 1024 * 1024,
                rotationDeg: 0,
                filename: 'document_scan.jpg',
            },
            options || {}
        );

        let drawSource = source;
        let srcW = 0;
        let srcH = 0;
        let objUrl = null;
        let baseName = opts.filename || 'document_scan.jpg';

        if (typeof File !== 'undefined' && source instanceof File) {
            if (!source.type || !source.type.startsWith('image/')) return source;
            baseName = (source.name || 'document_scan').replace(/\.[^.]+$/, '') + '.jpg';
            const loaded = await new Promise((resolve, reject) => {
                const img = new Image();
                objUrl = URL.createObjectURL(source);
                img.onload = () => resolve(img);
                img.onerror = () => reject(new Error('Could not decode selected document image.'));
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
                throw new Error('Document source has zero width or height.');
            }
            const dims = computeFullDocumentDimensions(srcW, srcH, opts.maxLongSide, opts.rotationDeg);
            const canvas = document.createElement('canvas');
            canvas.width = dims.width;
            canvas.height = dims.height;
            const ctx = canvas.getContext('2d');
            ctx.fillStyle = '#ffffff';
            ctx.fillRect(0, 0, canvas.width, canvas.height);

            if (dims.rotationDeg) {
                ctx.save();
                ctx.translate(canvas.width / 2, canvas.height / 2);
                ctx.rotate((dims.rotationDeg * Math.PI) / 180);
                const unrotW = (dims.rotationDeg === 90 || dims.rotationDeg === 270) ? canvas.height : canvas.width;
                const unrotH = (dims.rotationDeg === 90 || dims.rotationDeg === 270) ? canvas.width : canvas.height;
                ctx.drawImage(drawSource, -unrotW / 2, -unrotH / 2, unrotW, unrotH);
                ctx.restore();
            } else {
                ctx.drawImage(drawSource, 0, 0, canvas.width, canvas.height);
            }

            let bestBlob = null;
            for (const q of [0.90, 0.85, 0.80, 0.75, 0.70]) {
                const blob = await new Promise((r) => canvas.toBlob(r, 'image/jpeg', q));
                if (blob) {
                    bestBlob = blob;
                    if (blob.size <= opts.targetMaxBytes) break;
                }
            }
            if (!bestBlob) {
                throw new Error('Failed to encode compressed document JPEG.');
            }
            if (bestBlob.size > opts.maxAllowedBytes) {
                throw new Error('Captured document exceeds server upload size limit.');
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
     * Parse RFC-4180 UTF-8 CSV supporting BOM, quoted commas, escaped quotes, and multiline values.
     */
    function parseCsvRowsRFC4180(csvText) {
        let text = String(csvText || '');
        if (text.charCodeAt(0) === 0xFEFF) {
            text = text.slice(1);
        }
        const rows = [];
        let row = [];
        let field = '';
        let inQuotes = false;

        for (let i = 0; i < text.length; i += 1) {
            const ch = text[i];
            if (inQuotes) {
                if (ch === '"') {
                    if (text[i + 1] === '"') {
                        field += '"';
                        i += 1;
                    } else {
                        inQuotes = false;
                    }
                } else {
                    field += ch;
                }
            } else if (ch === '"') {
                inQuotes = true;
            } else if (ch === ',') {
                row.push(field);
                field = '';
            } else if (ch === '\r') {
                if (text[i + 1] === '\n') i += 1;
                row.push(field);
                rows.push(row);
                row = [];
                field = '';
            } else if (ch === '\n') {
                row.push(field);
                rows.push(row);
                row = [];
                field = '';
            } else {
                field += ch;
            }
        }
        if (inQuotes) {
            throw new Error('Malformed CSV: unclosed quote detected.');
        }
        if (field.length > 0 || row.length > 0) {
            row.push(field);
            rows.push(row);
        }
        return rows;
    }

    /**
     * Client-side UTF-8 CSV / SheetJS XLSX preview before backend /import/preview submission.
     */
    async function parseImportSpreadsheetLocal(file, requiredCols, forbiddenCols) {
        const filename = String((file && file.name) || 'import.csv');
        const ext = filename.includes('.') ? filename.slice(filename.lastIndexOf('.')).toLowerCase() : '';
        if (!['.csv', '.xlsx'].includes(ext)) {
            return { ok: false, filename, error: 'Unsupported file type. Please choose a .csv or .xlsx spreadsheet.' };
        }
        const buf = await file.arrayBuffer();
        if (!buf || buf.byteLength === 0) {
            return { ok: false, filename, error: 'Selected spreadsheet file is empty.' };
        }

        let rawRows = [];
        try {
            if (ext === '.csv') {
                const decoded = new TextDecoder('utf-8', { fatal: true }).decode(new Uint8Array(buf));
                rawRows = parseCsvRowsRFC4180(decoded);
            } else {
                if (!window.XLSX) {
                    return { ok: false, filename, error: 'SheetJS XLSX parser is not loaded.' };
                }
                const wb = window.XLSX.read(buf, { type: 'array', cellDates: true, raw: false });
                const firstSheet = wb.SheetNames[0];
                if (!firstSheet) {
                    return { ok: false, filename, error: 'Workbook contains no sheets.' };
                }
                rawRows = window.XLSX.utils.sheet_to_json(wb.Sheets[firstSheet], { header: 1, defval: '', raw: false });
            }
        } catch (err) {
            return { ok: false, filename, error: (err && err.message) ? err.message : 'Unable to parse spreadsheet file.' };
        }

        if (!rawRows.length) {
            return { ok: false, filename, error: 'Selected spreadsheet is empty.' };
        }
        const headers = rawRows[0].map((h) => String(h || '').trim().toLowerCase());
        while (headers.length > 0 && !headers[headers.length - 1]) {
            headers.pop();
        }
        if (!headers.length) {
            return { ok: false, filename, error: 'Spreadsheet header row is empty.' };
        }

        const forbiddenFound = headers.filter((h) => (forbiddenCols || []).includes(h));
        const missingCols = (requiredCols || []).filter((c) => !headers.includes(c));
        const dataRows = rawRows.slice(1).filter((r) => Array.isArray(r) && r.some((cell) => String(cell || '').trim() !== ''));
        if (!dataRows.length) {
            return { ok: false, filename, headers, totalRows: 0, error: 'Spreadsheet contains zero student data rows.' };
        }

        const seenKeys = new Set();
        const clientIssues = [];
        const previewObjects = [];
        const classCountsMap = Object.create(null);
        const classOrder = [];
        const admIdx = headers.indexOf('admission_no');
        const clsIdx = ['class_code', 'class_name', 'class'].map((k) => headers.indexOf(k)).find((i) => i >= 0);

        dataRows.forEach((r, idx) => {
            const rowNum = idx + 2;
            const obj = { row_number: rowNum };
            headers.forEach((h, cIdx) => {
                if (h) obj[h] = String(r[cIdx] == null ? '' : r[cIdx]).trim();
            });
            if (idx < 15) previewObjects.push(obj);

            if (clsIdx !== undefined && clsIdx >= 0) {
                const rawCls = String(r[clsIdx] == null ? '' : r[clsIdx]).trim();
                const normDisplay = rawCls || '';
                if (!Object.prototype.hasOwnProperty.call(classCountsMap, normDisplay)) {
                    classCountsMap[normDisplay] = 0;
                    classOrder.push(normDisplay);
                }
                classCountsMap[normDisplay] += 1;
            }

            (requiredCols || []).forEach((col) => {
                const cIdx = headers.indexOf(col);
                if (cIdx >= 0 && !String(r[cIdx] || '').trim()) {
                    clientIssues.push({ row: rowNum, field: col, message: `Missing required ${col}` });
                }
            });
            if (admIdx >= 0) {
                const admRaw = String(r[admIdx] || '').trim();
                const admKey = admRaw.toUpperCase();
                if (admKey) {
                    if (seenKeys.has(admKey)) {
                        clientIssues.push({ row: rowNum, field: 'admission_no', message: `Duplicate admission_no '${admRaw}' in file` });
                    }
                    seenKeys.add(admKey);
                }
            }
        });

        const classCounts = classOrder.map((src) => ({ sourceClass: src, count: classCountsMap[src] }));

        let errorMsg = null;
        if (forbiddenFound.length) {
            errorMsg = `Restricted columns cannot be imported: ${forbiddenFound.join(', ')}`;
        } else if (missingCols.length) {
            errorMsg = `Missing required template columns: ${missingCols.join(', ')}`;
        }

        return {
            ok: forbiddenFound.length === 0 && missingCols.length === 0,
            error: errorMsg,
            filename,
            headers,
            totalRows: dataRows.length,
            previewRows: dataRows.slice(0, 20),
            previewObjects,
            classCounts,
            forbiddenFound,
            missingCols,
            clientIssues,
        };
    }

    const _JS_WORD_TO_GRADE = {
        ONE: 1, TWO: 2, THREE: 3, FOUR: 4, FIVE: 5,
        SIX: 6, SEVEN: 7, EIGHT: 8, NINE: 9, TEN: 10,
        ELEVEN: 11, TWELVE: 12,
        FIRST: 1, SECOND: 2, THIRD: 3, FOURTH: 4, FIFTH: 5,
        SIXTH: 6, SEVENTH: 7, EIGHTH: 8, NINTH: 9, TENTH: 10,
        ELEVENTH: 11, TWELFTH: 12,
    };
    const _JS_ROMAN_TO_GRADE = {
        I: 1, II: 2, III: 3, IV: 4, V: 5,
        VI: 6, VII: 7, VIII: 8, IX: 9, X: 10,
        XI: 11, XII: 12,
    };

    function _normAlnumUpper(raw) {
        return String(raw || '').trim().toUpperCase().replace(/[^A-Z0-9]/g, '');
    }

    function canonicalizeClassLabel(rawLabel) {
        const text = String(rawLabel || '').trim().toUpperCase();
        if (!text) return '';
        const compact = text.replace(/[\s._:/-]+/g, '');
        if (['PLAYGROUP', 'PLAY', 'PG', 'PRENURSERY', 'PRENUR'].includes(compact)) return 'PRE_PLAY';
        if (['NURSERY', 'NUR', 'NURS'].includes(compact)) return 'PRE_NURSERY';
        if (['LKG', 'LOWERKG', 'KG1', 'JUNIORKG', 'JRKG'].includes(compact)) return 'PRE_LKG';
        if (['UKG', 'UPPERKG', 'KG2', 'SENIORKG', 'SRKG'].includes(compact)) return 'PRE_UKG';
        if (['KG', 'KINDERGARTEN', 'PREP'].includes(compact)) return 'PRE_KG';

        const stripped = text.replace(/^(?:CLASSES|CLASS|CLS|STD|STANDARD|GRADE|GR|LEVEL|YEAR|YR)[\s._:-]*/, '').trim();
        const strippedCompact = stripped.replace(/[\s._:/-]+/g, '');
        if (!strippedCompact) return `CUSTOM_${compact}`;

        const numMatch = strippedCompact.match(/^0*(\d{1,2})(?:ST|ND|RD|TH)?$/);
        if (numMatch) {
            const g = Number(numMatch[1]);
            if (g >= 1 && g <= 12) return `GRADE_${g}`;
        }
        if (Object.prototype.hasOwnProperty.call(_JS_WORD_TO_GRADE, strippedCompact)) {
            return `GRADE_${_JS_WORD_TO_GRADE[strippedCompact]}`;
        }
        if (Object.prototype.hasOwnProperty.call(_JS_ROMAN_TO_GRADE, strippedCompact)) {
            return `GRADE_${_JS_ROMAN_TO_GRADE[strippedCompact]}`;
        }
        return `CUSTOM_${compact}`;
    }

    function suggestNewClassSpec(sourceLabel) {
        const raw = String(sourceLabel || '').trim();
        const canon = canonicalizeClassLabel(raw);
        if (canon === 'PRE_PLAY') return { class_code: 'PLAY', name: 'Playgroup', numeric_order: -4 };
        if (canon === 'PRE_NURSERY') return { class_code: 'NUR', name: 'Nursery', numeric_order: -3 };
        if (canon === 'PRE_LKG') return { class_code: 'LKG', name: 'LKG', numeric_order: -2 };
        if (canon === 'PRE_UKG') return { class_code: 'UKG', name: 'UKG', numeric_order: -1 };
        if (canon === 'PRE_KG') return { class_code: 'KG', name: 'Kindergarten', numeric_order: -1 };
        if (canon.startsWith('GRADE_')) {
            const n = Number(canon.slice(6));
            return { class_code: `CLS-${n}`, name: `Class ${n}`, numeric_order: n };
        }
        const safeCode = raw.toUpperCase().replace(/[^A-Z0-9_-]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 20) || 'CLASS';
        return { class_code: safeCode, name: raw.slice(0, 80) || safeCode, numeric_order: 1 };
    }

    function analyzeImportClassMappings(classCounts, existingClasses, previousUserMap) {
        const activeClasses = (existingClasses || []).filter((c) => c && c.is_active !== false);
        const byId = Object.create(null);
        const byExactCode = Object.create(null);
        const byNormName = Object.create(null);
        const byCanon = Object.create(null);

        activeClasses.forEach((c) => {
            byId[c.id] = c;
            const cCode = String(c.class_code || '').trim().toUpperCase();
            if (cCode) byExactCode[cCode] = c;
            const nName = _normAlnumUpper(c.name);
            if (nName) {
                if (!byNormName[nName]) byNormName[nName] = [];
                byNormName[nName].push(c);
            }
            [c.class_code, c.name].forEach((lbl) => {
                const ck = canonicalizeClassLabel(lbl);
                if (ck) {
                    if (!byCanon[ck]) byCanon[ck] = [];
                    if (!byCanon[ck].some((x) => x.id === c.id)) byCanon[ck].push(c);
                }
            });
        });

        const userMap = previousUserMap || {};
        return (classCounts || []).map((entry) => {
            const src = String(entry.sourceClass || '').trim();
            const srcUpper = src.toUpperCase();
            const canon = canonicalizeClassLabel(src);
            const spec = suggestNewClassSpec(src);

            let targetClass = null;
            let status = 'MISSING';
            if (!src) {
                status = 'BLANK';
            } else if (userMap[srcUpper] && byId[userMap[srcUpper]]) {
                targetClass = byId[userMap[srcUpper]];
                status = 'MAPPED';
            } else if (byExactCode[srcUpper]) {
                targetClass = byExactCode[srcUpper];
                status = 'MATCHED';
            } else {
                const normHits = byNormName[_normAlnumUpper(src)] || [];
                const canonHits = byCanon[canon] || [];
                if (normHits.length === 1) {
                    targetClass = normHits[0];
                    status = 'MATCHED';
                } else if (canonHits.length === 1) {
                    targetClass = canonHits[0];
                    status = 'MATCHED';
                } else if (canonHits.length > 1 || normHits.length > 1) {
                    status = 'AMBIGUOUS';
                }
            }

            return {
                source_class: src,
                source_key: srcUpper,
                student_count: Number(entry.count || 0),
                canonical_key: canon,
                status,
                target_class_id: targetClass ? targetClass.id : '',
                target_class_code: targetClass ? targetClass.class_code : '',
                target_class_name: targetClass ? targetClass.name : '',
                suggested_code: spec.class_code,
                suggested_name: spec.name,
                numeric_order: spec.numeric_order,
            };
        });
    }

    function escHtml(val) {
        return String(val === null || val === undefined ? '' : val)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    async function fetchAuthenticatedImageDetails(logoDownloadUrl) {
        if (!logoDownloadUrl) return { ok: false, dataUrl: null, format: null, width: 0, height: 0, error: 'Missing file reference.' };
        const m = String(logoDownloadUrl).match(/\/api\/(?:desktop\/)?erp\/files\/([0-9a-fA-F-]+)\/download/);
        const proxyUrl = m ? `/api/desktop/erp/files/${m[1]}/download` : null;
        if (!proxyUrl) return { ok: false, dataUrl: null, format: null, width: 0, height: 0, error: 'Invalid file download URL.' };
        try {
            const res = await fetch(proxyUrl, { credentials: 'same-origin' });
            if (!res.ok) {
                return { ok: false, dataUrl: null, format: null, width: 0, height: 0, error: `HTTP ${res.status} retrieving image` };
            }
            const blob = await res.blob();
            if (!blob || !blob.type || !blob.type.startsWith('image/')) {
                return { ok: false, dataUrl: null, format: null, width: 0, height: 0, error: 'Downloaded file is not a valid image.' };
            }
            const dataUrl = await new Promise((resolve) => {
                const reader = new FileReader();
                reader.onloadend = () => resolve(reader.result || null);
                reader.onerror = () => resolve(null);
                reader.readAsDataURL(blob);
            });
            if (!dataUrl) {
                return { ok: false, dataUrl: null, format: null, width: 0, height: 0, error: 'Failed reading image payload.' };
            }
            const fmt = String(blob.type).toLowerCase().includes('png') ? 'PNG' : 'JPEG';
            let width = 0;
            let height = 0;
            if (typeof Image !== 'undefined') {
                await new Promise((resolve) => {
                    const img = new Image();
                    img.onload = () => { width = img.naturalWidth || img.width || 0; height = img.naturalHeight || img.height || 0; resolve(); };
                    img.onerror = () => resolve();
                    img.src = dataUrl;
                });
            }
            return { ok: true, dataUrl, format: fmt, width, height, error: null };
        } catch (e) {
            return { ok: false, dataUrl: null, format: null, width: 0, height: 0, error: (e && e.message) || 'Network error loading image.' };
        }
    }

    function isMoneyPresent(v) {
        return v !== null && v !== undefined && typeof v !== 'object' && String(v).trim() !== '';
    }

    function pickFirstPresent(arr) {
        for (let i = 0; i < arr.length; i++) {
            if (isMoneyPresent(arr[i])) return arr[i];
        }
        return null;
    }

    function resolveClassText(cls) {
        if (!cls) return '';
        if (typeof cls === 'string') return cls.trim();
        if (typeof cls === 'object') return String(cls.class_code || cls.code || cls.name || cls.class_name || '').trim();
        return '';
    }

    function resolveSectionText(sec) {
        if (!sec) return '';
        if (typeof sec === 'string') return sec.trim();
        if (typeof sec === 'object') return String(sec.name || sec.section_name || sec.code || sec.section_code || '').trim();
        return '';
    }

    function resolveSessionText(ses) {
        if (!ses) return '';
        if (typeof ses === 'string') return ses.trim();
        if (typeof ses === 'object') return String(ses.year_code || ses.academic_year_code || ses.name || ses.year_name || '').trim();
        return '';
    }

    function resolveSessionFromAttr(attr, stuObj) {
        if (attr && typeof attr === 'object') {
            const direct = attr.academic_year_code || attr.year_code || attr.academic_year_name || attr.name;
            if (direct) return String(direct).trim();
            if (Array.isArray(attr.distinct_sessions) && attr.distinct_sessions.length > 0) {
                const ds = attr.distinct_sessions.map(resolveSessionText).filter(Boolean);
                if (ds.length) return ds.join(', ');
            }
        }
        return stuObj ? resolveSessionText(stuObj.current_academic_session || stuObj.academic_session) : '';
    }

    function getSchoolTimeZone(sch) {
        return (
            (sch && (sch.timezone || sch.default_timezone)) ||
            (typeof window !== 'undefined' && window.ERP_ACCESS_CONTEXT && window.ERP_ACCESS_CONTEXT.timezone) ||
            'Asia/Kolkata'
        );
    }

    function _formatDatePartsInTz(val, tz, includeTime) {
        if (!val) return '—';
        const raw = String(val).trim();
        if (!raw) return '—';
        const mDateOnly = raw.match(/^(\d{4})-(\d{2})-(\d{2})$/);
        if (mDateOnly) {
            return `${mDateOnly[3]}-${mDateOnly[2]}-${mDateOnly[1]}`;
        }
        const dt = new Date(raw);
        if (Number.isNaN(dt.getTime())) return raw;
        try {
            const opts = {
                timeZone: tz || 'Asia/Kolkata',
                day: '2-digit',
                month: '2-digit',
                year: 'numeric',
                ...(includeTime ? { hour: '2-digit', minute: '2-digit', hour12: true } : {}),
            };
            const parts = new Intl.DateTimeFormat('en-GB', opts).formatToParts(dt);
            const map = {};
            parts.forEach((p) => { map[p.type] = p.value; });
            const dStr = `${map.day || '01'}-${map.month || '01'}-${map.year || '1970'}`;
            if (!includeTime) return dStr;
            const dp = map.dayPeriod ? ` ${String(map.dayPeriod).toUpperCase()}` : '';
            return `${dStr}, ${map.hour || '00'}:${map.minute || '00'}${dp}`;
        } catch (e) {
            const d = dt.getUTCDate();
            const mo = dt.getUTCMonth() + 1;
            const yr = dt.getUTCFullYear();
            return `${String(d).padStart(2, '0')}-${String(mo).padStart(2, '0')}-${yr}`;
        }
    }

    function formatSchoolDate(val, tz) {
        return _formatDatePartsInTz(val, tz || getSchoolTimeZone(null), false);
    }

    function formatSchoolDateTime(val, tz) {
        return _formatDatePartsInTz(val, tz || getSchoolTimeZone(null), true);
    }

    function wrapPdfTextLines(doc, text, maxWidthMm, fallbackCharsPerLine) {
        const s = String(text || '');
        if (!s) return [];
        if (typeof doc.splitTextToSize === 'function') {
            return doc.splitTextToSize(s, maxWidthMm);
        }
        const limit = fallbackCharsPerLine || 105;
        if (s.length <= limit) return [s];
        const words = s.split(/\s+/);
        const out = [];
        let cur = '';
        words.forEach((w) => {
            if (!cur) cur = w;
            else if ((cur.length + 1 + w.length) <= limit) cur += ' ' + w;
            else { out.push(cur); cur = w; }
        });
        if (cur) out.push(cur);
        return out.length ? out : [s];
    }

    const _MONTH_NAMES = [
        'January', 'February', 'March', 'April', 'May', 'June',
        'July', 'August', 'September', 'October', 'November', 'December',
    ];
    const _TECH_DISCLAIMER_RE = /erp backend|desktop application|tamper-proof|payment gateway|bank api|authorized json|historical snapshot unavailable/i;

    function formatBillingPeriodLabel(periodCode, periodName) {
        const cleanName = String(periodName || '').trim();
        const cleanCode = String(periodCode || '').trim();
        if (cleanName && !/^\d{4}-\d{2}$/.test(cleanName)) {
            return cleanName;
        }
        const raw = cleanName || cleanCode;
        const m = raw.match(/^(\d{4})-(\d{2})$/);
        if (m) {
            const idx = parseInt(m[2], 10);
            if (idx >= 1 && idx <= 12) return `${_MONTH_NAMES[idx - 1]} ${m[1]}`;
        }
        return raw || '—';
    }

    function formatReadableFrequency(rawFreq) {
        const f = String(rawFreq || '').trim().toUpperCase();
        const map = {
            MONTHLY: 'Monthly',
            QUARTERLY: 'Quarterly',
            HALF_YEARLY: 'Half-Yearly',
            ANNUAL: 'Annual',
            ONE_TIME: 'One-Time',
            EXAM_SPECIFIC: 'Exam',
            CUSTOM: 'Additional Charge',
        };
        return map[f] || '';
    }

    function sanitizeCustomerDeclaration(rawText) {
        const s = String(rawText || '').trim();
        if (!s || _TECH_DISCLAIMER_RE.test(s)) return '';
        return s;
    }

    function applyIndicProFooter(doc, marginMm, opts) {
        const cfgOpts = opts || {};
        const totalPages = (doc.internal && typeof doc.internal.getNumberOfPages === 'function')
            ? doc.internal.getNumberOfPages()
            : 1;
        const pageW = doc.internal.pageSize.getWidth();
        const pageH = doc.internal.pageSize.getHeight();
        const m = marginMm || 14;
        const isCompact = pageW < 170;
        const customSchoolNote = sanitizeCustomerDeclaration(cfgOpts.schoolFooterText);
        const customLines = customSchoolNote
            ? wrapPdfTextLines(doc, customSchoolNote, pageW - m * 2 - 26, 98).slice(0, 3)
            : [];
        const baseHeightMm = (cfgOpts.isReceipt ? 15 : 11.5) + (customLines.length * 3.4);
        const ruleY = pageH - Math.max(19, baseHeightMm + 4);

        const drawForPage = (pageNum) => {
            doc.setDrawColor(203, 213, 225);
            doc.line(m, ruleY, pageW - m, ruleY);

            let ly = ruleY + 3.8;
            doc.setFontSize(isCompact ? 6.5 : 7.1);
            doc.setTextColor(71, 85, 105);
            if (customLines.length) {
                customLines.forEach((ln) => {
                    doc.text(String(ln), m, ly);
                    ly += 3.3;
                });
            }
            if (cfgOpts.isReceipt) {
                doc.text('Thank you for your payment. Please retain this receipt for future reference.', m, ly);
                ly += 3.5;
            }

            doc.setFontSize(isCompact ? 6.4 : 7.0);
            doc.setTextColor(100, 116, 139);
            doc.text('Powered by IndicPro – Smart School Management ERP', m, ly);
            ly += 3.4;

            const linkTxt = 'www.indicpro.com';
            doc.setTextColor(37, 99, 235);
            if (typeof doc.textWithLink === 'function') {
                doc.textWithLink(linkTxt, m, ly, { url: 'http://www.indicpro.com' });
            } else {
                doc.text(linkTxt, m, ly);
            }
            const linkW = typeof doc.getTextWidth === 'function' ? doc.getTextWidth(linkTxt) : 24;
            doc.setTextColor(100, 116, 139);
            doc.text('  |  Simplifying School Administration', m + linkW + 1, ly);

            const pgLabel = `Page ${pageNum} of ${totalPages}`;
            const pgW = typeof doc.getTextWidth === 'function' ? doc.getTextWidth(pgLabel) : 20;
            doc.text(pgLabel, pageW - m - pgW, ruleY + 3.8);
        };

        if (typeof doc.setPage === 'function' && totalPages > 1) {
            for (let i = 1; i <= totalPages; i++) {
                doc.setPage(i);
                drawForPage(i);
            }
        } else {
            if (typeof doc.setPage === 'function') doc.setPage(1);
            drawForPage(1);
        }
    }

    function applyMultiPageFooters(doc, footerText, marginMm) {
        applyIndicProFooter(doc, marginMm, { isReceipt: false, schoolFooterText: footerText });
    }

    async function fetchHistoricalLogoDataUrl(logoDownloadUrl) {
        const res = await fetchAuthenticatedImageDetails(logoDownloadUrl);
        return res.ok ? res.dataUrl : null;
    }

    async function exportInvoicePDF(docData, filename) {
        if (!window.jspdf || !window.jspdf.jsPDF) return alert('jsPDF library is unavailable.');
        const doc = new window.jspdf.jsPDF({ orientation: 'p', format: 'a4' });
        const pageW = doc.internal.pageSize.getWidth();
        const pageH = doc.internal.pageSize.getHeight();
        const inv = docData.invoice || docData || {};
        const sch = docData.school || {};
        const stu = docData.student || {};
        const ses = docData.academic_session || {};
        const acct = docData.current_account_summary || {};
        const meta = docData.document_metadata || {};
        const br = sch.branding || {};

        const isPresent = (v) => v !== null && v !== undefined && String(v).trim() !== '';
        const fmtAmt = (v) => (isPresent(v) ? `INR ${String(v).trim()}` : '—');
        const computePaise = (v) => {
            if (!isPresent(v)) return null;
            const s = String(v).trim();
            if (!/^-?\d+(?:\.\d{1,4})?$/.test(s)) return null;
            const neg = s.startsWith('-');
            const p = (neg ? s.slice(1) : s).split('.');
            const val = (parseInt(p[0] || '0', 10) * 100) + parseInt(((p[1] || '') + '00').slice(0, 2), 10);
            return neg ? -val : val;
        };
        const formatPaise = (p) => {
            if (p === null) return null;
            const neg = p < 0;
            const abs = Math.abs(Math.round(p));
            return `${neg ? '-' : ''}${Math.floor(abs / 100)}.${String(abs % 100).padStart(2, '0')}`;
        };

        const logoUrl = (sch.has_historical_branding_snapshot !== false && br.show_logo !== false)
            ? (br.logo_download_url || (br.logo && br.logo.download_url))
            : null;
        const logoMeta = logoUrl ? await fetchAuthenticatedImageDetails(logoUrl) : { ok: false };

        let xText = 14;
        if (logoMeta.ok && logoMeta.dataUrl) {
            try {
                doc.addImage(logoMeta.dataUrl, logoMeta.format || 'PNG', 14, 10, 18, 18);
                xText = 36;
            } catch (e) {}
        }

        doc.setFontSize(14); doc.setTextColor(30, 58, 138);
        doc.text(String(sch.school_name || 'Fee Invoice'), xText, 16);

        let hdrY = 21;
        if (br.report_header_text) {
            doc.setFontSize(8.5); doc.setTextColor(71, 85, 105);
            doc.text(String(br.report_header_text).slice(0, 100), xText, hdrY);
            hdrY += 4.5;
        }
        const subParts = [];
        const addr = (sch.address && sch.address.display) || '';
        if (addr) subParts.push(addr);
        if (br.show_udise_code !== false && sch.udise_code) subParts.push(`UDISE: ${sch.udise_code}`);
        if (br.show_affiliation_details !== false && sch.affiliation_board) {
            subParts.push(`${sch.affiliation_board}${sch.affiliation_no ? ' (' + sch.affiliation_no + ')' : ''}`);
        }
        if (br.show_contact_info !== false && (sch.official_phone || sch.official_email)) {
            subParts.push([sch.official_phone, sch.official_email].filter(Boolean).join(' | '));
        }
        if (subParts.length) {
            doc.setFontSize(8); doc.setTextColor(100, 116, 139);
            doc.text(subParts.join(' · ').slice(0, 115), xText, hdrY);
            hdrY += 4.5;
        }

        const ruleY = Math.max(30, hdrY + 2);
        doc.setDrawColor(203, 213, 225);
        doc.line(14, ruleY, pageW - 14, ruleY);

        let y = ruleY + 6;
        doc.setFontSize(11.5); doc.setTextColor(15, 23, 42);
        doc.text(`FEE INVOICE — ${inv.invoice_no || inv.id || '—'}`, 14, y);
        doc.setFontSize(9.5);
        doc.text(`Status: ${inv.status || '—'}`, pageW - 48, y);
        y += 6;

        doc.setFontSize(8.5); doc.setTextColor(51, 65, 85);
        const clsStr = resolveClassText(stu.current_class || stu.class_code || stu.class_name);
        const secStr = resolveSectionText(stu.current_section || stu.section_name);
        const clsDisplay = [clsStr, secStr].filter(Boolean).join(' ') || '—';
        const sesDisplay = resolveSessionText(ses) || resolveSessionText(stu.current_academic_session) || '—';
        const invTz = getSchoolTimeZone(sch);
        doc.text(`Student: ${stu.student_name || '—'} (${stu.student_code || '—'})   ·   Adm No: ${stu.admission_no || '—'}`, 14, y);
        y += 4.8;
        doc.text(`Class / Section: ${clsDisplay}   ·   Academic Session: ${sesDisplay}   ·   Billing Month: ${inv.billing_period || '—'}`, 14, y);
        y += 4.8;
        doc.text(`Issue Date: ${formatSchoolDate(inv.issue_date, invTz)}   ·   Due Date: ${formatSchoolDate(inv.due_date, invTz)}`, 14, y);
        y += 5;

        if (String(inv.status || '').toUpperCase() === 'VOID') {
            doc.setFontSize(26); doc.setTextColor(220, 38, 38);
            doc.text('VOID INVOICE', 70, 130, { angle: 25 });
            doc.setTextColor(15, 23, 42);
        }

        const items = docData.items || inv.items || [];
        doc.autoTable({
            head: [['Fee Head', 'Frequency / Month-Year', 'Qty', 'Amount', 'Concession', 'Net Amount']],
            body: items.length
                ? items.map((it) => {
                    const frq = String(it.fee_frequency || (it.is_one_time_charge ? 'ONE_TIME' : '—'));
                    const per = String(it.billing_period || inv.billing_period || '');
                    return [
                        displayFeeName(it.fee_head_name || it.description || '—'),
                        per ? `${frq} (${per})` : frq,
                        isPresent(it.quantity) ? String(it.quantity) : '—',
                        fmtAmt(it.original_amount ?? it.unit_amount),
                        fmtAmt(it.discount_amount),
                        fmtAmt(it.net_amount),
                    ];
                })
                : [['No itemized charges returned.', '—', '—', '—', '—', '—']],
            startY: y,
            styles: { fontSize: 8.3, cellPadding: 2.3 },
            headStyles: { fillColor: [30, 58, 138], textColor: 255 },
        });

        const totalBillRaw = isPresent(inv.final_total_amount) ? inv.final_total_amount : (isPresent(inv.net_amount) ? inv.net_amount : inv.total_amount);
        const subtotalRaw = isPresent(inv.original_subtotal_amount) ? inv.original_subtotal_amount : inv.subtotal_amount;
        const discountRaw = isPresent(inv.total_discount_amount) ? inv.total_discount_amount : inv.discount_amount;
        const paidRaw = inv.paid_amount;
        const adjustedRaw = inv.adjusted_amount;
        let settledRaw = inv.total_settled_amount;
        if (!isPresent(settledRaw)) {
            const pP = computePaise(paidRaw);
            const aP = computePaise(adjustedRaw);
            if (pP !== null && aP !== null) settledRaw = formatPaise(pP + aP);
        }
        const outstandingRaw = isPresent(inv.invoice_balance_due) ? inv.invoice_balance_due : inv.outstanding_amount;

        const summaryRows = [
            ['Subtotal', fmtAmt(subtotalRaw)],
            ['Concession / Discount', fmtAmt(discountRaw)],
            ['Fine / Late Fee', fmtAmt(inv.fine_amount)],
            ['Total Bill', fmtAmt(totalBillRaw)],
            ['Cash / Online Paid', fmtAmt(paidRaw)],
            ['Advance Adjusted', fmtAmt(adjustedRaw)],
            ['Total Settled (Paid + Adjusted)', fmtAmt(settledRaw)],
            ['Outstanding Balance Due', fmtAmt(outstandingRaw)],
        ];

        const sumStartY = (doc.lastAutoTable && doc.lastAutoTable.finalY ? doc.lastAutoTable.finalY : y + 35) + 5;
        doc.autoTable({
            head: [['Financial Summary', 'Amount']],
            body: summaryRows,
            startY: sumStartY,
            margin: { left: 96 },
            styles: { fontSize: 8.5, cellPadding: 2.2 },
            headStyles: { fillColor: [241, 245, 249], textColor: [15, 23, 42] },
            columnStyles: { 1: { halign: 'right', fontStyle: 'bold' } },
        });

        let footY = (doc.lastAutoTable && doc.lastAutoTable.finalY ? doc.lastAutoTable.finalY : sumStartY + 55) + 7;
        const unappliedAdvP = computePaise(acct.advance_credit);
        if (unappliedAdvP !== null && unappliedAdvP > 0) {
            doc.setFontSize(8.2); doc.setTextColor(3, 105, 161);
            doc.text(`Remaining Unapplied Student Advance Credit: INR ${acct.advance_credit}`, 14, footY);
            footY += 5;
        }
        if (br.receipt_declaration) {
            doc.setFontSize(7.8); doc.setTextColor(71, 85, 105);
            const declLines = wrapPdfTextLines(doc, br.receipt_declaration, pageW - 28, 100);
            declLines.forEach((ln) => {
                if (footY > pageH - 26 && typeof doc.addPage === 'function') { doc.addPage(); footY = 18; }
                doc.text(String(ln), 14, footY);
                footY += 4;
            });
            footY += 2;
        }

        const sigLabel = br.authorized_signatory_designation || (sch.principal_name ? `Principal (${sch.principal_name})` : 'Authorized Signatory');
        if (footY + 18 > pageH - 16 && typeof doc.addPage === 'function') { doc.addPage(); footY = 18; }
        doc.setFontSize(8.5); doc.setTextColor(15, 23, 42);
        doc.line(pageW - 68, footY + 9, pageW - 14, footY + 9);
        doc.text(String(sigLabel).slice(0, 42), pageW - 68, footY + 14);

        const footerLeft = br.report_footer_text || meta.presentation_copy_notice || 'IndicPro ERP Fee Invoice';
        applyMultiPageFooters(doc, footerLeft, 14);

        if (typeof safeDownloadPDF === 'function') await safeDownloadPDF(doc, filename || `${inv.invoice_no || 'invoice'}.pdf`);
        else doc.save(filename || `${inv.invoice_no || 'invoice'}.pdf`);
    }

    function _intToIndianWords(num) {
        if (!Number.isFinite(num) || num < 0) return '';
        const n = Math.floor(num);
        if (n === 0) return 'Zero';
        const ones = ['', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten',
            'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen', 'Seventeen', 'Eighteen', 'Nineteen'];
        const tens = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety'];
        const twoDigits = (x) => (x < 20 ? ones[x] : (tens[Math.floor(x / 10)] + (x % 10 ? ' ' + ones[x % 10] : '')));
        const threeDigits = (x) => {
            const h = Math.floor(x / 100);
            const r = x % 100;
            if (!h) return twoDigits(r);
            return `${ones[h]} Hundred${r ? ' ' + twoDigits(r) : ''}`;
        };
        const crore = Math.floor(n / 10000000);
        const lakh = Math.floor((n % 10000000) / 100000);
        const thousand = Math.floor((n % 100000) / 1000);
        const rest = n % 1000;
        const parts = [];
        if (crore) parts.push(`${_intToIndianWords(crore)} Crore`);
        if (lakh) parts.push(`${twoDigits(lakh)} Lakh`);
        if (thousand) parts.push(`${twoDigits(thousand)} Thousand`);
        if (rest) parts.push(threeDigits(rest));
        return parts.join(' ').trim();
    }

    function formatAmountInWordsINR(raw) {
        if (!isMoneyPresent(raw)) return '—';
        const s = String(raw).trim();
        if (!/^\d+(?:\.\d{1,4})?$/.test(s)) return '—';
        const parts = s.split('.');
        const rupees = parseInt(parts[0] || '0', 10);
        const paise = parseInt(((parts[1] || '') + '00').slice(0, 2), 10);
        if (!Number.isFinite(rupees) || !Number.isFinite(paise)) return '—';
        const rWords = _intToIndianWords(rupees);
        if (paise > 0) {
            return `Rupees ${rWords} and ${_intToIndianWords(paise)} Paise Only`;
        }
        return `Rupees ${rWords} Only`;
    }

    async function exportReceiptPDF(docData, filename, opts) {
        if (!window.jspdf || !window.jspdf.jsPDF) return alert('jsPDF library is unavailable.');
        const meta = docData.document_metadata || {};
        const sch = docData.school || {};
        const rct = docData.receipt || {};
        const orig = (rct.original_receipt_data && typeof rct.original_receipt_data === 'object') ? rct.original_receipt_data : {};
        const cs = docData.current_status || {};
        const sp = rct.status_presentation || {};
        const br = sch.branding || {};
        const tz = getSchoolTimeZone(sch);

        const paperPref = String((br && br.default_paper_size) || 'A4').trim().toUpperCase();
        const paperFmt = paperPref === 'A5' ? 'a5' : 'a4';
        const isA5 = paperFmt === 'a5';
        const doc = new window.jspdf.jsPDF({ orientation: 'p', format: paperFmt });
        const M = isA5 ? 10 : 14;
        const pageW = doc.internal.pageSize.getWidth();
        const pageH = doc.internal.pageSize.getHeight();
        const contentW = pageW - M * 2;
        const hasSchoolFoot = Boolean(sanitizeCustomerDeclaration(sch.has_historical_branding_snapshot ? br.report_footer_text : ''));
        const maxBodyY = pageH - (hasSchoolFoot ? 30 : 25);

        const fmtAmt = (v) => (isMoneyPresent(v) ? `INR ${String(v).trim()}` : '—');
        const toPaise = (v) => {
            if (!isMoneyPresent(v)) return null;
            const s = String(v).trim();
            if (!/^-?\d+(?:\.\d{1,4})?$/.test(s)) return null;
            const neg = s.startsWith('-');
            const p = (neg ? s.slice(1) : s).split('.');
            const val = (parseInt(p[0] || '0', 10) * 100) + parseInt(((p[1] || '') + '00').slice(0, 2), 10);
            return neg ? -val : val;
        };
        const strictNonNegativePaise = (v) => {
            if (!isMoneyPresent(v)) return null;
            const s = String(v).trim();
            if (!/^\d+(?:\.\d{1,2})?$/.test(s)) return null;
            const p = s.split('.');
            const val = (Number(p[0]) * 100) + Number(((p[1] || '') + '00').slice(0, 2));
            return Number.isSafeInteger(val) ? val : null;
        };
        const formatPaiseINR = (paise) => {
            if (!Number.isSafeInteger(paise) || paise < 0) return null;
            return `INR ${Math.floor(paise / 100)}.${String(paise % 100).padStart(2, '0')}`;
        };

        const rctNo = rct.receipt_no || orig.receipt_no || rct.receipt_id || '—';
        let y = isA5 ? 11 : 14;
        const ensureSpace = (neededMm) => {
            if (y + neededMm <= maxBodyY) return;
            if (typeof doc.addPage === 'function') {
                doc.addPage();
                y = isA5 ? 13 : 16;
                doc.setFontSize(isA5 ? 7.2 : 8);
                doc.setTextColor(100, 116, 139);
                doc.text(`Receipt ${rctNo} (Continued)`, M, y);
                y += 5.5;
                doc.setTextColor(15, 23, 42);
            }
        };

        const logoUrl = (sch.has_historical_branding_snapshot && br.show_logo !== false)
            ? (br.logo_download_url || (br.logo && br.logo.download_url))
            : null;
        const sigUrl = (sch.has_historical_branding_snapshot && (br.show_authorized_signature || br.show_principal_signature))
            ? (br.authorized_signature_download_url || br.principal_signature_download_url || null)
            : null;
        const [logoMeta, sigMeta] = await Promise.all([
            logoUrl ? fetchAuthenticatedImageDetails(logoUrl) : Promise.resolve({ ok: false }),
            sigUrl ? fetchAuthenticatedImageDetails(sigUrl) : Promise.resolve({ ok: false }),
        ]);

        let xText = M;
        const logoSz = isA5 ? 14 : 18;
        if (logoMeta.ok && logoMeta.dataUrl) {
            try { doc.addImage(logoMeta.dataUrl, logoMeta.format || 'PNG', M, y - 3, logoSz, logoSz); xText = M + logoSz + 4; } catch (e) {}
        }
        const hdrTextW = pageW - M - xText;
        doc.setFontSize(isA5 ? 11.5 : 14);
        if (typeof doc.setFont === 'function') doc.setFont(undefined, 'bold');
        doc.setTextColor(30, 58, 138);
        doc.text(String(sch.school_name || 'School Receipt'), xText, y + 2);
        if (typeof doc.setFont === 'function') doc.setFont(undefined, 'normal');
        let hdrY = y + (isA5 ? 6.2 : 7);

        if (sch.has_historical_branding_snapshot && br.report_header_text) {
            const safeHdr = sanitizeCustomerDeclaration(br.report_header_text);
            if (safeHdr) {
                doc.setFontSize(isA5 ? 7.4 : 8.4); doc.setTextColor(71, 85, 105);
                wrapPdfTextLines(doc, safeHdr, hdrTextW, 90).forEach((ln) => {
                    doc.text(String(ln), xText, hdrY);
                    hdrY += 3.8;
                });
            }
        }
        const subParts = [];
        const addr = (sch.address && sch.address.display) || formatAddress(sch.address, sch.address_display);
        if (addr && addr !== '—') subParts.push(addr);
        if (br.show_udise_code !== false && sch.udise_code) subParts.push(`UDISE: ${sch.udise_code}`);
        if (br.show_affiliation_details !== false && sch.affiliation_board) {
            subParts.push(`${sch.affiliation_board}${sch.affiliation_no ? ' (' + sch.affiliation_no + ')' : ''}`);
        }
        if (br.show_contact_info !== false && (sch.official_phone || sch.official_email)) {
            subParts.push([sch.official_phone, sch.official_email].filter(Boolean).join(' | '));
        }
        if (br.effective_show_website && sch.website) subParts.push(sch.website);
        if (subParts.length) {
            doc.setFontSize(isA5 ? 6.9 : 7.8); doc.setTextColor(100, 116, 139);
            wrapPdfTextLines(doc, subParts.join(' · '), hdrTextW, 92).forEach((ln) => {
                doc.text(String(ln), xText, hdrY);
                hdrY += 3.6;
            });
        }

        y = Math.max(logoMeta.ok ? (y + logoSz + 1) : 24, hdrY + 1.5);
        doc.setDrawColor(30, 58, 138);
        doc.line(M, y, pageW - M, y);
        y += 4.5;

        const payNo = rct.payment_no || orig.payment_no || cs.payment_no || '—';
        const payModeRaw = rct.payment_mode || orig.payment_mode || cs.payment_mode || '—';
        const payMode = String(payModeRaw).replace(/_/g, ' ');
        const issuedAtRaw = rct.issued_at || orig.issued_at || '';
        const issuedDisplay = formatSchoolDateTime(issuedAtRaw, tz);
        const payerName = rct.payer_name || orig.payer_name || '—';
        const totalRecvRaw = pickFirstPresent([
            rct.total_received_amount, rct.total_amount, orig.total_received_amount, orig.total_amount, orig.fresh_payment_amount, cs.original_receipt_amount,
        ]);
        const allocRaw = pickFirstPresent([rct.allocated_amount, orig.allocated_amount]);
        const advRaw = pickFirstPresent([
            rct.newly_collected_advance_amount, rct.advance_amount, orig.newly_collected_advance_amount, orig.advance_amount,
        ]);
        const rType = rct.receipt_type || orig.receipt_type || (rct.is_advance_only ? 'ADVANCE_ONLY' : 'INVOICE_PAYMENT');
        const headingType = rType === 'ADVANCE_ONLY'
            ? 'ADVANCE FEE RECEIPT'
            : ((rType === 'INVOICE_AND_ADVANCE' || rType === 'FAMILY_INVOICE_AND_ADVANCE') ? 'FEE & ADVANCE RECEIPT' : 'FEE RECEIPT');
        const copyTag = rct.status === 'VOID'
            ? 'VOID'
            : (sp.is_bounced ? 'BOUNCED' : (meta.is_reprint_request ? 'REPRINT' : 'ORIGINAL'));

        if (typeof doc.setFillColor === 'function' && typeof doc.rect === 'function') {
            doc.setFillColor(241, 245, 249);
            doc.rect(M, y - 3.2, contentW, 8, 'F');
        }
        doc.setFontSize(isA5 ? 9.5 : 10.5); doc.setTextColor(15, 23, 42);
        if (typeof doc.setFont === 'function') doc.setFont(undefined, 'bold');
        doc.text(`${headingType}`, M + 2, y + 2);
        const rightHdr = `Receipt No: ${rctNo}  |  ${copyTag}`;
        const rHdrW = typeof doc.getTextWidth === 'function' ? doc.getTextWidth(rightHdr) : 65;
        doc.text(rightHdr, Math.max(M + 40, pageW - M - rHdrW - 2), y + 2);
        if (typeof doc.setFont === 'function') doc.setFont(undefined, 'normal');
        y += 8.5;

        const coll = rct.collected_by || docData.collected_by || {};
        const cashierTxt = coll.actor_name ? `${coll.actor_name}${coll.actor_code ? ' (' + coll.actor_code + ')' : ''}` : (coll.actor_code || 'School Counter');
        const famStudents = Array.isArray(rct.family_students) ? rct.family_students : [];
        const stuObj = rct.student || rct.advance_student || (famStudents.length === 1 ? famStudents[0] : null);
        const stuName = (stuObj && (stuObj.student_name || stuObj.full_name))
            || (rct.guardian && rct.guardian.full_name)
            || payerName;
        const admNo = (stuObj && stuObj.admission_no) || '—';
        const clsStr = stuObj ? resolveClassText(stuObj.current_class || stuObj.class_code || stuObj.class_name) : '';
        const secStr = stuObj ? resolveSectionText(stuObj.current_section || stuObj.section_name) : '';
        const clsSectionTxt = [clsStr, secStr].filter(Boolean).join(' ') || '—';
        const sesCode = resolveSessionFromAttr(rct.academic_session_attribution, stuObj) || '—';
        const guardName = (rct.guardian && rct.guardian.full_name) || '—';

        const refParts = [payMode];
        if (rct.reference_summary && rct.reference_summary.instrument_ref) {
            refParts.push(`Ref: ${rct.reference_summary.instrument_ref}${rct.reference_summary.bank_name ? ' (' + rct.reference_summary.bank_name + ')' : ''}`);
        } else if (rct.cheque_details && rct.cheque_details.cheque_no) {
            refParts.push(`Chq: ${rct.cheque_details.cheque_no}${rct.cheque_details.bank_name ? ' (' + rct.cheque_details.bank_name + ')' : ''}`);
        }

        const leftPairs = [
            `Student: ${stuName}`,
            `Admission No: ${admNo}`,
            clsStr ? `Class: ${clsStr}${secStr ? ', Section: ' + secStr : ''}` : (secStr ? `Section: ${secStr}` : 'Class / Sec: —'),
            `Session: ${sesCode}`,
            `Guardian: ${guardName}`,
        ];
        const rightPairs = [
            `Date & Time: ${issuedDisplay}`,
            `Payment Ref: ${payNo}`,
            `Mode: ${refParts.join(' · ')}`,
            `Received From: ${payerName}`,
            `Collected By: ${cashierTxt}`,
        ];
        const colHalfW = (contentW - 4) / 2;
        const rightX = M + colHalfW + 4;
        doc.setFontSize(isA5 ? 7.3 : 8.2); doc.setTextColor(30, 41, 59);
        const maxRows = Math.max(leftPairs.length, rightPairs.length);
        for (let idx = 0; idx < maxRows; idx++) {
            const lLines = wrapPdfTextLines(doc, leftPairs[idx] || '', colHalfW, 48);
            const rLines = wrapPdfTextLines(doc, rightPairs[idx] || '', colHalfW, 48);
            const rowLines = Math.max(lLines.length, rLines.length, 1);
            ensureSpace(rowLines * 4.2);
            for (let li = 0; li < rowLines; li++) {
                if (lLines[li]) doc.text(String(lLines[li]), M, y + li * 4);
                if (rLines[li]) doc.text(String(rLines[li]), rightX, y + li * 4);
            }
            y += rowLines * 4.1 + 0.5;
        }
        y += 1.5;

        // Soft background watermark placed clear of summary box
        if (rct.status === 'VOID' || sp.is_bounced || sp.is_fully_refunded || sp.is_partially_refunded || meta.is_reprint_request) {
            doc.setFontSize(isA5 ? 16 : 22);
            if (rct.status === 'VOID' || sp.is_bounced) doc.setTextColor(239, 185, 185);
            else if (sp.is_fully_refunded || sp.is_partially_refunded) doc.setTextColor(239, 198, 198);
            else doc.setTextColor(222, 228, 236);
            const wm = rct.status === 'VOID'
                ? 'VOID RECEIPT'
                : (sp.is_bounced ? 'CHEQUE BOUNCED' : (sp.is_fully_refunded ? 'FULLY REFUNDED' : (sp.is_partially_refunded ? 'PARTIALLY REFUNDED' : 'DUPLICATE / REPRINT')));
            doc.text(wm, isA5 ? 32 : 54, isA5 ? 132 : 184, { angle: 25 });
            doc.setTextColor(15, 23, 42);
        }

        let nextStartY = y + 1;
        if (famStudents.length > 0) {
            const famWidths = isA5 ? [30, 32, 22, 22, 22] : [42, 44, 32, 32, 32];
            doc.autoTable({
                head: [['Student (Adm No)', 'Class / Session', 'Applied', 'Advance', 'Total Paid']],
                body: famStudents.map((fs) => {
                    const fCls = resolveClassText(fs.current_class || fs.class_code || fs.class_name);
                    const fSec = resolveSectionText(fs.current_section || fs.section_name);
                    const fSes = resolveSessionText(fs.current_academic_session || fs.academic_session);
                    const clsSes = [fCls, fSec].filter(Boolean).join(' ') || '—';
                    const aP = toPaise(fs.allocated_total);
                    const advP = toPaise(fs.advance_amount);
                    const famTotStr = (aP !== null && advP !== null) ? `${((aP + advP) / 100).toFixed(2)}` : null;
                    return [
                        `${fs.student_name || '—'}${fs.admission_no ? ' (' + fs.admission_no + ')' : ''}`,
                        `${clsSes}${fSes ? ' · ' + fSes : ''}`,
                        fmtAmt(fs.allocated_total),
                        fmtAmt(fs.advance_amount),
                        fmtAmt(famTotStr),
                    ];
                }),
                startY: nextStartY,
                margin: { left: M, right: M, bottom: 25 },
                styles: { fontSize: isA5 ? 7.0 : 7.8, cellPadding: 2, overflow: 'linebreak' },
                headStyles: { fillColor: [30, 58, 138], textColor: 255 },
                columnStyles: {
                    0: { cellWidth: famWidths[0] },
                    1: { cellWidth: famWidths[1] },
                    2: { cellWidth: famWidths[2], halign: 'right' },
                    3: { cellWidth: famWidths[3], halign: 'right' },
                    4: { cellWidth: famWidths[4], halign: 'right', fontStyle: 'bold' },
                },
            });
            nextStartY = (doc.lastAutoTable && doc.lastAutoTable.finalY ? doc.lastAutoTable.finalY : nextStartY + 22) + 4;
        }

        const allocs = rct.allocations || [];
        const rebateEntriesAtIssue = Array.isArray(rct.rebate_entries) ? rct.rebate_entries : [];
        const bodyRows = allocs.length
            ? allocs.map((a) => {
                const perDisplay = formatBillingPeriodLabel(a.billing_period, a.billing_period_name);
                const allocPaise = toPaise(a.allocated_amount);
                const partSumPaise = Array.isArray(a.fee_particulars)
                    ? a.fee_particulars.reduce((acc, p) => acc + (toPaise(p && p.net_amount) || 0), 0)
                    : 0;
                const multiHeads = Array.isArray(a.fee_particulars) && a.fee_particulars.length > 1
                    && allocPaise !== null && partSumPaise > 0 && allocPaise === partSumPaise;
                let headsTxt = '';
                if (Array.isArray(a.fee_particulars) && a.fee_particulars.length) {
                    const seenLabels = new Set();
                    const cleanParts = [];
                    a.fee_particulars.forEach((p) => {
                        const headNm = displayFeeName(p.fee_head_name || '').trim();
                        const descTxt = displayFeeName(p.description || '').trim();
                        const sameText = headNm && descTxt && (
                            descTxt.toLowerCase() === headNm.toLowerCase()
                            || headNm.toLowerCase() === descTxt.toLowerCase()
                        );
                        const baseLabel = headNm
                            ? ((descTxt && !sameText) ? `${headNm} — ${descTxt}` : headNm)
                            : (descTxt || 'School Fee');
                        const amtTag = (multiHeads && isMoneyPresent(p.net_amount)) ? ` (INR ${String(p.net_amount).trim()})` : '';
                        const pPer = formatBillingPeriodLabel(p.billing_period || a.billing_period, p.billing_period_name);
                        const fullPart = `${baseLabel}${amtTag}${pPer && pPer !== '—' && pPer !== perDisplay ? ' - ' + pPer : ''}`;
                        const dedupKey = fullPart.toLowerCase();
                        if (!seenLabels.has(dedupKey)) {
                            seenLabels.add(dedupKey);
                            cleanParts.push(fullPart);
                        }
                    });
                    headsTxt = cleanParts.join('\n');
                    if (perDisplay && perDisplay !== '—' && !headsTxt.includes(perDisplay)) {
                        headsTxt = `${headsTxt}\n(${perDisplay})`;
                    }
                } else {
                    headsTxt = `School Fee${perDisplay !== '—' ? ' (' + perDisplay + ')' : ''}`;
                }
                const invTag = `${a.invoice_no || 'Bill'}${perDisplay !== '—' ? '\n' + perDisplay : ''}`;
                return [
                    a.student_name || stuName,
                    invTag,
                    resolveSessionText(a.academic_year_code || a.academic_session) || sesCode || '—',
                    headsTxt,
                    fmtAmt(a.allocated_amount),
                ];
            })
            : [[
                stuName,
                (rType === 'ADVANCE_ONLY') ? 'Advance Deposit' : 'Fee Payment',
                sesCode || '—',
                (rType === 'ADVANCE_ONLY') ? 'Student Advance Fee Deposit' : '—',
                fmtAmt(pickFirstPresent([advRaw, totalRecvRaw])),
            ]];

        const tblWidths = isA5 ? [18, 29, 14, 46, 21] : [28, 36, 18, 72, 28];
        doc.autoTable({
            head: [['Student', 'Bill & Period', 'Session', 'Fee Particulars', 'Amount Paid']],
            body: bodyRows,
            startY: nextStartY,
            margin: { left: M, right: M, bottom: 25 },
            styles: { fontSize: isA5 ? 7.0 : 7.8, cellPadding: 2.2, overflow: 'linebreak' },
            headStyles: { fillColor: [30, 58, 138], textColor: 255 },
            columnStyles: {
                0: { cellWidth: tblWidths[0] },
                1: { cellWidth: tblWidths[1] },
                2: { cellWidth: tblWidths[2] },
                3: { cellWidth: tblWidths[3] },
                4: { cellWidth: tblWidths[4], halign: 'right', fontStyle: 'bold' },
            },
        });
        y = (doc.lastAutoTable && doc.lastAutoTable.finalY ? doc.lastAutoTable.finalY : 95) + 6;

        // Highlighted Total Amount Received, Selected-Bills Remaining Due & Amount in Words box
        const advPaiseVal = toPaise(advRaw);
        const allocPaiseVal = toPaise(allocRaw);
        const hasInvoiceAllocations = Array.isArray(allocs) && allocs.length > 0;
        const showSelectedBillsRemaining = rType !== 'ADVANCE_ONLY' || hasInvoiceAllocations;
        let selectedBillsRemainingTxt = null;
        if (showSelectedBillsRemaining && !hasInvoiceAllocations) {
            selectedBillsRemainingTxt = 'Not recorded';
        } else if (hasInvoiceAllocations) {
            let remPaiseSum = 0;
            let allValidRem = true;
            const seenAllocInvs = new Map();
            for (const a of allocs) {
                if (!a || typeof a !== 'object') {
                    allValidRem = false;
                    break;
                }
                const invoiceId = String(a.invoice_id || '').trim();
                const invoiceNo = String(a.invoice_no || '').trim();
                const aliases = [];
                if (invoiceId) aliases.push(`id:${invoiceId}`);
                if (invoiceNo) aliases.push(`no:${invoiceNo}`);
                const remP = strictNonNegativePaise(a.remaining_after);
                if (!aliases.length || remP === null) {
                    allValidRem = false;
                    break;
                }
                const matchingRecords = new Set(aliases.map((key) => seenAllocInvs.get(key)).filter(Boolean));
                if (matchingRecords.size > 1) {
                    allValidRem = false;
                    break;
                }
                const existing = matchingRecords.values().next().value;
                if (existing) {
                    if (existing.remainingPaise !== remP) allValidRem = false;
                    if (!allValidRem) break;
                    aliases.forEach((key) => seenAllocInvs.set(key, existing));
                    continue;
                }
                if (!Number.isSafeInteger(remPaiseSum + remP)) {
                    allValidRem = false;
                    break;
                }
                remPaiseSum += remP;
                const record = { remainingPaise: remP };
                aliases.forEach((key) => seenAllocInvs.set(key, record));
            }
            selectedBillsRemainingTxt = allValidRem ? formatPaiseINR(remPaiseSum) : 'Not recorded';
            if (!selectedBillsRemainingTxt) selectedBillsRemainingTxt = 'Not recorded';
        }
        const rebateByInvoiceAtIssue = new Map(rebateEntriesAtIssue.map((entry) => [String(entry.invoice_id || ''), entry]));
        const rebateSummaryRows = allocs.filter((a) => a && rebateByInvoiceAtIssue.has(String(a.invoice_id || ''))).map((a) => {
            const rebate = rebateByInvoiceAtIssue.get(String(a.invoice_id || ''));
            const initial = toPaise(a.initial_concession_amount);
            const prior = toPaise(a.previous_rebates_amount);
            const current = toPaise(rebate.amount);
            const currentPaid = toPaise(a.current_received_amount);
            const priorPaid = toPaise(a.paid_before);
            return {
                invoiceNo: a.invoice_no || 'Bill',
                initialConcession: initial === null ? 'Not recorded' : formatPaiseINR(initial),
                previousRebates: prior === null ? 'Not recorded' : formatPaiseINR(prior),
                currentRebate: current === null ? 'Not recorded' : formatPaiseINR(current),
                totalRebate: (initial === null || prior === null || current === null) ? 'Not recorded' : formatPaiseINR(initial + prior + current),
                netFee: fmtAmt(a.net_fee_amount),
                previousPaid: priorPaid === null ? 'Not recorded' : formatPaiseINR(priorPaid),
                currentPaid: currentPaid === null ? 'Not recorded' : formatPaiseINR(currentPaid),
                totalPaid: toPaise(a.total_paid_after) === null ? 'Not recorded' : formatPaiseINR(toPaise(a.total_paid_after)),
                due: toPaise(a.remaining_after) === null ? 'Not recorded' : formatPaiseINR(toPaise(a.remaining_after)),
                reason: rebate.reason || '',
            };
        });
        const rebateSummaryLines = [];
        rebateSummaryRows.forEach((r) => {
            [
                `Invoice ${r.invoiceNo} — Net fee: ${r.netFee}; Initial concession: ${r.initialConcession}; Previous rebates: ${r.previousRebates}; Current rebate: ${r.currentRebate}; Total concession / rebates: ${r.totalRebate}`,
                `Previously paid: ${r.previousPaid}; Current payment: ${r.currentPaid}; Total paid: ${r.totalPaid}; Remaining due: ${r.due}`,
                `Current rebate reason: ${r.reason}`,
            ].forEach((txt) => wrapPdfTextLines(doc, txt, contentW, isA5 ? 58 : 90).forEach((ln) => rebateSummaryLines.push(String(ln))));
        });
        const wordsStr = formatAmountInWordsINR(totalRecvRaw);
        const wordLines = wrapPdfTextLines(doc, `Amount in Words: ${wordsStr}`, contentW - 8, 92);
        const boxH = 11
            + (wordLines.length * 4.2)
            + (advPaiseVal > 0 || (allocPaiseVal !== null && toPaise(totalRecvRaw) !== allocPaiseVal) ? 4.5 : 0)
            + (selectedBillsRemainingTxt !== null ? 4.8 : 0)
            + (rebateSummaryLines.length ? (rebateSummaryLines.length * (isA5 ? 3.8 : 4.0)) + 2 : 0);
        ensureSpace(boxH + 6);
        if (typeof doc.setFillColor === 'function' && typeof doc.rect === 'function') {
            doc.setFillColor(239, 246, 255);
            doc.setDrawColor(30, 58, 138);
            doc.rect(M, y, contentW, boxH, 'FD');
        }
        let by = y + 5.5;
        doc.setFontSize(isA5 ? 9.5 : 10.5);
        if (typeof doc.setFont === 'function') doc.setFont(undefined, 'bold');
        doc.setTextColor(30, 58, 138);
        doc.text('Total Amount Received:', M + 4, by);
        const totValTxt = fmtAmt(totalRecvRaw);
        const totValW = typeof doc.getTextWidth === 'function' ? doc.getTextWidth(totValTxt) : 28;
        doc.text(totValTxt, pageW - M - totValW - 4, by);
        if (typeof doc.setFont === 'function') doc.setFont(undefined, 'normal');
        by += 4.8;

        if (advPaiseVal !== null && advPaiseVal > 0) {
            doc.setFontSize(isA5 ? 7.2 : 8.0); doc.setTextColor(51, 65, 85);
            doc.text(`Applied to Bills: ${fmtAmt(allocRaw ?? '0.00')}   |   Advance Deposited: ${fmtAmt(advRaw)}`, M + 4, by);
            by += 4.5;
        } else if (allocPaiseVal !== null && toPaise(totalRecvRaw) !== allocPaiseVal) {
            doc.setFontSize(isA5 ? 7.2 : 8.0); doc.setTextColor(51, 65, 85);
            doc.text(`Applied to Bills: ${fmtAmt(allocRaw)}`, M + 4, by);
            by += 4.5;
        }

        if (selectedBillsRemainingTxt !== null) {
            doc.setFontSize(isA5 ? 7.6 : 8.4);
            if (typeof doc.setFont === 'function') doc.setFont(undefined, 'bold');
            doc.setTextColor(15, 23, 42);
            doc.text('Remaining Due (Selected Bills):', M + 4, by);
            const remValW = typeof doc.getTextWidth === 'function' ? doc.getTextWidth(selectedBillsRemainingTxt) : 28;
            doc.text(selectedBillsRemainingTxt, pageW - M - remValW - 4, by);
            if (typeof doc.setFont === 'function') doc.setFont(undefined, 'normal');
            by += 4.8;
        }

        if (rebateSummaryLines.length) {
            doc.setFontSize(isA5 ? 6.8 : 7.6);
            doc.setTextColor(51, 65, 85);
            rebateSummaryLines.forEach((ln) => {
                doc.text(ln, M + 4, by);
                by += isA5 ? 3.8 : 4.0;
            });
            by += 1;
        }

        doc.setFontSize(isA5 ? 7.6 : 8.4); doc.setTextColor(15, 23, 42);
        wordLines.forEach((ln) => {
            doc.text(String(ln), M + 4, by);
            by += 4.1;
        });
        y += boxH + 5;

        const rawCounterRemarks = (rct.reference_summary && typeof rct.reference_summary.remarks === 'string')
            ? rct.reference_summary.remarks
                .replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g, '')
                .replace(/\r\n?/g, '\n')
            : '';
        if (rawCounterRemarks.trim()) {
            const remarkParagraphs = rawCounterRemarks.split('\n');
            const remarkLines = [];
            doc.setFontSize(isA5 ? 7.4 : 8.2);
            remarkParagraphs.forEach((para, pIdx) => {
                const lineText = pIdx === 0 ? `Counter Remarks: ${para}` : para;
                if (!lineText.trim()) {
                    remarkLines.push('');
                    return;
                }
                wrapPdfTextLines(doc, lineText, contentW, isA5 ? 64 : 92).forEach((ln) => {
                    remarkLines.push(String(ln));
                });
            });
            doc.setTextColor(30, 41, 59);
            remarkLines.forEach((ln) => {
                ensureSpace(4.5);
                if (ln) doc.text(ln, M, y);
                y += isA5 ? 4.0 : 4.3;
            });
            y += 2;
        }

        const refundedPaise = toPaise(cs.refunded_amount ?? cs.total_processed_refund_amount);
        if (rct.status === 'VOID' || sp.is_bounced || sp.is_fully_refunded || sp.is_partially_refunded || (refundedPaise !== null && refundedPaise > 0)) {
            doc.setFontSize(8.2);
            doc.setTextColor(153, 27, 27);
            const statusSummary = sp.is_bounced
                ? 'Status Notice: Cheque Bounced — Reversed (not valid as active payment confirmation).'
                : (rct.status === 'VOID'
                    ? 'Status Notice: Receipt VOID (not valid as active payment confirmation).'
                    : `Status Notice: Refunded ${fmtAmt(cs.refunded_amount ?? cs.total_processed_refund_amount)} | Net Settled: ${fmtAmt(cs.net_settled_amount)}`);
            wrapPdfTextLines(doc, statusSummary, contentW, 95).forEach((ln) => {
                ensureSpace(5);
                doc.text(String(ln), M, y);
                y += 4.5;
            });
            doc.setTextColor(15, 23, 42);
        }

        const safeSchoolDecl = sanitizeCustomerDeclaration(rct.receipt_declaration || br.receipt_declaration);
        if (safeSchoolDecl) {
            doc.setFontSize(7.6); doc.setTextColor(71, 85, 105);
            wrapPdfTextLines(doc, safeSchoolDecl, contentW, 100).forEach((ln) => {
                ensureSpace(4.5);
                doc.text(String(ln), M, y);
                y += 4.0;
            });
            y += 2;
        }

        ensureSpace(22);
        if (br.show_school_stamp || br.has_school_stamp) {
            doc.setDrawColor(148, 163, 184);
            if (typeof doc.rect === 'function') doc.rect(M, y + 1, 34, 14);
            doc.setFontSize(7.2); doc.setTextColor(100, 116, 139);
            doc.text('School Stamp', M + 8, y + 9);
        }
        if (sigMeta.ok && sigMeta.dataUrl) {
            try { doc.addImage(sigMeta.dataUrl, sigMeta.format || 'PNG', pageW - M - 48, y - 1, 34, 10); } catch (e) {}
        }
        const sigLabel = rct.authorized_signatory_designation || br.authorized_signatory_designation || (sch.principal_name ? `Principal (${sch.principal_name})` : 'Authorized Signatory');
        doc.setFontSize(isA5 ? 7.6 : 8.4); doc.setTextColor(15, 23, 42);
        doc.setDrawColor(100, 116, 139);
        doc.line(pageW - M - 52, y + 11, pageW - M, y + 11);
        doc.text(String(sigLabel).slice(0, 42), pageW - M - 52, y + 15.5);

        applyIndicProFooter(doc, M, {
            isReceipt: true,
            schoolFooterText: sch.has_historical_branding_snapshot ? br.report_footer_text : '',
        });

        const outName = filename || `${rctNo === '—' ? 'receipt' : rctNo}.pdf`;
        if (opts && opts.buildOnly) {
            let pdfBase64 = '';
            try {
                if (typeof doc.output === 'function') {
                    const uri = doc.output('datauristring');
                    if (typeof uri === 'string' && uri.includes(',')) {
                        pdfBase64 = uri.split(',', 2)[1] || '';
                    }
                    if (!pdfBase64 && typeof btoa === 'function') {
                        const ab = doc.output('arraybuffer');
                        if (ab) {
                            const bytes = new Uint8Array(ab);
                            let bin = '';
                            for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
                            pdfBase64 = btoa(bin);
                        }
                    }
                }
            } catch (e) {}
            return { doc, filename: outName, pdfBase64 };
        }
        if (typeof safeDownloadPDF === 'function') await safeDownloadPDF(doc, outName);
        else doc.save(outName);
        return { doc, filename: outName, pdfBase64: '' };
    }

    function normalizePhoneE164(rawValue) {
        const raw = String(rawValue || '').trim();
        if (!raw) return { ok: false, e164: null, whatsapp_digits: null, is_indian: false, error: 'Mobile number is missing.' };
        let cleaned = raw.replace(/[\s().\-_\u200e\u200f\u202a-\u202e]+/g, '');
        if (cleaned.startsWith('00') && cleaned.length > 4) cleaned = '+' + cleaned.slice(2);
        if (cleaned.startsWith('+')) {
            const body = cleaned.slice(1);
            if (!/^\d+$/.test(body)) {
                return { ok: false, e164: null, whatsapp_digits: null, is_indian: false, error: 'Phone number contains invalid characters.' };
            }
            let digits = body;
            if (digits.startsWith('910') && digits.length === 13 && /^[6-9]/.test(digits[3])) {
                digits = '91' + digits.slice(3);
            }
            if (digits.startsWith('91')) {
                const nat = digits.slice(2);
                if (nat.length !== 10 || !/^[6-9]/.test(nat)) {
                    return { ok: false, e164: null, whatsapp_digits: null, is_indian: true, error: 'Indian mobile number after +91 must be 10 digits starting with 6-9.' };
                }
                return { ok: true, e164: '+' + digits, whatsapp_digits: digits, is_indian: true, error: null };
            }
            if (digits.length < 8 || digits.length > 15 || digits.startsWith('0')) {
                return { ok: false, e164: null, whatsapp_digits: null, is_indian: false, error: 'International phone number must have 8 to 15 digits after +.' };
            }
            if (/^(\d)\1+$/.test(digits)) {
                return { ok: false, e164: null, whatsapp_digits: null, is_indian: false, error: 'Phone number appears invalid.' };
            }
            return { ok: true, e164: '+' + digits, whatsapp_digits: digits, is_indian: false, error: null };
        }
        if (!/^\d+$/.test(cleaned)) {
            return { ok: false, e164: null, whatsapp_digits: null, is_indian: false, error: 'Phone number contains invalid characters.' };
        }
        if (cleaned.length === 10 && /^[6-9]/.test(cleaned)) {
            if (/^(\d)\1+$/.test(cleaned)) {
                return { ok: false, e164: null, whatsapp_digits: null, is_indian: true, error: 'Mobile number appears invalid.' };
            }
            return { ok: true, e164: '+91' + cleaned, whatsapp_digits: '91' + cleaned, is_indian: true, error: null };
        }
        if (cleaned.length === 11 && cleaned.startsWith('0') && /^[6-9]/.test(cleaned[1])) {
            const nat = cleaned.slice(1);
            return { ok: true, e164: '+91' + nat, whatsapp_digits: '91' + nat, is_indian: true, error: null };
        }
        if (cleaned.length === 12 && cleaned.startsWith('91') && /^[6-9]/.test(cleaned[2])) {
            return { ok: true, e164: '+' + cleaned, whatsapp_digits: cleaned, is_indian: true, error: null };
        }
        return {
            ok: false,
            e164: null,
            whatsapp_digits: null,
            is_indian: false,
            error: 'Enter a valid 10-digit Indian mobile number or international number with +country code.',
        };
    }

    function validateEmailSimple(rawValue) {
        const raw = String(rawValue || '').trim();
        if (!raw) return { ok: false, email: null, error: 'Email address is missing.' };
        if (raw.length > 254 || !/^[^\s@<>"']+@[^\s@<>"']+\.[^\s@<>"']{2,}$/.test(raw)) {
            return { ok: false, email: null, error: 'Email address format is invalid.' };
        }
        return { ok: true, email: raw, error: null };
    }

    function buildReceiptSharePdfFilename(receiptNo) {
        const clean = String(receiptNo || '').trim().replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^[._-]+|[._-]+$/g, '') || 'RECEIPT';
        return `Fee_Receipt_${clean}.pdf`;
    }

    function _extractShareReceiptContext(docData) {
        const d = docData || {};
        const sch = d.school || {};
        const rct = d.receipt || {};
        const orig = (rct.original_receipt_data && typeof rct.original_receipt_data === 'object') ? rct.original_receipt_data : {};
        const cs = d.current_status || {};
        const tz = getSchoolTimeZone(sch);
        const famStudents = Array.isArray(rct.family_students) ? rct.family_students : [];
        const stuObj = rct.student || rct.advance_student || (famStudents.length === 1 ? famStudents[0] : null);
        const studentName = famStudents.length > 1
            ? famStudents.map((s) => (s && (s.student_name || s.full_name))).filter(Boolean).join(', ')
            : ((stuObj && (stuObj.student_name || stuObj.full_name)) || rct.payer_name || 'Student');
        const clsStr = stuObj ? resolveClassText(stuObj.current_class || stuObj.class_code || stuObj.class_name) : '';
        const secStr = stuObj ? resolveSectionText(stuObj.current_section || stuObj.section_name) : '';
        const sesCode = resolveSessionFromAttr(rct.academic_session_attribution, stuObj) || '—';
        const amountRaw = pickFirstPresent([
            rct.total_received_amount, rct.total_amount, orig.total_received_amount, orig.total_amount, orig.fresh_payment_amount, cs.original_receipt_amount,
        ]) || '0.00';
        const issuedRaw = rct.issued_at || orig.issued_at || '';
        const payDate = formatSchoolDate(issuedRaw, tz);
        const payModeRaw = rct.payment_mode || orig.payment_mode || cs.payment_mode || '—';
        const payMode = String(payModeRaw).replace(/_/g, ' ');
        const receiptNo = String(rct.receipt_no || orig.receipt_no || rct.receipt_id || '—');
        const schoolName = String(sch.school_name || 'School Office');
        return {
            schoolName,
            studentName,
            clsStr: clsStr || '—',
            secStr: secStr || '',
            sesCode,
            amount: String(amountRaw).trim(),
            payDate,
            payMode,
            receiptNo,
            status: String(rct.status || 'ACTIVE').toUpperCase(),
            sp: rct.status_presentation || {},
        };
    }

    function buildReceiptShareEmailSubject(docData) {
        const ctx = _extractShareReceiptContext(docData);
        return `Fee Payment Receipt \u2013 ${ctx.studentName} \u2013 ${ctx.receiptNo}`;
    }

    function buildReceiptShareMessage(docData, opts) {
        const ctx = _extractShareReceiptContext(docData);
        const cfg = opts || {};
        const guardianName = String(cfg.guardianName || '').trim() || 'Parent / Guardian';
        const classLine = ctx.secStr && ctx.clsStr !== '—'
            ? `${ctx.clsStr} \u2013 ${ctx.secStr}`
            : ctx.clsStr;
        const lines = [
            `Dear ${guardianName},`,
            '',
            'We have successfully recorded the fee payment for your child.',
            '',
            `Student: ${ctx.studentName}`,
            `Class: ${classLine}`,
            `Academic Session: ${ctx.sesCode}`,
            `Amount Received: INR ${ctx.amount}`,
            `Payment Date: ${ctx.payDate}`,
            `Payment Mode: ${ctx.payMode}`,
            `Receipt No: ${ctx.receiptNo}`,
            '',
            'Please find the fee receipt attached for your records.',
            '',
            'Thank you for your payment.',
            '',
            'Regards,',
            ctx.schoolName,
            '',
            'Powered by IndicPro \u2013 Smart School Management ERP',
            'https://www.indicpro.com',
        ];
        return lines.join('\n');
    }

    function resolveReceiptGuardianCandidates(docData, linkedContacts) {
        const rct = (docData && docData.receipt) || {};
        const payerGid = rct.guardian && rct.guardian.guardian_id ? String(rct.guardian.guardian_id) : '';
        const list = Array.isArray(linkedContacts) ? linkedContacts : [];
        const sorted = list
            .filter((g) => g && (g.full_name || g.guardian_name || g.mobile || g.guardian_mobile || g.email || g.guardian_email))
            .slice()
            .sort((a, b) => {
                const aWa = a.whatsapp_no ? 0 : 1;
                const bWa = b.whatsapp_no ? 0 : 1;
                if (aWa !== bWa) return aWa - bWa;
                const aPri = a.is_primary_contact ? 0 : 1;
                const bPri = b.is_primary_contact ? 0 : 1;
                if (aPri !== bPri) return aPri - bPri;
                const aPayer = (payerGid && String(a.guardian_id || '') === payerGid) ? 0 : 1;
                const bPayer = (payerGid && String(b.guardian_id || '') === payerGid) ? 0 : 1;
                if (aPayer !== bPayer) return aPayer - bPayer;
                const aFee = a.is_fee_payer ? 0 : 1;
                const bFee = b.is_fee_payer ? 0 : 1;
                return aFee - bFee;
            });

        const candidates = [];
        sorted.forEach((g, idx) => {
            const name = String(g.full_name || g.guardian_name || 'Guardian').trim();
            const rel = String(g.relationship || '').trim();
            const relLabel = rel ? ` (${rel.replace(/_/g, ' ')})` : '';
            const primaryNum = String(g.whatsapp_no || g.mobile || g.guardian_mobile || '').trim();
            const altNum = String(g.alternate_mobile || g.guardian_alternate_mobile || '').trim();
            const email = String(g.email || g.guardian_email || '').trim();
            const tags = [];
            if (g.whatsapp_no) tags.push('WhatsApp');
            if (g.is_primary_contact) tags.push('Primary');
            if (payerGid && String(g.guardian_id || '') === payerGid) tags.push('Payer');
            else if (g.is_fee_payer) tags.push('Fee Payer');
            const tagStr = tags.length ? ` [${tags.join(', ')}]` : '';

            candidates.push({
                key: `g_${idx}_primary`,
                guardian_id: g.guardian_id || null,
                guardian_name: name,
                relationship: rel,
                phone: primaryNum,
                phone_norm: primaryNum ? normalizePhoneE164(primaryNum) : null,
                email,
                is_primary_contact: Boolean(g.is_primary_contact),
                is_whatsapp_explicit: Boolean(g.whatsapp_no),
                is_alternate_slot: false,
                label: `${name}${relLabel}${tagStr}${primaryNum ? ' — ' + primaryNum : ''}${email ? ' · ' + email : ''}`,
            });

            if (altNum && altNum !== primaryNum) {
                const nPrim = primaryNum ? normalizePhoneE164(primaryNum) : null;
                const nAlt = normalizePhoneE164(altNum);
                const sameE164 = nPrim && nPrim.ok && nAlt && nAlt.ok && nPrim.e164 === nAlt.e164;
                if (!sameE164) {
                    candidates.push({
                        key: `g_${idx}_alt`,
                        guardian_id: g.guardian_id || null,
                        guardian_name: name,
                        relationship: rel,
                        phone: altNum,
                        phone_norm: nAlt,
                        email,
                        is_primary_contact: Boolean(g.is_primary_contact),
                        is_whatsapp_explicit: false,
                        is_alternate_slot: true,
                        label: `${name}${relLabel} [Alternate Mobile] — ${altNum}${email ? ' · ' + email : ''}`,
                    });
                }
            }
        });
        return candidates;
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
            const admCls = resolveClassText(ac.current_class || ac.class_code || ac.class_name) || '—';
            const admSec = resolveSectionText(ac.current_section || ac.section_name);
            const admSes = resolveSessionText(exam.academic_year_code || exam.academic_year_name || ac.academic_session) || '—';
            doc.text(`Admit Card No: ${ac.admit_card_no || '—'}   Status: ${ac.status || '—'}`, 14, 42);
            doc.text(`Student: ${ac.student_name || '—'}   Adm No: ${ac.admission_no || '—'}`, 14, 48);
            doc.text(`Class / Section: ${[admCls, admSec].filter(Boolean).join(' ')}   Roll No: ${ac.roll_no || '—'}`, 14, 54);
            doc.text(`Session: ${admSes}   Dates: ${formatSchoolDate(exam.start_date)} to ${formatSchoolDate(exam.end_date)}`, 14, 60);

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
            const rcCls = resolveClassText(stu.current_class || stu.class_name || stu.class_code) || '—';
            const rcSec = resolveSectionText(stu.current_section || stu.section_name);
            const rcSes = resolveSessionText(stu.academic_year_name || stu.academic_year_code || exam.academic_year_code) || '—';
            doc.text(`Student: ${stu.student_name || '—'}   Admission No: ${stu.admission_no || '—'}`, 14, 42);
            doc.text(`Class / Section: ${[rcCls, rcSec].filter(Boolean).join(' ')}   Roll No: ${stu.roll_no || '—'}`, 14, 48);
            doc.text(`Academic Session: ${rcSes}`, 14, 54);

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

    async function exportStudentStatementPDF(stmtBundle, filename, opts) {
        if (!window.jspdf || !window.jspdf.jsPDF) {
            alert('jsPDF library is unavailable.');
            return;
        }
        const info = await loadSchoolBrandingInfo();
        const doc = new window.jspdf.jsPDF({ orientation: 'l', format: 'a4' });
        const M = 14;
        const pageW = doc.internal.pageSize.getWidth();
        const pageH = doc.internal.pageSize.getHeight();
        const contentW = pageW - M * 2;
        const sch = (stmtBundle && stmtBundle.school) || info.settings || {};
        const br = (sch && sch.branding) || info.branding || {};
        const tz = getSchoolTimeZone(sch);
        const stu = (stmtBundle && stmtBundle.student) || {};
        const totals = (stmtBundle && stmtBundle.totals) || {};
        const rows = Array.isArray(stmtBundle && stmtBundle.rows) ? stmtBundle.rows : [];
        const fmtAmt = (v) => (isMoneyPresent(v) ? `INR ${String(v).trim()}` : '—');

        const logoUrl = (br.show_logo !== false) ? (br.logo_download_url || (br.logo && br.logo.download_url)) : null;
        const logoMeta = logoUrl ? await fetchAuthenticatedImageDetails(logoUrl) : { ok: false };

        let xText = M;
        if (logoMeta.ok && logoMeta.dataUrl) {
            try {
                doc.addImage(logoMeta.dataUrl, logoMeta.format || 'PNG', M, 10, 16, 16);
                xText = M + 20;
            } catch (e) {}
        }

        const schoolName = sch.school_name || br.school_name || 'School Fee Statement';
        doc.setFontSize(14); doc.setTextColor(30, 58, 138);
        doc.text(String(schoolName), xText, 16);

        const subParts = [];
        const addr = formatAddress(sch.address, sch.address_display);
        if (addr && addr !== '—') subParts.push(addr);
        if (br.show_udise_code !== false && sch.udise_code) subParts.push(`UDISE: ${sch.udise_code}`);
        if (br.show_contact_info !== false && (sch.official_phone || sch.official_email)) {
            subParts.push([sch.official_phone, sch.official_email].filter(Boolean).join(' | '));
        }
        if (br.effective_show_website && sch.website) subParts.push(sch.website);
        let hdrY = 21.5;
        if (subParts.length) {
            doc.setFontSize(8); doc.setTextColor(100, 116, 139);
            doc.text(subParts.join(' · ').slice(0, 145), xText, hdrY);
            hdrY += 5;
        }
        const ruleY = Math.max(28, hdrY + 2);
        doc.setDrawColor(203, 213, 225);
        doc.line(M, ruleY, pageW - M, ruleY);

        let y = ruleY + 6;
        doc.setFontSize(11.5); doc.setTextColor(15, 23, 42);
        doc.text(`ANNUAL STUDENT FEE STATEMENT — ${stu.full_name || stu.student_name || 'Student'}`, M, y);
        doc.setFontSize(8.5); doc.setTextColor(71, 85, 105);
        doc.text(`Generated: ${formatSchoolDateTime(new Date().toISOString(), tz)}`, pageW - M - 58, y);
        y += 5.5;

        const clsStr = resolveClassText(stu.class_code || stu.class_name || (stu.current_enrollment && stu.current_enrollment.class_name));
        const secStr = resolveSectionText(stu.section_name || (stu.current_enrollment && stu.current_enrollment.section_name));
        const clsDisplay = [clsStr, secStr].filter(Boolean).join(' ') || '—';
        const filterTxt = (stmtBundle && stmtBundle.filter_label) || 'All Sessions';
        doc.text(
            `Student ID: ${stu.student_code || '—'} · Admission No: ${stu.admission_no || '—'} · Class / Section: ${clsDisplay} · Admission Date: ${formatSchoolDate(stu.admission_date, tz)} · Filter: ${filterTxt}`,
            M,
            y
        );
        y += 6;

        const grossDemandVal = pickFirstPresent([totals.gross_demand, totals.total_billed]);
        const netDemandVal = pickFirstPresent([totals.net_demand, totals.total_billed]);
        doc.autoTable({
            head: [['Gross Fee Demand', 'Total Concession', 'Net Fee Demand', 'Total Paid', 'Advance Deposited', 'Advance Adjusted', 'Refunds / Reversals', 'Total Settled', 'Outstanding Due']],
            body: [[
                fmtAmt(grossDemandVal),
                fmtAmt(totals.total_concessions),
                fmtAmt(netDemandVal),
                fmtAmt(totals.cash_online_paid),
                fmtAmt(totals.advance_deposited),
                fmtAmt(totals.advance_adjusted),
                fmtAmt(totals.refunds_reversals),
                fmtAmt(totals.total_settled),
                fmtAmt(totals.outstanding_balance),
            ]],
            startY: y,
            margin: { left: M, right: M },
            styles: { fontSize: 7.8, cellPadding: 2.2, halign: 'right' },
            headStyles: { fillColor: [241, 245, 249], textColor: [15, 23, 42] },
        });
        y = (doc.lastAutoTable && doc.lastAutoTable.finalY ? doc.lastAutoTable.finalY : y + 18) + 5;

        doc.autoTable({
            head: [['Month / Year', 'Session', 'Bill No & Date', 'Fee Particulars (Frequency)', 'Gross', 'Concession', 'Net Bill', 'Total Paid', 'Adv Adj', 'Total Settled', 'Balance Due', 'Receipts & Dates', 'Status']],
            body: rows.length
                ? rows.map((r) => [
                    String(r.billing_period_display || formatBillingPeriodLabel(r.billing_period, r.billing_period_name)),
                    resolveSessionText(r.academic_year_code || r.academic_session) || '—',
                    `${r.invoice_no || '—'}\n${formatSchoolDate(r.issue_date, tz)}`,
                    String(r.fee_heads_label || '—'),
                    fmtAmt(r.gross_amount ?? r.billed_amount),
                    fmtAmt(r.concession_amount),
                    fmtAmt(r.billed_amount),
                    fmtAmt(r.paid_amount),
                    fmtAmt(r.adjusted_amount),
                    fmtAmt(r.settled_amount),
                    fmtAmt(r.outstanding_amount),
                    String(r.receipt_dates_label || '—'),
                    String(r.status || '—'),
                ])
                : [['—', '—', 'No billing records matched filter.', '—', '—', '—', '—', '—', '—', '—', '—', '—', '—']],
            startY: y,
            margin: { left: M, right: M, bottom: 25 },
            styles: { fontSize: 6.8, cellPadding: 1.4, overflow: 'linebreak' },
            headStyles: { fillColor: [30, 58, 138], textColor: 255, fontSize: 6.7 },
            columnStyles: {
                0: { cellWidth: 20 },
                1: { cellWidth: 14 },
                2: { cellWidth: 30 },
                3: { cellWidth: 38 },
                4: { cellWidth: 18, halign: 'right' },
                5: { cellWidth: 18, halign: 'right' },
                6: { cellWidth: 18, halign: 'right' },
                7: { cellWidth: 18, halign: 'right' },
                8: { cellWidth: 16, halign: 'right' },
                9: { cellWidth: 18, halign: 'right', fontStyle: 'bold' },
                10: { cellWidth: 18, halign: 'right', fontStyle: 'bold' },
                11: { cellWidth: 31 },
                12: { cellWidth: 12 },
            },
        });

        let footY = (doc.lastAutoTable && doc.lastAutoTable.finalY ? doc.lastAutoTable.finalY : y + 30) + 6;
        if (footY > pageH - 28 && typeof doc.addPage === 'function') {
            doc.addPage();
            footY = 18;
        }
        doc.setFontSize(7.6); doc.setTextColor(71, 85, 105);
        wrapPdfTextLines(
            doc,
            'Note: Net Fee Demand = Gross Fee Demand - Total Concession. Total Settled = Total Paid + Advance Adjusted (shared family payments include only this student\'s attributed share).',
            contentW,
            135,
        ).forEach((ln) => {
            doc.text(String(ln), M, footY);
            footY += 4.1;
        });

        applyIndicProFooter(doc, M, { isReceipt: false, schoolFooterText: br.report_footer_text });

        const outName = filename || `fee_statement_${stu.admission_no || stu.student_code || 'student'}.pdf`;
        if (opts && opts.printPreview && typeof doc.autoPrint === 'function') {
            doc.autoPrint();
        }
        if (typeof safeDownloadPDF === 'function') await safeDownloadPDF(doc, outName);
        else doc.save(outName);
    }

    // ------------------------------------------------------------------
    // 6. Subscription Activation Certificate PDF (A4 Landscape, Client-Side)
    // ------------------------------------------------------------------

    function drawIndicProVectorCrest(doc, cx, cy, size) {
        const half = size / 2;
        doc.setFillColor(15, 41, 92);
        doc.setDrawColor(184, 134, 11);
        doc.setLineWidth(0.6);
        doc.roundedRect(cx - half, cy - half, size, size, 2.5, 2.5, 'FD');

        doc.setDrawColor(212, 175, 55);
        doc.setLineWidth(0.35);
        doc.roundedRect(cx - half + 1.1, cy - half + 1.1, size - 2.2, size - 2.2, 1.8, 1.8, 'S');

        doc.setFont('helvetica', 'bold');
        doc.setFontSize(size * 1.1);
        doc.setTextColor(255, 255, 255);
        doc.text('IP', cx, cy + size * 0.14, { align: 'center' });
    }

    function formatCertDuration(sub) {
        const days = Number(sub.total_duration_days || 0);
        const secs = Number(sub.total_duration_seconds || 0);
        if (days >= 1) {
            return days === 1 ? '1 Day' : `${days} Days`;
        }
        if (secs > 0) {
            const hrs = Math.round(secs / 3600);
            return `${Math.max(1, hrs)} Hour${hrs === 1 ? '' : 's'}`;
        }
        return '—';
    }

    async function exportSubscriptionCertificatePDF(certData, opts) {
        if (!window.jspdf || !window.jspdf.jsPDF) {
            throw new Error('PDF library is unavailable.');
        }
        const options = opts || {};
        const data = certData || {};
        const sub = data.subscription || data;
        const school = data.school || {};
        const tz = sub.timezone || data.school_timezone || 'Asia/Kolkata';

        const doc = new window.jspdf.jsPDF({ orientation: 'l', unit: 'mm', format: 'a4' });
        const W = doc.internal.pageSize.getWidth();   // 297
        const H = doc.internal.pageSize.getHeight();  // 210

        // Subtle parchment-ivory paper tint
        doc.setFillColor(252, 251, 247);
        doc.rect(0, 0, W, H, 'F');

        // Double navy-blue and antique-gold ceremonial border
        doc.setDrawColor(15, 41, 92);
        doc.setLineWidth(1.2);
        doc.rect(9, 9, W - 18, H - 18, 'S');

        doc.setDrawColor(184, 134, 11);
        doc.setLineWidth(0.5);
        doc.rect(12, 12, W - 24, H - 24, 'S');

        doc.setDrawColor(15, 41, 92);
        doc.setLineWidth(0.25);
        doc.rect(14.2, 14.2, W - 28.4, H - 28.4, 'S');

        // Corner gold accents
        const corners = [
            [12, 12, 1, 1],
            [W - 12, 12, -1, 1],
            [12, H - 12, 1, -1],
            [W - 12, H - 12, -1, -1],
        ];
        doc.setFillColor(184, 134, 11);
        corners.forEach(([x, y]) => {
            doc.circle(x, y, 1.4, 'F');
        });

        // Header Lockup: Vector Crest + Brand Name
        drawIndicProVectorCrest(doc, 29, 27, 13);
        doc.setFont('helvetica', 'bold');
        doc.setFontSize(14);
        doc.setTextColor(15, 41, 92);
        doc.text('INDICPRO', 39, 25.5);
        doc.setFont('helvetica', 'normal');
        doc.setFontSize(8.2);
        doc.setTextColor(100, 116, 139);
        doc.text('SCHOOL ERP & ATTENDANCE PLATFORM', 39, 30.2);

        // Truthful entitlement status badge (top right)
        const effState = String(sub.effective_state || sub.status || 'UNKNOWN').toUpperCase();
        const isExpiredOrSuspended = ['EXPIRED', 'SUSPENDED', 'CANCELLED'].includes(effState) || !sub.is_valid;
        const isTesting = String(sub.plan_classification || '').toUpperCase() === 'TESTING' || effState === 'TRIAL';
        const isGraceOrWait = ['GRACE PERIOD', 'GRACE', 'NOT YET STARTED'].includes(effState);
        const isUnverified = String(data.verification_status || '').toUpperCase() === 'UNVERIFIED_OFFLINE';

        let badgeFill = [220, 252, 231];
        let badgeStroke = [22, 163, 74];
        let badgeText = [22, 101, 52];
        let badgeLabel = `STATUS: ${effState}`;
        if (isExpiredOrSuspended) {
            badgeFill = [254, 242, 242];
            badgeStroke = [220, 38, 38];
            badgeText = [153, 27, 27];
            badgeLabel = `${effState} — NOT ACTIVE`;
        } else if (isGraceOrWait) {
            badgeFill = [255, 247, 237];
            badgeStroke = [217, 119, 6];
            badgeText = [154, 52, 18];
        } else if (isTesting) {
            badgeFill = [239, 246, 255];
            badgeStroke = [37, 99, 235];
            badgeText = [30, 64, 175];
        }

        doc.setFillColor(...badgeFill);
        doc.setDrawColor(...badgeStroke);
        doc.setLineWidth(0.45);
        doc.roundedRect(W - 88, 20.5, 68, 10, 2, 2, 'FD');
        doc.setFont('helvetica', 'bold');
        doc.setFontSize(8.2);
        doc.setTextColor(...badgeText);
        doc.text(badgeLabel, W - 54, 26.8, { align: 'center' });

        // Thin gold rule under header
        doc.setDrawColor(184, 134, 11);
        doc.setLineWidth(0.45);
        doc.line(22, 37, W - 22, 37);

        // Ceremonial Title
        doc.setFont('times', 'bold');
        doc.setFontSize(26);
        doc.setTextColor(15, 41, 92);
        doc.text('Certificate of Activation', W / 2, 50, { align: 'center' });

        doc.setFont('helvetica', 'bold');
        doc.setFontSize(8.5);
        doc.setTextColor(146, 105, 10);
        doc.text('OFFICIAL AUTHORITATIVE SOFTWARE SUBSCRIPTION RECORD', W / 2, 56, { align: 'center' });

        let y = 63;
        if (isExpiredOrSuspended || isUnverified) {
            const warnMsg = isUnverified
                ? 'UNVERIFIED OFFLINE RECORD — Server unreachable during generation. Verify online before relying on entitlement status.'
                : `NOTICE: This ${sub.subscription_scope || 'platform'} subscription is currently ${effState} and is not valid for active operational use.`;
            doc.setFillColor(isExpiredOrSuspended ? 254 : 255, isExpiredOrSuspended ? 242 : 247, isExpiredOrSuspended ? 242 : 237);
            doc.setDrawColor(isExpiredOrSuspended ? 220 : 217, isExpiredOrSuspended ? 38 : 119, isExpiredOrSuspended ? 38 : 6);
            doc.roundedRect(26, y - 4, W - 52, 8.2, 1.5, 1.5, 'FD');
            doc.setFont('helvetica', 'bold');
            doc.setFontSize(8);
            doc.setTextColor(isExpiredOrSuspended ? 153 : 154, isExpiredOrSuspended ? 27 : 52, isExpiredOrSuspended ? 27 : 18);
            doc.text(warnMsg, W / 2, y + 1.2, { align: 'center' });
            y += 10;
        }

        // School presentation line
        doc.setFont('helvetica', 'normal');
        doc.setFontSize(10);
        doc.setTextColor(71, 85, 105);
        doc.text('This confirms the platform subscription entitlement recorded for', W / 2, y + 2, { align: 'center' });
        y += 10;

        const schoolTitle = String(school.name || data.school_name || 'Registered School').trim();
        const schoolIdent = school.code || data.school_code || school.id || data.school_id || '—';
        doc.setFont('times', 'bold');
        doc.setFontSize(19);
        doc.setTextColor(15, 23, 42);
        doc.text(schoolTitle, W / 2, y + 1, { align: 'center' });
        y += 6.5;

        doc.setFont('helvetica', 'bold');
        doc.setFontSize(9.5);
        doc.setTextColor(51, 65, 85);
        doc.text(`School Identifier: ${schoolIdent}`, W / 2, y + 0.5, { align: 'center' });
        y += 8;

        // Structured details card
        const boxX = 24;
        const boxW = W - 48;
        const boxTop = y;
        const rowH = 11;
        const rows = [
            [
                { label: 'Subscription Reference', value: String(sub.subscription_id || sub.id || '—') },
                { label: 'Subscription Scope', value: String(sub.subscription_scope || 'ERP') },
            ],
            [
                { label: 'Plan Name', value: String(sub.plan_name || '—') },
                { label: 'Plan Classification', value: String(sub.plan_classification || 'CUSTOM') },
            ],
            [
                { label: `Activation Date & Time (${tz})`, value: formatSchoolDateTime(sub.activation_at || sub.starts_at, tz) },
                { label: `Expiry Date & Time (${tz})`, value: formatSchoolDateTime(sub.expires_at || sub.ends_at, tz) },
            ],
            [
                { label: 'Total Validity Duration', value: formatCertDuration(sub) },
                { label: 'Entitlement State', value: effState },
            ],
        ];
        const enabledMods = Array.isArray(data.enabled_modules) && data.enabled_modules.length
            ? data.enabled_modules.join(', ')
            : 'Core Configured Modules';
        const modRowH = 13;
        const totalBoxH = (rows.length * rowH) + modRowH;

        doc.setFillColor(255, 255, 255);
        doc.setDrawColor(203, 213, 225);
        doc.setLineWidth(0.35);
        doc.roundedRect(boxX, boxTop, boxW, totalBoxH, 2, 2, 'FD');

        const colMid = boxX + (boxW / 2);
        doc.setDrawColor(226, 232, 240);
        doc.line(colMid, boxTop, colMid, boxTop + (rows.length * rowH));

        rows.forEach((pair, idx) => {
            const ry = boxTop + (idx * rowH);
            if (idx > 0) {
                doc.setDrawColor(226, 232, 240);
                doc.line(boxX, ry, boxX + boxW, ry);
            }
            pair.forEach((cell, cIdx) => {
                const cx = cIdx === 0 ? boxX + 5 : colMid + 5;
                doc.setFont('helvetica', 'bold');
                doc.setFontSize(7.4);
                doc.setTextColor(100, 116, 139);
                doc.text(cell.label.toUpperCase(), cx, ry + 4.2);

                doc.setFont('helvetica', 'bold');
                doc.setFontSize(9.2);
                doc.setTextColor(15, 23, 42);
                const maxValW = (boxW / 2) - 9;
                const valLine = doc.splitTextToSize(String(cell.value || '—'), maxValW)[0] || '—';
                doc.text(valLine, cx, ry + 9);
            });
        });

        const modY = boxTop + (rows.length * rowH);
        doc.setDrawColor(226, 232, 240);
        doc.line(boxX, modY, boxX + boxW, modY);
        doc.setFont('helvetica', 'bold');
        doc.setFontSize(7.4);
        doc.setTextColor(100, 116, 139);
        doc.text('ENABLED MODULES IN SCOPE', boxX + 5, modY + 4.3);
        doc.setFont('helvetica', 'normal');
        doc.setFontSize(8.8);
        doc.setTextColor(15, 23, 42);
        const modLine = doc.splitTextToSize(enabledMods, boxW - 10).slice(0, 2).join(' ');
        doc.text(modLine, boxX + 5, modY + 9.5);

        // Server-Authoritative Record Stamp
        const srvUtc = data.server_time_utc || sub.server_time_utc || '';
        const srvLocal = srvUtc ? formatSchoolDateTime(srvUtc, tz) : '—';
        const stampY = modY + modRowH + 8;
        doc.setFont('helvetica', 'bold');
        doc.setFontSize(8.2);
        doc.setTextColor(15, 41, 92);
        doc.text(
            `Server-Authoritative Timestamp (${tz}): ${srvLocal}   |   UTC: ${srvUtc || 'UNAVAILABLE'}`,
            W / 2,
            stampY,
            { align: 'center' },
        );

        // Grounded Footer (no fake signatures / fake cert IDs)
        doc.setDrawColor(184, 134, 11);
        doc.setLineWidth(0.35);
        doc.line(24, H - 27, W - 24, H - 27);

        doc.setFont('helvetica', 'bold');
        doc.setFontSize(9.5);
        doc.setTextColor(15, 41, 92);
        doc.text('IndicPro Administration  ·  www.indicpro.com  ·  Simplifying School Administration', W / 2, H - 21.5, { align: 'center' });

        doc.setFont('helvetica', 'normal');
        doc.setFontSize(7.5);
        doc.setTextColor(100, 116, 139);
        doc.text(
            'System-generated activation summary derived from server subscription records. Live operational validity is enforced exclusively by the IndicPro server.',
            W / 2,
            H - 17,
            { align: 'center' },
        );

        const safeScope = String(sub.subscription_scope || 'ERP').toLowerCase();
        const safeCode = String(school.code || school.id || 'school').replace(/[^A-Za-z0-9_-]/g, '_');
        const outName = options.filename || `indicpro_activation_certificate_${safeCode}_${safeScope}.pdf`;
        if (options.returnBytes) {
            return doc.output('arraybuffer');
        }
        if (options.printPreview && typeof doc.autoPrint === 'function') {
            doc.autoPrint();
        }
        if (typeof safeDownloadPDF === 'function') await safeDownloadPDF(doc, outName);
        else doc.save(outName);
        return outName;
    }

    window.ErpDocs = {
        escHtml,
        isMoneyPresent,
        pickFirstPresent,
        resolveClassText,
        resolveSectionText,
        resolveSessionText,
        resolveSessionFromAttr,
        getSchoolTimeZone,
        formatBillingPeriodLabel,
        formatReadableFrequency,
        formatSchoolDate,
        formatSchoolDateTime,
        formatAddress,
        normalizePhoneE164,
        validateEmailSimple,
        buildReceiptSharePdfFilename,
        buildReceiptShareEmailSubject,
        buildReceiptShareMessage,
        resolveReceiptGuardianCandidates,
        loadSchoolBrandingInfo,
        exportBrandedTablePDF,
        exportStudentProfilePDF,
        exportStudentStatementPDF,
        exportInvoicePDF,
        exportReceiptPDF,
        exportAdmitCardPDF,
        exportReportCardPDF,
        exportSubscriptionCertificatePDF,
        exportTableXLSX,
        computeCenterSquareCrop,
        cropAndCompressSquareCanvas,
        computeFullDocumentDimensions,
        captureAndCompressDocumentCanvas,
        fetchAuthenticatedImageDetails,
        compressImageCanvas,
        parseImportSpreadsheetLocal,
        canonicalizeClassLabel,
        suggestNewClassSpec,
        analyzeImportClassMappings,
    };
})();
