from __future__ import annotations

from datetime import datetime, timedelta, timezone
import html
import logging
import math
import secrets
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.customer_device import Customer, Device
from app.models.telegram import TelegramLink, TelegramLinkCode, TelegramWebhookUpdate

logger = logging.getLogger(__name__)


def format_id_number(value: Any, places: int = 2) -> str:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(n):
        return "—"
    scale = 10**places
    cut = math.trunc(abs(n) * scale) / scale
    formatted = f"{cut:,.{places}f}"
    # Convert 1,234.56 -> 1.234,56
    formatted = formatted.replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if n < 0 else "") + formatted


def escape_html(value: Any) -> str:
    return html.escape(str("" if value is None else value), quote=True)


class TelegramService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def send_message(
        self,
        db: Session,
        message: str,
        *,
        parse_mode: str | None = None,
        customer_id: str | None = None,
        chat_id_override: str | None = None,
        keyboard: list[list[str]] | None = None,
    ) -> dict[str, Any]:
        if not self.settings.telegram_bot_token:
            return {"ok": False, "skipped": True, "message": "TELEGRAM_BOT_TOKEN not configured"}

        destinations: list[str] = []
        if chat_id_override:
            destinations.append(str(chat_id_override))
        else:
            destinations.extend(self.settings.telegram_global_chat_ids)
            if customer_id:
                links = db.query(TelegramLink).filter(TelegramLink.customer_id == customer_id).all()
                destinations.extend([lnk.chat_id for lnk in links])

        unique_chats = list(dict.fromkeys([c for c in destinations if c]))
        if not unique_chats:
            return {"ok": False, "skipped": True, "message": "No Telegram chat recipients"}

        url = f"https://api.telegram.org/bot{self.settings.telegram_bot_token}/sendMessage"
        results = []
        with httpx.Client(timeout=8.0) as client:
            for chat_id in unique_chats:
                payload: dict[str, Any] = {
                    "chat_id": chat_id,
                    "text": message,
                    "disable_web_page_preview": True,
                }
                if parse_mode:
                    payload["parse_mode"] = parse_mode
                if keyboard:
                    payload["reply_markup"] = {"keyboard": keyboard, "resize_keyboard": True}
                try:
                    resp = client.post(url, json=payload)
                    results.append({"chatId": chat_id, "status": resp.status_code})
                    if resp.status_code >= 300:
                        logger.warning("Telegram sendMessage failed (%s): %s", resp.status_code, resp.text)
                except Exception as exc:
                    logger.warning("Telegram request error for chat %s: %s", chat_id, exc)
                    results.append({"chatId": chat_id, "status": 0, "error": str(exc)})

        ok = any(200 <= r["status"] < 300 for r in results)
        return {"ok": ok, "results": results}

    def create_link_code(self, db: Session, customer_id: str, username: str) -> dict[str, Any]:
        code = f"{secrets.randbelow(900000) + 100000}"
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
        db.add(
            TelegramLinkCode(
                code=code,
                customer_id=customer_id,
                username=username,
                expires_at=expires_at,
            )
        )
        db.commit()
        return {
            "ok": True,
            "code": code,
            "expiresInMinutes": 10,
            "botUsername": self.settings.telegram_bot_username,
        }

    def get_link_status(self, db: Session, customer_id: str) -> dict[str, Any]:
        link = db.query(TelegramLink).filter(TelegramLink.customer_id == customer_id).first()
        return {
            "ok": True,
            "linked": link is not None,
            "username": link.telegram_username if link else "",
            "chatId": link.chat_id if link else "",
        }

    def unlink(self, db: Session, customer_id: str) -> dict[str, Any]:
        db.query(TelegramLink).filter(TelegramLink.customer_id == customer_id).delete()
        db.commit()
        return {"ok": True, "message": "Akun Telegram berhasil diputus dari akun pelanggan."}

    def notify_device_offline(
        self, db: Session, customer: Customer, device: Device, last_seen: datetime, minutes: int
    ) -> dict[str, Any]:
        when = last_seen.astimezone(self.settings.tz).strftime("%Y-%m-%d | %H:%M:%S")
        msg = (
            "<b>🚨 kWh-KU DEVICE ALERT</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🔴 <b>STATUS: ESP32 OFFLINE</b>\n\n"
            f"👤 <b>Pelanggan:</b> {escape_html(customer.name)}\n"
            f"🆔 <b>ID:</b> {escape_html(customer.customer_id)}\n"
            f"📟 <b>Perangkat:</b> {escape_html(device.device_id)}\n\n"
            f"⚠️ Tidak ada data diterima selama <b>{minutes} menit</b>.\n"
            f"🕒 <b>Data terakhir:</b> {when}\n"
            "━━━━━━━━━━━━━━━━━━━━"
        )
        return self.send_message(db, msg, parse_mode="HTML", customer_id=customer.customer_id)

    def notify_device_recovery(
        self, db: Session, customer: Customer, device_id: str, recovered_at: datetime
    ) -> dict[str, Any]:
        when = recovered_at.astimezone(self.settings.tz).strftime("%Y-%m-%d | %H:%M:%S")
        msg = (
            "<b>✅ kWh-KU DEVICE RECOVERY</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🟢 <b>STATUS: ESP32 ONLINE</b>\n\n"
            f"👤 <b>Pelanggan:</b> {escape_html(customer.name)}\n"
            f"🆔 <b>ID:</b> {escape_html(customer.customer_id)}\n"
            f"📟 <b>Perangkat:</b> {escape_html(device_id)}\n\n"
            "📡 Data sensor kembali diterima oleh server.\n"
            f"🕒 <b>Waktu pemulihan:</b> {when}\n"
            "━━━━━━━━━━━━━━━━━━━━"
        )
        return self.send_message(db, msg, parse_mode="HTML", customer_id=customer.customer_id)

    def notify_relay_ack(
        self, db: Session, customer_id: str, command_id: str, matched: bool, actual_state: str, detail: str
    ) -> None:
        link = db.query(TelegramLink).filter(TelegramLink.customer_id == customer_id).first()
        if not link:
            return
        prefix = "Perintah relay TERKONFIRMASI" if matched else "Perintah relay GAGAL"
        text = (
            f"{prefix}\n"
            f"Command: {command_id}\n"
            f"Output GPIO: {actual_state}\n"
            f"Detail: {(detail or '—')[:220]}\n"
            "Kirim /status untuk melihat kondisi terbaru."
        )
        self.send_message(db, text, chat_id_override=link.chat_id)

    def process_webhook_update(
        self,
        db: Session,
        update: dict[str, Any],
        relay_service: Any,
        influx_service: Any,
    ) -> dict[str, Any]:
        update_id = update.get("update_id")
        if update_id is None:
            return {"ok": False, "message": "Missing update_id"}
        existing = (
            db.query(TelegramWebhookUpdate)
            .filter(TelegramWebhookUpdate.update_id == int(update_id))
            .first()
        )
        if existing:
            return {"ok": True, "duplicate": True}

        db.add(TelegramWebhookUpdate(update_id=int(update_id)))
        db.commit()

        msg = update.get("message")
        if not isinstance(msg, dict):
            return {"ok": True, "ignored": True}
        chat = msg.get("chat") or {}
        if chat.get("type") != "private":
            return {"ok": True, "ignored": "non-private-chat"}

        chat_id = str(chat.get("id", ""))
        text_msg = str(msg.get("text", "")).strip()
        parts = text_msg.split()
        command = (parts[0].split("@")[0].lower()) if parts else ""
        arg = parts[1] if len(parts) > 1 else ""

        default_kb = [
            ["/status", "/relay"],
            ["/on CONFIRM", "/off"],
            ["/reset CONFIRM", "/mode"],
            ["/help", "/unlink"],
        ]

        if command in ("/start", "/link"):
            if arg and arg.isdigit() and len(arg) == 6:
                code_row = (
                    db.query(TelegramLinkCode)
                    .filter(TelegramLinkCode.code == arg, TelegramLinkCode.used_at.is_(None))
                    .first()
                )
                now = datetime.now(timezone.utc)
                if not code_row:
                    self.send_message(db, "Kode pengaitan tidak ditemukan atau sudah digunakan.", chat_id_override=chat_id)
                    return {"ok": True}
                exp = code_row.expires_at if code_row.expires_at.tzinfo else code_row.expires_at.replace(tzinfo=timezone.utc)
                if now > exp:
                    self.send_message(db, "Kode sudah kedaluwarsa. Buat kode baru.", chat_id_override=chat_id)
                    return {"ok": True}

                db.query(TelegramLink).filter(TelegramLink.customer_id == code_row.customer_id).delete()
                db.query(TelegramLink).filter(TelegramLink.chat_id == chat_id).delete()
                tg_user = ((msg.get("from") or {}).get("username")) or ""
                db.add(
                    TelegramLink(
                        chat_id=chat_id,
                        customer_id=code_row.customer_id,
                        username=code_row.username,
                        telegram_username=tg_user,
                    )
                )
                code_row.used_at = now
                db.commit()
                self.send_message(
                    db,
                    "Akun Telegram berhasil ditautkan. Gunakan /help.",
                    chat_id_override=chat_id,
                    keyboard=default_kb,
                )
                return {"ok": True}
            self.send_message(
                db,
                "Selamat datang di bot kWh-Ku. Buat kode pengaitan dari dashboard, lalu kirim /link KODE.",
                chat_id_override=chat_id,
            )
            return {"ok": True}

        link = db.query(TelegramLink).filter(TelegramLink.chat_id == chat_id).first()
        if not link:
            self.send_message(
                db,
                "Akun belum tertaut. Hubungkan melalui dashboard dengan /link KODE.",
                chat_id_override=chat_id,
            )
            return {"ok": True}

        if command == "/unlink":
            db.delete(link)
            db.commit()
            self.send_message(db, "Tautan akun Telegram telah diputus.", chat_id_override=chat_id)
            return {"ok": True}

        if command == "/help":
            help_text = (
                "PERINTAH kWh-Ku\n"
                "/status — data sensor terbaru dan status relay\n"
                "/relay — status output relay\n"
                "/mode — mode MANUAL/AUTO\n"
                "/on CONFIRM — minta relay ON (MANUAL)\n"
                "/off — minta relay OFF (prioritas OFF)\n"
                "/reset CONFIRM — reset trip AUTO (pemulihan manual)\n"
                "/history — 5 pembacaan terakhir\n"
                "/unlink — putuskan akun Telegram.\n"
                "ON dan RESET tetap diperiksa interlock firmware."
            )
            self.send_message(db, help_text, chat_id_override=chat_id, keyboard=default_kb)
            return {"ok": True}

        customer = (
            db.query(Customer)
            .filter(Customer.customer_id == link.customer_id, Customer.active.is_(True))
            .first()
        )
        if not customer:
            self.send_message(db, "Pelanggan tidak aktif atau tidak ditemukan.", chat_id_override=chat_id)
            return {"ok": True}

        statuses = relay_service.get_relay_status(db, target_customer_id=customer.customer_id)
        rr = statuses[0] if statuses else {}
        age = rr.get("statusAgeSeconds")
        fresh = age is not None and age <= self.settings.relay_heartbeat_stale_seconds

        if command == "/mode":
            self.send_message(
                db,
                f"Mode relay: {rr.get('mode', 'UNKNOWN')}\n"
                f"Kendali: {'AKTIF' if rr.get('enabled') else 'NONAKTIF'}\n"
                f"Status perangkat: {'ONLINE' if fresh else 'STALE/OFFLINE'}",
                chat_id_override=chat_id,
            )
            return {"ok": True}

        if command == "/history":
            rows = influx_service.query_electrical(customer_id=customer.customer_id, limit=5)
            if not rows:
                self.send_message(db, "Belum ada riwayat pengukuran untuk pelanggan ini.", chat_id_override=chat_id)
                return {"ok": True}
            lines = []
            for x in rows:
                ts = x["timestamp"]
                when = ts.astimezone(self.settings.tz).strftime("%d/%m %H:%M") if isinstance(ts, datetime) else str(ts)
                lines.append(
                    f"{when} | {format_id_number(x['voltageV'], 2)} V | "
                    f"{format_id_number(x['currentA'], 2)} A | "
                    f"{format_id_number(x['powerW'], 2)} W | "
                    f"{format_id_number(x['energyKwh'], 2)} kWh"
                )
            self.send_message(db, "RIWAYAT 5 PEMBACAAN TERAKHIR\n" + "\n".join(lines), chat_id_override=chat_id)
            return {"ok": True}

        if command in ("/status", "/relay"):
            if fresh and rr.get("voltageV") is not None:
                sensor_line = (
                    f"Tegangan: {format_id_number(rr.get('voltageV'), 2)} V\n"
                    f"Arus: {format_id_number(rr.get('currentA'), 2)} A\n"
                    f"Daya: {format_id_number(rr.get('powerW'), 2)} W\n"
                    f"Energi: {format_id_number(rr.get('energyKwh'), 2)} kWh\n"
                    f"Frekuensi: {format_id_number(rr.get('frequencyHz'), 2)} Hz\n"
                    f"Faktor daya: {format_id_number(rr.get('powerFactor'), 2)}\n"
                    f"Suhu: {format_id_number(rr.get('temperatureC'), 2)} °C\n"
                    f"Kelembapan: {format_id_number(rr.get('humidityPct'), 2)} %"
                )
            else:
                sensor_line = (
                    f"Data sensor tidak tersedia: heartbeat ESP32 lebih dari "
                    f"{self.settings.relay_heartbeat_stale_seconds} detik atau belum pernah diterima."
                )
            relay_line = (
                "\n\nRELAY CH1\n"
                f"Output GPIO: {rr.get('outputState', 'UNKNOWN')}\n"
                f"Mode: {rr.get('mode', 'UNKNOWN')}\n"
                f"Kendali: {'AKTIF' if rr.get('enabled') else 'NONAKTIF'}\n"
                f"Keputusan: {rr.get('decisionState', 'UNKNOWN')}\n"
                f"Alasan: {rr.get('decisionReason') or '—'}\n"
                f"Perintah terakhir: {rr.get('commandStatus', 'NO_COMMAND')}\n"
                f"Usia heartbeat: {'—' if age is None else f'{age} detik'}"
            )
            self.send_message(
                db,
                f"kWh-Ku\nPelanggan: {customer.name}\nPerangkat: {rr.get('deviceId', '-')}\n"
                f"Status data: {'ONLINE' if fresh else 'STALE/OFFLINE'}\n\nDATA SENSOR\n{sensor_line}{relay_line}",
                chat_id_override=chat_id,
            )
            return {"ok": True}

        if command == "/off":
            res = relay_service.queue_command(
                db,
                customer_id=customer.customer_id,
                mode="MANUAL",
                desired_state="OFF",
                actor=f"TELEGRAM:{chat_id}",
                from_telegram=True,
            )
            prefix = "Perintah OFF: " if res.get("ok") else "Gagal: "
            self.send_message(db, prefix + res.get("message", ""), chat_id_override=chat_id)
            return {"ok": True}

        if command == "/on":
            if arg != "CONFIRM":
                self.send_message(
                    db,
                    "Relay ON memerlukan konfirmasi. Kirim /on CONFIRM setelah memastikan beban dan kondisi sistem aman.",
                    chat_id_override=chat_id,
                )
                return {"ok": True}
            res = relay_service.queue_command(
                db,
                customer_id=customer.customer_id,
                mode="MANUAL",
                desired_state="ON",
                actor=f"TELEGRAM:{chat_id}",
                from_telegram=True,
            )
            prefix = "Perintah ON: " if res.get("ok") else "Gagal: "
            self.send_message(db, prefix + res.get("message", ""), chat_id_override=chat_id)
            return {"ok": True}

        if command == "/reset":
            if arg != "CONFIRM":
                self.send_message(
                    db,
                    "RESET AUTO memerlukan konfirmasi. Kirim /reset CONFIRM setelah memastikan seluruh kondisi sensor normal.",
                    chat_id_override=chat_id,
                )
                return {"ok": True}
            res = relay_service.queue_command(
                db,
                customer_id=customer.customer_id,
                mode="AUTO_RESET",
                desired_state="ON",
                actor=f"TELEGRAM:{chat_id}",
                from_telegram=True,
            )
            prefix = "Perintah RESET: " if res.get("ok") else "Gagal: "
            self.send_message(db, prefix + res.get("message", ""), chat_id_override=chat_id)
            return {"ok": True}

        self.send_message(db, "Perintah tidak dikenal. Kirim /help.", chat_id_override=chat_id)
        return {"ok": True}
