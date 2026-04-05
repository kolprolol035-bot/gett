import vk_api
from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType
from vk_api.keyboard import VkKeyboard, VkKeyboardColor
import pyodbc
import re
import time
from datetime import datetime
from functools import wraps

# ========== НАСТРОЙКИ ==========
VK_TOKEN = "vk1.a.JfQYO98XK7OY13qrDBwjQtKBUWIX3MP6AqPTlw7DT6Z8_-tIzzwxgOZKq7d4lvW4FE_jWfjUPmeN3tUV6RqqVz304_ipl7Dul3UaMqL7E2TbsNtOgNlOnp2jOfZkDWFY59GBm6H4YHP3mjbDWzcYqFSC2Dj-0MT5QN373HXe9k0HzGjtYziLq9xU90GMLosEEsk_7kpEjzjwy14fPIrixQ"

# ID группы (число из адреса vk.com/clubXXXXX)
GROUP_ID = 237230674  # ⚠️ ЗАМЕНИ НА СВОЙ ID ГРУППЫ

# ID администраторов (числа)
ADMIN_IDS = [535030936]  # ⚠️ ЗАМЕНИ НА СВОЙ VK ID

# Подключение к MS SQL
DB_CONFIG = (
    "DRIVER={ODBC Driver 17 for SQL Server};"
    "SERVER=localhost;"
    "DATABASE=workout_bot;"
    "Trusted_Connection=yes;"
)

# ========== СОСТОЯНИЯ ПОЛЬЗОВАТЕЛЕЙ (для диалогов) ==========
# Храним временные состояния: ожидание ввода текста
user_states = {}  # {user_id: 'waiting_plan' или 'waiting_achievement'}

# ========== ДЕКОРАТОР ДЛЯ ПОВТОРНЫХ ПОПЫТОК ==========
def retry_on_connection_error(max_retries=3, delay=2):
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            for attempt in range(max_retries):
                try:
                    return func(*args, **kwargs)
                except (ConnectionResetError, ConnectionError, 
                        vk_api.exceptions.ApiHttpError) as e:
                    print(f"⚠️ Ошибка соединения (попытка {attempt + 1}/{max_retries}): {e}")
                    if attempt < max_retries - 1:
                        time.sleep(delay)
                    else:
                        raise
            return None
        return wrapper
    return decorator

# ========== СОЗДАНИЕ КЛАВИАТУР ==========
def get_main_keyboard(role='user'):
    """Главная клавиатура для обычного пользователя или админа"""
    keyboard = VkKeyboard(one_time=False)
    
    # Первый ряд
    keyboard.add_button('🏋️ Моя тренировка', color=VkKeyboardColor.PRIMARY)
    keyboard.add_button('📝 Изменить план', color=VkKeyboardColor.SECONDARY)
    
    # Второй ряд
    keyboard.add_line()
    keyboard.add_button('🏆 Добавить достижение', color=VkKeyboardColor.PRIMARY)
    keyboard.add_button('📊 Моя статистика', color=VkKeyboardColor.SECONDARY)
    
    # Третий ряд
    keyboard.add_line()
    keyboard.add_button('🏅 Топ пользователей', color=VkKeyboardColor.PRIMARY)
    keyboard.add_button('❓ Помощь', color=VkKeyboardColor.SECONDARY)
    
    # Четвёртый ряд (только для админа)
    if role == 'admin':
        keyboard.add_line()
        keyboard.add_button('👑 Админ панель', color=VkKeyboardColor.NEGATIVE)
    
    return keyboard

