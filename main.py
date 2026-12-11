import asyncio
import sqlite3
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
import logging
import html
import logging.handlers
import os
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import Message, CallbackQuery, BotCommand, InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from keyboards import (
    get_user_keyboard, 
    get_admin_keyboard, 
    get_mixed_keyboard,
    get_payment_confirmation_keyboard,
    get_admin_payment_confirmation_keyboard,
    get_cancel_keyboard,
    get_back_keyboard,
    get_user_selection_keyboard,
    get_user_actions_keyboard,
    get_edit_user_settings_keyboard,
    get_delete_user_confirm_keyboard,
    get_user_stats_back_keyboard,
    get_mark_paid_confirm_keyboard
)

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS_STR = os.getenv("ADMIN_IDS", "")
ADMINS = [int(admin_id.strip()) for admin_id in ADMIN_IDS_STR.split(",") if admin_id.strip()]
PAYMENT_TIMEOUT_DAYS = int(os.getenv("PAYMENT_TIMEOUT_DAYS", "1"))
DB_PATH = "payment_bot.db"

EMOJI = {
    'success': '✅', 'error': '❌', 'warning': '⚠️', 'info': '💡', 'money': '💰',
    'clock': '⏰', 'calendar': '📅', 'user': '👤', 'admin': '👨‍💼', 'chat': '💬',
    'stats': '📊', 'settings': '⚙️', 'back': '🔙', 'cancel': '❌', 'add': '➕',
    'remove': '➖', 'list': '📋', 'search': '🔍', 'alert': '🚨', 'bell': '🔔',
    'check': '✔️', 'loading': '⏳', 'rocket': '🚀', 'broadcast': '📢'
}

MONTHS_RU = [
    "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
]

class AdminStates(StatesGroup):
    waiting_user_id = State()
    waiting_day = State()
    waiting_time = State()
    waiting_message = State()
    waiting_unlink_user = State()
    waiting_confirm_payment = State()
    waiting_alias = State()
    waiting_default_message = State()
    chatting_with_user = State()
    waiting_advance_date = State()
    waiting_edit_day = State()
    waiting_edit_time = State()
    waiting_edit_message = State()
    waiting_edit_custom_name = State()

class UserStates(StatesGroup):
    chatting_with_admin = State()
    admin_mode = State()
    user_mode = State()

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())
scheduler = AsyncIOScheduler()

def escape_html(text: str) -> str:
    return html.escape(str(text))

def format_user_info(user_id: int, user_name: str = None, username: str = None, custom_name: str = None) -> str:
    if custom_name:
        if user_name and user_name != "Недоступен":
            info = f'{EMOJI["user"]} <b>{escape_html(custom_name)}</b> (<a href="tg://user?id={user_id}">{escape_html(user_name)}</a>) '
        else:
            info = f'{EMOJI["user"]} <a href="tg://user?id={user_id}"><b>{escape_html(custom_name)}</b></a> '
    elif user_name:
        info = f'{EMOJI["user"]} <a href="tg://user?id={user_id}"><b>{escape_html(user_name)}</b></a> '
    else:
        info = f'{EMOJI["user"]} <a href="tg://user?id={user_id}"><b>Пользователь</b></a> '
    if username: info += f"(@{escape_html(username)}) "
    info += f"\n🆔 ID: <code>{user_id}</code>"
    return info

def format_date(date: datetime) -> str:
    return date.strftime('%d.%m.%Y %H:%M')

def format_payment_info(day: int, time: str, message: str) -> str:
    return (
        f"{EMOJI['calendar']} <b>День:</b> {day} число\n"
        f"{EMOJI['clock']} <b>Время:</b> {time}\n"
        f"{EMOJI['chat']} <b>Сообщение:</b> <i>{escape_html(message[:100])}"
        f"{'...' if len(message) > 100 else ''}</i>"
    )

def format_divider() -> str:
    return f"{'━' * 20}\n\n"

def parse_db_datetime(raw: str) -> datetime:
    cleaned = str(raw).strip()
    if cleaned.endswith('Z'):
        cleaned = cleaned[:-1] + '+00:00'
    dt = datetime.fromisoformat(cleaned)
    return dt.replace(tzinfo=None) if dt.tzinfo else dt

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute('''CREATE TABLE IF NOT EXISTS admin_settings (admin_id INTEGER PRIMARY KEY, alias TEXT NOT NULL DEFAULT 'Администратор', default_message TEXT NOT NULL DEFAULT 'Время оплаты! Пожалуйста, оплатите услуги.', show_notifications BOOLEAN DEFAULT TRUE, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS user_admin_links (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, admin_id INTEGER NOT NULL, payment_day INTEGER NOT NULL, payment_time TEXT NOT NULL, payment_message TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, admin_id))''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS payments (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, admin_id INTEGER NOT NULL, payment_date DATE NOT NULL, confirmed BOOLEAN DEFAULT FALSE, amount REAL DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS pending_payments (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, admin_id INTEGER NOT NULL, message_id INTEGER NOT NULL, due_date TIMESTAMP NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS active_chats (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, admin_id INTEGER NOT NULL, started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, admin_id))''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS message_history (id INTEGER PRIMARY KEY AUTOINCREMENT, from_user_id INTEGER NOT NULL, to_user_id INTEGER NOT NULL, message_type TEXT NOT NULL, message_content TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    conn.commit()
    for alter_sql in (
        "ALTER TABLE user_admin_links ADD COLUMN paid_until DATE",
        "ALTER TABLE user_admin_links ADD COLUMN custom_name TEXT",
        "ALTER TABLE pending_payments ADD COLUMN admin_notified BOOLEAN DEFAULT FALSE",
        "ALTER TABLE pending_payments ADD COLUMN notified_at TIMESTAMP",
    ):
        try:
            cursor.execute(alter_sql)
            conn.commit()
        except sqlite3.OperationalError:
            pass
    conn.close()

def get_db_connection():
    return sqlite3.connect(DB_PATH)

def is_admin(user_id: int) -> bool:
    return user_id in ADMINS

def get_admin_for_user(user_id: int) -> Optional[int]:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT admin_id FROM user_admin_links WHERE user_id = ?', (user_id,))
    result = cursor.fetchone()
    conn.close()
    return result[0] if result else None

def get_users_for_admin(admin_id: int) -> List[tuple]:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT user_id, payment_day, payment_time, payment_message FROM user_admin_links WHERE admin_id = ? ORDER BY payment_day, payment_time', (admin_id,))
    result = cursor.fetchall()
    conn.close()
    return result

def add_user_to_admin(user_id: int, admin_id: int, day: int, time: str, message: str):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('INSERT OR REPLACE INTO user_admin_links (user_id, admin_id, payment_day, payment_time, payment_message) VALUES (?, ?, ?, ?, ?)', (user_id, admin_id, day, time, message))
    conn.commit()
    conn.close()

def remove_user_from_admin(user_id: int, admin_id: int):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM user_admin_links WHERE user_id = ? AND admin_id = ?', (user_id, admin_id))
    cursor.execute('DELETE FROM pending_payments WHERE user_id = ? AND admin_id = ?', (user_id, admin_id))
    cursor.execute('DELETE FROM active_chats WHERE user_id = ? AND admin_id = ?', (user_id, admin_id))
    conn.commit()
    conn.close()
    try:
        scheduler.remove_job(f"payment_{user_id}_{admin_id}")
    except:
        pass

def get_unpaid_user_ids(admin_id: int, now: Optional[datetime] = None) -> List[int]:
    now = now or datetime.now()
    today_str = now.date().isoformat()
    month_start_str = now.date().replace(day=1).isoformat()
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        '''
        SELECT DISTINCT u.user_id
        FROM user_admin_links u
        WHERE u.admin_id = ?
          AND NOT EXISTS (
              SELECT 1 FROM payments p
              WHERE p.user_id = u.user_id
                AND p.admin_id = u.admin_id
                AND p.confirmed = TRUE
                AND SUBSTR(p.payment_date, 1, 10) >= ?
          )
          AND (u.paid_until IS NULL OR u.paid_until = '' OR SUBSTR(u.paid_until, 1, 10) <= ?)
        ORDER BY u.user_id
        ''',
        (admin_id, month_start_str, today_str),
    )
    rows = [row[0] for row in cursor.fetchall()]
    conn.close()
    return rows

def get_overdue_pending_payments(admin_id: int, now: Optional[datetime] = None) -> List[Tuple[int, str]]:
    now = now or datetime.now()
    today_str = now.date().isoformat()
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        '''
        SELECT pp.user_id, pp.due_date, u.paid_until
        FROM pending_payments pp
        JOIN user_admin_links u ON pp.user_id = u.user_id AND pp.admin_id = u.admin_id
        WHERE pp.admin_id = ?
        ORDER BY pp.due_date, pp.id
        ''',
        (admin_id,),
    )
    rows = cursor.fetchall()
    conn.close()

    seen = set()
    overdue: List[Tuple[int, str]] = []
    for uid, due_date, paid_until in rows:
        if paid_until and str(paid_until)[:10] > today_str:
            continue
        try:
            due_dt = parse_db_datetime(due_date)
        except ValueError:
            continue
        if due_dt > now or uid in seen:
            continue
        seen.add(uid)
        overdue.append((uid, due_date))
    return overdue

def get_payment_stats(admin_id: int, now: Optional[datetime] = None) -> Dict:
    now = now or datetime.now()
    today_str = now.date().isoformat()
    month_start_str = now.date().replace(day=1).isoformat()
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT COUNT(*) FROM payments WHERE admin_id = ? AND confirmed = TRUE', (admin_id,))
    confirmed_payments = cursor.fetchone()[0]
    cursor.execute('SELECT COUNT(*) FROM payments WHERE admin_id = ? AND confirmed = FALSE', (admin_id,))
    pending_payments = cursor.fetchone()[0]
    cursor.execute('SELECT COUNT(*) FROM user_admin_links WHERE admin_id = ?', (admin_id,))
    total_users = cursor.fetchone()[0]
    cursor.execute('SELECT COUNT(*) FROM payments WHERE admin_id = ? AND confirmed = TRUE AND SUBSTR(payment_date, 1, 10) >= ?', (admin_id, month_start_str))
    month_payments = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM user_admin_links WHERE admin_id = ? AND paid_until IS NOT NULL AND paid_until != '' AND SUBSTR(paid_until, 1, 10) > ?", (admin_id, today_str))
    paid_ahead = cursor.fetchone()[0]
    cursor.execute(
        '''
        SELECT COUNT(*) FROM user_admin_links u
        WHERE u.admin_id = ?
          AND (
              EXISTS (
                  SELECT 1 FROM payments p
                  WHERE p.user_id = u.user_id AND p.admin_id = u.admin_id
                    AND p.confirmed = TRUE AND SUBSTR(p.payment_date, 1, 10) >= ?
              )
              OR (u.paid_until IS NOT NULL AND u.paid_until != '' AND SUBSTR(u.paid_until, 1, 10) > ?)
          )
        ''',
        (admin_id, month_start_str, today_str),
    )
    covered_this_month = cursor.fetchone()[0]
    cursor.execute('SELECT SUM(amount) FROM payments WHERE admin_id = ? AND confirmed = TRUE AND SUBSTR(payment_date, 1, 10) >= ?', (admin_id, month_start_str))
    month_amount = cursor.fetchone()[0] or 0
    conn.close()
    overdue_payments = len(get_overdue_pending_payments(admin_id, now))
    return {
        'confirmed': confirmed_payments,
        'pending': pending_payments,
        'total_users': total_users,
        'month_payments': month_payments,
        'paid_ahead': paid_ahead,
        'covered_this_month': covered_this_month,
        'overdue': overdue_payments,
        'month_amount': month_amount,
    }

def get_user_custom_name(user_id: int, admin_id: int) -> Optional[str]:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT custom_name FROM user_admin_links WHERE user_id = ? AND admin_id = ?', (user_id, admin_id))
    row = cursor.fetchone()
    conn.close()
    if row and row[0]:
        val = str(row[0]).strip()
        return val or None
    return None

def set_user_custom_name(user_id: int, admin_id: int, custom_name: Optional[str]) -> bool:
    cleaned = custom_name.strip() if custom_name and custom_name.strip() else None
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('UPDATE user_admin_links SET custom_name = ? WHERE user_id = ? AND admin_id = ?', (cleaned, user_id, admin_id))
    changed = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return changed

def _confirm_latest_unconfirmed_payment(cursor, user_id: int, admin_id: int, now: datetime) -> bool:
    """Confirm latest unconfirmed payment; refresh payment_date to today if it came from a prior month."""
    today_str = now.date().isoformat()
    month_start_str = now.date().replace(day=1).isoformat()
    cursor.execute(
        'SELECT id, payment_date FROM payments WHERE user_id = ? AND admin_id = ? AND confirmed = FALSE ORDER BY id DESC LIMIT 1',
        (user_id, admin_id),
    )
    row = cursor.fetchone()
    if not row:
        return False

    latest_id, latest_date = row[0], row[1]
    if not latest_date or str(latest_date)[:10] < month_start_str:
        cursor.execute('UPDATE payments SET confirmed = TRUE, payment_date = ? WHERE id = ?', (today_str, latest_id))
    else:
        cursor.execute('UPDATE payments SET confirmed = TRUE WHERE id = ?', (latest_id,))

    cursor.execute(
        'DELETE FROM payments WHERE user_id = ? AND admin_id = ? AND confirmed = FALSE AND id != ?',
        (user_id, admin_id, latest_id),
    )
    return True

def mark_user_paid_by_admin(user_id: int, admin_id: int, now: Optional[datetime] = None) -> str:
    now = now or datetime.now()
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT 1 FROM user_admin_links WHERE user_id = ? AND admin_id = ?', (user_id, admin_id))
    if not cursor.fetchone():
        conn.close()
        return "not_linked"

    if _confirm_latest_unconfirmed_payment(cursor, user_id, admin_id, now):
        result = "confirmed_existing"
    else:
        cursor.execute(
            'INSERT INTO payments (user_id, admin_id, payment_date, confirmed) VALUES (?, ?, ?, TRUE)',
            (user_id, admin_id, now.date().isoformat()),
        )
        result = "created_new"

    cursor.execute('DELETE FROM pending_payments WHERE user_id = ? AND admin_id = ?', (user_id, admin_id))
    conn.commit()
    conn.close()
    return result

def get_user_payment_status_text(user_id: int, admin_id: int, paid_until: Optional[str], now: Optional[datetime] = None) -> str:
    now = now or datetime.now()
    today_str = now.date().isoformat()
    month_start_str = now.date().replace(day=1).isoformat()
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT 1 FROM payments WHERE user_id = ? AND admin_id = ? AND confirmed = FALSE LIMIT 1', (user_id, admin_id))
    has_unconfirmed = cursor.fetchone() is not None
    cursor.execute(
        'SELECT 1 FROM payments WHERE user_id = ? AND admin_id = ? AND confirmed = TRUE AND SUBSTR(payment_date, 1, 10) >= ? LIMIT 1',
        (user_id, admin_id, month_start_str),
    )
    paid_this_month = cursor.fetchone() is not None
    conn.close()

    if has_unconfirmed:
        return f"{EMOJI['loading']} Ожидает подтверждения"
    overdue_users = {uid for uid, _ in get_overdue_pending_payments(admin_id, now)}
    if user_id in overdue_users:
        return f"{EMOJI['alert']} Просрочен платёж"
    if paid_until and str(paid_until)[:10] > today_str:
        try:
            pd = datetime.strptime(str(paid_until)[:10], "%Y-%m-%d").strftime("%d.%m.%Y")
        except ValueError:
            pd = str(paid_until)
        return f"{EMOJI['money']} Оплачено наперёд до {pd}"
    if paid_this_month:
        return f"{EMOJI['success']} Оплачено в этом месяце"
    return f"{EMOJI['error']} Не оплачено в этом месяце"

def get_admin_settings(admin_id: int) -> tuple:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT alias, default_message, show_notifications FROM admin_settings WHERE admin_id = ?', (admin_id,))
    result = cursor.fetchone()
    conn.close()
    if result:
        return result
    else:
        create_admin_settings(admin_id)
        return ('Администратор', 'Время оплаты! Пожалуйста, оплатите услуги.', True)

def create_admin_settings(admin_id: int):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''INSERT OR IGNORE INTO admin_settings (admin_id, alias, default_message, show_notifications) VALUES (?, ?, ?, ?)''', (admin_id, 'Администратор', 'Время оплаты! Пожалуйста, оплатите услуги.', True))
    conn.commit()
    conn.close()

