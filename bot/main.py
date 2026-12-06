import asyncio
import logging
import re
from html import escape
from datetime import datetime

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, Message, ReplyKeyboardMarkup
from sqlalchemy import select
from datetime import timezone
from decimal import Decimal

from bot.config import load_settings
from bot.db import get_session, init_database, session_factory
from bot.menu import access_submit_menu, admin_menu, cargo_entry_menu, cargo_result_menu, comment_menu, confirm_menu, contact_menu, form_menu, marketplace_menu, organization_menu, partner_menu, partner_menu_for_access, product_menu, regulation_menu, role_menu, sku_menu, weight_menu
from bot.models import AccessRequest, CargoReport, MarketplaceDocument, Partner, Payment, Product, Request as DbRequest, RequestStatus, User
from bot.sheets import append_request, list_organizations

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
router = Router()
settings = load_settings()
accepted_users: set[int] = set()

PARTNER_ORGANIZATIONS = [
    "ИП Дарья", "ИП Сангинова", "ООО ФРУНАТ", "ИП Мардонов А.", "ООО RealComp",
]

async def available_organizations() -> list[str]:
    return await list_organizations(PARTNER_ORGANIZATIONS)


class RequestForm(StatesGroup):
    organization = State()
    product = State()
    marketplace = State()
    weight = State()
    sku = State()
    units = State()
    comment = State()
    confirm = State()


class AccessForm(StatesGroup):
    contact = State()
    fio = State()
    role = State()
    brands = State()
    phone = State()


class PaymentForm(StatesGroup):
    organization = State()
    amount = State()


class FileForm(StatesGroup):
    request_id = State()
    document = State()


class CargoForm(StatesGroup):
    request_id = State()
    boxes = State()
    units_per_box = State()
    confirm = State()


class NewPartnerForm(StatesGroup):
    name = State()


def parse_cargo_places(text: str) -> tuple[list[tuple[int, int]], int]:
    """Parse cargo-place notation and return (box groups, total units).

    Accepted examples: ``13 кор по 20 шт``, ``15 коробок по 15 штук``,
    ``2 кор по 8`` and ``1 кор 10 штук``.
    """
    pattern = re.compile(
        r"(?P<boxes>\d+)\s*(?:кор(?:об(?:ка|ок)?)?|коробок?)\s*"
        r"(?:по|=|равно)?\s*(?P<units>\d+)\s*(?:шт\.?|штук)?",
        re.IGNORECASE,
    )
    groups = [(int(match.group("boxes")), int(match.group("units"))) for match in pattern.finditer(text)]
    return groups, sum(boxes * units for boxes, units in groups)


def is_admin(message: Message) -> bool:
    return bool(message.from_user and message.from_user.id in settings.admin_ids)


async def show_regulation(message: Message) -> None:
    await message.answer(
        "<b>Регламент работы производства по фасовке товаров</b>\n\n"
        "Одна заявка — один товар, одна фасовка и один маркетплейс.\n"
        "Пример: миндаль, фасовка 500 г, Ozon — это одна заявка. Другой вес или другой маркетплейс оформляется отдельно.\n\n"
        "• В одном коробе максимум 23 кг товара.\n"
        "• В одном кластере максимум 30 грузомест. Если мест больше 30, оформляется отдельная заявка.\n"
        "• Штрихкод и состав отправляются до передачи заявки в работу.\n"
        "• Фактический вес поставки фиксируется после фасовки.\n"
        "• Недовес или перевес сохраняется в истории и отправляется партнёру.\n"
        "• Спор открывается через кнопку помощи с номером заявки и причиной.\n"
        "\n"
        "<b>Приёмка и доставка на склад</b>\n"
        "Адрес: Калужское шоссе, 22-й километр, 10с32, Фуд-сити (Терминал).\n"
        "Въезд: КПП 10. Для пропуска заранее согласуйте доставку с Бободжоном.\n"
        "До отправки обязательно сообщите марку и государственный номер машины.\n"
        "Контакт склада: Бободжон, +7 922 515 14 36.\n\n"
        "Перед доставкой на склад и перед отправкой на маркетплейс обязательно согласуйте дату и время со складом.\n"
        "Таблица «Фасовка Контроль»: https://docs.google.com/spreadsheets/d/1qqrex7LlYLlhG13iNAmlymm8RBd7eAIElSAEucYJoog/edit\n\n"
        "При проблеме с ботом нажмите «Помощь» и напишите администратору.",
        parse_mode="HTML", reply_markup=regulation_menu(),
    )


@router.message(CommandStart())
async def start(message: Message) -> None:
    if not message.from_user:
        return


    if is_admin(message):
        await message.answer("Добро пожаловать, администратор. Выберите действие.", reply_markup=admin_menu())
        return
    if not is_admin(message):
        async with session_factory() as session:
            access = (await session.execute(select(AccessRequest).where(AccessRequest.tg_id == message.from_user.id))).scalar_one_or_none()
            user = (await session.execute(select(User).where(User.tg_id == message.from_user.id))).scalar_one_or_none()
        if not access or access.status != "approved" or not user or not user.is_active:
            await stateless_access_request(message)
            return
    if not user.regulation_accepted_at:
        await message.answer(
            f"Добро пожаловать в «{settings.app_name}»!\n\nПеред началом работы ознакомьтесь с регламентом.",
        )
        await show_regulation(message)
        return
    await message.answer("Выберите действие.", reply_markup=admin_menu() if is_admin(message) else partner_menu())


@router.message(F.text == "➕ Добавить контрагента")
async def add_partner_start(message: Message, state: FSMContext) -> None:
    if not is_admin(message):
        await message.answer("Этот раздел доступен только администратору.")
        return
    await state.set_state(NewPartnerForm.name)
    await message.answer("Введите точное название нового ИП/ООО, как оно должно отображаться в таблице:", reply_markup=form_menu())


@router.message(NewPartnerForm.name)
async def add_partner_finish(message: Message, state: FSMContext) -> None:
    if not is_admin(message):
        await state.clear(); return
    name = (message.text or "").strip()
    if name in {"⬅️ Назад", "❌ Отмена"}:
        await state.clear(); await message.answer("Добавление отменено.", reply_markup=admin_menu()); return
    from bot.sheets import create_partner_sheet
    if await create_partner_sheet(name):
        await state.clear()
        await message.answer(f"✅ Лист «{escape(name)}» создан. Новые заявки этой организации будут подтягиваться автоматически.", parse_mode="HTML", reply_markup=admin_menu())
    else:
        await message.answer("Не удалось создать лист. Проверьте название и доступ к таблице.", reply_markup=admin_menu())


async def stateless_access_request(message: Message) -> None:
    await message.answer(
        "<b>Доступ к производству</b>\n\nДо подачи заявок администратор должен подтвердить ваш доступ.\n"
        "Нажмите /request_access и отправьте контакт, имя, роль и бренд.", parse_mode="HTML"
    )


@router.message(Command("request_access"))
async def request_access_start(message: Message, state: FSMContext) -> None:
    await state.set_state(AccessForm.contact)
    await message.answer("Сначала отправьте свой контакт кнопкой ниже.", reply_markup=contact_menu())