def get_admin_keyboard():
    """Клавиатура администратора"""
    keyboard = VkKeyboard(one_time=False)
    
    keyboard.add_button('👥 Список пользователей', color=VkKeyboardColor.PRIMARY)
    keyboard.add_button('📊 Статистика бота', color=VkKeyboardColor.SECONDARY)
    
    keyboard.add_line()
    keyboard.add_button('📝 Назначить план', color=VkKeyboardColor.PRIMARY)
    keyboard.add_button('🗑️ Сбросить план', color=VkKeyboardColor.NEGATIVE)
    
    keyboard.add_line()
    keyboard.add_button('🔙 Назад в главное меню', color=VkKeyboardColor.SECONDARY)
    
    return keyboard

def get_cancel_keyboard():
    """Клавиатура с кнопкой отмены"""
    keyboard = VkKeyboard(one_time=True)
    keyboard.add_button('❌ Отмена', color=VkKeyboardColor.NEGATIVE)
    return keyboard

# ========== РАБОТА С БД ==========
def get_db_connection():
    return pyodbc.connect(DB_CONFIG)

def init_db():
    """Создаёт таблицы, если их нет"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # Таблица пользователей
    cursor.execute("""
        IF NOT EXISTS (SELECT * FROM sysobjects WHERE name='users' AND xtype='U')
        CREATE TABLE users (
            vk_id INT PRIMARY KEY,
            full_name NVARCHAR(100),
            training_plan NVARCHAR(MAX) NULL,
            role NVARCHAR(20) DEFAULT 'user',
            registered_at DATETIME DEFAULT GETDATE()
        )
    """)
    
    # Таблица достижений
    cursor.execute("""
        IF NOT EXISTS (SELECT * FROM sysobjects WHERE name='achievements' AND xtype='U')
        CREATE TABLE achievements (
            id INT IDENTITY(1,1) PRIMARY KEY,
            vk_id INT FOREIGN KEY REFERENCES users(vk_id),
            achievement_text NVARCHAR(500),
            created_at DATETIME DEFAULT GETDATE()
        )
    """)
    
    conn.commit()
    conn.close()

def register_user(vk_id, full_name):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT vk_id FROM users WHERE vk_id = ?", (vk_id,))
        if not cursor.fetchone():
            role = 'admin' if vk_id in ADMIN_IDS else 'user'
            cursor.execute(
                "INSERT INTO users (vk_id, full_name, role) VALUES (?, ?, ?)",
                (vk_id, full_name, role)
            )
            conn.commit()
            conn.close()
            return True
        conn.close()
    except Exception as e:
        print(f"❌ Ошибка БД: {e}")
        return False
    return False

def get_user(vk_id):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT full_name, training_plan, role FROM users WHERE vk_id = ?",
            (vk_id,)
        )
        row = cursor.fetchone()
        conn.close()
        return row
    except Exception as e:
        print(f"❌ Ошибка БД: {e}")
        return None

def update_plan(vk_id, new_plan):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE users SET training_plan = ? WHERE vk_id = ?",
            (new_plan, vk_id)
        )
        conn.commit()
        conn.close()
        return True
    except Exception as e:
        print(f"❌ Ошибка БД: {e}")
        return False

def get_all_users():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT vk_id, full_name, training_plan, role FROM users ORDER BY vk_id")
        rows = cursor.fetchall()
        conn.close()
        return rows
    except Exception as e:
        print(f"❌ Ошибка БД: {e}")
        return []

def set_user_plan_by_admin(target_vk_id, plan_text):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE users SET training_plan = ? WHERE vk_id = ?",
            (plan_text, target_vk_id)
        )
        conn.commit()
        conn.close()
        return True
    except Exception as e:
        print(f"❌ Ошибка БД: {e}")
        return False

def clear_user_plan(target_vk_id):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE users SET training_plan = NULL WHERE vk_id = ?",
            (target_vk_id,)
        )
        conn.commit()
        conn.close()
        return True
    except Exception as e:
        print(f"❌ Ошибка БД: {e}")
        return False

def add_achievement(vk_id, achievement_text):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO achievements (vk_id, achievement_text) VALUES (?, ?)",
            (vk_id, achievement_text)
        )
        conn.commit()
        conn.close()
        return True
    except Exception as e:
        print(f"❌ Ошибка БД: {e}")
        return False

def get_achievements(vk_id):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, achievement_text, created_at FROM achievements WHERE vk_id = ? ORDER BY created_at DESC",
            (vk_id,)
        )
        rows = cursor.fetchall()
        conn.close()
        return rows
    except Exception as e:
        print(f"❌ Ошибка БД: {e}")
        return []

def delete_achievement(vk_id, achievement_id):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM achievements WHERE id = ? AND vk_id = ?",
            (achievement_id, vk_id)
        )
        conn.commit()
        affected = cursor.rowcount
        conn.close()
        return affected > 0
    except Exception as e:
        print(f"❌ Ошибка БД: {e}")
        return False

def get_top_users(limit=10):
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT u.vk_id, u.full_name, COUNT(a.id) as achievements_count
            FROM users u
            LEFT JOIN achievements a ON u.vk_id = a.vk_id
            GROUP BY u.vk_id, u.full_name
            ORDER BY achievements_count DESC
        """)
        rows = cursor.fetchall()
        conn.close()
        return rows[:limit]
    except Exception as e:
        print(f"❌ Ошибка БД: {e}")
        return []