def update_admin_alias(admin_id: int, alias: str):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('UPDATE admin_settings SET alias = ? WHERE admin_id = ?', (alias, admin_id))
    if cursor.rowcount == 0:
        cursor.execute('INSERT INTO admin_settings (admin_id, alias) VALUES (?, ?)', (admin_id, alias))
    conn.commit()
    conn.close()

def update_admin_default_message(admin_id: int, message: str):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('UPDATE admin_settings SET default_message = ? WHERE admin_id = ?', (message, admin_id))
    if cursor.rowcount == 0:
        cursor.execute('INSERT INTO admin_settings (admin_id, default_message) VALUES (?, ?)', (admin_id, message))
    conn.commit()
    conn.close()

def start_chat_session(user_id: int, admin_id: int):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('INSERT OR REPLACE INTO active_chats (user_id, admin_id) VALUES (?, ?)', (user_id, admin_id))
    conn.commit()
    conn.close()

def end_chat_session(user_id: int, admin_id: int):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM active_chats WHERE user_id = ? AND admin_id = ?', (user_id, admin_id))
    conn.commit()
    conn.close()

def get_active_chats_for_admin(admin_id: int) -> List[int]:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT user_id FROM active_chats WHERE admin_id = ?', (admin_id,))
    result = [row[0] for row in cursor.fetchall()]
    conn.close()
    return result

def is_chat_active(user_id: int, admin_id: int) -> bool:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT COUNT(*) FROM active_chats WHERE user_id = ? AND admin_id = ?', (user_id, admin_id))
    result = cursor.fetchone()[0] > 0
    conn.close()
    return result

def add_message_to_history(from_user_id: int, to_user_id: int, message_type: str, content: str = None):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('INSERT INTO message_history (from_user_id, to_user_id, message_type, message_content) VALUES (?, ?, ?, ?)', (from_user_id, to_user_id, message_type, content))
    conn.commit()
    conn.close()

@dp.message(Command("start"))
async def start_handler(message: Message, state: FSMContext):
    user_id = message.from_user.id
    user_name = message.from_user.full_name or "Пользователь"
    username = message.from_user.username
    await state.clear()
    await bot.send_chat_action(user_id, "typing")
    
    if is_admin(user_id):
        await state.set_state(UserStates.user_mode)
        keyboard = get_mixed_keyboard(True)
        text = (f"{EMOJI['rocket']} <b>Добро пожаловать в систему управления платежами!</b>\n\n"
                f"{format_user_info(user_id, user_name, username)}\n\n"
                f"{EMOJI['admin']} <b>Статус:</b> Администратор\n\n"
                f"{EMOJI['info']} Используйте кнопки меню для управления системой.")
        await message.answer(text, reply_markup=keyboard, parse_mode='HTML')
    else:
        admin_id = get_admin_for_user(user_id)
        keyboard = get_user_keyboard()
        if admin_id:
            admin_alias, _, _ = get_admin_settings(admin_id)
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute('SELECT payment_day, payment_time FROM user_admin_links WHERE user_id = ? AND admin_id = ?', (user_id, admin_id))
            payment_info = cursor.fetchone()
            conn.close()
            text = (f"{EMOJI['rocket']} <b>Добро пожаловать в систему управления платежами!</b>\n\n"
                    f"{format_user_info(user_id, user_name, username)}\n\n"
                    f"{EMOJI['success']} <b>Статус:</b> Активный пользователь\n"
                    f"{EMOJI['admin']} <b>Ваш администратор:</b> {escape_html(admin_alias)}\n")
            if payment_info:
                day, time = payment_info
                text += (f"\n{EMOJI['bell']} <b>Напоминания об оплате:</b>\n"
                         f"• Каждое <b>{day} число</b> месяца\n"
                         f"• В <b>{time}</b> по вашему времени\n")
            await message.answer(text, reply_markup=keyboard, parse_mode='HTML')
        else:
            text = (f"{EMOJI['rocket']} <b>Добро пожаловать в систему управления платежами!</b>\n\n"
                    f"{format_user_info(user_id, user_name, username)}\n\n"
                    f"{EMOJI['info']} <b>Статус:</b> Ожидание подключения\n\n"
                    f"{EMOJI['loading']} Администраторы уведомлены о вашем запросе.\n"
                    f"Как только один из них добавит вас в систему, вы получите уведомление.\n\n")
            await message.answer(text, reply_markup=keyboard, parse_mode='HTML')
            admin_keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"{EMOJI['add']} Добавить пользователя", callback_data=f"add_new_user_{user_id}")]])
            admin_text = (f"{EMOJI['bell']} <b>Новый пользователь в системе!</b>\n{format_divider()}{format_user_info(user_id, user_name, username)}\n\n{EMOJI['info']} Нажмите кнопку ниже, чтобы добавить пользователя к себе.")
            for a_id in ADMINS:
                try:
                    _, _, show_notifications = get_admin_settings(a_id)
                    if show_notifications:
                        await bot.send_message(a_id, admin_text, reply_markup=admin_keyboard, parse_mode='HTML')
                except Exception as e:
                    logging.error(f"Ошибка отправки уведомления админу {a_id}: {e}")

@dp.message(lambda message: message.text and message.text.startswith('/chat_') and is_admin(message.from_user.id))
async def quick_chat_command(message: Message, state: FSMContext):
    try:
        user_id = int(message.text.split('_')[1])
        if not is_chat_active(user_id, message.from_user.id):
            await message.answer(f"{EMOJI['error']} Чат с этим пользователем не активен.")
            return
        await state.set_state(AdminStates.chatting_with_user)
        await state.update_data(chat_user_id=user_id)
        try:
            user_info = await bot.get_chat(user_id)
            user_name = user_info.full_name or "Без имени"
            username = user_info.username
        except:
            user_name = "Недоступен"
            username = None
        custom_name = get_user_custom_name(user_id, message.from_user.id)
        keyboard = get_back_keyboard()
        text = (f"{EMOJI['chat']} <b>Чат с пользователем</b>\n\n{format_user_info(user_id, user_name, username, custom_name=custom_name)}\n\n{EMOJI['info']} Отправляйте сообщения, и они будут мгновенно переданы пользователю.\nИспользуйте кнопку '{EMOJI['back']} Назад' для завершения чата.")
        await message.answer(text, reply_markup=keyboard, parse_mode='HTML')
        admin_alias, _, _ = get_admin_settings(message.from_user.id)
        await bot.send_message(user_id, f"{EMOJI['admin']} <b>{escape_html(admin_alias)}</b> присоединился к чату", parse_mode='HTML')
    except:
        await message.answer(f"{EMOJI['error']} Неверный формат команды.")

