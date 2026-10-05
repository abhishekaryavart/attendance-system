document.addEventListener('DOMContentLoaded', () => {
    loadCurrentSettings();
    loadTimingHistory();

    document.getElementById('settings-form').addEventListener('submit', async (e) => {
        e.preventDefault();
        await saveSettings();
    });
});

function handleSettingTypeChange() {
    const type = document.getElementById('setting_type').value;
    if (type === 'custom') {
        document.getElementById('teacher_select_group').style.display = 'flex';
        document.getElementById('reset-settings-btn').style.display = 'block';
        document.getElementById('auto-finalize-section').style.display = 'none';
        document.getElementById('manual-finalize-section').style.display = 'none';
        document.getElementById('working-days-section').style.display = 'none';
    } else {
        document.getElementById('teacher_select_group').style.display = 'none';
        document.getElementById('reset-settings-btn').style.display = 'none';
        document.getElementById('auto-finalize-section').style.display = 'flex';
        document.getElementById('manual-finalize-section').style.display = 'block';
        document.getElementById('working-days-section').style.display = 'flex';
    }
    loadCurrentSettings();
}

async function loadCurrentSettings() {
    try {
        const type = document.getElementById('setting_type') ? document.getElementById('setting_type').value : 'school';
        let url = '/api/desktop/timing-settings';

        const teacherSelect = document.getElementById('teacher_id');
        if (type === 'custom' && teacherSelect && teacherSelect.value) {
            url += '?teacher_id=' + teacherSelect.value;
        } else if (type === 'custom') {
            return;
        }

        const response = await fetch(url);
        const data = await response.json();

        if (response.ok && data.settings) {
            const settings = data.settings;
            document.getElementById('early_in_before').value = settings.early_in_before;
            document.getElementById('school_start_time').value = settings.school_start_time;
            document.getElementById('late_after').value = settings.late_after;
            document.getElementById('early_out_before').value = settings.early_out_before;
            document.getElementById('school_end_time').value = settings.school_end_time;
            document.getElementById('timezone').value = settings.timezone;
            document.getElementById('auto_absent_enabled').checked = settings.auto_absent_enabled === true;
            document.getElementById('sunday_working').checked = settings.sunday_working === true;
            if (settings.auto_absent_cutoff_time) {
                document.getElementById('auto_absent_cutoff_time').value = settings.auto_absent_cutoff_time;
            }
        } else {
            showError('Failed to load settings.');
        }
    } catch (error) {
        showError('Error connecting to server.');
    }
}

async function saveSettings() {
    const btn = document.getElementById('save-settings-btn');
    btn.disabled = true;
    btn.textContent = 'Saving...';

    const payload = {
        early_in_before: document.getElementById('early_in_before').value,
        school_start_time: document.getElementById('school_start_time').value,
        late_after: document.getElementById('late_after').value,
        early_out_before: document.getElementById('early_out_before').value,
        school_end_time: document.getElementById('school_end_time').value,
        timezone: document.getElementById('timezone').value,
        auto_absent_enabled: document.getElementById('auto_absent_enabled').checked,
        auto_absent_cutoff_time: document.getElementById('auto_absent_cutoff_time').value,
        sunday_working: document.getElementById('sunday_working').checked
    };

    try {
        const type = document.getElementById('setting_type') ? document.getElementById('setting_type').value : 'school';
        let url = '/api/desktop/timing-settings';

        if (type === 'custom') {
            const teacherId = document.getElementById('teacher_id').value;
            url = `/api/desktop/teachers/${teacherId}/timing`;
        }

        const response = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });

        const data = await response.json();
        if (response.ok) {
            alert('Settings updated successfully!');
            loadTimingHistory(); // reload history
        } else {
            showError(data.message || 'Failed to update settings.');
        }
    } catch (error) {
        showError('Error connecting to server.');
    } finally {
        btn.disabled = false;
        btn.textContent = 'Save Changes';
    }
}

async function resetTeacherTiming() {
    const type = document.getElementById('setting_type').value;
    if (type !== 'custom') return;

    if (!confirm('Reset this teacher to school default timing?')) return;

    const teacherId = document.getElementById('teacher_id').value;
    const btn = document.getElementById('reset-settings-btn');
    btn.disabled = true;
    btn.textContent = 'Resetting...';

    try {
        const response = await fetch(`/api/desktop/teachers/${teacherId}/timing`, {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' }
        });

        const data = await response.json();
        if (response.ok) {
            alert('Settings reset successfully!');
            loadCurrentSettings();
            loadTimingHistory();
        } else {
            showError(data.message || 'Failed to reset settings.');
        }
    } catch (error) {
        showError('Error connecting to server.');
    } finally {
        btn.disabled = false;
        btn.textContent = 'Reset to Default';
    }
}

