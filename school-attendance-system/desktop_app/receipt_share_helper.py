"""Desktop Receipt Smart Sharing helpers (local-only, zero VPS PDF storage).

Provides:
- International/Indian E.164 phone normalization (+91 default for 10-digit Indian mobiles)
- Local OS share client detection (WhatsApp Desktop, WhatsApp Web, mailto, sms)
- Safe local staging of Fee_Receipt_<receipt_no>.pdf with Windows file-drop clipboard copy
- Honest launch status reporting (never claims message sent/delivered or WA registration verified)
"""

from __future__ import annotations

import base64
import glob
import os
import re
import subprocess
import sys
import tempfile
import webbrowser
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

_MAX_PDF_BYTES = 10 * 1024 * 1024  # 10 MB safety cap
_VALID_CHANNELS = frozenset({"WHATSAPP_DESKTOP", "WHATSAPP_WEB", "EMAIL", "SMS", "SAVE_ONLY"})
_EMAIL_RE = re.compile(r"^[^\s@<>\"']+@[^\s@<>\"']+\.[^\s@<>\"']{2,}$")


def normalize_phone_number(raw_value: Any) -> dict[str, Any]:
    """Normalize Indian/international mobile numbers to E.164 (+<cc><number>)."""
    raw = str(raw_value or "").strip()
    if not raw:
        return {"ok": False, "e164": None, "whatsapp_digits": None, "is_indian": False, "error": "Mobile number is missing."}

    cleaned = re.sub(r"[\s().\-_\u200e\u200f\u202a-\u202e]+", "", raw)
    if cleaned.startswith("00") and len(cleaned) > 4:
        cleaned = "+" + cleaned[2:]

    if cleaned.startswith("+"):
        digits = re.sub(r"\D", "", cleaned[1:])
        if not cleaned[1:].isdigit():
            return {"ok": False, "e164": None, "whatsapp_digits": None, "is_indian": False, "error": "Phone number contains invalid characters."}
        # Handle +9109876543210 typo gracefully -> +919876543210
        if digits.startswith("910") and len(digits) == 13 and digits[3] in "6789":
            digits = "91" + digits[3:]
        if digits.startswith("91"):
            nat = digits[2:]
            if len(nat) != 10 or nat[0] not in "6789":
                return {
                    "ok": False,
                    "e164": None,
                    "whatsapp_digits": None,
                    "is_indian": True,
                    "error": "Indian mobile number after +91 must be 10 digits starting with 6-9.",
                }
            return {"ok": True, "e164": f"+{digits}", "whatsapp_digits": digits, "is_indian": True, "error": None}
        if len(digits) < 8 or len(digits) > 15 or digits.startswith("0"):
            return {
                "ok": False,
                "e164": None,
                "whatsapp_digits": None,
                "is_indian": False,
                "error": "International phone number must have 8 to 15 digits after '+'.",
            }
        if len(set(digits)) == 1:
            return {"ok": False, "e164": None, "whatsapp_digits": None, "is_indian": False, "error": "Phone number appears invalid."}
        return {"ok": True, "e164": f"+{digits}", "whatsapp_digits": digits, "is_indian": False, "error": None}

    digits_only = re.sub(r"\D", "", cleaned)
    if not digits_only or digits_only != cleaned:
        return {"ok": False, "e164": None, "whatsapp_digits": None, "is_indian": False, "error": "Phone number contains invalid characters."}

    if len(digits_only) == 10 and digits_only[0] in "6789":
        if len(set(digits_only)) == 1:
            return {"ok": False, "e164": None, "whatsapp_digits": None, "is_indian": True, "error": "Mobile number appears invalid."}
        e164 = f"+91{digits_only}"
        return {"ok": True, "e164": e164, "whatsapp_digits": f"91{digits_only}", "is_indian": True, "error": None}

    if len(digits_only) == 11 and digits_only.startswith("0") and digits_only[1] in "6789":
        nat = digits_only[1:]
        return {"ok": True, "e164": f"+91{nat}", "whatsapp_digits": f"91{nat}", "is_indian": True, "error": None}

    if len(digits_only) == 12 and digits_only.startswith("91") and digits_only[2] in "6789":
        return {"ok": True, "e164": f"+{digits_only}", "whatsapp_digits": digits_only, "is_indian": True, "error": None}

    return {
        "ok": False,
        "e164": None,
        "whatsapp_digits": None,
        "is_indian": False,
        "error": "Enter a valid 10-digit Indian mobile number or international number with +country code.",
    }