@dp.message(F.text == f"{EMOJI['settings']} Админ-панель")
async def admin_panel_button(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return await message.answer(f"{EMOJI['error']} У вас нет прав администратора.")
    await bot.send_chat_action(message.chat.id, "typing")
    await state.set_state(UserStates.admin_mode)
    stats = get_payment_stats(message.from_user.id)
    text = (f"{EMOJI['settings']} <b>Панель администратора</b>\n{format_divider()}{EMOJI['stats']} <b>Краткая статистика:</b>\n• Пользователей: <b>{stats['total_users']}</b>\n• Платежей за месяц: <b>{stats['month_payments']}</b>\n• Ожидают подтверждения: <b>{stats['pending']}</b>\n")
    if stats['overdue'] > 0: text += f"{format_divider()}• {EMOJI['alert']} Просроченных: <b>{stats['overdue']}</b>\n"
    text += f"{format_divider()}\nИспользуйте кнопки ниже для управления системой:"
    await message.answer(text, reply_markup=get_admin_keyboard(), parse_mode='HTML')

@dp.message(F.text == f"{EMOJI['stats']} Мой статус")
async def status_button(message: Message):
    user_id = message.from_user.id
    admin_id = get_admin_for_user(user_id)
    await bot.send_chat_action(message.chat.id, "typing")
    if is_admin(user_id):
        stats = get_payment_stats(user_id)
        alias, default_message, show_notifications = get_admin_settings(user_id)
        text = f"{EMOJI['admin']} <b>Ваш статус: Администратор</b>\n{format_divider()}{EMOJI['user']} <b>Профиль:</b>\n• Псевдоним: <b>{escape_html(alias)}</b>\n• Уведомления: <b>{'Включены' if show_notifications else 'Выключены'}</b>\n\n{EMOJI['stats']} <b>Статистика:</b>\n• Пользователей: <b>{stats['total_users']}</b>\n• Всего платежей: <b>{stats['confirmed']}</b>\n• За текущий месяц: <b>{stats['month_payments']}</b>\n"
        if stats['paid_ahead'] > 0: text += f"• Оплачено наперед: <b>{stats['paid_ahead']}</b>\n"
        if stats['month_amount'] > 0: text += f"• Сумма за месяц: <b>{stats['month_amount']:.2f} ₽</b>\n"
        if stats['pending'] > 0: text += f"{format_divider()}\n{EMOJI['loading']} Ожидают подтверждения: <b>{stats['pending']}</b>\n"
        if stats['overdue'] > 0: text += f"{format_divider()}{EMOJI['alert']} Просроченных: <b>{stats['overdue']}</b>\n"
        if stats['confirmed'] + stats['pending'] > 0: text += f"{format_divider()}{EMOJI['success']} Успешность платежей: <b>{(stats['confirmed'] / (stats['confirmed'] + stats['pending']) * 100):.1f}%</b>"
    else:
        if admin_id:
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute('SELECT payment_day, payment_time, payment_message FROM user_admin_links WHERE user_id = ? AND admin_id = ?', (user_id, admin_id))
            result = cursor.fetchone()
            cursor.execute('SELECT COUNT(*) FROM payments WHERE user_id = ? AND admin_id = ? AND confirmed = TRUE', (user_id, admin_id))
            confirmed_count = cursor.fetchone()[0]
            cursor.execute('SELECT COUNT(*) FROM payments WHERE user_id = ? AND admin_id = ? AND confirmed = FALSE', (user_id, admin_id))
            pending_count = cursor.fetchone()[0]
            cursor.execute('SELECT payment_date FROM payments WHERE user_id = ? AND admin_id = ? AND confirmed = TRUE ORDER BY payment_date DESC LIMIT 1', (user_id, admin_id))
            last_payment = cursor.fetchone()
            cursor.execute('SELECT paid_until FROM user_admin_links WHERE user_id=? AND admin_id=?', (user_id, admin_id))
            paid_until = cursor.fetchone()
            conn.close()
            admin_alias, _, _ = get_admin_settings(admin_id)
            if result:
                day, time, msg = result
                text = f"{EMOJI['user']} <b>Ваш статус</b>\n{format_divider()}{EMOJI['success']} <b>Активный пользователь</b>\n{EMOJI['admin']} Администратор: <b>{escape_html(admin_alias)}</b>\n\n{EMOJI['bell']} <b>График напоминаний:</b>\n• День: <b>{day} число</b> каждого месяца\n• Время: <b>{time}</b> (+5 МСК)\n\n"
                if paid_until and paid_until[0]:
                    paid_dt = datetime.strptime(paid_until[0], '%Y-%m-%d').strftime('%d.%m.%Y')
                    text += f"{EMOJI['money']} <b>Оплачено наперед до:</b> {paid_dt}\n\n"
                text += f"{EMOJI['money']} <b>История платежей:</b>\n• Подтверждено: <b>{confirmed_count}</b>\n"
                if pending_count > 0: text += f"• Ожидают: <b>{pending_count}</b>\n"
                if last_payment:
                    days_ago = (datetime.now() - datetime.strptime(last_payment[0], '%Y-%m-%d')).days
                    text += f"{format_divider()}{EMOJI['calendar']} Последний платеж: <b>{days_ago} дн. назад</b>\n\n"
                next_reminder = calculate_next_reminder(day, time)
                if next_reminder: text += f"{format_divider()}{EMOJI['rocket']} <b>Первое напоминание:</b> {format_date(next_reminder)}\n\n"
                text += f"{format_divider()}{EMOJI['info']} Используйте /start для просмотра вашего статуса."
            else: text = f"{EMOJI['error']} Ошибка получения данных"
        else: text = f"{EMOJI['user']} <b>Ваш статус</b>\n{format_divider()}{EMOJI['warning']} <b>Не привязан к администратору</b>\n\nПередайте ваш ID администратору:\n<code>{user_id}</code>"
    await message.answer(text, parse_mode='HTML')

def calculate_next_reminder(day: int, time_str: str) -> Optional[datetime]:
    try:
        now = datetime.now()
        hour, minute = map(int, time_str.split(':'))
        try: next_date = now.replace(day=day, hour=hour, minute=minute, second=0, microsecond=0)
        except ValueError:
            import calendar
            last_day = calendar.monthrange(now.year, now.month)[1]
            next_date = now.replace(day=min(day, last_day), hour=hour, minute=minute, second=0, microsecond=0)
        if next_date <= now:
            if now.month == 12: next_date = next_date.replace(year=now.year + 1, month=1)
            else: next_date = next_date.replace(month=now.month + 1)
            try: next_date = next_date.replace(day=day)
            except ValueError:
                import calendar
                last_day = calendar.monthrange(next_date.year, next_date.month)[1]
                next_date = next_date.replace(day=min(day, last_day))
        return next_date
    except: return None

@dp.message(F.text == f"{EMOJI['chat']} Связь с админом")
async def chat_button(message: Message, state: FSMContext):
    user_id = message.from_user.id
    if is_admin(user_id): return await message.answer(f"{EMOJI['admin']} Вы администратор! Пользователи могут связаться с вами через эту функцию.")
    admin_id = get_admin_for_user(user_id)
    if not admin_id: return await message.answer(f"{EMOJI['error']} Вы не привязаны к администратору.\n\nПередайте ваш ID администратору:\n<code>{user_id}</code>", parse_mode='HTML')
    start_chat_session(user_id, admin_id)
    await state.set_state(UserStates.chatting_with_admin)
    await state.update_data(admin_id=admin_id)
    admin_alias, _, _ = get_admin_settings(admin_id)
    await message.answer(f"{EMOJI['chat']} <b>Чат с {escape_html(admin_alias)}</b>\n{format_divider()}{EMOJI['success']} Соединение установлено!\n\nОтправляйте текст, фото, видео или документы.\nАдминистратор получит их мгновенно.\n\nИспользуйте кнопку '{EMOJI['back']} Назад' для завершения.", reply_markup=get_back_keyboard(), parse_mode='HTML')
    try:
        u = await bot.get_chat(user_id)
        u_name, u_uname = u.full_name, u.username
    except:
        u_name, u_uname = None, None
    custom_name = get_user_custom_name(user_id, admin_id)
    try:
        await bot.send_message(admin_id, f"{EMOJI['bell']} <b>Новый чат!</b>\n\n{format_user_info(user_id, u_name, u_uname, custom_name=custom_name)}\n\n{EMOJI['chat']} Используйте:\n• Команду /chat_{user_id}\n• Или кнопку '{EMOJI['chat']} Активные чаты'", parse_mode='HTML')
    except: pass

@dp.message(F.text == f"{EMOJI['back']} Назад")
async def back_button(message: Message, state: FSMContext):
    current_state = await state.get_state()
    user_id = message.from_user.id
    if current_state == UserStates.chatting_with_admin.state:
        data = await state.get_data()
        admin_id = data.get('admin_id')
        if admin_id:
            end_chat_session(user_id, admin_id)
            custom_name = get_user_custom_name(user_id, admin_id)
            try:
                u = await bot.get_chat(user_id)
                display = custom_name or u.full_name
            except:
                display = custom_name or f"ID {user_id}"
            try:
                await bot.send_message(admin_id, f"{EMOJI['info']} {escape_html(display)} завершил чат", parse_mode='HTML')
            except: pass
        await state.clear()
        await message.answer(f"{EMOJI['success']} Чат завершен.", reply_markup=get_mixed_keyboard(True) if is_admin(user_id) else get_user_keyboard())
    elif current_state == AdminStates.chatting_with_user.state:
        data = await state.get_data()
        chat_user_id = data.get('chat_user_id')
        if chat_user_id:
            admin_alias, _, _ = get_admin_settings(user_id)
            try: await bot.send_message(chat_user_id, f"{EMOJI['info']} {escape_html(admin_alias)} завершил чат", parse_mode='HTML')
            except: pass
        await state.clear()
        await message.answer(f"{EMOJI['success']} Чат с пользователем завершен.", reply_markup=get_admin_keyboard())
    else: await start_handler(message, state)

@dp.message(F.text == f"{EMOJI['settings']} Настройки админа")
async def admin_settings_button(message: Message):
    if not is_admin(message.from_user.id): return await message.answer(f"{EMOJI['error']} У вас нет прав администратора.")
    alias, default_message, show_notifications = get_admin_settings(message.from_user.id)
    text = (f"{EMOJI['settings']} <b>Настройки администратора</b>\n{format_divider()}{EMOJI['user']} <b>Псевдоним:</b> {escape_html(alias)}\n{EMOJI['bell']} <b>Уведомления:</b> {'Включены' if show_notifications else 'Выключены'}\n\n{EMOJI['chat']} <b>Сообщение по умолчанию:</b>\n<i>{escape_html(default_message)}</i>\n\nВыберите, что хотите изменить:")
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"{EMOJI['user']} Изменить псевдоним", callback_data="change_alias")], [InlineKeyboardButton(text=f"{EMOJI['chat']} Изменить сообщение", callback_data="change_default_message")], [InlineKeyboardButton(text=f"{EMOJI['bell']} {'Выключить' if show_notifications else 'Включить'} уведомления", callback_data="toggle_notifications")]])
    await message.answer(text, reply_markup=keyboard, parse_mode='HTML')

@dp.message(F.text == f"{EMOJI['chat']} Активные чаты")
async def active_chats_button(message: Message):
    if not is_admin(message.from_user.id): return
    admin_id = message.from_user.id
    active_chats = get_active_chats_for_admin(admin_id)
    if not active_chats: return await message.answer(f"{EMOJI['info']} Нет активных чатов с пользователями.")
    text = f"{EMOJI['chat']} <b>Активные чаты:</b>\n{format_divider()}"
    buttons = []
    for i, user_id in enumerate(active_chats, 1):
        custom_name = get_user_custom_name(user_id, admin_id)
        try:
            u = await bot.get_chat(user_id)
            u_name, u_uname = u.full_name, u.username
        except:
            u_name, u_uname = None, None
        text += f"{i}. {format_user_info(user_id, u_name, u_uname, custom_name=custom_name)}\n\n"
        btn_name = custom_name or u_name or f"ID {user_id}"
        buttons.append([InlineKeyboardButton(text=f"{EMOJI['chat']} {btn_name}", callback_data=f"start_chat_{user_id}")])
    await message.answer(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons), parse_mode='HTML')

