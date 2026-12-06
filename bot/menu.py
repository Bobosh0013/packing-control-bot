from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

def partner_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="📤 Отправить заявку")],
        [KeyboardButton(text="⏳ Проверить очередь"), KeyboardButton(text="📊 Сводка")],
        [KeyboardButton(text="💳 Оплатить")],
        [KeyboardButton(text="📄 Отправить файл заявки")],
        [KeyboardButton(text="❓ Помощь")],
    ], resize_keyboard=True)

def admin_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="➕ Добавить контрагента")],
        [KeyboardButton(text="⏳ Очередь")],
        [KeyboardButton(text="📦 Грузоместа")],
        [KeyboardButton(text="📊 Сводка")],
    ], resize_keyboard=True)

def form_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="⬅️ Назад"), KeyboardButton(text="❌ Отмена")]], resize_keyboard=True)

def cargo_entry_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="➕ Добавить ещё грузоместо")],
        [KeyboardButton(text="✅ Готово")],
        [KeyboardButton(text="⬅️ Назад"), KeyboardButton(text="❌ Отмена")],
    ], resize_keyboard=True)

def cargo_result_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="✅ Фасовка завершена")],
        [KeyboardButton(text="🟠 Отправить частичную фасовку")],
        [KeyboardButton(text="⬅️ Назад"), KeyboardButton(text="❌ Отмена")],
    ], resize_keyboard=True)

def product_menu(products: list[str]) -> ReplyKeyboardMarkup:
    rows = [[KeyboardButton(text=name)] for name in products]
    rows.append([KeyboardButton(text="➕ Новый товар")])
    rows.append([KeyboardButton(text="⬅️ Назад"), KeyboardButton(text="❌ Отмена")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)

def organization_menu(organizations: list[str]) -> ReplyKeyboardMarkup:
    rows = [[KeyboardButton(text=name)] for name in organizations]
    rows.append([KeyboardButton(text="⬅️ Назад"), KeyboardButton(text="❌ Отмена")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)

def marketplace_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="Ozon"), KeyboardButton(text="WB")],
        [KeyboardButton(text="Яндекс Маркет")],
        [KeyboardButton(text="⬅️ Назад"), KeyboardButton(text="❌ Отмена")],
    ], resize_keyboard=True)

def weight_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="250 г"), KeyboardButton(text="300 г")],
        [KeyboardButton(text="500 г"), KeyboardButton(text="1000 г")],
        [KeyboardButton(text="Свой вариант")],
        [KeyboardButton(text="⬅️ Назад"), KeyboardButton(text="❌ Отмена")],
    ], resize_keyboard=True)

def sku_menu(skus: list[str]) -> ReplyKeyboardMarkup:
    rows = [[KeyboardButton(text=sku)] for sku in skus]
    rows.append([KeyboardButton(text="➕ Новый SKU")])
    rows.append([KeyboardButton(text="⬅️ Назад"), KeyboardButton(text="❌ Отмена")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)

def comment_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="⏭ Пропустить")],
        [KeyboardButton(text="⬅️ Назад"), KeyboardButton(text="❌ Отмена")],
    ], resize_keyboard=True)

def confirm_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="✅ Утверждено / Подтвердить")],
        [KeyboardButton(text="⬅️ Назад"), KeyboardButton(text="❌ Отмена")],
    ], resize_keyboard=True)

def regulation_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="✅ Ознакомлен, продолжить")]], resize_keyboard=True)

def contact_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="📱 Отправить мой контакт", request_contact=True)], [KeyboardButton(text="❌ Отмена")]], resize_keyboard=True)

def role_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="Владелец"), KeyboardButton(text="Менеджер")],
        [KeyboardButton(text="Другая роль")],
        [KeyboardButton(text="⬅️ Назад"), KeyboardButton(text="❌ Отмена")],
    ], resize_keyboard=True)

def partner_menu_for_access(names: list[str], selected: list[str]) -> ReplyKeyboardMarkup:
    rows = [[KeyboardButton(text=("✅ " if name in selected else "") + name)] for name in names if name not in selected]
    rows.append([KeyboardButton(text="✅ Готово")])
    rows.append([KeyboardButton(text="⬅️ Назад"), KeyboardButton(text="❌ Отмена")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)

def access_submit_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="📨 Отправить")],
        [KeyboardButton(text="⬅️ Назад"), KeyboardButton(text="❌ Отмена")],
    ], resize_keyboard=True)