def validate_email_address(raw_value: Any) -> dict[str, Any]:
    raw = str(raw_value or "").strip()
    if not raw:
        return {"ok": False, "email": None, "error": "Email address is missing."}
    if len(raw) > 254 or not _EMAIL_RE.match(raw):
        return {"ok": False, "email": None, "error": "Email address format is invalid."}
    return {"ok": True, "email": raw, "error": None}


def build_receipt_pdf_filename(receipt_no: Any) -> str:
    clean_no = re.sub(r"[^A-Za-z0-9._-]+", "_", str(receipt_no or "").strip()).strip("._-")
    if not clean_no:
        clean_no = "RECEIPT"
    return f"Fee_Receipt_{clean_no}.pdf"


def _win_reg_protocol_exists(scheme: str) -> bool:
    if not sys.platform.startswith("win"):
        return False
    try:
        import winreg  # type: ignore

        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_CLASSES_ROOT):
            sub = f"Software\\Classes\\{scheme}\\shell\\open\\command" if root == winreg.HKEY_CURRENT_USER else f"{scheme}\\shell\\open\\command"
            try:
                with winreg.OpenKey(root, sub):
                    return True
            except OSError:
                continue
    except Exception:
        return False
    return False


def _win_whatsapp_desktop_paths_exist() -> bool:
    if not sys.platform.startswith("win"):
        return False
    local_app = os.environ.get("LOCALAPPDATA") or ""
    if not local_app:
        return False
    candidates = [
        os.path.join(local_app, "WhatsApp", "WhatsApp.exe"),
        os.path.join(local_app, "Programs", "WhatsApp", "WhatsApp.exe"),
    ]
    if any(os.path.isfile(p) for p in candidates):
        return True
    pkgs = glob.glob(os.path.join(local_app, "Packages", "*WhatsApp*"))
    return bool(pkgs)