@router.message(AccessForm.contact, F.contact)
async def access_contact(message: Message, state: FSMContext) -> None:
    contact = message.contact
    await state.update_data(phone=contact.phone_number, tg_id=contact.user_id or message.from_user.id)
    await state.set_state(AccessForm.fio)
    await message.answer("Введите ваше имя и фамилию или имя менеджера.", reply_markup=form_menu())


@router.message(AccessForm.fio)
async def access_fio(message: Message, state: FSMContext) -> None:
    if message.text in {"❌ Отмена", "⬅️ Назад"}:
        await state.clear(); await message.answer("Запрос отменён."); return
    await state.update_data(fio=message.text.strip()); await state.set_state(AccessForm.role)
    await message.answer("Кем вы работаете? Выберите роль или нажмите «Другая роль».", reply_markup=role_menu())


@router.message(AccessForm.role)
async def access_role(message: Message, state: FSMContext) -> None:
    if message.text in {"❌ Отмена", "⬅️ Назад"}:
        await state.set_state(AccessForm.fio); await message.answer("Введите имя.", reply_markup=form_menu()); return
    if message.text == "Другая роль":
        await message.answer("Напишите вашу роль.", reply_markup=form_menu())
        return
    role = message.text.strip()
    if role not in {"Владелец", "Менеджер"}:
        await state.update_data(role=role); await state.set_state(AccessForm.brands)
    else:
        await state.update_data(role=role); await state.set_state(AccessForm.brands)
    organizations = await available_organizations()
    await message.answer("Выберите ИП/ООО, под которыми вы работаете. Можно выбрать несколько.", reply_markup=partner_menu_for_access(organizations, []))


@router.message(AccessForm.brands)
async def access_brands(message: Message, state: FSMContext) -> None:
    if message.text in {"❌ Отмена", "⬅️ Назад"}:
        await state.set_state(AccessForm.role); await message.answer("Кем вы работаете?", reply_markup=role_menu()); return
    names = await available_organizations()
    selected = list((await state.get_data()).get("selected_brands", []))
    text = message.text.replace("✅ ", "").strip()
    if message.text in {"✅ Готово", "Готово"}:
        if not selected:
            await message.answer("Выберите хотя бы одну организацию.", reply_markup=partner_menu_for_access(names, selected)); return
        await state.update_data(brands=", ".join(selected)); await state.set_state(AccessForm.phone)
        await message.answer("Проверьте данные и нажмите кнопку «📨 Отправить».", reply_markup=access_submit_menu()); return
    if text in names and text not in selected:
        selected.append(text); await state.update_data(selected_brands=selected)
        await message.answer("Выбрано: " + ", ".join(selected) + "\nВыберите ещё организацию или нажмите «✅ Готово».", reply_markup=partner_menu_for_access(names, selected)); return
    await message.answer("Выберите организацию кнопкой.", reply_markup=partner_menu_for_access(names, selected))


@router.message(AccessForm.phone)
async def access_phone(message: Message, state: FSMContext) -> None:
    if message.text == "❌ Отмена":
        await state.clear(); await message.answer("Запрос отменён."); return
    if message.text == "⬅️ Назад":
        data = await state.get_data()
        selected = [x.strip() for x in data.get("brands", "").split(",") if x.strip()]
        await state.set_state(AccessForm.brands)
        await message.answer("Измените список организаций или нажмите «✅ Готово».", reply_markup=partner_menu_for_access(await available_organizations(), selected)); return
    if message.text not in {"📨 Отправить", "Отправить"}:
        await message.answer("Нажмите кнопку «📨 Отправить».", reply_markup=access_submit_menu()); return
    data = await state.get_data()
    async with session_factory() as session:
        request = (await session.execute(select(AccessRequest).where(AccessRequest.tg_id == message.from_user.id))).scalar_one_or_none()
        if request is None:
            request = AccessRequest(tg_id=message.from_user.id, fio=data["fio"], phone=data.get("phone", ""), email=data.get("role", ""), brands=data.get("brands", ""), status="pending")
            session.add(request)
        else:
            request.fio, request.phone, request.email, request.brands, request.status = data["fio"], data.get("phone", ""), data.get("role", ""), data.get("brands", ""), "pending"
        await session.commit()
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Открыть доступ", callback_data=f"access_approve:{message.from_user.id}"), InlineKeyboardButton(text="❌ Отклонить", callback_data=f"access_reject:{message.from_user.id}")]])
    for admin_id in settings.admin_ids:
        await message.bot.send_message(admin_id, f"🔐 Запрос доступа\nИмя менеджера: {data['fio']}\nКонтакт: {data.get('phone', '')}\nРоль: {data.get('role', '')}\nИП/ООО/бренд: {data.get('brands', '')}\nTelegram ID: {message.from_user.id}", reply_markup=keyboard)
    await state.clear(); await message.answer("Запрос отправлен администратору. Дождитесь подтверждения.")


@router.callback_query(F.data.startswith("access_approve:"))
async def access_approve(callback: CallbackQuery) -> None:
    if not callback.from_user or callback.from_user.id not in settings.admin_ids: await callback.answer("Недостаточно прав", show_alert=True); return
    tg_id = int(callback.data.split(":", 1)[1])
    async with session_factory() as session:
        request = (await session.execute(select(AccessRequest).where(AccessRequest.tg_id == tg_id))).scalar_one_or_none()
        user = (await session.execute(select(User).where(User.tg_id == tg_id))).scalar_one_or_none()
        if request is None: await callback.answer("Запрос не найден", show_alert=True); return
        request.status = "approved"
        if user is None: user = User(tg_id=tg_id, role="partner_manager", fio=request.fio, phone=request.phone, is_active=True); session.add(user)
        else: user.is_active = True; user.fio, user.phone = request.fio, request.phone
        await session.commit()
    await callback.bot.send_message(tg_id, "✅ Доступ открыт. Добро пожаловать в производство фасовки товаров!\n\nПеред началом работы ознакомьтесь с регламентом: отправьте /start.")
    await callback.message.edit_reply_markup(reply_markup=None); await callback.answer("Доступ открыт")


@router.callback_query(F.data.startswith("access_reject:"))
async def access_reject(callback: CallbackQuery) -> None:
    if not callback.from_user or callback.from_user.id not in settings.admin_ids: await callback.answer("Недостаточно прав", show_alert=True); return
    tg_id = int(callback.data.split(":", 1)[1])
    async with session_factory() as session:
        request = (await session.execute(select(AccessRequest).where(AccessRequest.tg_id == tg_id))).scalar_one_or_none()
        if request: request.status = "rejected"; await session.commit()
    await callback.bot.send_message(tg_id, "⚠️ Доступ пока не подтверждён. Обратитесь к администратору.")
    await callback.message.edit_reply_markup(reply_markup=None); await callback.answer("Запрос отклонён")