def get_bot_statistics():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM users")
        total_users = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM achievements")
        total_achievements = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM users WHERE training_plan IS NOT NULL")
        users_with_plan = cursor.fetchone()[0]
        conn.close()
        return {
            'total_users': total_users,
            'total_achievements': total_achievements,
            'users_with_plan': users_with_plan
        }
    except Exception as e:
        print(f"❌ Ошибка БД: {e}")
        return None

def get_user_by_mention(mention_text):
    """Извлекает ID пользователя из упоминания"""
    match = re.search(r"\[id(\d+)\|.+?\]", mention_text)
    if match:
        return int(match.group(1))
    return None

# ========== ОТПРАВКА СООБЩЕНИЙ ==========
@retry_on_connection_error(max_retries=3, delay=1)
def send_message(vk, peer_id, message, keyboard=None):
    """Отправка сообщения с клавиатурой"""
    params = {
        'peer_id': peer_id,
        'message': message,
        'random_id': int(time.time() * 1000)
    }
    if keyboard:
        params['keyboard'] = keyboard.get_keyboard()
    
    vk.messages.send(**params)

def safe_send_message(vk, peer_id, message, keyboard=None):
    try:
        send_message(vk, peer_id, message, keyboard)
        return True
    except Exception as e:
        print(f"❌ Ошибка отправки: {e}")
        return False