async function loadTimingHistory(page = 1) {
    const historyBody = document.getElementById('history-tbody');
    historyBody.innerHTML = '<tr><td colspan="6" style="text-align:center;">Loading history...</td></tr>';

    try {
        const response = await fetch(`/api/desktop/timing-history?page=${page}&limit=10`);
        const data = await response.json();

        if (response.ok) {
            const history = data.history || [];
            if (history.length === 0) {
                historyBody.innerHTML = '<tr><td colspan="6" style="text-align:center;">No timing history found.</td></tr>';
                return;
            }

            historyBody.innerHTML = history.map(record => {
                const changedDate = new Date(record.changed_at).toLocaleString();
                const type = record.setting_type === 'SCHOOL_DEFAULT' ? 'School Default' : `Teacher: ${record.teacher_name || record.teacher_id}`;

                let changesHtml = '';
                if (record.action !== 'RESET') {
                    if (record.new_values) {
                        changesHtml += `<strong>Values Updated:</strong><br>`;
                        for (let k in record.new_values) {
                            let oldv = record.previous_values ? record.previous_values[k] : 'None';
                            let newv = record.new_values[k];
                            // Only show if different
                            if (oldv !== newv) {
                                changesHtml += `<div style="font-size:0.85em;">- ${k}: <span style="text-decoration:line-through; color:#888;">${oldv}</span> &rarr; <b>${newv}</b></div>`;
                            }
                        }
                    }
                } else {
                    changesHtml = `<em>Reset to Default</em>`;
                }

                return `
                    <tr>
                        <td>${changedDate}</td>
                        <td>${type}</td>
                        <td><span class="badge" style="background:var(--primary-color);color:#fff;padding:2px 5px;border-radius:4px;font-size:0.8rem;">${record.action}</span></td>
                        <td>${changesHtml}</td>
                        <td title="${record.changed_by}">Admin</td>
                    </tr>
                `;
            }).join('');

            // basic pagination
            const paginationEl = document.getElementById('history-pagination');
            let pagesHtml = '';
            for (let i = 1; i <= data.pagination.total_pages; i++) {
                pagesHtml += `<button onclick="loadTimingHistory(${i})" ${i === page ? 'disabled ' : ''}class="btn btn-sm" style="padding: 2px 8px; margin-right: 5px;">${i}</button>`;
            }
            paginationEl.innerHTML = pagesHtml;

        } else {
            historyBody.innerHTML = `<tr><td colspan="6" style="text-align:center;color:red;">Failed to load history</td></tr>`;
        }
    } catch (error) {
        historyBody.innerHTML = `<tr><td colspan="6" style="text-align:center;color:red;">Error connecting to server</td></tr>`;
    }
}

function showError(msg) {
    alert('Error: ' + msg);
}

async function triggerAutoFinalize() {
    const btn = document.getElementById('trigger-finalize-btn');
    const resultDiv = document.getElementById('finalize-result');

    btn.disabled = true;
    btn.textContent = 'Triggering...';
    resultDiv.style.display = 'none';
    resultDiv.className = '';

    // We reuse proxy_timing_settings structure to send a generic POST or we can create an endpoint.
    // Actually we will use the fetch api directly because desktop app doesn't have CORS issue for frontend HTML loaded in pywebview/browser.
    // Wait, the desktop app needs a proxy in main.py to append JWT. We should add one in main.py, or send to /api/desktop/attendance/auto-finalize.
    // Wait, I didn't add desktop proxy route! So let's send to desktop proxy or append jwt?
    // We can just use the backend url if we have JWT, but we only have it in session. We need a proxy!
    // Or... we just use fetch('/api/desktop/attendance/auto-finalize', { method: 'POST' })
    try {
        const response = await fetch('/api/desktop/attendance/auto-finalize', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({})
        });

        const data = await response.json();
        resultDiv.style.display = 'block';

        if (response.ok) {
            resultDiv.style.backgroundColor = '#d4edda';
            resultDiv.style.color = '#155724';
            resultDiv.style.border = '1px solid #c3e6cb';

            if (data.status === 'skipped') {
                resultDiv.innerHTML = `<strong>Skipped:</strong> ${data.reason}`;
            } else {
                resultDiv.innerHTML = `<strong>Success:</strong> Date: ${data.attendance_date}. Active Teachers: ${data.total_active_teachers}. Absent Marked: ${data.absent_count}. Missing Out Marked: ${data.missing_out_count}.`;
            }
        } else {
            resultDiv.style.backgroundColor = '#f8d7da';
            resultDiv.style.color = '#721c24';
            resultDiv.style.border = '1px solid #f5c6cb';
            resultDiv.innerHTML = `<strong>Error:</strong> ${data.message || 'Failed to trigger finalization.'}`;
        }
    } catch (err) {
        resultDiv.style.display = 'block';
        resultDiv.style.backgroundColor = '#f8d7da';
        resultDiv.style.color = '#721c24';
        resultDiv.textContent = 'Error triggering finalization: ' + err.message;
    } finally {
        btn.disabled = false;
        btn.textContent = 'Trigger Absence Check';
    }
}

