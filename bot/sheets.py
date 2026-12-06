import asyncio
import base64
import json
import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta

import gspread
import aiohttp
from google.oauth2.service_account import Credentials

from bot.config import load_settings

logger = logging.getLogger(__name__)
settings = load_settings()
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

PARTNER_HEADERS = ["№", "Дата подачи", "Организация", "Менеджер / роль", "Маркетплейс", "Товар", "SKU", "Вес, г", "План, шт.", "План, кг", "Грузоместо 1, шт.", "Грузоместо 2, шт.", "Грузоместо 3, шт.", "Грузоместо 4, шт.", "Грузоместо 5, шт.", "Факт, шт.", "Расхождение, шт.", "Статус", "Тариф, ₽/шт", "Сумма услуги, ₽", "Оплачено, ₽", "Остаток, ₽", "Комментарий"]


async def create_partner_sheet(organization: str) -> bool:
    """Create a compact partner tab; requests remain sourced from `Заявки`."""
    def create() -> bool:
        book = _book()
        if book is None:
            return False
        name = organization.strip()
        if not name or name in {sheet.title for sheet in book.worksheets()}:
            return False
        sheet = book.add_worksheet(title=name, rows=1000, cols=len(PARTNER_HEADERS))
        sheet.update("A1:W1", [PARTNER_HEADERS], value_input_option="USER_ENTERED")
        # Построчное зеркало `Заявки`: не используем разлив FILTER/QUERY,
        # чтобы скрытые/сгруппированные колонки не создавали #REF!.
        columns = list("ABCDEFGHIJKLMNOPQR")
        rows = []
        for row_number in range(2, 101):
            rows.append([
                f'=IF(\'Заявки\'!$C{row_number}="{name}";\'Заявки\'!{column}{row_number};"")'
                for column in columns
            ])
        sheet.update("A2:R100", rows, value_input_option="USER_ENTERED")
        financial = []
        for row_number in range(2, 101):
            financial.append([8, f'=IF(A{row_number}="";"";P{row_number}*S{row_number})', "", f'=IF(A{row_number}="";"";N(U{row_number})-T{row_number})', f'=IF(\'Заявки\'!$C{row_number}="{name}";\'Заявки\'!S{row_number};"")'])
        sheet.update("S2:W100", financial, value_input_option="USER_ENTERED")
        return True
    try:
        return await asyncio.to_thread(create)
    except Exception:
        logger.exception("Не удалось создать лист нового контрагента")
        return False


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


def _book():
    if not settings.sheet_id or not (settings.service_account_json_b64 or settings.service_account_file.exists()):
        return None
    credentials = _credentials()
    if credentials is None:
        return None
    return gspread.authorize(credentials).open_by_key(settings.sheet_id)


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


async def next_request_number(fallback_id: int) -> str:
    """Allocate the next visible number from the current `Заявки` sheet."""
    def read() -> str:
        worksheet = _worksheet()
        if worksheet is None:
            return f"З-{fallback_id:04d}"
        maximum = 0
        for value in worksheet.col_values(1)[1:]:
            match = re.search(r"(\d+)$", str(value).strip())
            if match:
                maximum = max(maximum, int(match.group(1)))
        return f"З-{maximum + 1:04d}"
    try:
        return await asyncio.to_thread(read)
    except Exception:
        logger.exception("Не удалось определить следующий номер заявки из таблицы")
        return f"З-{fallback_id:04d}"


async def append_partner_request(organization: str, row: list[object]) -> bool:
    """Partner sheets are formula views of the main request register."""
    def write() -> bool:
        book = _book()
        if book is None:
            return False
        try:
            worksheet = book.worksheet(organization.strip())
        except gspread.WorksheetNotFound:
            return False
        # A:S is populated by FILTER from the main `Заявки` sheet.
        # Do not append a second copy: it creates duplicates and breaks totals.
        return True
    try:
        return await asyncio.to_thread(write)
    except Exception:
        logger.exception("Не удалось записать заявку в лист контрагента")
        return False


