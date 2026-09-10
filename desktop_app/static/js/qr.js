// Dynamic 60-Second QR Display Logic
let currentMode = 'IN';
let timerInterval = null;
let countdownSeconds = 60;
let qrcodeInstance = null;

document.addEventListener('DOMContentLoaded', () => {
    initQrDisplay();
});

function initQrDisplay() {
    const modeInBtn = document.getElementById('mode-in-btn');
    const modeOutBtn = document.getElementById('mode-out-btn');

    if (modeInBtn) {
        modeInBtn.addEventListener('click', () => setMode('IN'));
    }
    if (modeOutBtn) {
        modeOutBtn.addEventListener('click', () => setMode('OUT'));
    }

    fetchAndRenderQr();
}

function setMode(mode) {
    currentMode = mode;
    const modeInBtn = document.getElementById('mode-in-btn');
    const modeOutBtn = document.getElementById('mode-out-btn');
    const modeTitle = document.getElementById('qr-mode-title');

    if (mode === 'IN') {
        if (modeInBtn) {
            modeInBtn.classList.add('btn-primary');
            modeInBtn.classList.remove('btn-secondary');
        }
        if (modeOutBtn) {
            modeOutBtn.classList.add('btn-secondary');
            modeOutBtn.classList.remove('btn-primary');
        }
        if (modeTitle) modeTitle.textContent = 'CHECK-IN QR CODE';
    } else {
        if (modeOutBtn) {
            modeOutBtn.classList.add('btn-primary');
            modeOutBtn.classList.remove('btn-secondary');
        }
        if (modeInBtn) {
            modeInBtn.classList.add('btn-secondary');
            modeInBtn.classList.remove('btn-primary');
        }
        if (modeTitle) modeTitle.textContent = 'CHECK-OUT QR CODE';
    }

    fetchAndRenderQr();
}

async function fetchAndRenderQr() {
    const qrContainer = document.getElementById('qr-box');
    const timerText = document.getElementById('timer-text');
    const tokenDisplay = document.getElementById('token-display');

    try {
        const response = await fetch('/api/qr/generate', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({ mode: currentMode })
        });

        const data = await response.json();

        if (response.ok && data.token) {
            renderQrCode(data.token);
            if (tokenDisplay) tokenDisplay.textContent = `Token: ${data.token.substring(0, 16)}...`;
            startCountdown(60);
        } else {
            const errorMsg = data.message || data.error || 'Unable to generate QR code. Please check backend connection and try again.';
            if (qrContainer) qrContainer.innerHTML = `<div class="error-msg" style="color: var(--danger); padding: 1rem;">${errorMsg}</div>`;
            if (tokenDisplay) tokenDisplay.textContent = 'Token: Generation Failed';
        }
    } catch (err) {
        console.error('Error generating QR code:', err);
        if (qrContainer) qrContainer.innerHTML = `<div class="error-msg" style="color: var(--danger); padding: 1rem;">Unable to generate QR code.<br>Please check backend connection and try again.</div>`;
        if (tokenDisplay) tokenDisplay.textContent = 'Token: Connection Error';
    }
}

function startCountdown(seconds) {
    if (timerInterval) clearInterval(timerInterval);
    countdownSeconds = seconds;
    updateTimerUI();

    timerInterval = setInterval(() => {
        countdownSeconds--;
        updateTimerUI();

        if (countdownSeconds <= 0) {
            clearInterval(timerInterval);
            fetchAndRenderQr();
        }
    }, 1000);
}

function updateTimerUI() {
    const timerText = document.getElementById('timer-text');
    if (timerText) {
        timerText.textContent = `Refreshes in ${countdownSeconds}s`;
    }
}

function renderQrCode(text) {
    const qrContainer = document.getElementById('qr-box');
    if (!qrContainer) return;

    qrContainer.innerHTML = '';

    if (typeof QRCode !== 'undefined') {
        qrcodeInstance = new QRCode(qrContainer, {
            text: text,
            width: 250,
            height: 250,
            colorDark: '#0f172a',
            colorLight: '#ffffff',
            correctLevel: QRCode.CorrectLevel.H
        });
    } else {
        const canvas = document.createElement('canvas');
        canvas.width = 250;
        canvas.height = 250;
        qrContainer.appendChild(canvas);
        const ctx = canvas.getContext('2d');
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, 250, 250);
        ctx.fillStyle = '#0f172a';
        ctx.font = '14px sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText('DYNAMIC QR CODE', 125, 120);
        ctx.fillText(text.substring(0, 16), 125, 140);
    }
}