@dp.message(F.text == f"{EMOJI['add']} Добавить пользователя")
async def add_user_button(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    await state.set_state(AdminStates.waiting_user_id)
    text = f"{EMOJI['add']} <b>Добавление пользователя</b>\n{format_divider()}Введите ID пользователя, которого хотите добавить.\n\n{EMOJI['info']} <b>Подсказка:</b>\nПользователь может узнать свой ID, написав боту /start"
    await message.answer(text, reply_markup=get_cancel_keyboard(), parse_mode='HTML')

async def render_users_list(admin_id: int, page: int = 0) -> Tuple[str, Optional[InlineKeyboardMarkup]]:
    users = get_users_for_admin(admin_id)
    if not users:
        return f"{EMOJI['info']} У вас нет привязанных пользователей.", None
    
    conn = get_db_connection()
    cursor = conn.cursor()
    users_data = []
    text = f"{EMOJI['list']} <b>Ваши пользователи ({len(users)}):</b>\n{format_divider()}"
    
    for i, (user_id, day, time, msg) in enumerate(users, 1):
        try:
            u = await bot.get_chat(user_id)
            name = u.full_name or "Без имени"
            uname = u.username
        except:
            name = "Недоступен"
            uname = None
        cursor.execute("SELECT paid_until, custom_name FROM user_admin_links WHERE user_id=? AND admin_id=?", (user_id, admin_id))
        res = cursor.fetchone()
        paid_until = res[0] if res else None
        custom_name = str(res[1]).strip() if res and res[1] else None
        paid_str = ""
        if paid_until:
            try:
                pd = datetime.strptime(paid_until, "%Y-%m-%d").strftime("%d.%m.%Y")
                paid_str = f"\n   {EMOJI['money']} Оплачено до: <b>{pd}</b>"
            except:
                pass
        uname_display = f"@{uname}" if uname else "нет @"
        if custom_name:
            tg_note = f" ({escape_html(name)})" if name and name != "Недоступен" else ""
            title_html = f"<b>{i}. {escape_html(custom_name)}</b>{tg_note}"
        else:
            title_html = f"<b>{i}. {escape_html(name)}</b>"
        text += f"{title_html}\n   {escape_html(uname_display)} | ID: <code>{user_id}</code>\n   {EMOJI['calendar']} {day} число, {EMOJI['clock']} {time}{paid_str}\n\n"
        
        if custom_name:
            btn_label = f"{i}. {custom_name}"
        else:
            btn_label = f"{i}. {name}"
            if uname and len(btn_label) < 25:
                btn_label += f" (@{uname})"
        users_data.append((user_id, btn_label, day, time))
    conn.close()
    
    keyboard = get_user_selection_keyboard(users_data, page=page)
    return text, keyboard

@dp.message(F.text == f"{EMOJI['list']} Список пользователей")
async def list_users_button(message: Message):
    if not is_admin(message.from_user.id):
        return await message.answer(f"{EMOJI['error']} У вас нет прав администратора.")
    await bot.send_chat_action(message.chat.id, "typing")
    text, keyboard = await render_users_list(message.from_user.id, page=0)
    await message.answer(text, reply_markup=keyboard, parse_mode='HTML')

@dp.message(F.text == f"{EMOJI['stats']} Статистика оплат")
async def payment_stats_button(message: Message):
    if not is_admin(message.from_user.id): return
    stats = get_payment_stats(message.from_user.id)
    text = f"{EMOJI['stats']} <b>Статистика оплат</b>\n{format_divider()}{EMOJI['user']} <b>Пользователи:</b>\n• Всего в системе: <b>{stats['total_users']}</b>\n\n{EMOJI['money']} <b>Платежи:</b>\n• Всего подтверждено: <b>{stats['confirmed']}</b>\n• Ожидают подтверждения: <b>{stats['pending']}</b>\n• За текущий месяц: <b>{stats['month_payments']}</b>\n"
    if stats['paid_ahead'] > 0: text += f"• Оплачено наперед: <b>{stats['paid_ahead']}</b>\n"
    if stats['month_amount'] > 0: text += f"• Сумма за месяц: <b>{stats['month_amount']:.2f} ₽</b>\n"
    if stats['overdue'] > 0: text += f"{format_divider()}\n{EMOJI['alert']} Просроченных: <b>{stats['overdue']}</b>\n"
    text += f"{format_divider()}\n{EMOJI['stats']} <b>Аналитика:</b>\n"
    if stats['total_users'] > 0: text += f"{format_divider()}• Закрыли месяц (вкл. наперед): <b>{(stats['covered_this_month'] / stats['total_users'] * 100):.1f}%</b>\n"
    if stats['confirmed'] + stats['pending'] > 0: text += f"{format_divider()}• Успешность платежей: <b>{(stats['confirmed'] / (stats['confirmed'] + stats['pending']) * 100):.1f}%</b>\n"
    await message.answer(text, parse_mode='HTML')

@dp.message(F.text == f"{EMOJI['remove']} Удалить пользователя")
async def remove_user_button(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    admin_id = message.from_user.id
    users = get_users_for_admin(admin_id)
    if not users: return await message.answer(f"{EMOJI['info']} У вас нет привязанных пользователей.")
    await state.set_state(AdminStates.waiting_unlink_user)
    text = f"{EMOJI['remove']} <b>Удаление пользователя</b>\n{format_divider()}"
    for uid, _, _, _ in users:
        custom_name = get_user_custom_name(uid, admin_id)
        try: u = await bot.get_chat(uid); tg_name = u.full_name or 'Без имени'
        except: tg_name = 'Недоступен'
        if custom_name:
            label = f"{escape_html(custom_name)} ({escape_html(tg_name)})" if tg_name != 'Недоступен' else escape_html(custom_name)
        else:
            label = escape_html(tg_name)
        text += f"• <code>{uid}</code> - {label}\n"
    text += f"{format_divider()}\n{EMOJI['info']} Введите ID пользователя для удаления:"
    await message.answer(text, reply_markup=get_cancel_keyboard(), parse_mode='HTML')

@dp.message(F.text.in_([f"{EMOJI['search']} Неоплатившие", f"{EMOJI['alert']} Просроченные"]))
async def unpaid_users_button(message: Message):
    if not is_admin(message.from_user.id): return
    admin_id = message.from_user.id
    now = datetime.now()
    overdue_entries = get_overdue_pending_payments(admin_id, now)
    overdue_map = dict(overdue_entries)
    unpaid_ids = get_unpaid_user_ids(admin_id, now)
    other_unpaid = [uid for uid in unpaid_ids if uid not in overdue_map]

    if not overdue_entries and not other_unpaid:
        return await message.answer(f"{EMOJI['success']} Все пользователи оплатили в этом месяце (или оплатили наперед)!")

    days_by_user = {uid: day for uid, day, _, _ in get_users_for_admin(admin_id)}
    month_label = f"{MONTHS_RU[now.month - 1]} {now.year}"
    text = f"{EMOJI['search']} <b>Неоплатившие ({month_label}):</b>\n{format_divider()}"
    buttons = []

    if overdue_entries:
        text += f"{EMOJI['alert']} <b>Просроченные ({len(overdue_entries)}):</b>\n\n"
        for uid, due_date in overdue_entries:
            custom_name = get_user_custom_name(uid, admin_id)
            try: u = await bot.get_chat(uid); name, uname = u.full_name, u.username
            except: name, uname = None, None
            delta = now - parse_db_datetime(due_date)
            days_overdue = delta.days
            hours_overdue = max(0, int(delta.total_seconds() // 3600))
            delay_str = f"{days_overdue} дн." if days_overdue >= 1 else f"{hours_overdue} ч."
            text += f"{format_user_info(uid, name, uname, custom_name=custom_name)}\n{EMOJI['clock']} Просрочка: <b>{delay_str}</b>\n\n"
            if len(buttons) < 25:
                btn_title = custom_name or name or f"ID {uid}"
                btn_text = f"{EMOJI['alert']} {btn_title} ({delay_str})"
                if len(btn_text) > 55:
                    btn_text = btn_text[:52] + "..."
                buttons.append([InlineKeyboardButton(text=btn_text, callback_data=f"select_user_{uid}")])

    if other_unpaid:
        text += f"{EMOJI['loading']} <b>Ожидают оплаты в этом месяце ({len(other_unpaid)}):</b>\n\n"
        for uid in other_unpaid:
            custom_name = get_user_custom_name(uid, admin_id)
            try: u = await bot.get_chat(uid); name, uname = u.full_name, u.username
            except: name, uname = None, None
            day_val = days_by_user.get(uid)
            day_line = f"\n{EMOJI['calendar']} День оплаты: <b>{day_val} число</b>" if day_val is not None else ""
            text += f"{format_user_info(uid, name, uname, custom_name=custom_name)}{day_line}\n\n"
            if len(buttons) < 25:
                btn_title = custom_name or name or f"ID {uid}"
                day_suffix = f" ({day_val} числ.)" if day_val is not None else ""
                btn_text = f"{EMOJI['loading']} {btn_title}{day_suffix}"
                if len(btn_text) > 55:
                    btn_text = btn_text[:52] + "..."
                buttons.append([InlineKeyboardButton(text=btn_text, callback_data=f"select_user_{uid}")])

    if len(text) > 3950:
        text = text[:3900] + "\n\n<i>...список сокращён, используйте кнопки ниже.</i>"
    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None
    await message.answer(text, reply_markup=keyboard, parse_mode='HTML')

@dp.message(F.text == f"{EMOJI['check']} Подтвердить оплаты")
async def confirm_payments_button(message: Message):
    if not is_admin(message.from_user.id): return
    admin_id = message.from_user.id
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT user_id, payment_date FROM payments WHERE admin_id = ? AND confirmed = FALSE ORDER BY payment_date DESC LIMIT 10', (admin_id,))
    pending = cursor.fetchall()
    conn.close()
    if not pending: return await message.answer(f"{EMOJI['success']} Нет платежей, ожидающих подтверждения!")
    text = f"{EMOJI['check']} <b>Ожидают подтверждения:</b>\n{format_divider()}"
    for uid, pd in pending:
        custom_name = get_user_custom_name(uid, admin_id)
        try: u = await bot.get_chat(uid); name, uname = u.full_name, u.username
        except: name, uname = None, None
        text += f"{format_user_info(uid, name, uname, custom_name=custom_name)}\n{EMOJI['calendar']} Дата: <b>{pd}</b>\n\n"
    await message.answer(text, parse_mode='HTML')

@dp.message(F.text == f"{EMOJI['cancel']} Отмена")
async def cancel_button(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(f"{EMOJI['info']} Операция отменена.", reply_markup=get_admin_keyboard() if is_admin(message.from_user.id) else get_user_keyboard())

@dp.callback_query(F.data.startswith("select_user_"))
async def select_user_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id): return
    await state.clear()
    user_id = int(callback.data.split("_")[2])
    admin_id = callback.from_user.id
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT payment_day, payment_time, payment_message, paid_until, custom_name FROM user_admin_links WHERE user_id=? AND admin_id=?", (user_id, admin_id))
    link = cursor.fetchone()
    conn.close()
    
    if not link:
        return await callback.answer("Пользователь не найден или отвязан.", show_alert=True)
        
    day, time, msg, paid_until, custom_name = link
    try:
        u = await bot.get_chat(user_id)
        name = u.full_name or "Без имени"
        uname = f"@{u.username}" if u.username else "нет @"
    except:
        name = "Недоступен"
        uname = "недоступен"
        
    paid_info = "Не установлена"
    if paid_until:
        try:
            paid_info = datetime.strptime(paid_until, "%Y-%m-%d").strftime("%d.%m.%Y")
        except:
            paid_info = paid_until

    custom_label = escape_html(custom_name) if custom_name else "Не задано"
    tg_link_html = f'<a href="tg://user?id={user_id}">{escape_html(name)}</a>'
    status_text = get_user_payment_status_text(user_id, admin_id, paid_until)
            
    text = (
        f"{EMOJI['user']} <b>Управление пользователем</b>\n{format_divider()}"
        f"📝 <b>Заметка (имя):</b> <b>{custom_label}</b>\n"
        f"👤 <b>Имя в Telegram:</b> {tg_link_html}\n"
        f"🏷 <b>Логин:</b> {escape_html(uname)}\n"
        f"🆔 <b>ID:</b> <code>{user_id}</code>\n\n"
        f"📌 <b>Статус оплаты:</b> {status_text}\n"
        f"{EMOJI['calendar']} <b>День напоминания:</b> {day} число\n"
        f"{EMOJI['clock']} <b>Время напоминания:</b> {time}\n"
        f"{EMOJI['money']} <b>Оплачено до:</b> <b>{paid_info}</b>\n"
        f"{EMOJI['chat']} <b>Текст напоминания:</b>\n<i>{escape_html(msg[:120])}{'...' if len(msg) > 120 else ''}</i>\n\n"
        f"Выберите действие:"
    )
    await callback.message.edit_text(text, reply_markup=get_user_actions_keyboard(user_id, True), parse_mode='HTML')

@dp.callback_query(F.data == "back_to_users_list")
async def back_to_users_list_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id): return
    await state.clear()
    text, keyboard = await render_users_list(callback.from_user.id, page=0)
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode='HTML')

@dp.callback_query(F.data.startswith("users_page_"))
async def users_page_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id): return
    page_data = callback.data.split("_")[2]
    if page_data == "noop":
        return await callback.answer()
    page = int(page_data)
    text, keyboard = await render_users_list(callback.from_user.id, page=page)
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode='HTML')

