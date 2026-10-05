/**
 * export_helper.js
 * ─────────────────────────────────────────────────────────────────────────────
 * PyWebView-safe file download helper, with global overlay integration.
 * ─────────────────────────────────────────────────────────────────────────────
 */

function _showLoaderSafe(label, sub) {
    try {
        if (typeof showNavLoader === 'function') {
            showNavLoader(label, sub);
        }
    } catch (e) {
        console.warn('showNavLoader not available', e);
    }
}

function _hideLoaderSafe() {
    try {
        if (typeof hideNavLoader === 'function') {
            hideNavLoader();
        }
    } catch (e) {
        console.warn('hideNavLoader not available', e);
    }
}

async function _waitPywebviewApi() {
    for (let i = 0; i < 30; i++) {
        if (window.pywebview && window.pywebview.api && window.pywebview.api.save_base64_file) {
            return true;
        }
        await new Promise(r => setTimeout(r, 100));
    }
    return false;
}

async function _nativeSave(b64OrDataUri, filename) {
    const isReady = await _waitPywebviewApi();

    // Crucial: Hide loader BEFORE opening Native Dialog so overlay doesn't block it
    _hideLoaderSafe();

    if (isReady) {
        try {
            const result = await window.pywebview.api.save_base64_file(b64OrDataUri, filename);
            if (result.error) {
                alert('Export failed: ' + result.error);
            } else if (result.ok) {
                // Optional: alert('Saved: ' + result.path); // Usually silent success is fine, but prompt requested:
                alert('Saved: ' + result.path);
            }
        } catch (err) {
            alert('Native save failed: ' + err.message);
        }
        return true;
    }
    return false;
}

async function withExportLoader(asyncFn, label = 'Preparing export…', sub) {
    _showLoaderSafe(label, sub);
    try {
        await asyncFn();
    } finally {
        _hideLoaderSafe();
    }
}

async function safeDownloadPDF(doc, filename) {
    if (window.pywebview) {
        const dataUri = doc.output('datauristring');
        await _nativeSave(dataUri, filename);
    } else {
        try {
            const pdfBytes = doc.output('arraybuffer');
            const blob = new Blob([pdfBytes], { type: 'application/pdf' });
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = filename;
            document.body.appendChild(a);
            a.click();
            setTimeout(() => { URL.revokeObjectURL(url); a.remove(); }, 2000);
        } finally {
            _hideLoaderSafe();
        }
    }
}

async function safeDownloadXLSX(workbook, filename) {
    if (window.pywebview) {
        const b64 = window.XLSX.write(workbook, { bookType: 'xlsx', type: 'base64' });
        await _nativeSave(b64, filename);
    } else {
        try {
            const xlsxBytes = window.XLSX.write(workbook, { bookType: 'xlsx', type: 'array' });
            const blob = new Blob([xlsxBytes], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = filename;
            document.body.appendChild(a);
            a.click();
            setTimeout(() => { URL.revokeObjectURL(url); a.remove(); }, 2000);
        } finally {
            _hideLoaderSafe();
        }
    }
}