# ========== ОБРАБОТЧИК СООБЩЕНИЙ ==========
def handle_message(vk, event):
    try:
        msg = event.object.message
        user_id = msg['from_id']
        text = msg['text'].strip()
        peer_id = msg['peer_id']
        
        print(f"📩 Получено от {user_id}: {text}")
        
        # Проверяем состояние пользователя (ожидание ввода)
        if user_id in user_states:
            state = user_states[user_id]
            
            if text == "❌ Отмена":
                del user_states[user_id]
                user = get_user(user_id)
                role = user[2] if user else 'user'
                safe_send_message(vk, peer_id, "❌ Действие отменено", get_main_keyboard(role))
                return
            
            if state == 'waiting_plan':
                if update_plan(user_id, text):
                    safe_send_message(vk, peer_id, f"✅ План тренировок обновлён!\n\n{text}", get_main_keyboard('admin' if user_id in ADMIN_IDS else 'user'))
                else:
                    safe_send_message(vk, peer_id, "❌ Ошибка при сохранении плана", get_main_keyboard('admin' if user_id in ADMIN_IDS else 'user'))
                del user_states[user_id]
                return
            
            elif state == 'waiting_achievement':
                if add_achievement(user_id, text):
                    safe_send_message(vk, peer_id, f"🏆 Достижение добавлено!\n\n{text}\n\nПродолжай в том же духе! 💪", get_main_keyboard('admin' if user_id in ADMIN_IDS else 'user'))
                else:
                    safe_send_message(vk, peer_id, "❌ Ошибка при сохранении достижения", get_main_keyboard('admin' if user_id in ADMIN_IDS else 'user'))
                del user_states[user_id]
                return
            
            elif state == 'waiting_admin_plan':
                # Ожидание ввода плана для другого пользователя
                # Формат: id пользователя|текст плана
                parts = text.split('|', 1)
                if len(parts) == 2:
                    target_id = int(parts[0])
                    plan_text = parts[1]
                    if set_user_plan_by_admin(target_id, plan_text):
                        safe_send_message(vk, peer_id, f"✅ План назначен пользователю id{target_id}:\n\n{plan_text}", get_admin_keyboard())
                    else:
                        safe_send_message(vk, peer_id, "❌ Ошибка при назначении плана", get_admin_keyboard())
                else:
                    safe_send_message(vk, peer_id, "❌ Неверный формат. Используй: ID пользователя | текст плана", get_admin_keyboard())
                del user_states[user_id]
                return
            
            elif state == 'waiting_admin_clear':
                # Ожидание ввода ID пользователя для сброса плана
                try:
                    target_id = int(text)
                    if clear_user_plan(target_id):
                        safe_send_message(vk, peer_id, f"🗑️ План для пользователя id{target_id} сброшен", get_admin_keyboard())
                    else:
                        safe_send_message(vk, peer_id, "❌ Ошибка при сбросе плана", get_admin_keyboard())
                except ValueError:
                    safe_send_message(vk, peer_id, "❌ Введи числовой ID пользователя", get_admin_keyboard())
                del user_states[user_id]
                return
        
        # Регистрация нового пользователя
        user = get_user(user_id)
        if not user:
            user_info = vk.users.get(user_ids=user_id)[0]
            full_name = f"{user_info['first_name']} {user_info['last_name']}"
            register_user(user_id, full_name)
            user = get_user(user_id)
            
            role = 'admin' if user_id in ADMIN_IDS else 'user'
            safe_send_message(vk, peer_id, 
                f"✅ Привет, {full_name}! Я бот для тренировок 💪\n\nВыбери действие на клавиатуре:",
                get_main_keyboard(role))
            return
        
        full_name, training_plan, role = user
        
        # --- Обработка кнопок ---
        
        # Главное меню
        if text == "🏋️ Моя тренировка":
            if training_plan:
                safe_send_message(vk, peer_id, f"🏋️ Твой план тренировок:\n\n{training_plan}", get_main_keyboard(role))
            else:
                safe_send_message(vk, peer_id, "❌ У тебя пока нет плана тренировок.\nНажми '📝 Изменить план' чтобы добавить", get_main_keyboard(role))
        
        elif text == "📝 Изменить план":
            user_states[user_id] = 'waiting_plan'
            safe_send_message(vk, peer_id, "📝 Напиши свой новый план тренировок:\n\n(Например: Присед 3x10, жим лёжа 3x8, пресс 3x15)", get_cancel_keyboard())
        
        elif text == "🏆 Добавить достижение":
            user_states[user_id] = 'waiting_achievement'
            safe_send_message(vk, peer_id, "🏆 Напиши своё достижение:\n\n(Например: Пробежал 5 км за 25 минут)", get_cancel_keyboard())
        
        elif text == "📊 Моя статистика":
            achievements = get_achievements(user_id)
            if not achievements:
                safe_send_message(vk, peer_id, "📊 У тебя пока нет достижений. Нажми '🏆 Добавить достижение' чтобы добавить первое!", get_main_keyboard(role))
            else:
                msg_text = f"🏆 ТВОИ ДОСТИЖЕНИЯ ({len(achievements)}):\n\n"
                for idx, (aid, ach_text, created_at) in enumerate(achievements[:10], 1):
                    date_str = created_at.strftime("%d.%m.%Y") if created_at else "недавно"
                    msg_text += f"{idx}. {ach_text}\n   📅 {date_str}\n"
                
                if len(achievements) > 10:
                    msg_text += f"\n... и ещё {len(achievements) - 10} достижений"
                
                msg_text += "\n\n💡 Чтобы удалить достижение, напиши: Удалить [номер]"
                safe_send_message(vk, peer_id, msg_text, get_main_keyboard(role))
        
        elif text == "🏅 Топ пользователей":
            top_users = get_top_users(10)
            if not top_users or all(count == 0 for _, _, count in top_users):
                safe_send_message(vk, peer_id, "📊 Пока нет достижений ни у кого. Будь первым! 🏆", get_main_keyboard(role))
            else:
                msg_text = "🏆 ТОП ПОЛЬЗОВАТЕЛЕЙ ПО ДОСТИЖЕНИЯМ:\n\n"
                for idx, (uid, name, count) in enumerate(top_users, 1):
                    medal = "🥇" if idx == 1 else "🥈" if idx == 2 else "🥉" if idx == 3 else f"{idx}."
                    msg_text += f"{medal} {name} — {count} достиж.\n"
                safe_send_message(vk, peer_id, msg_text, get_main_keyboard(role))
        
        elif text == "❓ Помощь":
            help_text = """📚 *ПОМОЩЬ ПО КНОПКАМ*

🏋️ *Моя тренировка* - показать текущий план
📝 *Изменить план* - установить новый план
🏆 *Добавить достижение* - записать спортивное достижение
📊 *Моя статистика* - все твои достижения
🏅 *Топ пользователей* - рейтинг по достижениям

💡 *Дополнительные команды:*
• Удалить [номер] - удалить достижение по номеру

👑 *Если вы админ*, доступна кнопка "Админ панель" """
            safe_send_message(vk, peer_id, help_text, get_main_keyboard(role))
        
        # Админ панель
        elif text == "👑 Админ панель" and role == "admin":
            safe_send_message(vk, peer_id, "👑 Панель администратора\n\nВыбери действие:", get_admin_keyboard())
        
        elif text == "🔙 Назад в главное меню":
            safe_send_message(vk, peer_id, "🔙 Главное меню:", get_main_keyboard(role))
        
        elif text == "👥 Список пользователей" and role == "admin":
            users = get_all_users()
            if not users:
                safe_send_message(vk, peer_id, "📋 Пользователей пока нет", get_admin_keyboard())
                return
            
            msg_text = "📋 СПИСОК ПОЛЬЗОВАТЕЛЕЙ:\n\n"
            for uid, name, plan, r in users:
                plan_status = "✅" if plan else "❌"
                admin_mark = " 👑" if uid in ADMIN_IDS else ""
                msg_text += f"{name}{admin_mark} (id:{uid})\n   План: {plan_status}\n\n"
                
                if len(msg_text) > 3500:
                    safe_send_message(vk, peer_id, msg_text, get_admin_keyboard())
                    msg_text = ""
            
            if msg_text:
                safe_send_message(vk, peer_id, msg_text, get_admin_keyboard())
        
        elif text == "📊 Статистика бота" and role == "admin":
            stats = get_bot_statistics()
            if stats:
                msg_text = f"""📊 СТАТИСТИКА БОТА

👥 Всего пользователей: {stats['total_users']}
🏆 Всего достижений: {stats['total_achievements']}
📋 Пользователей с планом: {stats['users_with_plan']}

💪 Средняя активность: {stats['total_achievements'] / max(1, stats['total_users']):.1f} достиж./пользователя"""
                safe_send_message(vk, peer_id, msg_text, get_admin_keyboard())
            else:
                safe_send_message(vk, peer_id, "❌ Ошибка получения статистики", get_admin_keyboard())
        
        elif text == "📝 Назначить план" and role == "admin":
            user_states[user_id] = 'waiting_admin_plan'
            safe_send_message(vk, peer_id, "📝 Назначить план пользователю\n\nВведи в формате:\nID пользователя | текст плана\n\nПример:\n123456789 | Приседать 100 раз в день", get_cancel_keyboard())
        
        elif text == "🗑️ Сбросить план" and role == "admin":
            user_states[user_id] = 'waiting_admin_clear'
            safe_send_message(vk, peer_id, "🗑️ Сбросить план пользователя\n\nВведи числовой ID пользователя:\n\nПример:\n123456789", get_cancel_keyboard())
        
        # Удаление достижения (текстовая команда)
        elif text.lower().startswith("удалить"):
            parts = text.split()
            if len(parts) >= 2:
                try:
                    achievement_num = int(parts[1])
                    achievements = get_achievements(user_id)
                    
                    if 1 <= achievement_num <= len(achievements):
                        achievement_id = achievements[achievement_num - 1][0]
                        achievement_text = achievements[achievement_num - 1][1]
                        
                        if delete_achievement(user_id, achievement_id):
                            safe_send_message(vk, peer_id, f"🗑️ Достижение удалено:\n\n{achievement_text}", get_main_keyboard(role))
                        else:
                            safe_send_message(vk, peer_id, "❌ Ошибка при удалении", get_main_keyboard(role))
                    else:
                        safe_send_message(vk, peer_id, f"❌ Достижения с номером {achievement_num} не найдено", get_main_keyboard(role))
                except ValueError:
                    safe_send_message(vk, peer_id, "❌ Напиши: Удалить [номер]", get_main_keyboard(role))
            else:
                safe_send_message(vk, peer_id, "❌ Чтобы удалить достижение, напиши:\nУдалить [номер]\n\nНомер можно посмотреть в 'Моя статистика'", get_main_keyboard(role))
        
        else:
            safe_send_message(vk, peer_id, "❓ Неизвестная команда\n\nИспользуй кнопки на клавиатуре 👇", get_main_keyboard(role))
    
    except Exception as e:
        print(f"❌ Ошибка: {e}")
        import traceback
        traceback.print_exc()