@router.message(F.text == "✅ Ознакомлен, продолжить")
async def accept_regulation(message: Message) -> None:
    if message.from_user:
        accepted_users.add(message.from_user.id)
        async with session_factory() as session:
            user = (await session.execute(select(User).where(User.tg_id == message.from_user.id))).scalar_one_or_none()
            if user:
                user.regulation_accepted_at = datetime.now(timezone.utc)
                await session.commit()
    await message.answer("Регламент принят. Теперь можно работать.", reply_markup=admin_menu() if is_admin(message) else partner_menu())


@router.message(Command("help"))
@router.message(F.text == "❓ Помощь")
async def help_command(message: Message) -> None:
    if settings.admin_username:
        contact = f"<a href=\"https://t.me/{settings.admin_username}\">написать администратору</a>"
    else:
        contact = "ссылка администратора ещё не настроена"
    await message.answer(
        "<b>Помощь</b>\n\n"
        "Если вопрос относится к заявке, укажите её номер и подробно опишите проблему.\n"
        "Фото и спорные ситуации отправляйте в рабочую группу по правилам из справочника таблицы.\n\n"
        "Для доставки: Калужское шоссе, 22-й километр, 10с32, Фуд-сити (Терминал), КПП 10.\n"
        "До отправки согласуйте доставку и передайте марку и номер машины администратору: Бободжон, +7 922 515 14 36.\n\n"
        "Перед отправкой товара на склад или с фасовки на маркетплейс заранее согласуйте дату и время со складом.\n"
        "Таблица: https://docs.google.com/spreadsheets/d/1qqrex7LlYLlhG13iNAmlymm8RBd7eAIElSAEucYJoog/edit\n\n"
        "Чтобы сбросить текущий шаг и начать заново, нажмите /start.\n\n"
        f"Администратор: {contact}", parse_mode="HTML"
    )


@router.message(Command("status"))
async def status_command(message: Message) -> None:
    await message.answer(f"Бот «{settings.app_name}» работает: {datetime.now():%d.%m.%Y %H:%M}.")


