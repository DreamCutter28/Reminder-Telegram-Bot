from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardMarkup, InlineKeyboardButton
import datetime
from typing import List, Tuple, Union

EMOJI = {
    'success': '✅', 'error': '❌', 'warning': '⚠️', 'info': '💡', 'money': '💰',
    'clock': '⏰', 'calendar': '📅', 'user': '👤', 'admin': '👨‍💼', 'chat': '💬',
    'stats': '📊', 'settings': '⚙️', 'help': '❓', 'back': '🔙', 'cancel': '❌',
    'add': '➕', 'remove': '➖', 'list': '📋', 'search': '🔍', 'alert': '🚨',
    'bell': '🔔', 'check': '✔️', 'loading': '⏳', 'rocket': '🚀'
}

def get_user_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[
            KeyboardButton(text=f"{EMOJI['stats']} Мой статус"),
            KeyboardButton(text=f"{EMOJI['chat']} Связь с админом")
        ]],
        resize_keyboard=True,
        input_field_placeholder="Выберите действие..."
    )

def get_admin_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text=f"{EMOJI['list']} Список пользователей"), KeyboardButton(text=f"{EMOJI['stats']} Статистика оплат")],
        [KeyboardButton(text=f"{EMOJI['add']} Добавить пользователя"), KeyboardButton(text=f"{EMOJI['remove']} Удалить пользователя")],
        [KeyboardButton(text=f"{EMOJI['search']} Неоплатившие"), KeyboardButton(text=f"{EMOJI['alert']} Просроченные")],
        [KeyboardButton(text=f"{EMOJI['check']} Подтвердить оплаты"), KeyboardButton(text=f"{EMOJI['chat']} Активные чаты")],
        [KeyboardButton(text=f"{EMOJI['settings']} Настройки админа")]
    ], resize_keyboard=True)

def get_mixed_keyboard(is_admin: bool) -> ReplyKeyboardMarkup:
    if is_admin:
        return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=f"{EMOJI['settings']} Админ-панель")]], resize_keyboard=True)
    return get_user_keyboard()

def get_payment_confirmation_keyboard(admin_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{EMOJI['success']} Оплатил", callback_data=f"paid_{admin_id}")],
        [InlineKeyboardButton(text=f"{EMOJI['chat']} Связаться с админом", callback_data=f"contact_admin_{admin_id}")]
    ])

def get_admin_payment_confirmation_keyboard(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"{EMOJI['success']} Подтвердить", callback_data=f"confirm_{user_id}"),
            InlineKeyboardButton(text=f"{EMOJI['error']} Отклонить", callback_data=f"reject_{user_id}")
        ],
        [InlineKeyboardButton(text=f"{EMOJI['chat']} Начать чат", callback_data=f"start_chat_{user_id}")]
    ])

def get_message_choice_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{EMOJI['chat']} Ввести своё сообщение", callback_data="enter_custom_msg")],
        [InlineKeyboardButton(text=f"{EMOJI['success']} Использовать сообщение по умолчанию", callback_data="use_default_msg")]
    ])

def get_user_selection_keyboard(users: list, page: int = 0, per_page: int = 8) -> InlineKeyboardMarkup:
    total_users = len(users)
    total_pages = max(1, (total_users + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    
    start_idx = page * per_page
    end_idx = start_idx + per_page
    page_users = users[start_idx:end_idx]
    
    buttons = []
    for item in page_users:
        user_id = item[0]
        if len(item) >= 2 and isinstance(item[1], str) and not item[1].isdigit():
            name_label = item[1]
            button_text = f"{EMOJI['user']} {name_label}"
        elif len(item) >= 3:
            day = item[1]
            time = item[2]
            button_text = f"{EMOJI['user']} ID: {user_id} ({day} число, {time})"
        else:
            button_text = f"{EMOJI['user']} ID: {user_id}"
            
        if len(button_text) > 55:
            button_text = button_text[:52] + "..."
            
        buttons.append([InlineKeyboardButton(text=button_text, callback_data=f"select_user_{user_id}")])
    
    if total_pages > 1:
        nav_row = []
        if page > 0:
            nav_row.append(InlineKeyboardButton(text="◀️ Назад", callback_data=f"users_page_{page - 1}"))
        nav_row.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="users_page_noop"))
        if page < total_pages - 1:
            nav_row.append(InlineKeyboardButton(text="Вперед ▶️", callback_data=f"users_page_{page + 1}"))
        buttons.append(nav_row)
        
    buttons.append([InlineKeyboardButton(text=f"{EMOJI['cancel']} Закрыть", callback_data="cancel_selection")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_back_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=f"{EMOJI['back']} Назад")]], resize_keyboard=True)

def get_cancel_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=f"{EMOJI['cancel']} Отмена")]], resize_keyboard=True)

def get_settings_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{EMOJI['user']} Изменить псевдоним", callback_data="change_alias")],
        [InlineKeyboardButton(text=f"{EMOJI['chat']} Изменить сообщение", callback_data="change_default_message")],
        [InlineKeyboardButton(text=f"{EMOJI['bell']} Настройки уведомлений", callback_data="notification_settings")],
        [InlineKeyboardButton(text=f"{EMOJI['back']} Назад", callback_data="back_to_admin")]
    ])