@dp.callback_query(F.data == "cancel_selection")
async def cancel_selection_callback(callback: CallbackQuery):
    await callback.message.delete()
    await callback.answer("Закрыто")

@dp.callback_query(F.data.startswith("start_chat_"))
async def start_chat_with_user_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[2])
    admin_id = callback.from_user.id
    
    start_chat_session(user_id, admin_id)
    await state.set_state(AdminStates.chatting_with_user)
    await state.update_data(chat_user_id=user_id)
    
    try:
        u = await bot.get_chat(user_id)
        name, uname = u.full_name or "Пользователь", u.username
    except:
        name, uname = "Пользователь", None
    custom_name = get_user_custom_name(user_id, admin_id)
        
    alias, _, _ = get_admin_settings(admin_id)
    try:
        await bot.send_message(
            user_id,
            f"{EMOJI['admin']} Администратор <b>{escape_html(alias)}</b> открыл с вами диалог.\n\n"
            f"Вы можете отвечать прямо сюда — администратор получит ваши сообщения.",
            parse_mode='HTML'
        )
    except:
        pass
        
    await callback.message.edit_text(
        f"{EMOJI['chat']} <b>Чат с пользователем</b>\n{format_divider()}"
        f"{format_user_info(user_id, name, uname, custom_name=custom_name)}\n\n"
        f"{EMOJI['success']} Сессия диалога открыта!\n"
        f"Отправляйте сообщения в этот чат — они будут пересылаться пользователю.\n\n"
        f"Для завершения чата нажмите кнопку <b>'{EMOJI['back']} Назад'</b> на клавиатуре.",
        parse_mode='HTML'
    )
    await bot.send_message(admin_id, "Используйте кнопку для выхода из чата:", reply_markup=get_back_keyboard())

@dp.callback_query(F.data.startswith("user_payment_stats_"))
async def user_payment_stats_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[3])
    admin_id = callback.from_user.id
    
    try:
        u = await bot.get_chat(user_id)
        name = u.full_name or "Без имени"
        uname = f"@{u.username}" if u.username else "нет @"
    except:
        name = "Недоступен"
        uname = "нет @"
        
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM payments WHERE user_id=? AND admin_id=? AND confirmed=TRUE", (user_id, admin_id))
    confirmed_count = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM payments WHERE user_id=? AND admin_id=? AND confirmed=FALSE", (user_id, admin_id))
    pending_count = cursor.fetchone()[0]
    
    cursor.execute("SELECT SUM(amount) FROM payments WHERE user_id=? AND admin_id=? AND confirmed=TRUE", (user_id, admin_id))
    total_amount = cursor.fetchone()[0] or 0
    
    cursor.execute("SELECT payment_date, confirmed, amount FROM payments WHERE user_id=? AND admin_id=? ORDER BY id DESC LIMIT 5", (user_id, admin_id))
    recent_payments = cursor.fetchall()
    
    cursor.execute("SELECT paid_until, payment_day, payment_time, custom_name FROM user_admin_links WHERE user_id=? AND admin_id=?", (user_id, admin_id))
    link = cursor.fetchone()
    conn.close()
    
    paid_str = "Не установлена"
    day_str = "-"
    time_str = "-"
    custom_name = None
    if link:
        if link[0]:
            try:
                paid_str = datetime.strptime(link[0], "%Y-%m-%d").strftime("%d.%m.%Y")
            except:
                paid_str = link[0]
        day_str = str(link[1])
        time_str = str(link[2])
        custom_name = str(link[3]).strip() if link[3] else None

    user_label = (
        f"{escape_html(custom_name)} ({escape_html(name)}, {escape_html(uname)})"
        if custom_name
        else f"{escape_html(name)} ({escape_html(uname)})"
    )
        
    text = (
        f"{EMOJI['stats']} <b>Статистика платежей пользователя</b>\n{format_divider()}"
        f"👤 <b>Пользователь:</b> {user_label}\n"
        f"🆔 <b>ID:</b> <code>{user_id}</code>\n"
        f"📅 <b>График:</b> {day_str} число в {time_str}\n"
        f"💰 <b>Оплачено до:</b> <b>{paid_str}</b>\n\n"
        f"✅ <b>Подтвержденных платежей:</b> {confirmed_count}\n"
        f"⏳ <b>Ожидает подтверждения:</b> {pending_count}\n"
    )
    if total_amount > 0:
        text += f"💵 <b>Сумма оплат:</b> {total_amount:.2f} ₽\n"
        
    text += f"\n{EMOJI['calendar']} <b>Последние платежи:</b>\n"
    if recent_payments:
        for p_date, conf, amt in recent_payments:
            status_icon = EMOJI['success'] if conf else EMOJI['loading']
            status_text = "Подтвержден" if conf else "Ожидает"
            amt_str = f" ({amt:.2f} ₽)" if amt else ""
            text += f"• {p_date}: {status_icon} {status_text}{amt_str}\n"
    else:
        text += "• Платежей пока нет\n"
        
    await callback.message.edit_text(text, reply_markup=get_user_stats_back_keyboard(user_id), parse_mode='HTML')

def save_pending_payment(user_id: int, admin_id: int, message_id: int, now: Optional[datetime] = None):
    now = now or datetime.now()
    due_date_str = (now + timedelta(days=PAYMENT_TIMEOUT_DAYS)).strftime('%Y-%m-%d %H:%M:%S')
    created_at_str = now.strftime('%Y-%m-%d %H:%M:%S')
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM pending_payments WHERE user_id = ? AND admin_id = ?', (user_id, admin_id))
    cursor.execute(
        'INSERT INTO pending_payments (user_id, admin_id, message_id, due_date, created_at, admin_notified, notified_at) VALUES (?, ?, ?, ?, ?, 0, NULL)',
        (user_id, admin_id, message_id, due_date_str, created_at_str),
    )
    conn.commit()
    conn.close()

@dp.callback_query(F.data.startswith("send_reminder_now_"))
async def send_reminder_now_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[3])
    admin_id = callback.from_user.id
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT payment_message FROM user_admin_links WHERE user_id=? AND admin_id=?", (user_id, admin_id))
    res = cursor.fetchone()
    conn.close()
    
    if not res:
        return await callback.answer("Пользователь не найден.", show_alert=True)
        
    msg = res[0]
    if not msg:
        _, default_msg, _ = get_admin_settings(admin_id)
        msg = default_msg
        
    try:
        now = datetime.now()
        admin_alias, _, _ = get_admin_settings(admin_id)
        keyboard = get_payment_confirmation_keyboard(admin_id)
        text = f"{EMOJI['money']} <b>Напоминание об оплате!</b>\n{format_divider()}{escape_html(msg)}\n\n{EMOJI['admin']} От: <b>{escape_html(admin_alias)}</b>\n{EMOJI['clock']} Время: <b>{format_date(now)}</b>"
        sent_msg = await bot.send_message(user_id, text, reply_markup=keyboard, parse_mode='HTML')
        
        save_pending_payment(user_id, admin_id, sent_msg.message_id, now=now)
        
        await callback.answer(f"{EMOJI['success']} Напоминание успешно отправлено!", show_alert=True)
    except Exception as e:
        logging.error(f"Ошибка при отправке напоминания {user_id}: {e}")
        await callback.answer(f"{EMOJI['error']} Не удалось отправить. Возможно, бот заблокирован пользователем.", show_alert=True)

@dp.callback_query(F.data.regexp(r"^mark_paid_(\d+)$"))
async def mark_paid_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[2])
    admin_id = callback.from_user.id

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT custom_name FROM user_admin_links WHERE user_id=? AND admin_id=?", (user_id, admin_id))
    link = cursor.fetchone()
    if not link:
        conn.close()
        return await callback.answer("Пользователь не найден или отвязан.", show_alert=True)
    custom_name = str(link[0]).strip() if link[0] else None
    cursor.execute("SELECT 1 FROM payments WHERE user_id=? AND admin_id=? AND confirmed=FALSE LIMIT 1", (user_id, admin_id))
    has_unconfirmed = cursor.fetchone() is not None
    conn.close()

    try:
        u = await bot.get_chat(user_id)
        tg_name, uname = u.full_name, u.username
    except:
        tg_name, uname = None, None

    action_desc = (
        "У пользователя уже есть неподтверждённый платёж — он будет подтверждён."
        if has_unconfirmed
        else "Будет создана подтверждённая запись об оплате за сегодня."
    )
    text = (
        f"{EMOJI['money']} <b>Подтверждение оплаты вручную</b>\n{format_divider()}"
        f"{format_user_info(user_id, tg_name, uname, custom_name=custom_name)}\n\n"
        f"{EMOJI['info']} {action_desc}\n"
        f"Просрочка и напоминания в ожидании будут сняты, а пользователь получит уведомление об оплате."
    )
    await callback.message.edit_text(text, reply_markup=get_mark_paid_confirm_keyboard(user_id), parse_mode='HTML')

@dp.callback_query(F.data.regexp(r"^mark_paid_confirm_(\d+)$"))
async def mark_paid_confirm_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[3])
    admin_id = callback.from_user.id

    result = mark_user_paid_by_admin(user_id, admin_id)
    if result == "not_linked":
        return await callback.answer("Пользователь не найден.", show_alert=True)

    try:
        await bot.send_message(user_id, f"{EMOJI['success']} <b>Платеж подтвержден!</b>", parse_mode='HTML')
    except:
        pass

    result_msg = (
        "Ожидающий платёж подтверждён."
        if result == "confirmed_existing"
        else "Оплата за сегодня отмечена и подтверждена."
    )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{EMOJI['user']} К пользователю", callback_data=f"select_user_{user_id}")],
        [InlineKeyboardButton(text=f"{EMOJI['list']} К списку пользователей", callback_data="back_to_users_list")],
    ])
    await callback.message.edit_text(
        f"{EMOJI['success']} <b>Оплата отмечена!</b>\n\n{result_msg}",
        reply_markup=keyboard,
        parse_mode='HTML',
    )
    await callback.answer("Оплата отмечена")

@dp.callback_query(F.data.startswith("delete_user_"))
async def delete_user_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[2])
    custom_name = get_user_custom_name(user_id, callback.from_user.id)
    
    try:
        u = await bot.get_chat(user_id)
        tg_name = u.full_name or f"ID {user_id}"
    except:
        tg_name = f"ID {user_id}"
    name = f"{custom_name} ({tg_name})" if custom_name else tg_name
        
    text = (
        f"{EMOJI['warning']} <b>Удаление пользователя</b>\n{format_divider()}"
        f"Вы действительно хотите удалить пользователя <b>{escape_html(name)}</b> (ID: <code>{user_id}</code>)?\n\n"
        f"• Связь с вашим аккаунтом будет разорвана.\n"
        f"• Регулярные напоминания будут отключены."
    )
    await callback.message.edit_text(text, reply_markup=get_delete_user_confirm_keyboard(user_id), parse_mode='HTML')

@dp.callback_query(F.data.startswith("confirm_delete_user_"))
async def confirm_delete_user_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[3])
    admin_id = callback.from_user.id
    
    remove_user_from_admin(user_id, admin_id)
    try:
        scheduler.remove_job(f"payment_{user_id}_{admin_id}")
    except:
        pass
    end_chat_session(user_id, admin_id)
    
    try:
        await bot.send_message(user_id, f"{EMOJI['warning']} Вы были удалены из системы напоминаний администратором.", parse_mode='HTML')
    except:
        pass
        
    text = f"{EMOJI['success']} Пользователь <code>{user_id}</code> успешно удален."
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{EMOJI['list']} К списку пользователей", callback_data="back_to_users_list")]
    ])
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode='HTML')