@router.message(F.text.in_({"📤 Отправить заявку", "📋 Подать заявку"}))
async def request_start(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        return
    async with session_factory() as session:
        access = (await session.execute(select(AccessRequest).where(
            AccessRequest.tg_id == message.from_user.id, AccessRequest.status == "approved"
        ))).scalar_one_or_none()
        organizations = [x.strip() for x in (access.brands if access else "").split(",") if x.strip()]
        organizations = [x for x in organizations if x in await available_organizations()]
        user = (await session.execute(select(User).where(User.tg_id == message.from_user.id))).scalar_one_or_none()
        products = []
        if user:
            products = list((await session.execute(
                select(Product.name).where(Product.owner_user_id == user.id).order_by(Product.name)
            )).scalars().all())
    if not organizations:
        await message.answer("У вас нет подтверждённой организации для подачи заявки. Обратитесь к администратору.", reply_markup=partner_menu())
        return
    await state.set_state(RequestForm.organization)
    await message.answer("Сначала выберите ИП/ООО, от имени которого отправляется заявка.", reply_markup=organization_menu(organizations))


@router.message(RequestForm.organization)
async def request_organization(message: Message, state: FSMContext) -> None:
    if message.text == "❌ Отмена":
        await state.clear(); await message.answer("Заявка отменена.", reply_markup=partner_menu()); return
    if message.text == "⬅️ Назад":
        await state.clear(); await message.answer("Выберите действие.", reply_markup=partner_menu()); return
    async with session_factory() as session:
        access = (await session.execute(select(AccessRequest).where(
            AccessRequest.tg_id == message.from_user.id, AccessRequest.status == "approved"
        ))).scalar_one_or_none()
    organizations = [x.strip() for x in (access.brands if access else "").split(",") if x.strip()]
    if message.text not in organizations or message.text not in await available_organizations():
        await message.answer("Выберите только организацию, подтверждённую администратором.", reply_markup=organization_menu(organizations)); return
    await state.update_data(organization=message.text)
    async with session_factory() as session:
        user = (await session.execute(select(User).where(User.tg_id == message.from_user.id))).scalar_one_or_none()
        products = list((await session.execute(
            select(Product.name).where(Product.owner_user_id == user.id).order_by(Product.name)
        )).scalars().all()) if user else []
    await state.set_state(RequestForm.product)
    if products:
        await message.answer("Выберите сохранённый товар или добавьте новый.", reply_markup=product_menu(products))
    else:
        await message.answer("Введите только название товара, например: Изюм Малаяр. Артикул/SKU и граммовка вводятся отдельно на следующих шагах.", reply_markup=form_menu())


@router.message(RequestForm.product)
async def request_product(message: Message, state: FSMContext) -> None:
    if message.text == "❌ Отмена":
        await state.clear(); await message.answer("Заявка отменена.", reply_markup=admin_menu() if is_admin(message) else partner_menu()); return
    if message.text == "⬅️ Назад":
        data = await state.get_data()
        organizations = [data.get("organization")] if data.get("organization") else []
        async with session_factory() as session:
            access = (await session.execute(select(AccessRequest).where(
                AccessRequest.tg_id == message.from_user.id, AccessRequest.status == "approved"
            ))).scalar_one_or_none()
        organizations = [x.strip() for x in (access.brands if access else "").split(",") if x.strip()]
        await state.set_state(RequestForm.organization)
        await message.answer("Выберите ИП/ООО для заявки.", reply_markup=organization_menu(organizations)); return
    if message.text == "➕ Новый товар":
        await message.answer("Введите только название нового товара. Артикул/SKU и граммовка будут указаны отдельно.", reply_markup=form_menu())
        return
    product = message.text.strip()
    if not product:
        await message.answer("Название товара не может быть пустым.", reply_markup=form_menu())
        return
    await state.update_data(product=product); await state.set_state(RequestForm.marketplace)
    await message.answer("Выберите маркетплейс.", reply_markup=marketplace_menu())


@router.message(RequestForm.marketplace)
async def request_marketplace(message: Message, state: FSMContext) -> None:
    if message.text == "⬅️ Назад":
        await state.set_state(RequestForm.product); await message.answer("Введите название товара.", reply_markup=form_menu()); return
    if message.text == "❌ Отмена":
        await state.clear(); await message.answer("Заявка отменена.", reply_markup=partner_menu()); return
    if message.text not in {"Ozon", "WB", "Яндекс Маркет"}:
        await message.answer("Выберите маркетплейс кнопкой.", reply_markup=marketplace_menu()); return
    await state.update_data(marketplace=message.text.strip()); await state.set_state(RequestForm.weight)
    await message.answer("Выберите вес одной упаковки.", reply_markup=weight_menu())


@router.message(RequestForm.weight)
async def request_weight(message: Message, state: FSMContext) -> None:
    if message.text == "⬅️ Назад":
        await state.set_state(RequestForm.marketplace); await message.answer("Укажите маркетплейс.", reply_markup=form_menu()); return
    if message.text == "❌ Отмена":
        await state.clear(); await message.answer("Заявка отменена.", reply_markup=partner_menu()); return
    if message.text == "Свой вариант":
        await message.answer("Введите вес целым числом от 50 до 5000 граммов.", reply_markup=form_menu()); return
    try:
        weight = int(message.text.replace("г", "").strip())
        if not 50 <= weight <= 5000: raise ValueError
    except ValueError:
        await message.answer("Введите целое число от 50 до 5000 граммов.", reply_markup=form_menu()); return
    await state.update_data(weight=weight)
    skus = []
    async with session_factory() as session:
        user = (await session.execute(select(User).where(User.tg_id == message.from_user.id))).scalar_one_or_none()
        if user:
            rows = await session.execute(select(DbRequest.sku).where(DbRequest.created_by_user_id == user.id, DbRequest.product_name == (await state.get_data()).get("product"), DbRequest.weight_category_g == weight, DbRequest.sku.is_not(None)).distinct())
            skus = [str(value) for value in rows.scalars().all() if value]
    await state.set_state(RequestForm.sku)
    if skus:
        await message.answer("Выберите сохранённый SKU для этого товара и веса или добавьте новый.", reply_markup=sku_menu(skus))
    else:
        await message.answer("Введите SKU из кабинета продавца маркетплейса для этого товара и веса.", reply_markup=form_menu())


@router.message(RequestForm.sku)
async def request_sku(message: Message, state: FSMContext) -> None:
    if message.text == "⬅️ Назад":
        await state.set_state(RequestForm.weight); await message.answer("Выберите вес одной упаковки.", reply_markup=weight_menu()); return
    if message.text == "❌ Отмена":
        await state.clear(); await message.answer("Заявка отменена.", reply_markup=partner_menu()); return
    if message.text == "➕ Новый SKU":
        await message.answer("Введите SKU из кабинета продавца.", reply_markup=form_menu()); return
    sku = message.text.strip()
    if not sku:
        await message.answer("SKU не может быть пустым.", reply_markup=form_menu()); return
    await state.update_data(sku=sku); await state.set_state(RequestForm.units)
    await message.answer("✍️ Введите количество упаковок (напишите число от руки):", reply_markup=form_menu())


@router.message(RequestForm.units)
async def request_units(message: Message, state: FSMContext) -> None:
    if message.text == "⬅️ Назад":
        await state.set_state(RequestForm.weight); await message.answer("Введите вес в граммах.", reply_markup=form_menu()); return
    if message.text == "❌ Отмена":
        await state.clear(); await message.answer("Заявка отменена.", reply_markup=partner_menu()); return
    try:
        units = int(message.text.strip())
        if units <= 0: raise ValueError
    except ValueError:
        await message.answer("Введите целое количество больше нуля.", reply_markup=form_menu()); return
    data = await state.update_data(units=units); await state.set_state(RequestForm.comment)
    await message.answer(f"Плановый вес: <b>{units * data.get('weight', 0) / 1000:.2f} кг</b>. Если есть примечание — напишите его.", parse_mode="HTML", reply_markup=comment_menu())


@router.message(RequestForm.comment)
async def request_comment(message: Message, state: FSMContext) -> None:
    if message.text == "⬅️ Назад":
        await state.set_state(RequestForm.units); await message.answer("Введите количество упаковок.", reply_markup=form_menu()); return
    if message.text == "❌ Отмена":
        await state.clear(); await message.answer("Заявка отменена.", reply_markup=partner_menu()); return
    await state.update_data(comment=None if message.text == "⏭ Пропустить" else message.text.strip())
    data = await state.get_data(); total = data["units"] * data["weight"] / 1000; await state.set_state(RequestForm.confirm)
    async with session_factory() as session:
        profile = (await session.execute(select(AccessRequest).where(AccessRequest.tg_id == message.from_user.id))).scalar_one_or_none()
    role = profile.email if profile else "Менеджер"
    brands = profile.brands if profile else "Не указано"
    await state.update_data(role=role, brands=brands)
    await message.answer(
        f"<b>Предпросмотр заявки</b>\n\nКто подаёт: {message.from_user.full_name} — {role}\nОрганизация заявки: {data.get('organization', 'Не указано')}\nТовар: {data['product']}\nSKU: {data.get('sku', 'Не указан')}\nМаркетплейс: {data['marketplace']}\nФасовка: {data['weight']} г\nКоличество: {data['units']} шт.\nПлан: {total:.2f} кг\n\nПроверьте данные и нажмите кнопку подтверждения.",
        parse_mode="HTML", reply_markup=confirm_menu()
    )


@router.message(RequestForm.confirm)
async def request_confirm(message: Message, state: FSMContext) -> None:
    if message.text == "❌ Отмена":
        await state.clear(); await message.answer("Заявка отменена.", reply_markup=partner_menu()); return
    if message.text == "⬅️ Назад":
        await state.set_state(RequestForm.comment)
        await message.answer("Вернулись к примечанию. Напишите примечание или нажмите «⏭ Пропустить».", reply_markup=comment_menu())
        return
    if message.text != "✅ Утверждено / Подтвердить":
        await message.answer("Нажмите кнопку «✅ Утверждено / Подтвердить».", reply_markup=confirm_menu()); return
    data = await state.get_data()
    async with session_factory() as session:
        user = (await session.execute(select(User).where(User.tg_id == message.from_user.id))).scalar_one_or_none()
        if user is None:
            user = User(tg_id=message.from_user.id, role="partner_manager", fio=message.from_user.full_name)
            session.add(user); await session.flush()
        existing_product = (await session.execute(select(Product).where(
            Product.owner_user_id == user.id, Product.name == data["product"]
        ))).scalar_one_or_none()
        if existing_product is None:
            session.add(Product(owner_user_id=user.id, name=data["product"]))
        organization = data.get("organization", "Партнёр")
        partner = (await session.execute(select(Partner).where(Partner.name == f"{organization} / {user.id}"))).scalar_one_or_none()
        if partner is None:
            partner = Partner(name=f"{organization} / {user.id}", owner_user_id=user.id, marketplaces="[]")
            session.add(partner); await session.flush()
        total = Decimal(data["units"] * data["weight"]) / Decimal(1000)
        request = DbRequest(
            number="TEMP", partner_id=partner.id, created_by_user_id=user.id,
            product_name=data["product"], sku=data.get("sku"), weight_category_g=data["weight"], units_count=data["units"],
            total_kg=total, marketplace=data["marketplace"], status=RequestStatus.PENDING_APPROVAL,
            comment=data.get("comment"),
        )
        session.add(request); await session.flush()
        from bot.sheets import next_request_number
        request.number = await next_request_number(request.id)
        await session.commit()
        access = (await session.execute(select(AccessRequest).where(AccessRequest.tg_id == message.from_user.id))).scalar_one_or_none()
        partner_label = data.get("organization") or (access.brands if access and access.brands else partner.name)
        for admin_id in settings.admin_ids:
            try:
                keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Принять в очередь", callback_data=f"approve:{request.id}"), InlineKeyboardButton(text="❌ Отклонить", callback_data=f"reject:{request.id}")]])
                await message.bot.send_message(admin_id, f"📋 Новая заявка {request.number}\nОрганизация: {data.get('organization', 'Не указано')}\nКто подаёт: {message.from_user.full_name} ({data.get('role', 'Менеджер')})\nТовар: {request.product_name}\nФасовка: {request.weight_category_g} г\nКоличество: {request.units_count} шт.\nПлан: {request.total_kg} кг\nМаркетплейс: {request.marketplace}\n\nЗаявка ожидает вашей проверки.", reply_markup=keyboard)
            except Exception:
                logging.exception("Не удалось уведомить администратора")
    await state.clear(); await message.answer(f"📨 Заявка {request.number} отправлена администратору на проверку. После принятия вы получите уведомление.", reply_markup=partner_menu())


@router.callback_query(F.data.startswith("approve:"))
async def approve_request(callback: CallbackQuery) -> None:
    if not callback.from_user or callback.from_user.id not in settings.admin_ids:
        await callback.answer("Недостаточно прав", show_alert=True); return
    request_id = int(callback.data.split(":", 1)[1])
    async with session_factory() as session:
        request = await session.get(DbRequest, request_id)
        if request is None:
            await callback.answer("Заявка не найдена", show_alert=True); return
        user = await session.get(User, request.created_by_user_id)
        partner = await session.get(Partner, request.partner_id)
        if user is None or partner is None:
            await callback.answer("Не найден партнёр заявки", show_alert=True); return
        organization = (partner.name.split(" / ", 1)[0] if partner.name else "Не указано")
        now = datetime.now().isoformat(timespec="minutes")
        row = [request.number, now.strftime("%d.%m.%Y"), organization, user.fio or str(user.tg_id),
               request.marketplace, request.product_name, request.sku or "", request.weight_category_g,
               request.units_count, float(request.total_kg), "", "", "", "", "", "", "", "В очереди", request.comment or ""]
        if not await append_request(row):
            await callback.answer("Google Таблица не подтвердила запись. Проверьте доступ сервисного аккаунта и JSON-файл.", show_alert=True)
            return
        from bot.sheets import append_partner_request
        if not await append_partner_request(organization, row):
            await callback.answer("Не удалось записать заявку в лист контрагента. Проверьте название листа организации.", show_alert=True)
            return
        request.status = RequestStatus.IN_QUEUE
        request.accepted_at = datetime.now(timezone.utc)
        await session.commit()
    if user:
        try:
            await callback.bot.send_message(user.tg_id, f"✅ Заявка {request.number} принята в очередь.")
        except Exception:
            logging.exception("Не удалось уведомить партнёра")
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer("Заявка принята в очередь")


@router.callback_query(F.data.startswith("reject:"))
async def reject_request(callback: CallbackQuery) -> None:
    if not callback.from_user or callback.from_user.id not in settings.admin_ids:
        await callback.answer("Недостаточно прав", show_alert=True); return
    request_id = int(callback.data.split(":", 1)[1])
    async with session_factory() as session:
        request = await session.get(DbRequest, request_id)
        if request is None:
            await callback.answer("Заявка не найдена", show_alert=True); return
        request.status = RequestStatus.NEEDS_ACTION; await session.commit()
        user = await session.get(User, request.created_by_user_id)
    if user:
        await callback.bot.send_message(user.tg_id, f"⚠️ Заявка {request.number} требует уточнения. Администратор свяжется с вами.")
    await callback.message.edit_reply_markup(reply_markup=None); await callback.answer("Заявка отправлена на уточнение")


@router.message(F.text == "⏳ Проверить очередь")
async def partner_queue(message: Message) -> None:
    if not message.from_user:
        return
    async with session_factory() as session:
        user = (await session.execute(select(User).where(User.tg_id == message.from_user.id))).scalar_one_or_none()
        requests = []
        if user:
            partner = (await session.execute(select(Partner).where(Partner.owner_user_id == user.id))).scalar_one_or_none()
            if partner:
                requests = list((await session.execute(
                    select(DbRequest, Partner).join(Partner, Partner.id == DbRequest.partner_id).where(DbRequest.status == RequestStatus.IN_QUEUE).order_by(DbRequest.created_at, DbRequest.id)
                )).all())
    if not requests:
        await message.answer("⏳ Очередь сейчас пуста.", reply_markup=partner_menu()); return
    await message.answer("\n".join(["<b>⏳ Ваши заявки в очереди</b>", *[
        f"• {index}. {escape(partner.name.split(' / ', 1)[0])}: {item.product_name}, {item.weight_category_g} г × {item.units_count} шт. = {item.total_kg} кг"
        for index, (item, partner) in enumerate(requests, 1)
    ]]), parse_mode="HTML", reply_markup=partner_menu())


@router.message(F.text == "📊 Сводка")
async def summary_command(message: Message) -> None:
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Последние 7 дней", callback_data="summary_period:7")],
        [InlineKeyboardButton(text="Последние 2 недели", callback_data="summary_period:14")],
        [InlineKeyboardButton(text="Последний месяц", callback_data="summary_period:30")],
    ])
    await message.answer("📊 За какой период показать сводку?", reply_markup=keyboard)