async def update_partner_request(organization: str, number: str, actual_units: int, difference_units: int, status: str, cargo_details: str, cargo_groups: list[list[int]]) -> bool:
    """Update fact/status/comment in a partner sheet row by request number."""
    def write() -> bool:
        book = _book()
        if book is None:
            return False
        try:
            worksheet = book.worksheet(organization.strip())
        except gspread.WorksheetNotFound:
            return False
        # Cargo/status are written once to `Заявки`; the partner view mirrors it.
        return True
    try:
        return await asyncio.to_thread(write)
    except Exception:
        logger.exception("Не удалось обновить заявку в листе контрагента")
        return False


async def update_main_request(number: str, actual_units: int, difference_units: int, status: str, cargo_details: str, cargo_groups: list[list[int]]) -> bool:
    """Update fact/status/comment in the main Заявки sheet."""
    def write() -> bool:
        worksheet = _worksheet()
        if worksheet is None:
            return False
        cell = worksheet.find(number, in_column=1)
        if cell is None:
            return False
        cargo_values = [f"={boxes}*{units}" for boxes, units in cargo_groups[:5]]
        cargo_values.extend([""] * (5 - len(cargo_values)))
        worksheet.update(f"K{cell.row}:S{cell.row}", [cargo_values + [f"=SUM(K{cell.row}:O{cell.row})", f"=P{cell.row}-I{cell.row}", status, f"Грузоместа: {cargo_details}"]], value_input_option="USER_ENTERED")
        return True
    try:
        return await asyncio.to_thread(write)
    except Exception:
        logger.exception("Не удалось обновить заявку в основном листе")
        return False


def _money(value: object) -> float:
    try:
        return float(str(value).replace("₽", "").replace(" ", "").replace(",", "."))
    except (TypeError, ValueError):
        return 0.0


async def partner_summary(organization: str, days: int = 30) -> list[dict[str, object]]:
    """Read and aggregate packed rows from one compact partner sheet."""
    def read() -> list[dict[str, object]]:
        book = _book()
        if book is None:
            return []
        try:
            rows = book.worksheet(organization.strip()).get_all_values()
        except gspread.WorksheetNotFound:
            return []
        cutoff = datetime.now() - timedelta(days=days)
        grouped: dict[tuple[str, str], dict[str, object]] = defaultdict(lambda: {"product": "", "weight": "", "fact": 0.0, "fee": 0.0, "paid": 0.0})
        for row in rows[1:]:
            if len(row) < 23 or not row[0]:
                continue
            try:
                row_date = datetime.fromisoformat(row[1].replace("Z", "+00:00")).replace(tzinfo=None)
            except (ValueError, TypeError):
                row_date = datetime.now()
            if row_date < cutoff or str(row[17]).lower() not in {"фасовано", "packed"}:
                continue
            key = (str(row[5]), str(row[7]))
            item = grouped[key]
            item["product"], item["weight"] = key
            item["fact"] = float(item["fact"]) + _money(row[15])
            item["fee"] = float(item["fee"]) + _money(row[19])
            item["paid"] = float(item["paid"]) + _money(row[20])
        for item in grouped.values():
            item["balance"] = max(float(item["fee"]) - float(item["paid"]), 0.0)
        return list(grouped.values())
    try:
        return await asyncio.to_thread(read)
    except Exception:
        logger.exception("Не удалось сформировать сводку контрагента")
        return []


async def apply_partner_payment(organization: str, amount: float) -> bool:
    """Allocate a confirmed payment to the oldest unpaid rows in Q (Оплачено)."""
    def write() -> bool:
        book = _book()
        if book is None:
            return False
        try:
            worksheet = book.worksheet(organization.strip())
        except gspread.WorksheetNotFound:
            return False
        rows = worksheet.get_all_values()
        remaining = float(amount)
        for index, row in enumerate(rows[1:], start=2):
            if len(row) < 23 or not row[0] or remaining <= 0:
                continue
            fee, paid = _money(row[19]), _money(row[20])
            due = max(fee - paid, 0.0)
            if due <= 0:
                continue
            applied = min(remaining, due)
            worksheet.update_cell(index, 21, paid + applied)
            remaining -= applied
        return remaining <= 0.005
    try:
        return await asyncio.to_thread(write)
    except Exception:
        logger.exception("Не удалось распределить оплату по листу контрагента")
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
        reserved = {"Дашборд", "Заявки", "Справочник", "ИП Ампукаев Д.Ч.", "ИП Рахматов Р.Д.", "ИП Рахматов Б.Д."}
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