@dp.callback_query(F.data.startswith("edit_user_settings_"))
async def edit_user_settings_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[3])
    admin_id = callback.from_user.id
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT payment_day, payment_time, payment_message, custom_name FROM user_admin_links WHERE user_id=? AND admin_id=?", (user_id, admin_id))
    link = cursor.fetchone()
    conn.close()
    
    if not link:
        return await callback.answer("Пользователь не найден.", show_alert=True)
        
    day, time, msg, custom_name = link
    try:
        u = await bot.get_chat(user_id)
        name = u.full_name or "Без имени"
    except:
        name = f"ID {user_id}"
    custom_label = escape_html(custom_name) if custom_name else "Не задана"
        
    text = (
        f"{EMOJI['settings']} <b>Настройки пользователя</b>\n{format_divider()}"
        f"📝 <b>Заметка (имя):</b> <b>{custom_label}</b>\n"
        f"👤 <b>Пользователь:</b> {escape_html(name)}\n"
        f"{EMOJI['calendar']} <b>День напоминания:</b> {day} число\n"
        f"{EMOJI['clock']} <b>Время напоминания:</b> {time}\n"
        f"{EMOJI['chat']} <b>Текст напоминания:</b> <i>{escape_html(msg[:100])}{'...' if len(msg) > 100 else ''}</i>\n\n"
        f"Выберите, что хотите изменить:"
    )
    await callback.message.edit_text(text, reply_markup=get_edit_user_settings_keyboard(user_id), parse_mode='HTML')

@dp.callback_query(F.data.startswith("edit_custom_name_"))
async def edit_custom_name_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[3])
    admin_id = callback.from_user.id
    current_name = get_user_custom_name(user_id, admin_id)
    current_str = escape_html(current_name) if current_name else "Не задано"
    await state.set_state(AdminStates.waiting_edit_custom_name)
    await state.update_data(edit_user_id=user_id)
    try:
        await callback.message.delete()
    except:
        pass
    text = (
        f"✏️ <b>Имя (заметка) для пользователя</b>\n{format_divider()}"
        f"🆔 ID: <code>{user_id}</code>\n"
        f"Текущая заметка: <b>{current_str}</b>\n\n"
        f"Введите понятное имя для себя (до 60 символов) — пользователь его не увидит.\n\n"
        f"<i>💡 Отправьте <code>0</code> или <code>сброс</code>, чтобы удалить заметку.</i>"
    )
    await bot.send_message(admin_id, text, reply_markup=get_cancel_keyboard(), parse_mode='HTML')

@dp.message(StateFilter(AdminStates.waiting_edit_custom_name))
async def process_edit_custom_name(message: Message, state: FSMContext):
    if message.text == f"{EMOJI['cancel']} Отмена": return await cancel_button(message, state)
    raw = (message.text or "").strip()
    data = await state.get_data()
    user_id = data.get('edit_user_id')
    admin_id = message.from_user.id

    if raw.lower() in ['0', 'сброс', 'удалить', 'очистить']:
        set_user_custom_name(user_id, admin_id, None)
        await state.clear()
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"{EMOJI['user']} К управлению пользователем", callback_data=f"select_user_{user_id}")]
        ])
        await message.answer(f"{EMOJI['success']} Заметка (имя) пользователя удалена.", reply_markup=get_admin_keyboard())
        return await message.answer("Перейти к пользователю:", reply_markup=keyboard)

    if len(raw) < 1 or len(raw) > 60:
        return await message.answer(f"{EMOJI['error']} Введите имя от 1 до 60 символов (или <code>0</code> для сброса).", parse_mode='HTML')

    set_user_custom_name(user_id, admin_id, raw)
    await state.clear()
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{EMOJI['user']} К управлению пользователем", callback_data=f"select_user_{user_id}")]
    ])
    await message.answer(f"{EMOJI['success']} <b>Имя для пользователя сохранено:</b> {escape_html(raw)}", reply_markup=get_admin_keyboard(), parse_mode='HTML')
    await message.answer("Перейти к пользователю:", reply_markup=keyboard)

@dp.callback_query(F.data.startswith("edit_day_"))
async def edit_day_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[2])
    await state.set_state(AdminStates.waiting_edit_day)
    await state.update_data(edit_user_id=user_id)
    await callback.message.delete()
    await bot.send_message(callback.from_user.id, f"{EMOJI['calendar']} Введите новый день месяца (1–31):", reply_markup=get_cancel_keyboard(), parse_mode='HTML')

@dp.message(StateFilter(AdminStates.waiting_edit_day))
async def process_edit_day(message: Message, state: FSMContext):
    if message.text == f"{EMOJI['cancel']} Отмена": return await cancel_button(message, state)
    try:
        new_day = int(message.text.strip())
        if not (1 <= new_day <= 31): raise ValueError
    except:
        return await message.answer(f"{EMOJI['error']} Введите корректное число от 1 до 31.")
        
    data = await state.get_data()
    user_id = data.get('edit_user_id')
    admin_id = message.from_user.id
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE user_admin_links SET payment_day = ? WHERE user_id = ? AND admin_id = ?", (new_day, user_id, admin_id))
    conn.commit()
    cursor.execute("SELECT payment_time, payment_message FROM user_admin_links WHERE user_id = ? AND admin_id = ?", (user_id, admin_id))
    link = cursor.fetchone()
    conn.close()
    
    if link:
        time_str, msg = link
        try:
            h, m = map(int, time_str.split(':'))
            scheduler.add_job(send_payment_reminder, CronTrigger(day=new_day, hour=h, minute=m), args=[user_id, admin_id, msg], id=f"payment_{user_id}_{admin_id}", replace_existing=True)
        except Exception as e:
            logging.error(f"Ошибка перерегистрации расписания: {e}")
            
    await state.clear()
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{EMOJI['user']} К управлению пользователем", callback_data=f"select_user_{user_id}")]
    ])
    await message.answer(f"{EMOJI['success']} <b>День оплаты успешно изменен на {new_day} число!</b>", reply_markup=get_admin_keyboard(), parse_mode='HTML')
    await message.answer("Перейти к пользователю:", reply_markup=keyboard)

@dp.callback_query(F.data.startswith("edit_time_"))
async def edit_time_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[2])
    await state.set_state(AdminStates.waiting_edit_time)
    await state.update_data(edit_user_id=user_id)
    await callback.message.delete()
    await bot.send_message(callback.from_user.id, f"{EMOJI['clock']} Введите новое время в формате <code>ЧЧ:ММ</code> (например, 10:00 или 14:30):", reply_markup=get_cancel_keyboard(), parse_mode='HTML')

@dp.message(StateFilter(AdminStates.waiting_edit_time))
async def process_edit_time(message: Message, state: FSMContext):
    if message.text == f"{EMOJI['cancel']} Отмена": return await cancel_button(message, state)
    time_str = message.text.strip()
    try:
        datetime.strptime(time_str, "%H:%M")
    except:
        return await message.answer(f"{EMOJI['error']} Неверный формат времени. Введите в формате ЧЧ:ММ (например, 10:00).")
        
    data = await state.get_data()
    user_id = data.get('edit_user_id')
    admin_id = message.from_user.id
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE user_admin_links SET payment_time = ? WHERE user_id = ? AND admin_id = ?", (time_str, user_id, admin_id))
    conn.commit()
    cursor.execute("SELECT payment_day, payment_message FROM user_admin_links WHERE user_id = ? AND admin_id = ?", (user_id, admin_id))
    link = cursor.fetchone()
    conn.close()
    
    if link:
        day, msg = link
        try:
            h, m = map(int, time_str.split(':'))
            scheduler.add_job(send_payment_reminder, CronTrigger(day=day, hour=h, minute=m), args=[user_id, admin_id, msg], id=f"payment_{user_id}_{admin_id}", replace_existing=True)
        except Exception as e:
            logging.error(f"Ошибка перерегистрации расписания: {e}")
            
    await state.clear()
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{EMOJI['user']} К управлению пользователем", callback_data=f"select_user_{user_id}")]
    ])
    await message.answer(f"{EMOJI['success']} <b>Время напоминания успешно изменено на {time_str}!</b>", reply_markup=get_admin_keyboard(), parse_mode='HTML')
    await message.answer("Перейти к пользователю:", reply_markup=keyboard)

@dp.callback_query(F.data.startswith("edit_msg_"))
async def edit_msg_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[2])
    await state.set_state(AdminStates.waiting_edit_message)
    await state.update_data(edit_user_id=user_id)
    await callback.message.delete()
    await bot.send_message(callback.from_user.id, f"{EMOJI['chat']} Введите новый персональный текст напоминания (до 500 символов):", reply_markup=get_cancel_keyboard(), parse_mode='HTML')

@dp.message(StateFilter(AdminStates.waiting_edit_message))
async def process_edit_message(message: Message, state: FSMContext):
    if message.text == f"{EMOJI['cancel']} Отмена": return await cancel_button(message, state)
    new_msg = message.text.strip()
    if len(new_msg) > 500:
        return await message.answer(f"{EMOJI['error']} Сообщение слишком длинное (максимум 500 символов).")
        
    data = await state.get_data()
    user_id = data.get('edit_user_id')
    admin_id = message.from_user.id
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE user_admin_links SET payment_message = ? WHERE user_id = ? AND admin_id = ?", (new_msg, user_id, admin_id))
    conn.commit()
    cursor.execute("SELECT payment_day, payment_time FROM user_admin_links WHERE user_id = ? AND admin_id = ?", (user_id, admin_id))
    link = cursor.fetchone()
    conn.close()
    
    if link:
        day, time_str = link
        try:
            h, m = map(int, time_str.split(':'))
            scheduler.add_job(send_payment_reminder, CronTrigger(day=day, hour=h, minute=m), args=[user_id, admin_id, new_msg], id=f"payment_{user_id}_{admin_id}", replace_existing=True)
        except Exception as e:
            logging.error(f"Ошибка перерегистрации расписания: {e}")
            
    await state.clear()
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{EMOJI['user']} К управлению пользователем", callback_data=f"select_user_{user_id}")]
    ])
    await message.answer(f"{EMOJI['success']} <b>Текст напоминания успешно обновлен!</b>", reply_markup=get_admin_keyboard(), parse_mode='HTML')
    await message.answer("Перейти к пользователю:", reply_markup=keyboard)

@dp.callback_query(F.data.startswith("advance_payment_"))
async def advance_payment_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[2])
    admin_id = callback.from_user.id
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT paid_until FROM user_admin_links WHERE user_id=? AND admin_id=?", (user_id, admin_id))
    res = cursor.fetchone()
    conn.close()
    
    cur_paid = "Не установлена"
    if res and res[0]:
        try:
            cur_paid = datetime.strptime(res[0], "%Y-%m-%d").strftime("%d.%m.%Y")
        except:
            cur_paid = res[0]
            
    await state.update_data(advance_user_id=user_id)
    await state.set_state(AdminStates.waiting_advance_date)
    await callback.message.delete()
    
    text = (
        f"{EMOJI['calendar']} <b>Оплата наперед</b>\n{format_divider()}"
        f"Текущий статус: <b>{cur_paid}</b>\n\n"
        f"Укажите дату <b>следующего напоминания</b> в формате <code>ДД.ММ.ГГГГ</code> (например, 15.08.2025).\n"
        f"До этой даты бот не будет тревожить пользователя напоминаниями.\n\n"
        f"<i>💡 Отправьте <code>0</code> или <code>сброс</code>, чтобы отменить оплату наперед.</i>"
    )
    await bot.send_message(callback.from_user.id, text, reply_markup=get_cancel_keyboard(), parse_mode='HTML')