@router.callback_query(F.data.startswith("summary_period:"))
async def summary_period(callback: CallbackQuery) -> None:
    days = int(callback.data.split(":", 1)[1])
    organizations = await available_organizations() if is_admin(callback.message) else []
    if not is_admin(callback.message):
        async with session_factory() as session:
            access = (await session.execute(select(AccessRequest).where(AccessRequest.tg_id == callback.from_user.id))).scalar_one_or_none()
        organizations = [item.strip() for item in (access.brands if access and access.brands else "").split(",") if item.strip()]
    from bot.sheets import partner_summary
    period_label = {7: "7 дней", 14: "2 недели", 30: "месяц"}.get(days, f"{days} дней")
    lines = [f"📊 <b>Сводка за {period_label}</b>"]
    total_balance = 0.0
    for organization in organizations:
        items = await partner_summary(organization, days)
        if not items:
            continue
        lines.append(f"\n<b>{escape(organization)}</b>")
        for item in items:
            balance = float(item["balance"]); total_balance += balance
            lines.append(f"• {escape(str(item['product']))}, {item['weight']} г — {float(item['fact']):.2f} кг; услуга {float(item['fee']):.2f} ₽; оплачено {float(item['paid']):.2f} ₽; остаток {balance:.2f} ₽")
    if len(lines) == 1:
        lines.append("\nДанных за выбранный период пока нет.")
    elif is_admin(callback.message):
        lines.append(f"\n<b>Не оплачено всего: {total_balance:.2f} ₽</b>")
    await callback.message.edit_text("\n".join(lines), parse_mode="HTML", reply_markup=admin_menu() if is_admin(callback.message) else partner_menu())
    await callback.answer()