# ========== ЗАПУСК БОТА ==========
def main():
    try:
        init_db()
        print("✅ База данных подключена")
    except Exception as e:
        print(f"❌ Ошибка БД: {e}")
        return
    
    try:
        vk_session = vk_api.VkApi(token=VK_TOKEN)
        vk = vk_session.get_api()
        print("✅ Авторизация ВК успешна")
    except Exception as e:
        print(f"❌ Ошибка авторизации: {e}")
        return
    
    try:
        longpoll = VkBotLongPoll(vk_session, GROUP_ID)
        print(f"✅ Бот запущен!")
        print(f"📱 Group ID: {GROUP_ID}")
        print(f"👑 Администраторы: {ADMIN_IDS}")
        print("🎧 Слушаю сообщения...")
        print("\n📱 Бот использует КНОПКИ! Напиши любое сообщение в группу, появится клавиатура.\n")
    except Exception as e:
        print(f"❌ Ошибка Long Poll: {e}")
        return
    
    while True:
        try:
            for event in longpoll.listen():
                if event.type == VkBotEventType.MESSAGE_NEW:
                    try:
                        handle_message(vk, event)
                    except Exception as e:
                        print(f"❌ Ошибка обработки: {e}")
        except (ConnectionResetError, ConnectionError, vk_api.exceptions.ApiHttpError) as e:
            print(f"⚠️ Потеря соединения: {e}")
            print("🔄 Переподключение через 5 секунд...")
            time.sleep(5)
            continue
        except Exception as e:
            print(f"❌ Ошибка: {e}")
            time.sleep(10)
            continue

if __name__ == "__main__":
    main()