@dp.message(StateFilter(AdminStates.waiting_advance_date))
async def process_advance_date(message: Message, state: FSMContext):
    if message.text == f"{EMOJI['cancel']} Отмена": return await cancel_button(message, state)
    uid = (await state.get_data()).get('advance_user_id')
    aid = message.from_user.id
    raw_text = message.text.strip().lower()
    
    if raw_text in ['0', 'сброс', 'отмена_оплаты', 'отменить']:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE user_admin_links SET paid_until=NULL WHERE user_id=? AND admin_id=?", (uid, aid))
        conn.commit()
        conn.close()
        await state.clear()
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"{EMOJI['user']} К управлению пользователем", callback_data=f"select_user_{uid}")]
        ])
        await message.answer(f"{EMOJI['success']} Оплата наперед сброшена! Напоминания будут приходить в обычном режиме.", reply_markup=get_admin_keyboard())
        return await message.answer("Перейти к пользователю:", reply_markup=keyboard)
        
    try:
        d = datetime.strptime(message.text.strip(), "%d.%m.%Y")
        if d.date() < datetime.now().date():
            return await message.answer(f"{EMOJI['error']} Дата не может быть в прошлом.")
            
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE user_admin_links SET paid_until=? WHERE user_id=? AND admin_id=?", (d.strftime("%Y-%m-%d"), uid, aid))
        if d.date() > datetime.now().date():
            cursor.execute("DELETE FROM pending_payments WHERE user_id=? AND admin_id=?", (uid, aid))
        conn.commit()
        conn.close()
        await state.clear()
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"{EMOJI['user']} К управлению пользователем", callback_data=f"select_user_{uid}")]
        ])
        await message.answer(f"{EMOJI['success']} <b>Оплата наперед установлена!</b>\n\nПользователь ID <code>{uid}</code> оплатил до <b>{message.text.strip()}</b>.", reply_markup=get_admin_keyboard(), parse_mode='HTML')
        await message.answer("Перейти к пользователю:", reply_markup=keyboard)
        
        try:
            alias, _, _ = get_admin_settings(aid)
            await bot.send_message(uid, f"{EMOJI['success']} <b>Оплата зачтена наперед!</b>\n\n{EMOJI['admin']} Администратор <b>{escape_html(alias)}</b> отметил оплату.\n{EMOJI['calendar']} Следующее напоминание: <b>{message.text.strip()}</b>", parse_mode='HTML')
        except:
            pass
    except ValueError:
        await message.answer(f"{EMOJI['error']} Неверный формат. Используйте <code>ДД.ММ.ГГГГ</code> (например 15.08.2025):", parse_mode='HTML')

@dp.callback_query(F.data == "change_alias")
async def change_alias_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id): return
    await state.set_state(AdminStates.waiting_alias)
    await callback.message.edit_text(f"{EMOJI['user']} <b>Изменение псевдонима</b>\n\nВведите новый псевдоним.\n\n{EMOJI['info']} Макс 50 символов", parse_mode='HTML')

@dp.callback_query(F.data == "change_default_message")
async def change_default_message_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id): return
    await state.set_state(AdminStates.waiting_default_message)
    await callback.message.edit_text(f"{EMOJI['chat']} <b>Изменение сообщения</b>\n\nВведите новое сообщение.\n\n{EMOJI['info']} Макс 500 символов", parse_mode='HTML')

@dp.callback_query(F.data == "toggle_notifications")
async def toggle_notifications_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id): return
    _, _, show_notifications = get_admin_settings(callback.from_user.id)
    new_status = not show_notifications
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('UPDATE admin_settings SET show_notifications = ? WHERE admin_id = ?', (new_status, callback.from_user.id))
    conn.commit()
    conn.close()
    alias, msg, _ = get_admin_settings(callback.from_user.id)
    text = (f"{EMOJI['settings']} <b>Настройки администратора</b>\n{format_divider()}{EMOJI['user']} <b>Псевдоним:</b> {escape_html(alias)}\n{EMOJI['bell']} <b>Уведомления:</b> {'Включены' if new_status else 'Выключены'}\n\n{EMOJI['chat']} <b>Сообщение по умолчанию:</b>\n<i>{escape_html(msg)}</i>")
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"{EMOJI['user']} Изменить псевдоним", callback_data="change_alias")], [InlineKeyboardButton(text=f"{EMOJI['chat']} Изменить сообщение", callback_data="change_default_message")], [InlineKeyboardButton(text=f"{EMOJI['bell']} {'Выключить' if new_status else 'Включить'} уведомления", callback_data="toggle_notifications")]])
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode='HTML')

@dp.message(StateFilter(AdminStates.waiting_alias))
async def process_alias_change(message: Message, state: FSMContext):
    if message.text == f"{EMOJI['cancel']} Отмена": return await cancel_button(message, state)
    new_alias = message.text.strip()
    if len(new_alias) > 50 or len(new_alias) < 2: return await message.answer(f"{EMOJI['error']} Некорректная длина.")
    update_admin_alias(message.from_user.id, new_alias)
    await state.clear()
    await message.answer(f"{EMOJI['success']} <b>Псевдоним изменен!</b>\n\nНовый псевдоним: <b>{escape_html(new_alias)}</b>", reply_markup=get_admin_keyboard(), parse_mode='HTML')

@dp.message(StateFilter(AdminStates.waiting_default_message))
async def process_default_message_change(message: Message, state: FSMContext):
    if message.text == f"{EMOJI['cancel']} Отмена": return await cancel_button(message, state)
    new_message = message.text.strip()
    if len(new_message) > 500 or len(new_message) < 10: return await message.answer(f"{EMOJI['error']} Некорректная длина.")
    update_admin_default_message(message.from_user.id, new_message)
    await state.clear()
    await message.answer(f"{EMOJI['success']} <b>Сообщение изменено!</b>", reply_markup=get_admin_keyboard(), parse_mode='HTML')

@dp.message(StateFilter(AdminStates.waiting_user_id))
async def process_user_id(message: Message, state: FSMContext):
    if message.text == f"{EMOJI['cancel']} Отмена": return await cancel_button(message, state)
    try:
        user_id = int(message.text.strip())
        if user_id == message.from_user.id: return await message.answer(f"{EMOJI['error']} Вы не можете добавить самого себя!")
        if get_admin_for_user(user_id): return await message.answer(f"{EMOJI['error']} Пользователь уже привязан.")
        u = await bot.get_chat(user_id)
        await state.update_data(user_id=user_id, user_name=u.full_name)
        await state.set_state(AdminStates.waiting_day)
        await message.answer(f"{EMOJI['success']} Пользователь найден!\n\n{EMOJI['calendar']} Введите день месяца для напоминания (1-31):", reply_markup=get_cancel_keyboard(), parse_mode='HTML')
    except: await message.answer(f"{EMOJI['error']} Неверный ID или пользователь не найден.")

@dp.message(StateFilter(AdminStates.waiting_day))
async def process_day(message: Message, state: FSMContext):
    if message.text == f"{EMOJI['cancel']} Отмена": return await cancel_button(message, state)
    try:
        day = int(message.text.strip())
        if not 1 <= day <= 31: return await message.answer(f"{EMOJI['error']} День от 1 до 31.")
        await state.update_data(day=day)
        await state.set_state(AdminStates.waiting_time)
        await message.answer(f"{EMOJI['success']} День: <b>{day}</b>\n\n{EMOJI['clock']} Введите время ЧЧ:ММ (напр: 10:00):", parse_mode='HTML')
    except: await message.answer(f"{EMOJI['error']} Неверный формат.")

@dp.message(StateFilter(AdminStates.waiting_time))
async def process_time(message: Message, state: FSMContext):
    if message.text == f"{EMOJI['cancel']} Отмена": return await cancel_button(message, state)
    time_str = message.text.strip()
    try:
        datetime.strptime(time_str, "%H:%M")
        await state.update_data(time=time_str)
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"{EMOJI['chat']} Своё сообщение", callback_data="enter_custom_msg")], [InlineKeyboardButton(text=f"{EMOJI['success']} Использовать по умолчанию", callback_data="use_default_msg")]])
        await message.answer(f"{EMOJI['success']} Время: <b>{time_str}</b>\n\nВыберите сообщение:", reply_markup=keyboard, parse_mode='HTML')
    except: await message.answer(f"{EMOJI['error']} Неверный формат ЧЧ:ММ.")

@dp.message(StateFilter(AdminStates.waiting_message))
async def process_message(message: Message, state: FSMContext):
    if message.text == f"{EMOJI['cancel']} Отмена": return await cancel_button(message, state)
    msg = message.text.strip()
    if len(msg) < 5 or len(msg) > 500: return await message.answer(f"{EMOJI['error']} Некорректная длина.")
    data = await state.get_data()
    await complete_user_addition(message.from_user.id, data['user_id'], data['day'], data['time'], msg, state, message)

async def complete_user_addition(admin_id: int, user_id: int, day: int, time: str, msg: str, state: FSMContext, message: Message):
    add_user_to_admin(user_id, admin_id, day, time, msg)
    hour, minute = map(int, time.split(':'))
    scheduler.add_job(send_payment_reminder, CronTrigger(day=day, hour=hour, minute=minute), args=[user_id, admin_id, msg], id=f"payment_{user_id}_{admin_id}", replace_existing=True)
    await state.clear()
    await message.answer(f"{EMOJI['success']} <b>Пользователь добавлен!</b>", reply_markup=get_admin_keyboard(), parse_mode='HTML')
    quick_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Задать имя (заметку)", callback_data=f"edit_custom_name_{user_id}")],
        [InlineKeyboardButton(text=f"{EMOJI['user']} К пользователю", callback_data=f"select_user_{user_id}")],
    ])
    await message.answer("Хотите сразу подписать пользователя для себя?", reply_markup=quick_kb)
    try: await bot.send_message(user_id, f"{EMOJI['bell']} <b>Вы добавлены в систему!</b>\nНапоминания: {day} числа в {time}", reply_markup=get_user_keyboard(), parse_mode='HTML')
    except: pass

@dp.message(StateFilter(AdminStates.waiting_unlink_user))
async def process_unlink_user(message: Message, state: FSMContext):
    if message.text == f"{EMOJI['cancel']} Отмена": return await cancel_button(message, state)
    try:
        user_id = int(message.text.strip())
        if user_id not in [u[0] for u in get_users_for_admin(message.from_user.id)]: return await message.answer(f"{EMOJI['error']} Пользователь не привязан к вам!")
        remove_user_from_admin(user_id, message.from_user.id)
        try: scheduler.remove_job(f"payment_{user_id}_{message.from_user.id}")
        except: pass
        end_chat_session(user_id, message.from_user.id)
        await state.clear()
        await message.answer(f"{EMOJI['success']} Пользователь <code>{user_id}</code> удален.", reply_markup=get_admin_keyboard(), parse_mode='HTML')
    except: await message.answer(f"{EMOJI['error']} Неверный ID.")

@dp.message(StateFilter(UserStates.chatting_with_admin))
async def forward_to_admin(message: Message, state: FSMContext):
    if message.text == f"{EMOJI['back']} Назад": return await back_button(message, state)
    admin_id = (await state.get_data())['admin_id']
    _, _, show_notifications = get_admin_settings(admin_id)
    if not show_notifications: return await message.answer(f"{EMOJI['success']} Сообщение отправлено")
    try:
        custom_name = get_user_custom_name(message.from_user.id, admin_id)
        user_info = format_user_info(message.from_user.id, message.from_user.full_name, message.from_user.username, custom_name=custom_name)
        txt = f"{EMOJI['chat']} <b>Сообщение от пользователя</b>\n{user_info}\n\n"
        if message.text: await bot.send_message(admin_id, txt + escape_html(message.text), parse_mode='HTML')
        else: await bot.send_message(admin_id, txt + "[Медиафайл]", parse_mode='HTML')
        await message.answer(f"{EMOJI['success']} Доставлено")
    except: await message.answer(f"{EMOJI['error']} Ошибка отправки.")

@dp.message(StateFilter(AdminStates.chatting_with_user))
async def forward_to_user(message: Message, state: FSMContext):
    if message.text == f"{EMOJI['back']} Назад": return await back_button(message, state)
    user_id = (await state.get_data()).get('chat_user_id')
    if not is_chat_active(user_id, message.from_user.id):
        await state.clear()
        return await message.answer(f"{EMOJI['error']} Чат неактивен.", reply_markup=get_admin_keyboard())
    alias, _, _ = get_admin_settings(message.from_user.id)
    try:
        txt = f"{EMOJI['admin']} <b>{escape_html(alias)}:</b>\n\n"
        if message.text: await bot.send_message(user_id, txt + escape_html(message.text), parse_mode='HTML')
        else: await bot.send_message(user_id, txt + "[Медиафайл]", parse_mode='HTML')
        await message.answer(f"{EMOJI['success']} Доставлено")
    except: await message.answer(f"{EMOJI['error']} Ошибка отправки.")