@router.message(F.text == "💳 Оплатить")
async def payment_start(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        return
    async with session_factory() as session:
        access = (await session.execute(select(AccessRequest).where(AccessRequest.tg_id == message.from_user.id))).scalar_one_or_none()
    organizations = [item.strip() for item in (access.brands if access and access.brands else "").split(",") if item.strip()]
    if not organizations:
        organizations = await available_organizations()
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=org, callback_data=f"payment_org:{org}")] for org in organizations])
    await state.set_state(PaymentForm.organization)
    await message.answer("💳 Выберите организацию, по которой хотите посмотреть задолженность:", reply_markup=keyboard)


@router.callback_query(F.data.startswith("payment_org:"))
async def payment_organization(callback: CallbackQuery, state: FSMContext) -> None:
    organization = callback.data.split(":", 1)[1]
    from bot.sheets import partner_summary
    items = await partner_summary(organization, 3650)
    if not items:
        await callback.answer("Задолженности по этой организации не найдены", show_alert=True); return
    total = sum(float(item["balance"]) for item in items)
    lines = [f"💳 <b>{escape(organization)}</b>", "\nВаши позиции:"]
    for item in items:
        lines.append(f"• {escape(str(item['product']))}, {item['weight']} г — долг {float(item['balance']):.2f} ₽")
    lines.append(f"\n<b>Итого к оплате: {total:.2f} ₽</b>")
    await state.update_data(organization=organization)
    await state.set_state(PaymentForm.amount)
    await callback.message.edit_text("\n".join(lines) + "\n\nНажмите «Перевести оплату», затем укажите фактически отправленную сумму. Сумму проверяет и подтверждает администратор.", parse_mode="HTML")
    await callback.message.answer("Выберите действие:", reply_markup=ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="💸 Перевести оплату")], [KeyboardButton(text="⬅️ Назад"), KeyboardButton(text="❌ Отмена")]], resize_keyboard=True))
    await callback.answer()


@router.message(PaymentForm.amount)
async def payment_amount(message: Message, state: FSMContext) -> None:
    if message.text == "❌ Отмена":
        await state.clear(); await message.answer("Оплата отменена.", reply_markup=partner_menu()); return
    if message.text == "⬅️ Назад":
        await state.clear(); await payment_start(message, state); return
    if message.text != "💸 Перевести оплату":
        await message.answer("Сначала нажмите «💸 Перевести оплату».", reply_markup=form_menu()); return
    await state.set_state(PaymentForm.organization)
    await message.answer("Укажите фактически отправленную сумму в рублях. Её проверит администратор по поступлению денег.", reply_markup=form_menu())


@router.message(PaymentForm.organization)
async def payment_amount_input(message: Message, state: FSMContext) -> None:
    if message.text == "❌ Отмена":
        await state.clear(); await message.answer("Оплата отменена.", reply_markup=partner_menu()); return
    if message.text == "⬅️ Назад":
        await state.clear(); await payment_start(message, state); return
    try:
        amount = Decimal(message.text.replace(" ", "").replace(",", "."))
        if amount <= 0:
            raise ValueError
    except Exception:
        await message.answer("Введите положительную сумму, например: 25000", reply_markup=form_menu()); return
    async with session_factory() as session:
        user = (await session.execute(select(User).where(User.tg_id == message.from_user.id))).scalar_one_or_none()
        data = await state.get_data(); organization = data.get("organization", "")
        partner = (await session.execute(select(Partner).where(Partner.owner_user_id == user.id, Partner.name.like(f"{organization} /%")))).scalar_one_or_none() if user else None
        if partner is None and user and organization:
            partner = Partner(name=f"{organization} / {user.id}", owner_user_id=user.id, marketplaces="[]")
            session.add(partner); await session.flush()
        if not user or not partner:
            await state.clear(); await message.answer("Профиль партнёра не найден.", reply_markup=partner_menu()); return
        payment = Payment(partner_id=partner.id, created_by_user_id=user.id, amount=amount, status="PENDING")
        session.add(payment); await session.flush(); await session.commit()
        for admin_id in settings.admin_ids:
            keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Подтвердить оплату", callback_data=f"payment_confirm:{payment.id}"), InlineKeyboardButton(text="❌ Отклонить", callback_data=f"payment_reject:{payment.id}")]])
            await message.bot.send_message(admin_id, f"💳 Запрос оплаты №{payment.id}\nОрганизация: {organization}\nПартнёр: {partner.name}\nСумма: {amount:.2f} ₽\n\nСумма будет внесена в таблицу только после вашей проверки.", reply_markup=keyboard)
    await state.clear(); await message.answer("Оплата отправлена администратору на подтверждение.", reply_markup=partner_menu())


@router.callback_query(F.data.startswith("payment_confirm:"))
async def payment_confirm(callback: CallbackQuery) -> None:
    if not callback.from_user or callback.from_user.id not in settings.admin_ids:
        await callback.answer("Недостаточно прав", show_alert=True); return
    payment_id = int(callback.data.split(":", 1)[1])
    async with session_factory() as session:
        payment = await session.get(Payment, payment_id)
        if not payment:
            await callback.answer("Платёж не найден", show_alert=True); return
        payment.status = "CONFIRMED"; payment.confirmed_at = datetime.now(timezone.utc)
        user = await session.get(User, payment.created_by_user_id)
        partner = await session.get(Partner, payment.partner_id)
        await session.commit()
    organization = partner.name.split(" / ", 1)[0] if partner and partner.name else ""
    from bot.sheets import apply_partner_payment
    if not await apply_partner_payment(organization, float(payment.amount)):
        await callback.answer("Оплата подтверждена в боте, но таблица не обновилась", show_alert=True)
        return
    if user:
        await callback.bot.send_message(user.tg_id, f"✅ Оплата {payment.amount:.2f} ₽ подтверждена администратором.")
    await callback.message.edit_reply_markup(reply_markup=None); await callback.answer("Оплата подтверждена")


@router.callback_query(F.data.startswith("payment_reject:"))
async def payment_reject(callback: CallbackQuery) -> None:
    if not callback.from_user or callback.from_user.id not in settings.admin_ids:
        await callback.answer("Недостаточно прав", show_alert=True); return
    payment_id = int(callback.data.split(":", 1)[1])
    async with session_factory() as session:
        payment = await session.get(Payment, payment_id)
        if not payment:
            await callback.answer("Платёж не найден", show_alert=True); return
        payment.status = "REJECTED"; user = await session.get(User, payment.created_by_user_id); await session.commit()
    if user:
        await callback.bot.send_message(user.tg_id, "⚠️ Оплата отклонена администратором. Свяжитесь со складом.")
    await callback.message.edit_reply_markup(reply_markup=None); await callback.answer("Оплата отклонена")


@router.message(F.text == "📦 Грузоместа")
async def cargo_start(message: Message) -> None:
    if not is_admin(message):
        await message.answer("Раздел доступен только администратору."); return
    async with session_factory() as session:
        requests = list((await session.execute(select(DbRequest).where(DbRequest.status.in_([RequestStatus.IN_QUEUE, RequestStatus.IN_WORK, RequestStatus.PACKING])).order_by(DbRequest.created_at, DbRequest.id))).scalars().all())
    if not requests:
        await message.answer("Нет заявок для грузомест.", reply_markup=admin_menu()); return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"{item.number} · {item.product_name}", callback_data=f"cargo_select:{item.id}")] for item in requests])
    await message.answer("Выберите заявку, для которой вводите грузоместа:", reply_markup=keyboard)


