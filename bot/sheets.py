import asyncio
import base64
import json
import logging

import gspread
import aiohttp
from google.oauth2.service_account import Credentials

from bot.config import load_settings

logger = logging.getLogger(__name__)
settings = load_settings()
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


def _credentials():
    if settings.service_account_json_b64:
        raw = base64.b64decode(settings.service_account_json_b64).decode("utf-8")
        return Credentials.from_service_account_info(json.loads(raw), scopes=SCOPES)
    if settings.service_account_file.exists():
        return Credentials.from_service_account_file(str(settings.service_account_file), scopes=SCOPES)
    return None


def _worksheet():
    if not settings.sheet_id or settings.sheet_id.startswith("PASTE_"):
        return None
    credentials = _credentials()
    if credentials is None:
        logger.warning("Google credentials не найдены: JSON-файл или GOOGLE_SERVICE_ACCOUNT_JSON_B64")
        return None
    return gspread.authorize(credentials).open_by_key(settings.sheet_id).worksheet("Заявки")


async def append_request(row: list[object]) -> bool:
    def write() -> bool:
        worksheet = _worksheet()
        if worksheet is None:
            return False
        worksheet.append_row(["" if value is None else value for value in row], value_input_option="USER_ENTERED")
        return True

    # Основной режим: прямое подключение через сервисный аккаунт.
    if settings.sheet_id and (settings.service_account_json_b64 or settings.service_account_file.exists()):
        try:
            return await asyncio.to_thread(write)
        except Exception:
            logger.exception("Не удалось записать заявку напрямую в Google Таблицу")
            return False

    # Резервный режим для старых развёртываний без JSON-файла.
    if settings.sheets_webhook_url and not settings.sheets_webhook_url.startswith("PASTE_"):
        try:
            async with aiohttp.ClientSession() as client:
                async with client.post(settings.sheets_webhook_url, json={"secret": settings.sheets_webhook_secret, "action": "append_request", "row": row}, timeout=20) as response:
                    return response.status == 200
        except Exception:
            logger.exception("Не удалось записать заявку через резервный шлюз Google Таблиц")
            return False
    return False


async def list_organizations(fallback: list[str]) -> list[str]:
    """Return partner sheet names from Google Sheets, with a safe local fallback."""
    def read_direct() -> list[str]:
        if not settings.sheet_id or not (settings.service_account_json_b64 or settings.service_account_file.exists()):
            return []
        credentials = _credentials()
        if credentials is None:
            return []
        book = gspread.authorize(credentials).open_by_key(settings.sheet_id)
        reserved = {"Дашборд", "Заявки", "Справочник"}
        return sorted({sheet.title.strip() for sheet in book.worksheets() if sheet.title.strip() not in reserved and (sheet.title.startswith("ИП ") or sheet.title.startswith("ООО "))})

    if settings.sheet_id and (settings.service_account_json_b64 or settings.service_account_file.exists()):
        try:
            names = await asyncio.to_thread(read_direct)
            if names:
                return names
        except Exception:
            logger.exception("Не удалось получить организации напрямую из Google Таблицы")

    if settings.sheets_webhook_url and not settings.sheets_webhook_url.startswith("PASTE_"):
        try:
            async with aiohttp.ClientSession() as client:
                async with client.post(
                    settings.sheets_webhook_url,
                    json={"secret": settings.sheets_webhook_secret, "action": "list_organizations"},
                    timeout=20,
                ) as response:
                    payload = await response.json(content_type=None)
                    names = payload.get("organizations", []) if payload.get("ok") else []
                    if names:
                        return [str(name) for name in names]
        except Exception:
            logger.exception("Не удалось получить список организаций через Apps Script")
    return fallback