async def send_payment_reminder(user_id: int, admin_id: int, message_text: str):
    keyboard = get_payment_confirmation_keyboard(admin_id)
    admin_alias, _, _ = get_admin_settings(admin_id)
    try:
        if get_admin_for_user(user_id) != admin_id: return
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT paid_until FROM user_admin_links WHERE user_id = ? AND admin_id = ?", (user_id, admin_id))
        res = cursor.fetchone()
        conn.close()
        if res and res[0]:
            paid_until_date = datetime.strptime(res[0], "%Y-%m-%d").date()
            if datetime.now().date() < paid_until_date: return
        
        now = datetime.now()
        text = f"{EMOJI['money']} <b>Напоминание об оплате!</b>\n{format_divider()}{escape_html(message_text)}\n\n{EMOJI['admin']} От: <b>{escape_html(admin_alias)}</b>\n{EMOJI['clock']} Время: <b>{format_date(now)}</b>"
        sent_msg = await bot.send_message(user_id, text, reply_markup=keyboard, parse_mode='HTML')
        
        save_pending_payment(user_id, admin_id, sent_msg.message_id, now=now)
    except Exception as e: logging.error(f"Ошибка {e}")

async def check_overdue_payments(now: Optional[datetime] = None) -> int:
    now = now or datetime.now()
    today_str = now.date().isoformat()
    notified_count = 0

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        '''
        SELECT id, user_id, admin_id, due_date, created_at
        FROM pending_payments
        WHERE COALESCE(admin_notified, 0) = 0
        ORDER BY id ASC
        '''
    )
    rows = cursor.fetchall()
    conn.close()

    for pending_id, uid, aid, due_date_raw, created_at_raw in rows:
        try:
            due_dt = parse_db_datetime(due_date_raw)
        except ValueError:
            conn = get_db_connection()
            conn.execute('DELETE FROM pending_payments WHERE id = ?', (pending_id,))
            conn.commit()
            conn.close()
            continue

        if due_dt > now:
            continue

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT paid_until FROM user_admin_links WHERE user_id = ? AND admin_id = ?', (uid, aid))
        link = cursor.fetchone()
        if not link:
            cursor.execute('DELETE FROM pending_payments WHERE id = ?', (pending_id,))
            conn.commit()
            conn.close()
            continue

        paid_until = link[0]
        if paid_until and str(paid_until)[:10] > today_str:
            cursor.execute('DELETE FROM pending_payments WHERE id = ?', (pending_id,))
            conn.commit()
            conn.close()
            continue

        created_date = str(created_at_raw)[:10]
        cursor.execute(
            '''
            SELECT 1 FROM payments
            WHERE user_id = ? AND admin_id = ? AND confirmed = TRUE
              AND SUBSTR(payment_date, 1, 10) >= ?
            LIMIT 1
            ''',
            (uid, aid, created_date),
        )
        if cursor.fetchone():
            cursor.execute('DELETE FROM pending_payments WHERE id = ?', (pending_id,))
            conn.commit()
            conn.close()
            continue

        cursor.execute(
            'SELECT 1 FROM payments WHERE user_id = ? AND admin_id = ? AND confirmed = FALSE LIMIT 1',
            (uid, aid),
        )
        has_unconfirmed = cursor.fetchone() is not None
        conn.close()

        custom_name = get_user_custom_name(uid, aid)
        try:
            u = await bot.get_chat(uid)
            name, uname = u.full_name or "Без имени", u.username
        except Exception:
            name, uname = "Недоступен", None

        delta = now - due_dt
        delay_str = f"{delta.days} дн." if delta.days >= 1 else f"{max(0, int(delta.total_seconds() // 3600))} ч."
        status_line = (
            f"{EMOJI['loading']} Пользователь нажал «Оплатил», платеж ждёт подтверждения."
            if has_unconfirmed
            else f"{EMOJI['error']} Пользователь ещё не подтвердил оплату."
        )
        text = (
            f"{EMOJI['alert']} <b>Просрочка платежа!</b>\n"
            f"{format_divider()}"
            f"{format_user_info(uid, name, uname, custom_name=custom_name)}\n\n"
            f"{EMOJI['clock']} Срок оплаты истёк: <b>{format_date(due_dt)}</b> (просрочка: <b>{delay_str}</b>)\n\n"
            f"{status_line}"
        )
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text=f"{EMOJI['chat']} Начать чат", callback_data=f"start_chat_{uid}"),
                    InlineKeyboardButton(text=f"{EMOJI['bell']} Напомнить ещё раз", callback_data=f"send_reminder_now_{uid}"),
                ]
            ]
        )

        notified_at_str = now.strftime('%Y-%m-%d %H:%M:%S')
        try:
            await bot.send_message(aid, text, reply_markup=keyboard, parse_mode='HTML')
            conn = get_db_connection()
            conn.execute('UPDATE pending_payments SET admin_notified = 1, notified_at = ? WHERE id = ?', (notified_at_str, pending_id))
            conn.commit()
            conn.close()
            notified_count += 1
        except (TelegramForbiddenError, TelegramBadRequest) as e:
            logging.warning(f"Не удалось отправить уведомление о просрочке админу {aid}: {e}")
            conn = get_db_connection()
            conn.execute('UPDATE pending_payments SET admin_notified = 1, notified_at = ? WHERE id = ?', (notified_at_str, pending_id))
            conn.commit()
            conn.close()
        except Exception as e:
            logging.error(f"Ошибка отправки уведомления о просрочке админу {aid}: {e}")

    return notified_count

@dp.callback_query(F.data.startswith("paid_"))
async def payment_confirmation(callback: CallbackQuery):
    admin_id = int(callback.data.split("_")[1])
    user_id = callback.from_user.id
    today_str = datetime.now().date().isoformat()
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM payments WHERE user_id=? AND admin_id=? AND confirmed=FALSE", (user_id, admin_id))
    if cursor.fetchone()[0] > 0:
        conn.close()
        return await callback.answer(f"{EMOJI['warning']} Уже отправлено.", show_alert=True)
    cursor.execute("INSERT INTO payments (user_id, admin_id, payment_date, confirmed) VALUES (?, ?, ?, FALSE)", (user_id, admin_id, today_str))
    conn.commit()
    conn.close()
    await callback.message.edit_reply_markup()
    await callback.message.edit_text(callback.message.html_text + f"\n\n{EMOJI['success']} <b>Отправлено!</b>", parse_mode='HTML')
    user_name = callback.from_user.full_name or "Без имени"
    username = callback.from_user.username
    custom_name = get_user_custom_name(user_id, admin_id)
    admin_text = (
        f"{EMOJI['money']} <b>Новое подтверждение!</b>\n"
        f"{format_divider()}"
        f"{format_user_info(user_id, user_name, username, custom_name=custom_name)}\n\n"
        f"{EMOJI['calendar']} Дата: <b>{datetime.now().strftime('%d.%m.%Y')}</b>\n"
        f"{EMOJI['clock']} Время: <b>{datetime.now().strftime('%H:%M')}</b>"
    )
    try:
        await bot.send_message(admin_id, admin_text, reply_markup=get_admin_payment_confirmation_keyboard(user_id), parse_mode='HTML')
    except Exception as e:
        logging.error(f"Ошибка отправки уведомления админу {admin_id}: {e}")
    await callback.answer("Отправлено")

@dp.callback_query(F.data.regexp(r"^confirm_(\d+)$"))
async def confirm_payment(callback: CallbackQuery):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[1])
    conn = get_db_connection()
    cursor = conn.cursor()
    if not _confirm_latest_unconfirmed_payment(cursor, user_id, callback.from_user.id, datetime.now()):
        conn.close()
        return await callback.answer("Уже обработано.", show_alert=True)
    cursor.execute("DELETE FROM pending_payments WHERE user_id=? AND admin_id=?", (user_id, callback.from_user.id))
    conn.commit()
    conn.close()
    await callback.message.edit_text(callback.message.html_text + f"\n\n{EMOJI['success']} <b>ПОДТВЕРЖДЕН</b>", parse_mode='HTML')
    try: await bot.send_message(user_id, f"{EMOJI['success']} <b>Платеж подтвержден!</b>", parse_mode='HTML')
    except: pass
    await callback.answer("Подтверждено")

@dp.callback_query(F.data.regexp(r"^reject_(\d+)$"))
async def reject_payment(callback: CallbackQuery):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[1])
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM payments WHERE user_id=? AND admin_id=? AND confirmed=FALSE ORDER BY id DESC LIMIT 1", (user_id, callback.from_user.id))
    row = cursor.fetchone()
    if not row:
        conn.close()
        return await callback.answer("Уже обработано.", show_alert=True)
    cursor.execute("DELETE FROM payments WHERE id=?", (row[0],))
    conn.commit()
    conn.close()
    await callback.message.edit_text(callback.message.html_text + f"\n\n{EMOJI['error']} <b>ОТКЛОНЕН</b>", parse_mode='HTML')
    await callback.answer("Отклонено")

@dp.callback_query(F.data.startswith("contact_admin_"))
async def contact_admin_from_rejection(callback: CallbackQuery, state: FSMContext):
    admin_id = int(callback.data.split("_")[2])
    user_id = callback.from_user.id
    start_chat_session(user_id, admin_id)
    await state.set_state(UserStates.chatting_with_admin)
    await state.update_data(admin_id=admin_id)
    await callback.message.answer(f"{EMOJI['chat']} <b>Чат начат</b>", reply_markup=get_back_keyboard(), parse_mode='HTML')
    await callback.answer()

@dp.callback_query(F.data == "use_default_msg")
async def use_default_message_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id): return
    data = await state.get_data()
    _, msg, _ = get_admin_settings(callback.from_user.id)
    await complete_user_addition(callback.from_user.id, data['user_id'], data['day'], data['time'], msg, state, callback.message)

@dp.callback_query(F.data == "enter_custom_msg")
async def enter_custom_message_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id): return
    await state.set_state(AdminStates.waiting_message)
    await bot.send_message(callback.from_user.id, "Введите текст:", reply_markup=get_cancel_keyboard())

@dp.callback_query(F.data.startswith("add_new_user_"))
async def add_new_user_callback(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id): return
    user_id = int(callback.data.split("_")[3])
    if get_admin_for_user(user_id): return await callback.answer("Уже привязан", show_alert=True)
    await state.update_data(user_id=user_id)
    await state.set_state(AdminStates.waiting_day)
    await bot.send_message(callback.from_user.id, f"{EMOJI['calendar']} Введите день (1-31):", reply_markup=get_cancel_keyboard())

async def setup_bot_commands():
    await bot.set_my_commands([BotCommand(command="start", description=f"{EMOJI['rocket']} Старт")])

@dp.message()
async def handle_unknown_message(message: Message, state: FSMContext):
    if await state.get_state(): return
    user_id = message.from_user.id
    if not is_admin(user_id):
        admin_id = get_admin_for_user(user_id)
        if admin_id and is_chat_active(user_id, admin_id):
            try:
                _, _, show_notifications = get_admin_settings(admin_id)
                if show_notifications:
                    custom_name = get_user_custom_name(user_id, admin_id)
                    user_info = format_user_info(user_id, message.from_user.full_name, message.from_user.username, custom_name=custom_name)
                    txt = f"{EMOJI['chat']} <b>Сообщение от пользователя</b>\n{user_info}\n\n"
                    if message.text:
                        await bot.send_message(admin_id, txt + escape_html(message.text), parse_mode='HTML')
                    else:
                        await bot.send_message(admin_id, txt + "[Медиафайл]", parse_mode='HTML')
                await message.answer(f"{EMOJI['success']} Доставлено")
                return
            except Exception as e:
                logging.error(f"Ошибка пересылки сообщения админу: {e}")
    if is_admin(user_id): await message.answer("Используйте меню.", reply_markup=get_mixed_keyboard(True))
    else: await message.answer("Используйте меню.", reply_markup=get_user_keyboard())

async def main():
    init_db()
    for a in ADMINS: create_admin_settings(a)
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT user_id, admin_id, payment_day, payment_time, payment_message FROM user_admin_links')
    for uid, aid, day, time, msg in cursor.fetchall():
        try:
            h, m = map(int, time.split(':'))
            scheduler.add_job(send_payment_reminder, CronTrigger(day=day, hour=h, minute=m), args=[uid, aid, msg], id=f"payment_{uid}_{aid}", replace_existing=True)
        except: pass
    conn.close()
    scheduler.add_job(check_overdue_payments, IntervalTrigger(minutes=1), id="check_overdue_payments", replace_existing=True)
    scheduler.start()
    await setup_bot_commands()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