@router.callback_query(F.data.startswith("cargo_select:"))
async def cargo_select(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.from_user or callback.from_user.id not in settings.admin_ids:
        await callback.answer("Недостаточно прав", show_alert=True); return
    request_id = int(callback.data.split(":", 1)[1]); await state.update_data(request_id=request_id, cargo_groups=[]); await state.set_state(CargoForm.boxes)
    await callback.message.answer(
        "Сколько коробок в первой группе грузомест?\nНапример: 10",
        reply_markup=form_menu(),
    ); await callback.answer()


@router.message(CargoForm.boxes)
async def cargo_boxes(message: Message, state: FSMContext) -> None:
    if message.text == "❌ Отмена":
        await state.clear(); await message.answer("Ввод грузомест отменён.", reply_markup=admin_menu()); return
    if message.text == "⬅️ Назад":
        await state.clear(); await cargo_start(message); return
    if message.text == "✅ Готово":
        await cargo_preview(message, state); return
    try:
        boxes = int((message.text or "").strip())
        if boxes <= 0: raise ValueError
    except ValueError:
        await message.answer("Введите целое число коробок, например: 10.", reply_markup=form_menu()); return
    await state.update_data(pending_boxes=boxes)
    await state.set_state(CargoForm.units_per_box)
    await message.answer("Сколько штук товара в каждой коробке этой группы?\nНапример: 20", reply_markup=form_menu())


@router.message(CargoForm.units_per_box)
async def cargo_units_per_box(message: Message, state: FSMContext) -> None:
    if message.text == "❌ Отмена":
        await state.clear(); await message.answer("Ввод грузомест отменён.", reply_markup=admin_menu()); return
    if message.text == "⬅️ Назад":
        await state.set_state(CargoForm.boxes); await message.answer("Введите количество коробок этой группы.", reply_markup=form_menu()); return
    if message.text == "➕ Добавить ещё грузоместо":
        await cargo_add_group(message, state); return
    if message.text == "✅ Готово":
        await cargo_preview(message, state); return
    try:
        units = int((message.text or "").strip())
        if units <= 0: raise ValueError
    except ValueError:
        await message.answer("Введите целое число штук, например: 20.", reply_markup=form_menu()); return
    data = await state.get_data()
    groups = list(data.get("cargo_groups", [])); groups.append([int(data["pending_boxes"]), units])
    await state.update_data(cargo_groups=groups, pending_boxes=None)
    await message.answer("Группа добавлена. Добавить ещё грузоместо?", reply_markup=cargo_entry_menu())


@router.message(F.text == "➕ Добавить ещё грузоместо")
async def cargo_add_group(message: Message, state: FSMContext) -> None:
    if await state.get_state() not in {CargoForm.boxes.state, CargoForm.units_per_box.state}:
        return
    await state.set_state(CargoForm.boxes)
    await message.answer("Сколько коробок в следующей группе?", reply_markup=form_menu())


@router.message(CargoForm.boxes, F.text == "✅ Готово")
@router.message(CargoForm.units_per_box, F.text == "✅ Готово")
async def cargo_preview(message: Message, state: FSMContext) -> None:
    if await state.get_state() not in {CargoForm.boxes.state, CargoForm.units_per_box.state}:
        return
    data = await state.get_data(); groups = data.get("cargo_groups", [])
    if not groups:
        await message.answer("Сначала добавьте хотя бы одну группу грузомест.", reply_markup=form_menu()); return
    actual_units = sum(boxes * units for boxes, units in groups)
    details = ", ".join(f"{boxes} кор. по {units} шт." for boxes, units in groups)
    await state.update_data(actual_units=actual_units, cargo_details=details)
    async with session_factory() as session:
        request = await session.get(DbRequest, int(data["request_id"]))
    if not request:
        await state.clear(); await message.answer("Заявка не найдена.", reply_markup=admin_menu()); return
    actual_kg = actual_units * request.weight_category_g / 1000
    diff_units = actual_units - request.units_count
    await state.set_state(CargoForm.confirm)
    await message.answer(
        f"<b>Предпросмотр грузомест</b>\n\nЗаявка: {request.number}\n"
        f"Товар: {request.product_name}\nГрузоместа: {details}\n"
        f"Итого: {actual_units} шт. / {actual_kg:.2f} кг\n"
        f"План: {request.units_count} шт. / {float(request.total_kg):.2f} кг\n"
        f"Отклонение к полной заявке: {diff_units:+d} шт.\n"
        f"Остаток к фасовке: {max(request.units_count - actual_units, 0)} шт.\n\n"
        "Выберите: завершить заявку полностью или отправить частичный результат.",
        parse_mode="HTML", reply_markup=cargo_result_menu())


@router.message(CargoForm.confirm)
async def cargo_confirm(message: Message, state: FSMContext) -> None:
    if message.text == "❌ Отмена":
        await state.clear(); await message.answer("Отправка грузомест отменена.", reply_markup=admin_menu()); return
    if message.text == "⬅️ Назад":
        await state.set_state(CargoForm.boxes); await message.answer("Введите количество коробок следующей группы или нажмите «✅ Готово».", reply_markup=cargo_entry_menu()); return
    if message.text not in {"✅ Фасовка завершена", "🟠 Отправить частичную фасовку"}:
        await message.answer("Выберите завершённую или частичную фасовку.", reply_markup=cargo_result_menu()); return
    is_partial = message.text == "🟠 Отправить частичную фасовку"
    data = await state.get_data(); raw_details = data["cargo_details"]; actual_units = int(data["actual_units"])
    cargo_groups = data.get("cargo_groups", [])

    async with session_factory() as session:
        request = await session.get(DbRequest, int(data["request_id"]))
        if not request:
            await state.clear(); await message.answer("Заявка не найдена.", reply_markup=admin_menu()); return
        actual_kg = actual_units * request.weight_category_g / 1000
        difference_units = actual_units - request.units_count
        difference_kg = actual_kg - float(request.total_kg)
        normalized = (
            f"{raw_details}\n"
            f"Итого: {actual_units} шт. / {actual_kg:.2f} кг\n"
            f"Отклонение: {difference_units:+d} шт. / {difference_kg:+.2f} кг"
        )
        session.add(CargoReport(request_id=request.id, details=normalized))
        request.status = RequestStatus.PACKING if is_partial else RequestStatus.PACKED
        user = await session.get(User, request.created_by_user_id)
        partner = await session.get(Partner, request.partner_id)
        await session.commit()
    from bot.sheets import append_partner_request, update_main_request, update_partner_request
    organization = partner.name.split(" / ", 1)[0] if partner and partner.name else ""
    sheet_status = "Фасуется частично" if is_partial else "Фасовано"
    main_ok = await update_main_request(request.number, actual_units, difference_units, sheet_status, raw_details, cargo_groups)
    partner_ok = await update_partner_request(organization, request.number, actual_units, difference_units, sheet_status, raw_details, cargo_groups)
    if not partner_ok and organization:
        # Старые заявки могли быть приняты до появления синхронизации листа контрагента.
        # Восстанавливаем строку и сразу применяем результат фасовки.
        cargo_values = [f"={boxes}*{units}" for boxes, units in cargo_groups[:5]]
        cargo_values.extend([""] * (5 - len(cargo_values)))
        fallback_row = [
            request.number, request.created_at.isoformat(timespec="minutes") if request.created_at else "",
            organization, user.fio if user else str(request.created_by_user_id), request.marketplace,
            request.product_name, request.sku or "", request.weight_category_g, request.units_count,
            float(request.total_kg), *cargo_values, actual_units, difference_units, sheet_status, f"Грузоместа: {raw_details}",
        ]
        if await append_partner_request(organization, fallback_row):
            partner_ok = True
    if not main_ok or not partner_ok:
        await state.clear(); await message.answer("Грузоместа сохранены в боте, но один из листов таблицы не обновился. Проверьте доступ и название листа контрагента.", reply_markup=admin_menu()); return
    if user:
        sign = "совпадает с планом" if difference_units == 0 else f"отклонение {difference_units:+d} шт."
        await message.bot.send_message(
            user.tg_id,
            f"📦 <b>{'Частичная фасовка по заявке' if is_partial else 'Заявка'} {request.number}</b>\n\n"
            f"Товар: {request.product_name}\n"
            f"Фасовка: {request.weight_category_g} г\n"
            f"План: {request.units_count} шт. / {float(request.total_kg):.2f} кг\n"
            f"Фактически готово сейчас: {actual_units} шт. / {actual_kg:.2f} кг\n"
            f"Осталось по заявке: {max(request.units_count - actual_units, 0)} шт. / {max(float(request.total_kg) - actual_kg, 0):.2f} кг\n"
            f"{sign}\n\n"
            f"Грузоместа:\n{escape(raw_details)}\n\n"
            "⚠️ <b>Перед оформлением отправки согласуйте со складом дату отправки "
            f"товара на {request.marketplace}.</b>\n"
            "Уточните распределительный центр (например, Щербинка или Внуково), "
            "затем получите подтверждение склада и сообщите ему, что готовую часть можно отправлять. "
            + ("Оставшаяся часть заявки будет дофасована отдельно, после чего склад отправит новое уведомление." if is_partial else "Заявка полностью отфасована и готова к отправке."),
            parse_mode="HTML",
        )
    await state.clear(); await message.answer("Грузоместа сохранены, партнёр уведомлён.", reply_markup=admin_menu())


@router.message(F.text == "📄 Отправить файл заявки")
async def marketplace_file_start(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        return
    async with session_factory() as session:
        user = (await session.execute(select(User).where(User.tg_id == message.from_user.id))).scalar_one_or_none()
        requests = list((await session.execute(select(DbRequest).where(DbRequest.created_by_user_id == user.id, DbRequest.status == RequestStatus.PACKED).order_by(DbRequest.created_at.desc()))).scalars().all()) if user else []
    if not requests:
        await message.answer("Нет отработанных заявок, к которым можно прикрепить файл.", reply_markup=partner_menu()); return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"{item.number} · {item.product_name} · {item.weight_category_g} г", callback_data=f"file_request:{item.id}")] for item in requests])
    await message.answer("Выберите отработанную заявку и отправьте PDF/файл маркетплейса:", reply_markup=keyboard)