def get_notification_settings_keyboard(current_status: bool) -> InlineKeyboardMarkup:
    status_text = "Выключить" if current_status else "Включить"
    status_emoji = EMOJI['error'] if current_status else EMOJI['success']
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{status_emoji} {status_text} уведомления", callback_data="toggle_notifications")],
        [InlineKeyboardButton(text=f"{EMOJI['back']} Назад", callback_data="back_to_settings")]
    ])

def get_chat_actions_keyboard(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{EMOJI['info']} Информация", callback_data=f"chat_info_{user_id}"),
         InlineKeyboardButton(text=f"{EMOJI['stats']} Статистика", callback_data=f"chat_stats_{user_id}")],
        [InlineKeyboardButton(text=f"{EMOJI['calendar']} История платежей", callback_data=f"payment_history_{user_id}")],
        [InlineKeyboardButton(text=f"{EMOJI['bell']} Отправить напоминание", callback_data=f"send_reminder_now_{user_id}")]
    ])

def get_payment_history_keyboard(user_id: int, page: int = 0, total_pages: int = 1) -> InlineKeyboardMarkup:
    buttons = []
    nav_buttons = []
    if page > 0: nav_buttons.append(InlineKeyboardButton(text="◀️ Назад", callback_data=f"history_page_{user_id}_{page-1}"))
    nav_buttons.append(InlineKeyboardButton(text=f"{page+1}/{total_pages}", callback_data="history_current_page"))
    if page < total_pages - 1: nav_buttons.append(InlineKeyboardButton(text="Вперед ▶️", callback_data=f"history_page_{user_id}_{page+1}"))
    if nav_buttons: buttons.append(nav_buttons)
    buttons.append([InlineKeyboardButton(text=f"{EMOJI['back']} Закрыть", callback_data="close_history")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_quick_actions_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text=f"{EMOJI['bell']} Напомнить всем"), KeyboardButton(text=f"{EMOJI['stats']} Быстрая статистика")],
        [KeyboardButton(text=f"{EMOJI['search']} Проверить оплаты"), KeyboardButton(text=f"{EMOJI['back']} Главное меню")]
    ], resize_keyboard=True)

def get_user_actions_keyboard(user_id: int, is_admin: bool = False) -> InlineKeyboardMarkup:
    buttons = []
    if is_admin:
        buttons.append([InlineKeyboardButton(text=f"{EMOJI['success']} Отметить оплату", callback_data=f"mark_paid_{user_id}")])
    buttons.extend([
        [InlineKeyboardButton(text=f"{EMOJI['chat']} Начать чат", callback_data=f"start_chat_{user_id}")],
        [InlineKeyboardButton(text=f"{EMOJI['stats']} Статистика платежей", callback_data=f"user_payment_stats_{user_id}")],
        [InlineKeyboardButton(text=f"{EMOJI['settings']} Изменить настройки", callback_data=f"edit_user_settings_{user_id}")]
    ])
    if is_admin:
        buttons.append([InlineKeyboardButton(text=f"{EMOJI['calendar']} Задать оплату наперед", callback_data=f"advance_payment_{user_id}")])
        buttons.append([InlineKeyboardButton(text=f"{EMOJI['bell']} Отправить напоминание", callback_data=f"send_reminder_now_{user_id}")])
        buttons.append([InlineKeyboardButton(text=f"{EMOJI['remove']} Удалить пользователя", callback_data=f"delete_user_{user_id}")])
        buttons.append([InlineKeyboardButton(text=f"{EMOJI['back']} К списку пользователей", callback_data="back_to_users_list")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_edit_user_settings_keyboard(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Изменить имя (заметку)", callback_data=f"edit_custom_name_{user_id}")],
        [InlineKeyboardButton(text=f"{EMOJI['calendar']} Изменить день оплаты", callback_data=f"edit_day_{user_id}")],
        [InlineKeyboardButton(text=f"{EMOJI['clock']} Изменить время напоминания", callback_data=f"edit_time_{user_id}")],
        [InlineKeyboardButton(text=f"{EMOJI['chat']} Изменить текст сообщения", callback_data=f"edit_msg_{user_id}")],
        [InlineKeyboardButton(text=f"{EMOJI['back']} Назад к пользователю", callback_data=f"select_user_{user_id}")]
    ])

def get_mark_paid_confirm_keyboard(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"{EMOJI['success']} Да, оплачено", callback_data=f"mark_paid_confirm_{user_id}"),
            InlineKeyboardButton(text=f"{EMOJI['cancel']} Отмена", callback_data=f"select_user_{user_id}")
        ]
    ])

def get_delete_user_confirm_keyboard(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"{EMOJI['remove']} Да, удалить", callback_data=f"confirm_delete_user_{user_id}"),
            InlineKeyboardButton(text=f"{EMOJI['cancel']} Отмена", callback_data=f"select_user_{user_id}")
        ]
    ])

def get_user_stats_back_keyboard(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{EMOJI['back']} Назад к пользователю", callback_data=f"select_user_{user_id}")]
    ])

def get_confirmation_keyboard(action: str, data: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"{EMOJI['success']} Да, подтверждаю", callback_data=f"confirm_{action}_{data}"),
            InlineKeyboardButton(text=f"{EMOJI['cancel']} Отмена", callback_data=f"cancel_{action}")
        ]
    ])