def detect_share_capabilities(
    *,
    protocol_probe: Callable[[str], bool] | None = None,
    desktop_path_probe: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Detect supported local desktop share handlers safely without browser scraping."""
    p_probe = protocol_probe or _win_reg_protocol_exists
    d_probe = desktop_path_probe or _win_whatsapp_desktop_paths_exist
    is_windows = sys.platform.startswith("win")

    wa_desktop = bool(p_probe("whatsapp") or d_probe())
    email_handler = bool(p_probe("mailto"))
    sms_handler = bool(p_probe("sms") or p_probe("ms-sms"))

    return {
        "platform": sys.platform,
        "whatsapp_desktop_installed": wa_desktop,
        "whatsapp_web_supported": True,
        "direct_pdf_auto_attach": False,
        "clipboard_file_supported": is_windows,
        "email_client_available": email_handler,
        "sms_client_available": sms_handler,
        "whatsapp_registration_verifiable": False,
        "attachment_guidance": (
            "PDF will be saved locally as Fee_Receipt_<No>.pdf and copied to your clipboard (Windows) "
            "so you can paste/attach it inside the opened chat or email window."
        ),
    }


def _default_receipts_dir() -> Path:
    home = Path.home()
    downloads = home / "Downloads"
    base = downloads if downloads.is_dir() else Path(tempfile.gettempdir())
    target = base / "IndicPro_Receipts"
    target.mkdir(parents=True, exist_ok=True)
    return target


def stage_receipt_pdf_file(
    *,
    receipt_no: str,
    pdf_base64: str,
    target_dir: Path | str | None = None,
) -> Path:
    """Decode validated base64 PDF and stage locally for user attachment / save."""
    raw_b64 = str(pdf_base64 or "").strip()
    if raw_b64.startswith("data:") and "," in raw_b64:
        raw_b64 = raw_b64.split(",", 1)[1]
    if not raw_b64:
        raise ValueError("Missing receipt PDF data.")

    try:
        pdf_bytes = base64.b64decode(raw_b64, validate=True)
    except Exception as exc:
        raise ValueError(f"Invalid PDF base64 payload: {exc}") from exc

    if len(pdf_bytes) > _MAX_PDF_BYTES:
        raise ValueError("Receipt PDF exceeds 10 MB local staging limit.")
    if not pdf_bytes.startswith(b"%PDF-"):
        raise ValueError("Generated payload is not a valid PDF document.")

    safe_name = build_receipt_pdf_filename(receipt_no)
    dest_dir = Path(target_dir) if target_dir is not None else _default_receipts_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = (dest_dir / safe_name).resolve()
    if dest_dir.resolve() not in dest_path.parents:
        raise ValueError("Unsafe receipt filename.")
    dest_path.write_bytes(pdf_bytes)
    return dest_path


def _copy_file_to_windows_clipboard(file_path: Path) -> bool:
    if not sys.platform.startswith("win"):
        return False
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$sc = New-Object System.Collections.Specialized.StringCollection; "
        f"[void]$sc.Add('{str(file_path).replace(chr(39), chr(39) * 2)}'); "
        "[System.Windows.Forms.Clipboard]::SetFileDropList($sc)"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return proc.returncode == 0
    except Exception:
        return False


def _launch_uri_native(uri: str) -> None:
    if sys.platform.startswith("win") and hasattr(os, "startfile"):
        os.startfile(uri)  # type: ignore[attr-defined]
    else:
        ok = webbrowser.open(uri)
        if not ok:
            raise RuntimeError("System could not open target application URL.")


def _reveal_file_in_explorer(file_path: Path) -> bool:
    if not sys.platform.startswith("win"):
        return False
    try:
        subprocess.Popen(["explorer", "/select,", str(file_path)])
        return True
    except Exception:
        return False


def prepare_and_launch_share(
    *,
    channel: str,
    receipt_no: str,
    pdf_base64: str,
    recipient: str | None = None,
    message: str = "",
    subject: str = "",
    confirm_recipient: bool = False,
    reveal_file: bool = False,
    target_dir: Path | str | None = None,
    capabilities_fn: Callable[[], dict[str, Any]] | None = None,
    clipboard_fn: Callable[[Path], bool] | None = None,
    launcher_fn: Callable[[str], None] | None = None,
    reveal_fn: Callable[[Path], bool] | None = None,
) -> dict[str, Any]:
    """Prepare PDF locally and open the chosen client cleanly without spoofing delivery."""
    ch = str(channel or "").strip().upper()
    if ch not in _VALID_CHANNELS:
        raise ValueError(f"Unsupported share channel '{channel}'.")

    if ch != "SAVE_ONLY" and not confirm_recipient:
        raise ValueError("Please confirm the selected guardian recipient before sharing.")

    caps = (capabilities_fn or detect_share_capabilities)()
    saved_path = stage_receipt_pdf_file(
        receipt_no=receipt_no,
        pdf_base64=pdf_base64,
        target_dir=target_dir,
    )
    clipboard_copied = bool((clipboard_fn or _copy_file_to_windows_clipboard)(saved_path)) if ch in ("WHATSAPP_DESKTOP", "WHATSAPP_WEB", "EMAIL") else False
    revealed = bool((reveal_fn or _reveal_file_in_explorer)(saved_path)) if reveal_file else False

    msg_clean = str(message or "").strip()
    subj_clean = str(subject or "").strip()
    launcher = launcher_fn or _launch_uri_native

    if ch == "SAVE_ONLY":
        return {
            "channel": ch,
            "filename": saved_path.name,
            "staged_pdf_path": str(saved_path),
            "clipboard_copied": False,
            "revealed": revealed,
            "launch_status": "SAVED_LOCAL_PDF",
            "launch_uri": None,
            "message": f"Receipt PDF saved locally at {saved_path}",
            "direct_pdf_auto_attach": False,
        }

    if ch in ("WHATSAPP_DESKTOP", "WHATSAPP_WEB"):
        phone_norm = normalize_phone_number(recipient)
        if not phone_norm["ok"]:
            raise ValueError(phone_norm["error"] or "Valid guardian mobile number is required for WhatsApp sharing.")
        wa_digits = phone_norm["whatsapp_digits"]
        if ch == "WHATSAPP_DESKTOP":
            if not caps.get("whatsapp_desktop_installed"):
                wa_web_uri = f"https://wa.me/{wa_digits}?text={quote(msg_clean)}"
                return {
                    "channel": ch,
                    "fallback_channel": "WHATSAPP_WEB",
                    "recipient_normalized": phone_norm["e164"],
                    "filename": saved_path.name,
                    "staged_pdf_path": str(saved_path),
                    "clipboard_copied": clipboard_copied,
                    "revealed": revealed,
                    "launch_status": "WHATSAPP_DESKTOP_UNAVAILABLE",
                    "launch_uri": wa_web_uri,
                    "whatsapp_registration_status": "UNVERIFIED",
                    "direct_pdf_auto_attach": False,
                    "message": (
                        "WhatsApp Desktop was not detected on this PC. Use WhatsApp Web or attach the saved PDF manually."
                    ),
                }
            uri = f"whatsapp://send?phone={wa_digits}&text={quote(msg_clean)}"
            try:
                launcher(uri)
            except Exception as exc:
                return {
                    "channel": ch,
                    "fallback_channel": "WHATSAPP_WEB",
                    "recipient_normalized": phone_norm["e164"],
                    "filename": saved_path.name,
                    "staged_pdf_path": str(saved_path),
                    "clipboard_copied": clipboard_copied,
                    "revealed": revealed,
                    "launch_status": "CLIENT_LAUNCH_FAILED",
                    "launch_uri": f"https://wa.me/{wa_digits}?text={quote(msg_clean)}",
                    "whatsapp_registration_status": "UNVERIFIED",
                    "direct_pdf_auto_attach": False,
                    "message": f"Could not launch WhatsApp Desktop ({exc}). Saved PDF at {saved_path}; try WhatsApp Web.",
                }
            return {
                "channel": ch,
                "recipient_normalized": phone_norm["e164"],
                "filename": saved_path.name,
                "staged_pdf_path": str(saved_path),
                "clipboard_copied": clipboard_copied,
                "revealed": revealed,
                "launch_status": "CHAT_OPENED_PENDING_USER_SEND",
                "launch_uri": uri,
                "whatsapp_registration_status": "UNVERIFIED",
                "direct_pdf_auto_attach": False,
                "message": (
                    f"Opened WhatsApp Desktop chat for {phone_norm['e164']} with prefilled text. "
                    + (
                        "Receipt PDF copied to clipboard (press Ctrl+V in chat to attach, then send)."
                        if clipboard_copied
                        else f"Please attach {saved_path} manually before sending."
                    )
                ),
            }

        # WHATSAPP_WEB
        uri = f"https://wa.me/{wa_digits}?text={quote(msg_clean)}"
        try:
            launcher(uri)
        except Exception as exc:
            return {
                "channel": ch,
                "recipient_normalized": phone_norm["e164"],
                "filename": saved_path.name,
                "staged_pdf_path": str(saved_path),
                "clipboard_copied": clipboard_copied,
                "revealed": revealed,
                "launch_status": "CLIENT_LAUNCH_FAILED",
                "launch_uri": uri,
                "whatsapp_registration_status": "UNVERIFIED",
                "direct_pdf_auto_attach": False,
                "message": f"Could not open WhatsApp Web ({exc}). Please open https://wa.me/{wa_digits} manually.",
            }
        return {
            "channel": ch,
            "recipient_normalized": phone_norm["e164"],
            "filename": saved_path.name,
            "staged_pdf_path": str(saved_path),
            "clipboard_copied": clipboard_copied,
            "revealed": revealed,
            "launch_status": "CHAT_OPENED_PENDING_USER_SEND",
            "launch_uri": uri,
            "whatsapp_registration_status": "UNVERIFIED",
            "direct_pdf_auto_attach": False,
            "message": (
                f"Opened WhatsApp Web for {phone_norm['e164']} with prefilled text. "
                + (
                    "Receipt PDF copied to clipboard (paste/attach in WhatsApp Web, then send)."
                    if clipboard_copied
                    else f"Please attach {saved_path} manually before sending."
                )
            ),
        }

    if ch == "EMAIL":
        em_check = validate_email_address(recipient)
        if not em_check["ok"]:
            raise ValueError(em_check["error"] or "Valid guardian email address is required.")
        uri = f"mailto:{quote(em_check['email'])}?subject={quote(subj_clean)}&body={quote(msg_clean)}"
        if not caps.get("email_client_available"):
            return {
                "channel": ch,
                "recipient_normalized": em_check["email"],
                "filename": saved_path.name,
                "staged_pdf_path": str(saved_path),
                "clipboard_copied": clipboard_copied,
                "revealed": revealed,
                "launch_status": "EMAIL_CLIENT_UNAVAILABLE",
                "launch_uri": uri,
                "direct_pdf_auto_attach": False,
                "message": (
                    f"No default desktop mail client is configured for mailto links. "
                    f"Use Copy Message & attach {saved_path} manually in your webmail."
                ),
            }
        try:
            launcher(uri)
        except Exception as exc:
            return {
                "channel": ch,
                "recipient_normalized": em_check["email"],
                "filename": saved_path.name,
                "staged_pdf_path": str(saved_path),
                "clipboard_copied": clipboard_copied,
                "revealed": revealed,
                "launch_status": "CLIENT_LAUNCH_FAILED",
                "launch_uri": uri,
                "direct_pdf_auto_attach": False,
                "message": f"Could not launch mail client ({exc}). Use Copy Message & attach {saved_path}.",
            }
        return {
            "channel": ch,
            "recipient_normalized": em_check["email"],
            "filename": saved_path.name,
            "staged_pdf_path": str(saved_path),
            "clipboard_copied": clipboard_copied,
            "revealed": revealed,
            "launch_status": "MAIL_CLIENT_OPENED_PENDING_USER_SEND",
            "launch_uri": uri,
            "direct_pdf_auto_attach": False,
            "message": (
                f"Opened mail draft to {em_check['email']}. "
                + (
                    "Receipt PDF copied to clipboard (paste/attach before sending)."
                    if clipboard_copied
                    else f"Please attach {saved_path} before sending."
                )
            ),
        }

    # SMS
    phone_norm = normalize_phone_number(recipient)
    if not phone_norm["ok"]:
        raise ValueError(phone_norm["error"] or "Valid guardian mobile number is required for SMS.")
    uri = f"sms:{phone_norm['e164']}?body={quote(msg_clean)}"
    if not caps.get("sms_client_available"):
        return {
            "channel": ch,
            "recipient_normalized": phone_norm["e164"],
            "filename": saved_path.name,
            "staged_pdf_path": str(saved_path),
            "clipboard_copied": False,
            "revealed": revealed,
            "launch_status": "SMS_CLIENT_UNAVAILABLE",
            "launch_uri": uri,
            "direct_pdf_auto_attach": False,
            "message": (
                f"No desktop SMS app is linked on this PC. Copy the message text for {phone_norm['e164']} "
                f"to send from Phone Link / mobile device."
            ),
        }
    try:
        launcher(uri)
    except Exception as exc:
        return {
            "channel": ch,
            "recipient_normalized": phone_norm["e164"],
            "filename": saved_path.name,
            "staged_pdf_path": str(saved_path),
            "clipboard_copied": False,
            "revealed": revealed,
            "launch_status": "CLIENT_LAUNCH_FAILED",
            "launch_uri": uri,
            "direct_pdf_auto_attach": False,
            "message": f"Could not launch SMS app ({exc}). Use Copy Message to send manually.",
        }
    return {
        "channel": ch,
        "recipient_normalized": phone_norm["e164"],
        "filename": saved_path.name,
        "staged_pdf_path": str(saved_path),
        "clipboard_copied": False,
        "revealed": revealed,
        "launch_status": "SMS_CLIENT_OPENED_PENDING_USER_SEND",
        "launch_uri": uri,
        "direct_pdf_auto_attach": False,
        "message": f"Opened SMS composer for {phone_norm['e164']} with prepared message. Review before sending.",
    }