@router.callback_query(F.data.startswith("file_request:"))
async def marketplace_file_select(callback: CallbackQuery, state: FSMContext) -> None:
    request_id = int(callback.data.split(":", 1)[1])
    await state.update_data(request_id=request_id); await state.set_state(FileForm.document)
    await callback.message.answer("Отправьте PDF или файл заявки маркетплейса. В подписи укажите отличающиеся грузоместа; если все одинаковые — напишите «все одинаковые».", reply_markup=form_menu())
    await callback.answer()


@router.message(FileForm.document, F.document)
async def marketplace_file_receive(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    async with session_factory() as session:
        user = (await session.execute(select(User).where(User.tg_id == message.from_user.id))).scalar_one_or_none()
        request = await session.get(DbRequest, int(data["request_id"]))
        if not user or not request:
            await state.clear(); await message.answer("Заявка не найдена.", reply_markup=partner_menu()); return
        record = MarketplaceDocument(request_id=request.id, uploaded_by_user_id=user.id, file_id=message.document.file_id, file_name=message.document.file_name, caption=message.caption)
        partner = await session.get(Partner, request.partner_id)
        session.add(record); await session.commit()
    chat_link = f'<a href="tg://user?id={message.from_user.id}">Открыть чат с отправителем</a>'
    for admin_id in settings.admin_ids:
        await message.bot.send_document(admin_id, message.document.file_id, caption=f"📄 Файл по заявке {request.number}\nОрганизация: {escape(partner.name if partner else 'Не указано')}\nКомментарий: {escape(message.caption or 'не указан')}\n{chat_link}", parse_mode="HTML")
    await state.clear(); await message.answer("Файл принят и отправлен администратору. Отличающиеся грузоместа переданы вместе с файлом.", reply_markup=partner_menu())


@router.message(FileForm.document)
async def marketplace_file_wrong_type(message: Message) -> None:
    await message.answer("Отправьте именно PDF или другой файл документом. Фото и текст сюда не подходят.", reply_markup=form_menu())


@router.message(F.text.in_({"⏳ Очередь", "📦 Грузоместа"}))
async def admin_actions(message: Message) -> None:
    if not is_admin(message):
        await message.answer("Этот раздел доступен только администратору."); return
    if message.text == "⏳ Очередь":
        async with session_factory() as session:
            requests = list((await session.execute(
                select(DbRequest).where(DbRequest.status == RequestStatus.IN_QUEUE).order_by(DbRequest.created_at, DbRequest.id)
            )).scalars().all())
        if not requests:
            await message.answer("⏳ Очередь пуста.", reply_markup=admin_menu()); return
        lines = ["<b>⏳ Очередь заявок</b>", ""]
        for position, item in enumerate(requests, 1):
            lines.append(f"{position}. <b>{item.number}</b> — {item.product_name}, {item.weight_category_g} г × {item.units_count} шт. = {item.total_kg} кг")
        await message.answer("\n".join(lines), parse_mode="HTML", reply_markup=admin_menu()); return
    await message.answer("<b>Админ-панель</b>\n\nЗдесь находятся очередь, грузоместа и месячная сводка. Новые заявки автоматически попадают в очередь.", parse_mode="HTML", reply_markup=admin_menu())


async def main() -> None:
    try:
        await init_database()
    except Exception:
        logging.exception("База данных пока недоступна; запускаю Telegram-часть для проверки")
    bot = Bot(token=settings.bot_token); dispatcher = Dispatcher(); dispatcher.include_router(router)
    logging.info("Запуск бота «%s»", settings.app_name); await dispatcher.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
