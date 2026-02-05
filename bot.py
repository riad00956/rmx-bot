import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from flask import Flask, request, jsonify, Response
import telebot
from telebot import types
import logging

# Configuration
BOT_TOKEN = os.environ.get("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
ADMIN_IDS = [int(id.strip()) for id in os.environ.get("ADMIN_IDS", "").split(",") if id.strip()]
PORT = 8080
DATABASE_FILE = "telegram_bot.db"

# Flask app and Telegram bot
app = Flask(__name__)
bot = telebot.TeleBot(BOT_TOKEN)

# Database setup
def init_database():
    """Initialize SQLite database with required tables"""
    conn = sqlite3.connect(DATABASE_FILE, check_same_thread=False)
    cursor = conn.cursor()
    
    # Users table (stores regular users)
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        username TEXT,
        first_name TEXT,
        last_name TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    
    # Blocked users table
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS blocked_users (
        user_id INTEGER PRIMARY KEY,
        blocked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    
    # Active chats table (for admin-user conversations)
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS active_chats (
        admin_id INTEGER PRIMARY KEY,
        user_id INTEGER,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    
    # Messages table for auto-cleaner
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS messages_to_delete (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER,
        message_id INTEGER,
        delete_at TIMESTAMP,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    
    conn.commit()
    conn.close()

# Database helper functions
class Database:
    @staticmethod
    def execute_query(query: str, params: tuple = (), fetch_one: bool = False, fetch_all: bool = False):
        """Execute SQL query and return results"""
        conn = sqlite3.connect(DATABASE_FILE, check_same_thread=False)
        cursor = conn.cursor()
        cursor.execute(query, params)
        
        if fetch_one:
            result = cursor.fetchone()
        elif fetch_all:
            result = cursor.fetchall()
        else:
            result = None
            
        conn.commit()
        conn.close()
        return result
    
    @staticmethod
    def add_user(user_id: int, first_name: str, username: str = None, last_name: str = None):
        """Add or update user in database"""
        query = '''
        INSERT OR REPLACE INTO users (user_id, username, first_name, last_name)
        VALUES (?, ?, ?, ?)
        '''
        Database.execute_query(query, (user_id, username, first_name, last_name))
    
    @staticmethod
    def is_admin(user_id: int) -> bool:
        """Check if user is admin"""
        return user_id in ADMIN_IDS
    
    @staticmethod
    def is_blocked(user_id: int) -> bool:
        """Check if user is blocked"""
        query = "SELECT 1 FROM blocked_users WHERE user_id = ?"
        result = Database.execute_query(query, (user_id,), fetch_one=True)
        return result is not None
    
    @staticmethod
    def block_user(user_id: int):
        """Block a user"""
        if not Database.is_blocked(user_id):
            query = "INSERT INTO blocked_users (user_id) VALUES (?)"
            Database.execute_query(query, (user_id,))
    
    @staticmethod
    def unblock_user(user_id: int):
        """Unblock a user"""
        query = "DELETE FROM blocked_users WHERE user_id = ?"
        Database.execute_query(query, (user_id,))
    
    @staticmethod
    def get_all_users() -> List[Tuple]:
        """Get all registered users"""
        query = "SELECT user_id, first_name FROM users ORDER BY created_at DESC"
        return Database.execute_query(query, fetch_all=True) or []
    
    @staticmethod
    def set_active_chat(admin_id: int, user_id: int):
        """Set active chat for admin"""
        query = '''
        INSERT OR REPLACE INTO active_chats (admin_id, user_id)
        VALUES (?, ?)
        '''
        Database.execute_query(query, (admin_id, user_id))
    
    @staticmethod
    def get_active_chat(admin_id: int) -> Optional[int]:
        """Get active chat user_id for admin"""
        query = "SELECT user_id FROM active_chats WHERE admin_id = ?"
        result = Database.execute_query(query, (admin_id,), fetch_one=True)
        return result[0] if result else None
    
    @staticmethod
    def clear_active_chat(admin_id: int):
        """Clear active chat for admin"""
        query = "DELETE FROM active_chats WHERE admin_id = ?"
        Database.execute_query(query, (admin_id,))
    
    @staticmethod
    def add_message_to_delete(chat_id: int, message_id: int, delete_after_hours: int = 1):
        """Add message to auto-delete queue"""
        delete_at = datetime.now() + timedelta(hours=delete_after_hours)
        query = '''
        INSERT INTO messages_to_delete (chat_id, message_id, delete_at)
        VALUES (?, ?, ?)
        '''
        Database.execute_query(query, (chat_id, message_id, delete_at.isoformat()))
    
    @staticmethod
    def get_messages_to_delete() -> List[Tuple]:
        """Get messages that should be deleted now"""
        query = "SELECT id, chat_id, message_id FROM messages_to_delete WHERE delete_at <= ?"
        now = datetime.now().isoformat()
        return Database.execute_query(query, (now,), fetch_all=True) or []
    
    @staticmethod
    def delete_message_record(record_id: int):
        """Remove message from delete queue"""
        query = "DELETE FROM messages_to_delete WHERE id = ?"
        Database.execute_query(query, (record_id,))
    
    @staticmethod
    def clear_all_data():
        """Clear all user data (reset)"""
        Database.execute_query("DELETE FROM users")
        Database.execute_query("DELETE FROM blocked_users")
        Database.execute_query("DELETE FROM active_chats")
        Database.execute_query("DELETE FROM messages_to_delete")

# Telegram bot handlers
@bot.message_handler(commands=['start'])
def handle_start(message):
    """Handle /start command"""
    user_id = message.from_user.id
    first_name = message.from_user.first_name
    username = message.from_user.username
    last_name = message.from_user.last_name
    
    is_admin = Database.is_admin(user_id)
    
    if not is_admin:
        Database.add_user(user_id, first_name, username, last_name)
    
    welcome_text = ""
    if is_admin:
        welcome_text = "👨‍💻 <b>এডমিন প্যানেল:</b> /admin লিখুন।"
    else:
        welcome_text = f"👋 <b>হ্যালো {first_name}!</b>\nআমাদের সাপোর্ট বটে মেসেজ লিখুন। আপনার সব মেসেজ ১ ঘণ্টা পর অটো ডিলিট হবে।"
    
    bot.send_message(user_id, welcome_text, parse_mode='HTML')
    
    # Add message to auto-delete queue
    Database.add_message_to_delete(user_id, message.message_id + 1)

@bot.message_handler(commands=['admin'])
def handle_admin(message):
    """Handle /admin command (admin only)"""
    user_id = message.from_user.id
    
    if not Database.is_admin(user_id):
        return
    
    keyboard = types.InlineKeyboardMarkup()
    keyboard.row(
        types.InlineKeyboardButton("👥 ইউজার লিস্ট", callback_data="users"),
        types.InlineKeyboardButton("🧹 সব ডেটা রিসেট", callback_data="cleaner")
    )
    
    bot.send_message(user_id, "📊 <b>অ্যাডমিন কন্ট্রোল প্যানেল</b>", 
                     parse_mode='HTML', reply_markup=keyboard)
    
    # Add message to auto-delete queue
    Database.add_message_to_delete(user_id, message.message_id + 1)

@bot.message_handler(func=lambda message: True)
def handle_all_messages(message):
    """Handle all other messages"""
    user_id = message.from_user.id
    text = message.text
    first_name = message.from_user.first_name
    
    is_admin = Database.is_admin(user_id)
    
    # Check if user is blocked
    if not is_admin and Database.is_blocked(user_id):
        return
    
    # Add user message to auto-delete queue
    Database.add_message_to_delete(user_id, message.message_id)
    
    # User to Admin forwarding
    if not is_admin and text:
        for admin_id in ADMIN_IDS:
            keyboard = types.InlineKeyboardMarkup()
            keyboard.row(types.InlineKeyboardButton("💬 রিপ্লাই দিন", 
                                                   callback_data=f"u_{user_id}"))
            
            forward_text = f"📨 <b>মেসেজ:</b>\n👤 {first_name}\n🆔 <code>{user_id}</code>\n\n📝 {text}"
            sent_msg = bot.send_message(admin_id, forward_text, 
                                        parse_mode='HTML', reply_markup=keyboard)
            
            # Add forwarded message to auto-delete queue
            Database.add_message_to_delete(admin_id, sent_msg.message_id)
    
    # Admin to User forwarding
    elif is_admin and text:
        target_user_id = Database.get_active_chat(user_id)
        if target_user_id:
            # Send to user
            user_msg = bot.send_message(target_user_id, f" <b> </b>\n{text}", parse_mode='HTML')
            
            # Add both messages to auto-delete queue
            Database.add_message_to_delete(user_id, message.message_id)
            Database.add_message_to_delete(target_user_id, user_msg.message_id)

@bot.callback_query_handler(func=lambda call: True)
def handle_callback_query(call):
    """Handle callback queries"""
    admin_id = call.from_user.id
    data = call.data
    
    if not Database.is_admin(admin_id):
        return
    
    if data == "users":
        users = Database.get_all_users()
        if users:
            keyboard = types.InlineKeyboardMarkup()
            for user_id, first_name in users:
                keyboard.row(types.InlineKeyboardButton(f"👤 {first_name}", 
                                                       callback_data=f"u_{user_id}"))
            response_text = "👥 <b>ইউজার লিস্ট:</b>"
        else:
            keyboard = None
            response_text = "ইউজার লিস্ট খালি।"
        
        bot.send_message(admin_id, response_text, 
                         parse_mode='HTML', reply_markup=keyboard)
        
        # Add message to auto-delete queue
        Database.add_message_to_delete(admin_id, call.message.message_id + 1)
    
    elif data.startswith("u_"):
        target_user_id = int(data[2:])
        Database.set_active_chat(admin_id, target_user_id)
        
        is_blocked = Database.is_blocked(target_user_id)
        keyboard = types.InlineKeyboardMarkup()
        button_text = "✅ Unblock" if is_blocked else "🚫 Block"
        keyboard.row(types.InlineKeyboardButton(button_text, 
                                               callback_data=f"toggle_{target_user_id}"))
        
        response_text = f"✅ ইউজার <code>{target_user_id}</code> সিলেক্ট হয়েছে। এখন যা লিখবেন তার কাছে যাবে।"
        bot.send_message(admin_id, response_text, 
                         parse_mode='HTML', reply_markup=keyboard)
        
        # Add message to auto-delete queue
        Database.add_message_to_delete(admin_id, call.message.message_id + 1)
    
    elif data.startswith("toggle_"):
        target_user_id = int(data.split("_")[1])
        is_blocked = Database.is_blocked(target_user_id)
        
        if is_blocked:
            Database.unblock_user(target_user_id)
            response_text = "✅ আনব্লক হয়েছে।"
        else:
            Database.block_user(target_user_id)
            response_text = "🚫 ব্লক হয়েছে।"
        
        bot.answer_callback_query(call.id, response_text)
        
        # Update the message
        keyboard = types.InlineKeyboardMarkup()
        new_button_text = "🚫 Block" if not is_blocked else "✅ Unblock"
        keyboard.row(types.InlineKeyboardButton(new_button_text, 
                                               callback_data=f"toggle_{target_user_id}"))
        
        bot.edit_message_reply_markup(chat_id=admin_id, 
                                      message_id=call.message.message_id,
                                      reply_markup=keyboard)
    
    elif data == "cleaner":
        Database.clear_all_data()
        bot.send_message(admin_id, "🧹 সব ডেটা রিসেট করা হয়েছে।")
        
        # Add message to auto-delete queue
        Database.add_message_to_delete(admin_id, call.message.message_id + 1)
    
    # Answer callback query
    bot.answer_callback_query(call.id)

# Flask routes for webhook
@app.route('/webhook', methods=['POST', 'GET'])
def webhook():
    """Webhook endpoint for Telegram"""
    if request.method == 'GET':
        return '🤖 Bot Active'
    
    if request.method == 'POST':
        try:
            update = request.get_json()
            # Process update with bot
            bot.process_new_updates([telebot.types.Update.de_json(update)])
            return jsonify({"status": "ok"})
        except Exception as e:
            print(f"Error processing update: {e}")
            return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/')
def index():
    """Root endpoint"""
    return '🤖 Telegram Bot is Running!'

# Auto-cleaner thread
def auto_cleaner():
    """Background thread to auto-delete messages"""
    while True:
        try:
            messages = Database.get_messages_to_delete()
            for msg_id, chat_id, message_id in messages:
                try:
                    bot.delete_message(chat_id, message_id)
                except Exception as e:
                    print(f"Failed to delete message {message_id} from {chat_id}: {e}")
                
                # Remove from database
                Database.delete_message_record(msg_id)
            
            # Sleep for 1 minute
            time.sleep(60)
        except Exception as e:
            print(f"Error in auto-cleaner: {e}")
            time.sleep(60)

# Initialize and start
def main():
    """Main function to initialize and start the bot"""
    print("Initializing database...")
    init_database()
    
    print("Starting auto-cleaner thread...")
    cleaner_thread = threading.Thread(target=auto_cleaner, daemon=True)
    cleaner_thread.start()
    
    print(f"Bot is starting on port {PORT}...")
    print(f"Admin IDs: {ADMIN_IDS}")
    
    # Set webhook (you might need to adjust the URL)
    # bot.remove_webhook()
    # bot.set_webhook(url=f"https://your-domain.com/webhook")
    
    # For polling (development) - comment out for production with webhook
    # bot.polling(none_stop=True)
    
    # For Flask (production with webhook)
    app.run(host='0.0.0.0', port=PORT, debug=False)

if __name__ == "__main__":
    main()