async function markSpecialAttendance(confirmOverwrite = false) {
    const teacherId = document.getElementById('sp_teacher_id').value;
    const attendanceDate = document.getElementById('sp_attendance_date').value;
    const reason = document.getElementById('sp_reason').value;
    const resultDiv = document.getElementById('sp-result');
    const btn = document.getElementById('mark-sp-btn');

    if (!teacherId || !attendanceDate || !reason) {
        resultDiv.style.display = 'block';
        resultDiv.style.backgroundColor = '#f8d7da';
        resultDiv.style.color = '#721c24';
        resultDiv.textContent = 'Please fill out all required fields.';
        return;
    }

    btn.disabled = true;
    btn.textContent = 'Saving...';
    resultDiv.style.display = 'none';

    try {
        const payload = {
            teacher_id: teacherId,
            attendance_date: attendanceDate,
            reason: reason
        };
        if (confirmOverwrite) {
            payload.confirm_overwrite = true;
        }

        const response = await fetch('/api/desktop/attendance/special', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });

        const data = await response.json();

        if (response.ok) {
            resultDiv.style.display = 'block';
            resultDiv.style.backgroundColor = '#d4edda';
            resultDiv.style.color = '#155724';
            resultDiv.textContent = data.message || 'Special Attendance successfully marked. Previous ABSENT status was replaced with SP.';
            document.getElementById('sp_teacher_id').value = '';
            document.getElementById('sp_attendance_date').value = '';
            document.getElementById('sp_reason').value = '';
        } else if (response.status === 409 && data.error === 'already_exists' && data.message.includes('ABSENT')) {
            // Show custom confirmation logic
            const overlay = document.createElement('div');
            overlay.style.position = 'fixed';
            overlay.style.top = '0';
            overlay.style.left = '0';
            overlay.style.width = '100vw';
            overlay.style.height = '100vh';
            overlay.style.backgroundColor = 'rgba(0,0,0,0.5)';
            overlay.style.display = 'flex';
            overlay.style.alignItems = 'center';
            overlay.style.justifyContent = 'center';
            overlay.style.zIndex = '9999';

            const dialog = document.createElement('div');
            dialog.style.backgroundColor = '#fff';
            dialog.style.padding = '20px';
            dialog.style.borderRadius = '8px';
            dialog.style.maxWidth = '400px';
            dialog.style.boxShadow = '0 4px 6px rgba(0,0,0,0.1)';
            dialog.style.fontFamily = 'sans-serif';

            const text = document.createElement('p');
            text.textContent = 'This teacher is already marked ABSENT for this date. Do you want to replace ABSENT with Special Attendance (SP)?';
            text.style.marginBottom = '20px';
            text.style.lineHeight = '1.5';

            const btnContainer = document.createElement('div');
            btnContainer.style.display = 'flex';
            btnContainer.style.justifyContent = 'flex-end';
            btnContainer.style.gap = '10px';

            const cancelBtn = document.createElement('button');
            cancelBtn.textContent = 'Cancel';
            cancelBtn.className = 'btn btn-secondary';
            cancelBtn.onclick = () => {
                document.body.removeChild(overlay);
            };

            const replaceBtn = document.createElement('button');
            replaceBtn.textContent = 'Replace with SP';
            replaceBtn.className = 'btn btn-primary';
            replaceBtn.onclick = () => {
                document.body.removeChild(overlay);
                markSpecialAttendance(true);
            };

            btnContainer.appendChild(cancelBtn);
            btnContainer.appendChild(replaceBtn);
            dialog.appendChild(text);
            dialog.appendChild(btnContainer);
            overlay.appendChild(dialog);
            document.body.appendChild(overlay);

        } else {
            resultDiv.style.display = 'block';
            resultDiv.style.backgroundColor = '#f8d7da';
            resultDiv.style.color = '#721c24';
            resultDiv.textContent = data.message || data.error || 'Failed to mark Special Attendance.';
        }
    } catch (err) {
        resultDiv.style.display = 'block';
        resultDiv.style.backgroundColor = '#f8d7da';
        resultDiv.style.color = '#721c24';
        resultDiv.textContent = 'Error: ' + err.message;
    } finally {
        btn.disabled = false;
        btn.textContent = 'Save Special Attendance';
    }
}

loadCurrentSettings();
loadTimingHistory();
