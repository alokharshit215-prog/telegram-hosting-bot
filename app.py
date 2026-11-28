import asyncio
import ast
import html
import venv
import shutil
import os
import sys
import logging
import subprocess
import re
import psutil
import sqlite3
import hashlib
import json
import zipfile
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile
from aiogram.fsm.storage.memory import MemoryStorage
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TOKEN = os.getenv('BOT_TOKEN')
OWNER_ID_STR = os.getenv('OWNER_ID')
ADMIN_ID_STR = os.getenv('ADMIN_ID')
YOUR_USERNAME = os.getenv('YOUR_USERNAME')
UPDATE_CHANNEL = os.getenv('UPDATE_CHANNEL')

if not TOKEN:
    logger.error("BOT_TOKEN not found in environment variables!")
    raise ValueError("BOT_TOKEN is required. Please set it in .env file or environment variables.")

if not OWNER_ID_STR or not ADMIN_ID_STR:
    logger.error("OWNER_ID or ADMIN_ID not found in environment variables!")
    raise ValueError("OWNER_ID and ADMIN_ID are required. Please set them in .env file.")

try:
    OWNER_ID = int(OWNER_ID_STR)
    ADMIN_ID = int(ADMIN_ID_STR)
except ValueError:
    logger.error("OWNER_ID or ADMIN_ID must be valid integers!")
    raise

YOUR_USERNAME = os.getenv('YOUR_USERNAME', '@your_username')
UPDATE_CHANNEL = os.getenv('UPDATE_CHANNEL', 'https://t.me/your_channel')
YOUTUBE_CHANNEL = os.getenv('YOUTUBE_CHANNEL', '')
CHANNEL_USERNAME = '@' + UPDATE_CHANNEL.rstrip('/').split('/')[-1]

BASE_DIR = Path(__file__).parent.absolute()
UPLOAD_BOTS_DIR = BASE_DIR / 'upload_bots'
IROTECH_DIR = BASE_DIR / 'inf'
DATABASE_PATH = IROTECH_DIR / 'bot_data.db'

FREE_USER_LIMIT = float('inf')
SUBSCRIBED_USER_LIMIT = float('inf')
ADMIN_LIMIT = 999
OWNER_LIMIT = float('inf')

UPLOAD_BOTS_DIR.mkdir(parents=True, exist_ok=True)
IROTECH_DIR.mkdir(exist_ok=True)

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())
BOT_START_TIME = datetime.now()

bot_scripts = {}
pending_uploads = {}
user_subscriptions = {}
user_files = {}
user_favorites = {}
banned_users = set()
active_users = set()
admin_ids = {ADMIN_ID, OWNER_ID}
bot_locked = False
bot_stats = {'total_uploads': 0, 'total_downloads': 0, 'total_runs': 0}

def migrate_db():
    logger.info("Running database migrations...")
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()

        c.execute("PRAGMA table_info(user_files)")
        columns = [row[1] for row in c.fetchall()]
        if 'upload_date' not in columns:
            logger.info("Adding upload_date column to user_files table...")
            c.execute('ALTER TABLE user_files ADD COLUMN upload_date TEXT')
            logger.info("upload_date column added successfully.")

        c.execute("PRAGMA table_info(active_users)")
        columns = [row[1] for row in c.fetchall()]
        if 'join_date' not in columns:
            logger.info("Adding join_date column to active_users table...")
            c.execute('ALTER TABLE active_users ADD COLUMN join_date TEXT')
            logger.info("join_date column added successfully.")
        if 'last_active' not in columns:
            logger.info("Adding last_active column to active_users table...")
            c.execute('ALTER TABLE active_users ADD COLUMN last_active TEXT')
            logger.info("last_active column added successfully.")

        conn.commit()
        conn.close()
        logger.info("Database migrations completed successfully.")
    except Exception as e:
        logger.error(f"Database migration error: {e}", exc_info=True)

def init_db():
    logger.info(f"Initializing database at: {DATABASE_PATH}")
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS subscriptions
                     (user_id INTEGER PRIMARY KEY, expiry TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS user_files
                     (user_id INTEGER, file_name TEXT, file_type TEXT, upload_date TEXT,
                      PRIMARY KEY (user_id, file_name))''')
        c.execute('''CREATE TABLE IF NOT EXISTS active_users
                     (user_id INTEGER PRIMARY KEY, join_date TEXT, last_active TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS admins
                     (user_id INTEGER PRIMARY KEY)''')
        c.execute('''CREATE TABLE IF NOT EXISTS banned_users
                     (user_id INTEGER PRIMARY KEY, banned_date TEXT, reason TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS favorites
                     (user_id INTEGER, file_name TEXT, PRIMARY KEY (user_id, file_name))''')
        c.execute('''CREATE TABLE IF NOT EXISTS bot_stats
                     (stat_name TEXT PRIMARY KEY, stat_value INTEGER)''')

        c.execute('INSERT OR IGNORE INTO admins (user_id) VALUES (?)', (OWNER_ID,))
        if ADMIN_ID != OWNER_ID:
            c.execute('INSERT OR IGNORE INTO admins (user_id) VALUES (?)', (ADMIN_ID,))

        for stat in ['total_uploads', 'total_downloads', 'total_runs']:
            c.execute('INSERT OR IGNORE INTO bot_stats (stat_name, stat_value) VALUES (?, 0)', (stat,))

        conn.commit()
        conn.close()
        logger.info("Database initialized successfully.")
    except Exception as e:
        logger.error(f"Database initialization error: {e}", exc_info=True)

def load_data():
    logger.info("Loading data from database...")
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()

        c.execute('SELECT user_id, expiry FROM subscriptions')
        for user_id, expiry in c.fetchall():
            try:
                user_subscriptions[user_id] = {'expiry': datetime.fromisoformat(expiry)}
            except ValueError:
                logger.warning(f"Invalid expiry date for user {user_id}")

        c.execute('SELECT user_id, file_name, file_type FROM user_files')
        for user_id, file_name, file_type in c.fetchall():
            if user_id not in user_files:
                user_files[user_id] = []
            user_files[user_id].append((file_name, file_type))

        c.execute('SELECT user_id FROM active_users')
        active_users.update(user_id for (user_id,) in c.fetchall())

        c.execute('SELECT user_id FROM admins')
        admin_ids.update(user_id for (user_id,) in c.fetchall())

        c.execute('SELECT user_id FROM banned_users')
        banned_users.update(user_id for (user_id,) in c.fetchall())

        c.execute('SELECT user_id, file_name FROM favorites')
        for user_id, file_name in c.fetchall():
            if user_id not in user_favorites:
                user_favorites[user_id] = []
            user_favorites[user_id].append(file_name)

        c.execute('SELECT stat_name, stat_value FROM bot_stats')
        for stat_name, stat_value in c.fetchall():
            bot_stats[stat_name] = stat_value

        conn.close()
        logger.info(f"Data loaded: {len(active_users)} users, {len(banned_users)} banned, {len(admin_ids)} admins.")
    except Exception as e:
        logger.error(f"Error loading data: {e}", exc_info=True)

init_db()
migrate_db()
load_data()

# ── AUTO DEPENDENCY INSTALLER ────────────────────────
# Import name → actual pip package name (jab dono alag hote hain)
IMPORT_TO_PIP = {
    'telebot': 'pyTelegramBotAPI',
    'telegram': 'python-telegram-bot',
    'pyrogram': 'pyrogram',
    'tgcrypto': 'TgCrypto',
    'PIL': 'Pillow',
    'cv2': 'opencv-python-headless',
    'bs4': 'beautifulsoup4',
    'yaml': 'PyYAML',
    'dotenv': 'python-dotenv',
    'Crypto': 'pycryptodome',
    'Cryptodome': 'pycryptodomex',
    'jwt': 'PyJWT',
    'dateutil': 'python-dateutil',
    'discord': 'discord.py',
    'yt_dlp': 'yt-dlp',
    'youtube_dl': 'youtube-dl',
    'sklearn': 'scikit-learn',
    'websocket': 'websocket-client',
    'serial': 'pyserial',
}

# Python built-in modules — inhe kabhi install karne ki koshish nahi karni
STDLIB_MODULES = set(sys.stdlib_module_names) if hasattr(sys, 'stdlib_module_names') else {
    'os', 'sys', 'time', 'json', 're', 'math', 'random', 'datetime', 'collections',
    'itertools', 'functools', 'subprocess', 'threading', 'asyncio', 'socket', 'io',
    'sqlite3', 'hashlib', 'base64', 'logging', 'pathlib', 'shutil', 'zipfile',
    'urllib', 'http', 'email', 'csv', 'string', 'copy', 'typing', 'traceback',
    'signal', 'struct', 'queue', 'multiprocessing', 'abc', 'enum', 'uuid', 'glob'
}

def extract_imports(file_path):
    """Read Python imports using the AST (not a fragile line-based regex)."""
    modules = set()
    try:
        tree = ast.parse(Path(file_path).read_text(errors='replace'))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.add(node.module.split('.')[0])
    except (OSError, SyntaxError) as exc:
        logger.warning('Could not inspect imports in %s: %s', file_path, exc)
    return modules


def _read_script_requirements(folder):
    req_file = Path(folder) / 'requirements.txt'
    if not req_file.is_file():
        return [], []
    packages, invalid = [], []
    allowed = re.compile(r'^([A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9_,.-]+\])?(?:\s*(?:===|==|~=|!=|<=|>=|<|>)\s*[A-Za-z0-9][A-Za-z0-9.*+!_-]*)?)\s*(?:#.*)?$')
    for line_no, raw in enumerate(req_file.read_text(errors='replace').splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        match = allowed.fullmatch(line)
        if match:
            packages.append(match.group(1).replace(' ', ''))
        else:
            invalid.append(f'requirements.txt:{line_no}')
    return packages, invalid


def install_missing_dependencies(file_path, timeout=180):
    """Install inferred/declared Python libraries into this script folder's venv."""
    file_path = Path(file_path).resolve()
    folder = file_path.parent
    env_dir = folder / '.venv'
    python_exe = env_dir / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    installed, failed = [], []
    try:
        if not python_exe.exists():
            venv.EnvBuilder(with_pip=True, system_site_packages=True).create(str(env_dir))
        python_exe = env_dir / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        if not python_exe.exists():
            return [], ['could not create virtual environment'], str(sys.executable)

        declared, invalid = _read_script_requirements(folder)
        failed.extend(invalid)
        if declared:
            command = [str(python_exe), '-m', 'pip', 'install', '--disable-pip-version-check', '--quiet', *declared]
            label = declared
        elif invalid:
            command, label = [], []
        else:
            modules = sorted(extract_imports(file_path) - STDLIB_MODULES - {'__future__'})
            probe = (
                'import importlib.util,json,sys; '
                'print(json.dumps([m for m in json.loads(sys.argv[1]) '
                'if importlib.util.find_spec(m) is None]))'
            )
            check = subprocess.run(
                [str(python_exe), '-c', probe, json.dumps(modules)],
                capture_output=True, text=True, timeout=30, check=False
            )
            if check.returncode != 0:
                return [], ['could not inspect installed libraries'], str(python_exe)
            missing_modules = json.loads(check.stdout or '[]')
            missing = []
            for module in missing_modules:
                package = IMPORT_TO_PIP.get(module, module)
                if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', package):
                    missing.append(package)
                else:
                    failed.append(package)
            missing = sorted(set(missing))
            command = ([str(python_exe), '-m', 'pip', 'install', '--disable-pip-version-check', '--quiet', *missing]
                       if missing else [])
            label = missing

        if command:
            result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
            if result.returncode == 0:
                installed.extend(label)
            else:
                logger.error('Dependency installation failed in %s: %s', folder, (result.stderr or result.stdout)[-2000:])
                failed.extend(label or ['package installation failed'])
    except subprocess.TimeoutExpired:
        failed.append('dependency installation timed out')
    except Exception as exc:
        logger.exception('Dependency installation error in %s', folder)
        failed.append(str(exc)[:180])
    return installed, failed, str(python_exe)


def install_node_dependencies(file_path, timeout=180):
    """Install declared Node packages in the script's folder without running npm lifecycle scripts."""
    folder = Path(file_path).resolve().parent
    manifest = folder / 'package.json'
    if not manifest.is_file():
        return [], [], False
    npm = shutil.which('npm')
    if not npm:
        return [], ['npm is not installed'], True
    try:
        data = json.loads(manifest.read_text(errors='replace'))
        if not isinstance(data, dict):
            return [], ['invalid package.json'], True
        packages = {}
        for key in ('dependencies', 'devDependencies'):
            value = data.get(key, {})
            if value and not isinstance(value, dict):
                return [], ['invalid package.json dependencies'], True
            packages.update(value or {})
        package_name = re.compile(r'^(?:@[A-Za-z0-9._-]+/)?[A-Za-z0-9._-]+$')
        version_spec = re.compile(r'^[~^<>=*xX0-9A-Za-z.+_-]+$')
        for name, version in packages.items():
            if not package_name.fullmatch(str(name)) or not version_spec.fullmatch(str(version)):
                return [], [f'unsupported package spec: {str(name)[:80]}'], True
        if not packages:
            return [], [], False
        result = subprocess.run(
            [npm, 'install', '--ignore-scripts', '--no-audit', '--no-fund', '--package-lock=false'],
            cwd=str(folder), capture_output=True, text=True, timeout=timeout, check=False
        )
        if result.returncode == 0:
            return sorted(str(name) for name in packages), [], True
        logger.error('npm install failed in %s: %s', folder, (result.stderr or result.stdout)[-2000:])
        return [], ['npm install failed; check package.json'], True
    except subprocess.TimeoutExpired:
        return [], ['npm installation timed out'], True
    except (OSError, json.JSONDecodeError) as exc:
        return [], [f'package.json error: {str(exc)[:120]}'], True

def get_user_file_limit(user_id):
    return OWNER_LIMIT  # Sabke liye unlimited — koi upload limit nahi

def format_limit(limit):
    return "Unlimited ♾️" if limit == float('inf') else f"{limit} files"

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_FOLDER_FILES = 250
MAX_ZIP_UNPACKED_BYTES = 50 * 1024 * 1024


def safe_folder_name(raw_name):
    name = re.sub(r'\s+', '_', (raw_name or '').strip())
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,31}', name) or '..' in name or name.lower() == 'unsorted':
        raise ValueError('Use 1–32 letters/numbers, dot, dash or underscore; “Unsorted” is reserved.')
    return name


def safe_upload_filename(raw_name):
    raw_name = (raw_name or 'uploaded_file.bin').replace('\\', '/').split('/')[-1]
    raw_name = re.sub(r'[^A-Za-z0-9._-]+', '_', raw_name).strip('._') or 'uploaded_file.bin'
    if raw_name in {'.', '..'}:
        raw_name = 'uploaded_file.bin'
    return raw_name[:100]


def safe_file_path(user_id, file_ref):
    ref = str(file_ref).replace('\\', '/')
    parts = Path(ref).parts
    if not ref or ref.startswith('/') or any(part in {'', '.', '..', '.venv'} for part in parts):
        raise ValueError('Invalid file path')
    root = (UPLOAD_BOTS_DIR / str(int(user_id))).resolve()
    target = root.joinpath(*parts).resolve()
    if not target.is_relative_to(root):
        raise ValueError('Invalid file path')
    return target


def folder_name_for_ref(file_ref):
    parts = Path(file_ref).parts
    return parts[0] if len(parts) > 1 else 'Unsorted'


def file_callback_id(user_id, file_ref):
    return hashlib.sha256(f'{user_id}:{file_ref}'.encode()).hexdigest()[:16]


def folder_callback_id(user_id, folder_name):
    return hashlib.sha256(f'folder:{user_id}:{folder_name}'.encode()).hexdigest()[:16]

def script_callback_id(script_key):
    return hashlib.sha256(f'script:{script_key}'.encode()).hexdigest()[:16]


def resolve_file_ref(user_id, token):
    for file_ref, _file_type in user_files.get(user_id, []):
        if token == file_ref or token == file_callback_id(user_id, file_ref):
            return file_ref
    return None


def resolve_folder_name(user_id, token):
    folder_names = {folder_name_for_ref(file_ref) for file_ref, _kind in user_files.get(user_id, [])}
    for name in folder_names:
        if token == name or token == folder_callback_id(user_id, name):
            return name
    return None


def register_user_file(user_id, file_ref, file_type=None):
    file_ref = Path(file_ref).as_posix()
    file_type = (file_type or Path(file_ref).suffix.lstrip('.') or 'file').lower()
    if user_id not in user_files:
        user_files[user_id] = []
    if not any(existing == file_ref for existing, _kind in user_files[user_id]):
        user_files[user_id].append((file_ref, file_type))
    conn = sqlite3.connect(DATABASE_PATH)
    conn.execute(
        'INSERT OR REPLACE INTO user_files (user_id, file_name, file_type, upload_date) VALUES (?, ?, ?, ?)',
        (user_id, file_ref, file_type, datetime.now().isoformat())
    )
    conn.commit()
    conn.close()


def sync_saved_files(user_id):
    """Pick up any ordinary files placed in a user's upload folders; ignore venv/cache internals."""
    root = UPLOAD_BOTS_DIR / str(user_id)
    if not root.exists():
        return
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [name for name in dirs if not name.startswith('.') and name not in {'__pycache__', 'node_modules'}]
        for name in files:
            path = Path(current) / name
            if name.startswith('.') or path.is_symlink() or not path.is_file():
                continue
            try:
                ref = path.relative_to(root).as_posix()
                register_user_file(user_id, ref, path.suffix.lstrip('.').lower() or 'file')
            except (OSError, ValueError):
                logger.warning('Skipping unsafe uploaded file: %s', path)


def unique_destination(folder, filename):
    candidate = Path(folder) / filename
    if not candidate.exists():
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    counter = 2
    while True:
        candidate = Path(folder) / f'{stem}_{counter}{suffix}'
        if not candidate.exists():
            return candidate
        counter += 1


def get_main_keyboard(user_id):
    if user_id in admin_ids:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📢 Updates", url=UPDATE_CHANNEL)],
            [InlineKeyboardButton(text="📤 Upload File", callback_data="upload_file"),
             InlineKeyboardButton(text="📁 My Files", callback_data="check_files")],
            [InlineKeyboardButton(text="🔍 Search Files", callback_data="search_files"),
             InlineKeyboardButton(text="⚡ Bot Speed", callback_data="bot_speed")],
            [InlineKeyboardButton(text="📊 My Stats", callback_data="statistics"),
             InlineKeyboardButton(text="👑 Admin Panel", callback_data="admin_panel")],
            [InlineKeyboardButton(text="💬 Contact", url=f"https://t.me/{YOUR_USERNAME.replace('@', '')}")]
        ])
    else:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📢 Updates Channel", url=UPDATE_CHANNEL)],
            [InlineKeyboardButton(text="📤 Upload File", callback_data="upload_file"),
             InlineKeyboardButton(text="📁 My Files", callback_data="check_files")],
            [InlineKeyboardButton(text="🔍 Search Files", callback_data="search_files"),
             InlineKeyboardButton(text="⚡ Bot Speed", callback_data="bot_speed")],
            [InlineKeyboardButton(text="📊 My Stats", callback_data="statistics")],
            [InlineKeyboardButton(text="💬 Contact Owner", url=f"https://t.me/{YOUR_USERNAME.replace('@', '')}")]
        ])
    return keyboard

def get_admin_panel_keyboard():
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏱️ Bot Uptime", callback_data="admin_bot_uptime")],
        [InlineKeyboardButton(text="👥 Total Users", callback_data="admin_total_users_simple")],
        [InlineKeyboardButton(text="📝 Logs", callback_data="admin_view_logs")],
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])
    return keyboard

def build_welcome_text(user_id: int, full_name: str) -> str:
    return f"""╔═══════════════════════╗
    🚀 <b>GENIUS HOSTBOT</b> 🚀
    ⚡ <i>Script Runner Bot</i>
╚═══════════════════════╝

👋 <b>Welcome, {full_name}!</b>

🆔 <b>Your ID:</b> <code>{user_id}</code>
📦 <b>Upload Limit:</b> Unlimited ♾️

━━━━━━━━━━━━━━━━━━━━
<b>🔥 AVAILABLE FEATURES</b>

📤 <b>Upload Files</b> — any file, saved in a named folder
📁 <b>Manage Files</b> — open folders, view and delete files
🔍 <b>Search Files</b> — Find by name/type
▶️ <b>Run Scripts</b> — Python/Node.js inside a folder
🛑 <b>Stop Scripts</b> — Force stop running
📊 <b>View Stats</b> — Usage & storage
⚡ <b>Speed Test</b> — Bot response time
💾 <b>File Info</b> — Size, type, date
ℹ️ <b>Help &amp; Support</b> — Get assistance

━━━━━━━━━━━━━━━━━━━━
📢 <b>Updates:</b> {UPDATE_CHANNEL}
🎥 <b>YouTube:</b> {YOUTUBE_CHANNEL}

⚡ <b>Developed by</b> Aditya (Genius Hacker)
🔒 <b>Version:</b> 2.0"""

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    user_id = message.from_user.id

    if user_id in banned_users:
        await message.answer("🚫 <b>You are banned from using this bot!</b>\n\nContact admin for more info.", parse_mode="HTML")
        return

    active_users.add(user_id)

    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        now = datetime.now().isoformat()
        c.execute('INSERT OR IGNORE INTO active_users (user_id, join_date, last_active) VALUES (?, ?, ?)',
                  (user_id, now, now))
        c.execute('UPDATE active_users SET last_active = ? WHERE user_id = ?', (now, user_id))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"Error saving active user: {e}")

    welcome_text = build_welcome_text(user_id, message.from_user.full_name)
    await message.answer(welcome_text, reply_markup=get_main_keyboard(user_id), parse_mode="HTML")

@dp.callback_query(F.data == "back_to_main")
async def callback_back_to_main(callback: types.CallbackQuery):
    user_id = callback.from_user.id

    welcome_text = f"""
╔═══════════════════════╗
    🏠 <b>MAIN MENU</b> 🏠
╚═══════════════════════╝

👤 <b>User:</b> {callback.from_user.full_name}
🆔 <b>ID:</b> <code>{user_id}</code>
📦 <b>Files:</b> {len(user_files.get(user_id, []))} (Unlimited ♾️)

Use buttons below to navigate 👇
"""
    await callback.message.edit_text(welcome_text, reply_markup=get_main_keyboard(user_id), parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "upload_file")
async def callback_upload_file(callback: types.CallbackQuery):
    user_id = callback.from_user.id

    if bot_locked and user_id not in admin_ids:
        await callback.answer("🔒 Bot is locked for maintenance!", show_alert=True)
        return

    current_files = len(user_files.get(user_id, []))
    limit = get_user_file_limit(user_id)

    upload_text = f"""
╔═══════════════════════╗
    📤 <b>UPLOAD FILES</b> 📤
╚═══════════════════════╝

📊 <b>Current Usage:</b> {current_files} files (Unlimited ♾️)

📝 <b>Any file up to 20 MB</b> can be saved.
🐍 Run Python (.py) and JavaScript (.js)
📦 ZIP archives can be safely extracted.
━━━━━━━━━━━━━━━━━━━━
<b>💡 How to Upload:</b>
1️⃣ Send a file to the bot
2️⃣ Reply with a folder name
3️⃣ Open My Files → folder → Run
⚡ <b>Upload limit:</b> {limit} files
🔥 <b>Quick & Easy!</b>
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])

    await callback.message.edit_text(upload_text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "check_files")
async def callback_check_files(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    sync_saved_files(user_id)
    files = user_files.get(user_id, [])
    if not files:
        text = "📭 <b>No files found.</b> Send any file to the bot; it will ask which folder to save it in."
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📤 Upload File", callback_data="upload_file")],
            [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
        ])
    else:
        folders = {}
        for file_ref, _kind in files:
            folder = folder_name_for_ref(file_ref)
            folders[folder] = folders.get(folder, 0) + 1
        lines = [f"📁 <b>MY FOLDERS ({len(folders)})</b>", "Tap a folder to see its files:"]
        buttons = []
        for folder, count in sorted(folders.items(), key=lambda item: item[0].lower()):
            label = "📂 Unsorted" if folder == 'Unsorted' else f"📂 {folder}"
            lines.append(f"• <code>{html.escape(folder)}</code> — {count} file(s)")
            buttons.append([InlineKeyboardButton(
                text=f"{label} ({count})", callback_data=f"open_folder:{folder_callback_id(user_id, folder)}")])
        buttons.extend([
            [InlineKeyboardButton(text="📤 Upload File", callback_data="upload_file")],
            [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
        ])
        text = '\n'.join(lines)
        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data.startswith("open_folder:"))
async def callback_open_folder(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    sync_saved_files(user_id)
    token = callback.data.split(':', 1)[1]
    folder = resolve_folder_name(user_id, token)
    if not folder:
        await callback.answer('Folder not found. Refresh My Files.', show_alert=True)
        return
    files = [(ref, kind) for ref, kind in user_files.get(user_id, []) if folder_name_for_ref(ref) == folder]
    lines = [f"📂 <b>{html.escape(folder)}</b>", f"{len(files)} saved file(s)"]
    buttons = []
    for file_ref, kind in sorted(files, key=lambda item: item[0].lower()):
        name = Path(file_ref).name
        icon = '🐍' if kind == 'py' else '🟨' if kind == 'js' else '📦' if kind == 'zip' else '📄'
        lines.append(f"{icon} <code>{html.escape(name)}</code>")
        token = file_callback_id(user_id, file_ref)
        row = []
        if kind in {'py', 'js'}:
            row.append(InlineKeyboardButton(text=f"▶️ Run {name[:18]}", callback_data=f"run_script:{token}"))
        elif kind == 'zip':
            row.append(InlineKeyboardButton(text=f"📦 Extract {name[:16]}", callback_data=f"extract_zip:{token}"))
        row.append(InlineKeyboardButton(text="ℹ️ Info", callback_data=f"file_info:{token}"))
        star = "⭐" if file_ref in user_favorites.get(user_id, []) else "☆"
        row.append(InlineKeyboardButton(text=star, callback_data=f"toggle_fav:{token}"))
        row.append(InlineKeyboardButton(text="🗑️ Delete", callback_data=f"delete_file:{token}"))
        buttons.append(row)
    buttons.extend([
        [InlineKeyboardButton(text="⬅️ Folders", callback_data="check_files")],
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])
    await callback.message.edit_text('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons), parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data == "my_favorites")
async def callback_my_favorites(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    sync_saved_files(user_id)
    favorites = user_favorites.get(user_id, [])
    lines = [f"⭐ <b>FAVORITES ({len(favorites)})</b>"]
    buttons = []
    for file_ref in favorites:
        match = next(((ref, kind) for ref, kind in user_files.get(user_id, []) if ref == file_ref), None)
        if not match:
            continue
        ref, kind = match
        token = file_callback_id(user_id, ref)
        name = Path(ref).name
        lines.append(f"⭐ <code>{html.escape(name)}</code> — {html.escape(folder_name_for_ref(ref))}")
        row = []
        if kind in {'py', 'js'}:
            row.append(InlineKeyboardButton(text=f"▶️ {name[:18]}", callback_data=f"run_script:{token}"))
        row.append(InlineKeyboardButton(text="☆ Remove", callback_data=f"toggle_fav:{token}"))
        buttons.append(row)
    if len(lines) == 1:
        lines.append('No saved favorites.')
    buttons.append([InlineKeyboardButton(text="📁 My Folders", callback_data="check_files")])
    buttons.append([InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")])
    await callback.message.edit_text('\n'.join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons), parse_mode="HTML")
    await callback.answer()
@dp.callback_query(F.data == "search_files")
async def callback_search_files(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    files = user_files.get(user_id, [])

    text = f"""
╔═══════════════════════╗
    🔍 <b>SEARCH FILES</b> 🔍
╚═══════════════════════╝

📊 <b>Total Files:</b> {len(files)}

<b>File Types:</b>
🐍 Python: {sum(1 for f in files if f[1] == 'py')}
🟨 JavaScript: {sum(1 for f in files if f[1] == 'js')}
📦 ZIP: {sum(1 for f in files if f[1] == 'zip')}

━━━━━━━━━━━━━━━━━━━━
To search, use:
<code>/search filename</code>
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📁 View All Files", callback_data="check_files")],
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "bot_speed")
async def callback_bot_speed(callback: types.CallbackQuery):
    start_time = datetime.now()
    await callback.answer("⚡ Testing...")
    end_time = datetime.now()
    speed = (end_time - start_time).total_seconds() * 1000

    if speed < 100:
        status = "🟢 Excellent"
        emoji = "🚀"
    elif speed < 300:
        status = "🟡 Good"
        emoji = "⚡"
    else:
        status = "🔴 Slow"
        emoji = "🐌"

    text = f"""
╔═══════════════════════╗
    ⚡ <b>SPEED TEST</b> ⚡
╚═══════════════════════╝

{emoji} <b>Response Time:</b> {speed:.2f}ms
📊 <b>Status:</b> {status}

🖥️ <b>Server Info:</b>
• CPU: {psutil.cpu_percent()}%
• Memory: {psutil.virtual_memory().percent}%
• Uptime: Online ✅

✨ Bot is running smoothly!
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Test Again", callback_data="bot_speed"),
         InlineKeyboardButton(text="🏠 Home", callback_data="back_to_main")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")

@dp.callback_query(F.data == "statistics")
async def callback_statistics(callback: types.CallbackQuery):
    user_id = callback.from_user.id

    user_file_count = len(user_files.get(user_id, []))
    user_fav_count = len(user_favorites.get(user_id, []))
    limit = get_user_file_limit(user_id)
    is_premium = user_id in user_subscriptions

    text = f"""
╔═══════════════════════╗
    📊 <b>YOUR STATISTICS</b> 📊
╚═══════════════════════╝

👤 <b>User:</b> {callback.from_user.full_name}
🆔 <b>ID:</b> <code>{user_id}</code>

━━━━━━━━━━━━━━━━━━━━
📦 <b>FILE STATISTICS:</b>

📁 Total Files: {user_file_count} (Unlimited ♾️)
⭐ Favorites: {user_fav_count}
💎 Account: Free 🆓 (Unlimited ♾️)
🚀 Running: {sum(1 for k in bot_scripts if k.startswith(f"{user_id}_"))}

━━━━━━━━━━━━━━━━━━━━
📈 <b>USAGE:</b>

📤 Uploads: {bot_stats.get('total_uploads', 0)}
📥 Downloads: {bot_stats.get('total_downloads', 0)}
▶️ Script Runs: {bot_stats.get('total_runs', 0)}

{'✅ Bot Status: Active' if not bot_locked else '🔒 Bot: Maintenance'}
"""

    if user_id in admin_ids:
        text += f"\n━━━━━━━━━━━━━━━━━━━━\n👑 <b>ADMIN STATS:</b>\n"
        text += f"👥 Total Users: {len(active_users)}\n"
        text += f"📁 Total Files: {sum(len(files) for files in user_files.values())}\n"

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "help_info")
async def callback_help_info(callback: types.CallbackQuery):
    text = """
╔═══════════════════════╗
    ℹ️ <b>HELP & INFO</b> ℹ️
╚═══════════════════════╝

<b>🎯 HOW TO USE:</b>

1️⃣ <b>Upload Files:</b>
   • Click 'Upload File'
   • Send any file and reply with a folder name
   • Reuse that folder name to add more files

2️⃣ <b>Run Scripts:</b>
   • Go to 'My Files'
   • Open a folder, then click 'Run' on a .py or .js file
   • Monitor script execution

3️⃣ <b>Manage Files:</b>
   • View all files in 'My Files'
   • Add to favorites with ⭐
   • Delete unwanted files

4️⃣ <b>Search:</b>
   • Use /search [filename]
   • Quick file lookup

━━━━━━━━━━━━━━━━━━━━
<b>💡 COMMANDS:</b>

/start - Start the bot
/help - Show this help
/search - Search files
/stats - Your statistics
/premium - Free info

<b>Need help? Contact owner! 💬</b>
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎯 Features", callback_data="all_features")],
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "all_features")
async def callback_all_features(callback: types.CallbackQuery):
    text = """
╔═══════════════════════╗
    🎯 <b>ALL FEATURES</b> 🎯
╚═══════════════════════╝

<b>✨ FREE USER FEATURES (12+):</b>

1. 📤 Upload Files (Python, JS, ZIP)
2. 📁 View & Manage Files
3. ⭐ Add to Favorites
4. 🔍 Search Files by Name
5. ▶️ Run Python Scripts
6. ▶️ Run JavaScript Scripts
7. 🛑 Stop Running Scripts
8. 📊 View Your Statistics
9. ⚡ Bot Speed Test
10. 📥 Download Your Files
11. 💾 View File Information
12. ℹ️ Help & Support
13. 🎯 Feature Discovery

━━━━━━━━━━━━━━━━━━━━
<b>🆓 SAB KUCH FREE HAI!</b>

• Unlimited file uploads
• Koi premium plan nahi
• Sabke liye same features
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "get_premium")
async def callback_get_premium(callback: types.CallbackQuery):
    text = """
╔═══════════════════════╗
    🆓 <b>100% FREE</b> 🆓
╚═══════════════════════╝

Is bot mein <b>koi premium plan nahi</b> hai.
✅ Unlimited uploads
✅ Saare features sabke liye free

Help chahiye? Owner se contact karo 💬
"""
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💬 Contact Owner", url=f"https://t.me/{YOUR_USERNAME.replace('@', '')}")],
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_panel")
async def callback_admin_panel(callback: types.CallbackQuery):
    user_id = callback.from_user.id

    if user_id not in admin_ids:
        await callback.answer("❌ Admin access required!", show_alert=True)
        return

    text = """
╔═══════════════════════╗
    👑 <b>ADMIN PANEL</b> 👑
╚═══════════════════════╝

Select an option below 👇
"""

    await callback.message.edit_text(text, reply_markup=get_admin_panel_keyboard(), parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_bot_uptime")
async def callback_admin_bot_uptime(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    if user_id not in admin_ids:
        await callback.answer("❌ Admin access required!", show_alert=True)
        return

    delta = datetime.now() - BOT_START_TIME
    days = delta.days
    hours, rem = divmod(delta.seconds, 3600)
    minutes, seconds = divmod(rem, 60)

    text = f"""╔═══════════════════════╗
    ⏱️ <b>BOT UPTIME</b> ⏱️
╚═══════════════════════╝

🟢 <b>Status:</b> Running
📅 <b>Started:</b> {BOT_START_TIME.strftime('%d %b %Y, %I:%M %p')}
⏳ <b>Uptime:</b> {days}d {hours}h {minutes}m {seconds}s"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Back", callback_data="admin_panel")]
    ])
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_total_users_simple")
async def callback_admin_total_users_simple(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    if user_id not in admin_ids:
        await callback.answer("❌ Admin access required!", show_alert=True)
        return

    total_users = len(active_users)
    total_active_scripts = len(bot_scripts)

    text = f"""╔═══════════════════════╗
    👥 <b>TOTAL USERS</b> 👥
╚═══════════════════════╝

👤 <b>Total Users:</b> {total_users}
▶️ <b>Currently Running Scripts:</b> {total_active_scripts}"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Back", callback_data="admin_panel")]
    ])
    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data.startswith("toggle_fav:"))
async def callback_toggle_favorite(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    file_ref = resolve_file_ref(user_id, callback.data.split(':', 1)[1])
    if not file_ref:
        await callback.answer('File not found.', show_alert=True)
        return
    favorites = user_favorites.setdefault(user_id, [])
    conn = sqlite3.connect(DATABASE_PATH)
    if file_ref in favorites:
        favorites.remove(file_ref)
        conn.execute('DELETE FROM favorites WHERE user_id = ? AND file_name = ?', (user_id, file_ref))
        note = 'Removed from favorites.'
    else:
        favorites.append(file_ref)
        conn.execute('INSERT OR IGNORE INTO favorites (user_id, file_name) VALUES (?, ?)', (user_id, file_ref))
        note = 'Added to favorites.'
    conn.commit()
    conn.close()
    await callback.answer(note, show_alert=True)
    await callback_check_files(callback)


@dp.callback_query(F.data.startswith("file_info:"))
async def callback_file_info(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    file_ref = resolve_file_ref(user_id, callback.data.split(':', 1)[1])
    if not file_ref:
        await callback.answer('File not found.', show_alert=True)
        return
    try:
        file_path = safe_file_path(user_id, file_ref)
        if not file_path.is_file():
            await callback.answer('File not found.', show_alert=True)
            return
        file_size = file_path.stat().st_size
        modified = datetime.fromtimestamp(file_path.stat().st_mtime).strftime('%Y-%m-%d %H:%M')
        is_favorite = file_ref in user_favorites.get(user_id, [])
        text = (
            f"ℹ️ <b>FILE INFO</b>\n"
            f"📂 Folder: <code>{html.escape(folder_name_for_ref(file_ref))}</code>\n"
            f"📄 Name: <code>{html.escape(file_path.name)}</code>\n"
            f"📦 Type: {file_path.suffix.upper() or 'FILE'}\n"
            f"💾 Size: {file_size / 1024:.2f} KB\n"
            f"📅 Modified: {modified}\n"
            f"⭐ Favorite: {'Yes' if is_favorite else 'No'}"
        )
        token = file_callback_id(user_id, file_ref)
        rows = []
        if file_path.suffix.lower() in {'.py', '.js'}:
            rows.append([InlineKeyboardButton(text="▶️ Run", callback_data=f"run_script:{token}")])
        elif file_path.suffix.lower() == '.zip':
            rows.append([InlineKeyboardButton(text="📦 Extract ZIP", callback_data=f"extract_zip:{token}")])
        rows.append([InlineKeyboardButton(text="🗑️ Delete", callback_data=f"delete_file:{token}")])
        favorite_label = "⭐ Remove favorite" if file_ref in user_favorites.get(user_id, []) else "☆ Add favorite"
        rows.append([InlineKeyboardButton(text=favorite_label, callback_data=f"toggle_fav:{token}")])
        rows.append([InlineKeyboardButton(text="📁 My Folders", callback_data="check_files")])
        await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML")
        await callback.answer()
    except Exception as exc:
        logger.exception('File info failed')
        await callback.answer(f'File info error: {str(exc)[:120]}', show_alert=True)
@dp.message(F.document)
async def handle_document(message: types.Message):
    user_id = message.from_user.id
    if user_id in banned_users:
        await message.answer('🚫 You are banned from using this bot!')
        return
    if bot_locked and user_id not in admin_ids:
        await message.answer('🔒 Bot is currently locked!')
        return
    document = message.document
    if document.file_size and document.file_size > MAX_UPLOAD_BYTES:
        await message.answer('❌ File too large. Maximum upload size is 20 MB.')
        return
    pending_uploads[user_id] = {
        'file_id': document.file_id,
        'file_name': safe_upload_filename(document.file_name),
        'file_size': document.file_size or 0,
        'chat_id': message.chat.id,
    }
    await message.answer(
        f"📄 File received: <code>{html.escape(safe_upload_filename(document.file_name))}</code>\n"
        'Which folder should I save it in? Reply with a folder name (1–32 letters/numbers, `_`, `-`, `.`).\n'
        'Send /cancel to cancel. You can reuse the same folder name to add more files.',
        parse_mode='HTML'
    )


@dp.message(F.text, lambda message: message.from_user and message.from_user.id in pending_uploads)
async def handle_folder_name(message: types.Message):
    user_id = message.from_user.id
    pending = pending_uploads.get(user_id)
    if not pending or message.chat.id != pending['chat_id']:
        return
    answer = (message.text or '').strip()
    if answer.lower() in {'/cancel', 'cancel'}:
        pending_uploads.pop(user_id, None)
        await message.answer('Upload cancelled.')
        return
    if answer.startswith('/'):
        await message.answer('Enter a folder name, or send /cancel.')
        return
    try:
        folder_name = safe_folder_name(answer)
    except ValueError as exc:
        await message.answer(f'❌ {html.escape(str(exc))}', parse_mode='HTML')
        return

    pending_uploads.pop(user_id, None)
    user_root = UPLOAD_BOTS_DIR / str(user_id)
    destination_folder = user_root / folder_name
    destination_folder.mkdir(parents=True, exist_ok=True)
    destination = unique_destination(destination_folder, pending['file_name'])
    status = await message.answer(f'📥 Saving to <code>{html.escape(folder_name)}/</code>…', parse_mode='HTML')
    try:
        telegram_file = await bot.get_file(pending['file_id'])
        await bot.download_file(telegram_file.file_path, destination=destination)
        file_ref = destination.relative_to(user_root).as_posix()
        file_type = destination.suffix.lstrip('.').lower() or 'file'
        register_user_file(user_id, file_ref, file_type)
        bot_stats['total_uploads'] = bot_stats.get('total_uploads', 0) + 1
        conn = sqlite3.connect(DATABASE_PATH)
        conn.execute('UPDATE bot_stats SET stat_value = stat_value + 1 WHERE stat_name = ?', ('total_uploads',))
        conn.commit()
        conn.close()

        rows = []
        file_token = file_callback_id(user_id, file_ref)
        if file_type in {'py', 'js'}:
            rows.append([InlineKeyboardButton(text='▶️ Run now', callback_data=f'run_script:{file_token}')])
        elif file_type == 'zip':
            rows.append([InlineKeyboardButton(text='📦 Extract ZIP', callback_data=f'extract_zip:{file_token}')])
        rows.extend([
            [InlineKeyboardButton(text='ℹ️ File info', callback_data=f'file_info:{file_token}')],
            [InlineKeyboardButton(text='☆ Add favorite', callback_data=f'toggle_fav:{file_token}')],
            [InlineKeyboardButton(text=f'📂 Open {folder_name}', callback_data=f'open_folder:{folder_callback_id(user_id, folder_name)}')],
            [InlineKeyboardButton(text='📁 My folders', callback_data='check_files')]
        ])
        await status.edit_text(
            f'✅ Saved in <code>{html.escape(folder_name)}/</code>\n'
            f'📄 <code>{html.escape(destination.name)}</code>\n'
            f'💾 {destination.stat().st_size / 1024:.2f} KB',
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode='HTML'
        )
    except Exception as exc:
        logger.exception('Upload/save failed')
        try:
            destination.unlink(missing_ok=True)
        except OSError:
            pass
        await status.edit_text(f'❌ Upload failed: {html.escape(str(exc)[:250])}', parse_mode='HTML')
@dp.callback_query(F.data.startswith("run_script:"))
async def callback_run_script(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    file_ref = resolve_file_ref(user_id, callback.data.split(':', 1)[1])
    if not file_ref:
        await callback.answer('❌ File not found. Open My Files and try again.', show_alert=True)
        return
    try:
        file_path = safe_file_path(user_id, file_ref)
    except ValueError:
        await callback.answer('❌ Invalid file path.', show_alert=True)
        return
    if not file_path.is_file():
        await callback.answer('❌ File not found!', show_alert=True)
        return
    file_ext = file_path.suffix.lower()
    if file_ext not in {'.py', '.js'}:
        await callback.answer('Only Python and JavaScript scripts can be run.', show_alert=True)
        return
    script_key = f'{user_id}_{file_ref}'
    if script_key in bot_scripts and bot_scripts[script_key]['process'].poll() is None:
        await callback.answer('⚠️ Script is already running!', show_alert=True)
        return
    log_file_path = file_path.parent / f'.run_{file_path.stem}{file_ext}.log'
    log_file = None
    try:
        if file_ext == '.py':
            status_msg = await callback.message.answer('📦 Checking and installing this folder’s Python dependencies…')
            installed, failed, python_exe = await asyncio.to_thread(install_missing_dependencies, file_path)
            try:
                await status_msg.delete()
            except Exception:
                pass
            if failed:
                await callback.answer('❌ Dependency setup failed; check the script folder’s requirements.txt/imports.', show_alert=True)
                return
            if installed:
                logger.info('Installed script dependencies in %s: %s', file_path.parent, ', '.join(installed))
            command = [python_exe, str(file_path)]
        else:
            status_msg = await callback.message.answer('📦 Checking this folder’s package.json…')
            installed, failed, found_manifest = await asyncio.to_thread(install_node_dependencies, file_path)
            try:
                await status_msg.delete()
            except Exception:
                pass
            if failed:
                await callback.answer('❌ Node dependencies failed; check package.json.', show_alert=True)
                return
            if installed:
                logger.info('Installed Node dependencies in %s: %s', file_path.parent, ', '.join(installed))
            command = ['node', str(file_path)]
        log_file = open(log_file_path, 'w', encoding='utf-8', errors='replace')
        process = subprocess.Popen(command, cwd=str(file_path.parent), stdout=log_file, stderr=log_file)
        bot_scripts[script_key] = {
            'process': process, 'file_name': file_ref, 'script_owner_id': user_id,
            'start_time': datetime.now(), 'user_folder': str(file_path.parent),
            'type': file_ext[1:], 'log_file': log_file,
        }
        conn = sqlite3.connect(DATABASE_PATH)
        conn.execute('UPDATE bot_stats SET stat_value = stat_value + 1 WHERE stat_name = ?', ('total_runs',))
        conn.commit()
        conn.close()
        bot_stats['total_runs'] = bot_stats.get('total_runs', 0) + 1
        await callback.answer(f'✅ Script started! (PID: {process.pid})', show_alert=True)
        file_token = file_callback_id(user_id, file_ref)
        rows = [
            [InlineKeyboardButton(text='🛑 Stop Script', callback_data=f'stop_script:{script_callback_id(script_key)}')],
            [InlineKeyboardButton(text='📋 View Output', callback_data=f'view_log:{file_token}')],
            [InlineKeyboardButton(text='📂 Open Folder', callback_data=f'open_folder:{folder_callback_id(user_id, folder_name_for_ref(file_ref))}')]
        ]
        await callback.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    except FileNotFoundError as exc:
        if log_file and not log_file.closed:
            log_file.close()
        await callback.answer('❌ Runtime not installed (Python/Node.js).', show_alert=True)
    except Exception as exc:
        if log_file and not log_file.closed:
            log_file.close()
        logger.exception('Error running script %s', file_ref)
        await callback.answer(f'❌ Error: {str(exc)[:150]}', show_alert=True)
@dp.callback_query(F.data.startswith("view_log:"))
async def callback_view_log(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    file_ref = resolve_file_ref(user_id, callback.data.split(':', 1)[1])
    if not file_ref:
        await callback.answer('❌ Script not found.', show_alert=True)
        return
    try:
        script_path = safe_file_path(user_id, file_ref)
        log_path = script_path.parent / f'.run_{script_path.stem}{script_path.suffix.lower()}.log'
        if not log_path.is_file():
            await callback.answer('❌ No output log yet.', show_alert=True)
            return
        content = log_path.read_text(errors='replace').strip() or '(No output yet.)'
        content = content[-3000:]
        script_key = f'{user_id}_{file_ref}'
        running = script_key in bot_scripts and bot_scripts[script_key]['process'].poll() is None
        text = (
            f"📋 <b>SCRIPT OUTPUT</b> — {'🟢 Running' if running else '🔴 Stopped'}\n"
            f"📄 <code>{html.escape(script_path.name)}</code>\n"
            f"<pre>{html.escape(content)}</pre>"
        )
        token = file_callback_id(user_id, file_ref)
        rows = [
            [InlineKeyboardButton(text='🔄 Refresh', callback_data=f'view_log:{token}')],
            [InlineKeyboardButton(text='📂 Open Folder', callback_data=f'open_folder:{folder_callback_id(user_id, folder_name_for_ref(file_ref))}')]
        ]
        await callback.message.answer(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode='HTML')
        await callback.answer()
    except Exception as exc:
        logger.exception('Log read error')
        await callback.answer(f'❌ Log read error: {str(exc)[:120]}', show_alert=True)
@dp.callback_query(F.data.startswith("stop_script:"))
async def callback_stop_script(callback: types.CallbackQuery):
    stop_token = callback.data.split(":", 1)[1]
    script_key = next((key for key in bot_scripts if key == stop_token or script_callback_id(key) == stop_token), None)
    if not script_key:
        await callback.answer("❌ Script not found or already stopped!", show_alert=True)
        return
    try:
        script_info = bot_scripts[script_key]
        process = script_info['process']
        log_file = script_info.get('log_file')
        if log_file and not log_file.closed:
            log_file.close()
        parent = psutil.Process(process.pid)
        for child in parent.children(recursive=True):
            child.terminate()
        parent.terminate()
        del bot_scripts[script_key]
        await callback.answer("✅ Script stopped successfully!", show_alert=True)
        if callback.from_user.id in admin_ids:
            await callback.message.edit_text("🛑 Script stopped!", parse_mode="HTML")
        else:
            await callback_back_to_main(callback)
    except Exception as exc:
        logger.exception('Error stopping script')
        await callback.answer(f"❌ Error: {str(exc)[:120]}", show_alert=True)
@dp.callback_query(F.data.startswith("extract_zip:"))
async def callback_extract_zip(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    file_ref = resolve_file_ref(user_id, callback.data.split(':', 1)[1])
    if not file_ref:
        await callback.answer('❌ ZIP not found.', show_alert=True)
        return
    try:
        zip_path = safe_file_path(user_id, file_ref)
        if zip_path.suffix.lower() != '.zip' or not zipfile.is_zipfile(zip_path):
            await callback.answer('❌ Invalid ZIP file.', show_alert=True)
            return
        status = await callback.message.answer('📦 Safely extracting files into this folder…')
        user_root = UPLOAD_BOTS_DIR / str(user_id)
        destination_folder = zip_path.parent
        extracted, skipped, total_bytes = [], 0, 0
        conn = sqlite3.connect(DATABASE_PATH)
        with zipfile.ZipFile(zip_path, 'r') as archive:
            entries = [info for info in archive.infolist() if not info.is_dir()]
            if len(entries) > MAX_FOLDER_FILES:
                raise ValueError(f'ZIP has too many files (maximum {MAX_FOLDER_FILES}).')
            for info in entries:
                internal = info.filename.replace('\\', '/')
                pure = Path(internal)
                if internal.startswith('/') or '..' in pure.parts or not pure.name:
                    skipped += 1
                    continue
                unix_mode = (info.external_attr >> 16) & 0o170000
                if unix_mode == 0o120000:
                    skipped += 1
                    continue
                total_bytes += info.file_size
                if info.file_size < 0 or total_bytes > MAX_ZIP_UNPACKED_BYTES:
                    raise ValueError('ZIP expands beyond the 50 MB extraction limit.')
                base_name = safe_upload_filename(pure.name)
                destination = unique_destination(destination_folder, base_name)
                with archive.open(info, 'r') as source, open(destination, 'wb') as target:
                    remaining = info.file_size
                    while remaining:
                        chunk = source.read(min(1024 * 1024, remaining))
                        if not chunk:
                            break
                        target.write(chunk)
                        remaining -= len(chunk)
                    if remaining:
                        destination.unlink(missing_ok=True)
                        skipped += 1
                        continue
                ref = destination.relative_to(user_root).as_posix()
                kind = destination.suffix.lstrip('.').lower() or 'file'
                if user_id not in user_files:
                    user_files[user_id] = []
                if not any(existing == ref for existing, _ in user_files[user_id]):
                    user_files[user_id].append((ref, kind))
                conn.execute(
                    'INSERT OR REPLACE INTO user_files (user_id, file_name, file_type, upload_date) VALUES (?, ?, ?, ?)',
                    (user_id, ref, kind, datetime.now().isoformat())
                )
                extracted.append(ref)
        conn.commit()
        conn.close()
        preview = '\n'.join(f'• <code>{html.escape(Path(ref).name)}</code>' for ref in extracted[:15]) or 'No files extracted.'
        if len(extracted) > 15:
            preview += f'\n… and {len(extracted) - 15} more'
        await status.edit_text(
            f'✅ Extracted {len(extracted)} file(s) into <code>{html.escape(folder_name_for_ref(file_ref))}/</code>.\n'
            f'⏭ Skipped unsafe entries: {skipped}\n{preview}',
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text='📂 Open Folder', callback_data=f'open_folder:{folder_callback_id(user_id, folder_name_for_ref(file_ref))}')],
                [InlineKeyboardButton(text='📁 My Folders', callback_data='check_files')]
            ]), parse_mode='HTML'
        )
        await callback.answer('ZIP extracted safely.')
    except zipfile.BadZipFile:
        await callback.answer('❌ Corrupted ZIP.', show_alert=True)
    except Exception as exc:
        logger.exception('ZIP extraction failed')
        try:
            await callback.message.answer(f'❌ Extraction failed: {html.escape(str(exc)[:180])}', parse_mode='HTML')
        except Exception:
            pass
        await callback.answer('ZIP extraction failed.', show_alert=True)
@dp.callback_query(F.data.startswith("delete_file:"))
async def callback_delete_file(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    file_ref = resolve_file_ref(user_id, callback.data.split(':', 1)[1])
    if not file_ref:
        await callback.answer('❌ File not found.', show_alert=True)
        return
    try:
        file_path = safe_file_path(user_id, file_ref)
        script_key = f'{user_id}_{file_ref}'
        if script_key in bot_scripts:
            _stop_script(script_key)
        if file_path.is_file():
            file_path.unlink()
        user_files[user_id] = [(ref, kind) for ref, kind in user_files.get(user_id, []) if ref != file_ref]
        user_favorites[user_id] = [ref for ref in user_favorites.get(user_id, []) if ref != file_ref]
        conn = sqlite3.connect(DATABASE_PATH)
        conn.execute('DELETE FROM user_files WHERE user_id = ? AND file_name = ?', (user_id, file_ref))
        conn.execute('DELETE FROM favorites WHERE user_id = ? AND file_name = ?', (user_id, file_ref))
        conn.commit()
        conn.close()
        await callback.answer('✅ File deleted.', show_alert=True)
        await callback_check_files(callback)
    except Exception as exc:
        logger.exception('File deletion failed')
        await callback.answer(f'❌ Error: {str(exc)[:120]}', show_alert=True)
@dp.callback_query(F.data == "admin_total_users")
async def callback_admin_total_users(callback: types.CallbackQuery):
    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    user_list = "\n".join([f"• <code>{uid}</code>" for uid in list(active_users)[:15]])
    text = f"""
╔═══════════════════════╗
    👥 <b>USER STATISTICS</b> 👥
╚═══════════════════════╝

📊 <b>Total Users:</b> {len(active_users)}
🚫 <b>Banned:</b> {len(banned_users)}
✅ <b>Active:</b> {len(active_users) - len(banned_users)}

<b>📝 Recent Users (15):</b>
{user_list}

{'...' if len(active_users) > 15 else ''}
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_total_files")
async def callback_admin_total_files(callback: types.CallbackQuery):
    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    total_files = sum(len(files) for files in user_files.values())
    py_files = sum(1 for files in user_files.values() for f in files if f[1] == 'py')
    js_files = sum(1 for files in user_files.values() for f in files if f[1] == 'js')
    zip_files = sum(1 for files in user_files.values() for f in files if f[1] == 'zip')

    text = f"""
╔═══════════════════════╗
    📁 <b>FILE STATISTICS</b> 📁
╚═══════════════════════╝

📊 <b>Total Files:</b> {total_files}

<b>📦 By Type:</b>
🐍 Python: {py_files}
🟨 JavaScript: {js_files}
📦 ZIP: {zip_files}

<b>📈 Top Users:</b>
"""

    top_users = sorted(user_files.items(), key=lambda x: len(x[1]), reverse=True)[:5]
    for user_id, files in top_users:
        text += f"• User <code>{user_id}</code>: {len(files)} files\n"

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_running_scripts")
async def callback_admin_running_scripts(callback: types.CallbackQuery):
    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    if not bot_scripts:
        text = """
╔═══════════════════════╗
    🚀 <b>RUNNING SCRIPTS</b> 🚀
╚═══════════════════════╝

💤 No scripts running currently
"""
        buttons = []
    else:
        text = f"""
╔═══════════════════════╗
    🚀 <b>RUNNING ({len(bot_scripts)})</b> 🚀
╚═══════════════════════╝

"""
        buttons = []
        for script_key, info in bot_scripts.items():
            runtime = (datetime.now() - info['start_time']).total_seconds()
            text += f"🔸 <code>{info['file_name']}</code>\n"
            text += f"   PID: {info['process'].pid} | User: {info['script_owner_id']}\n"
            text += f"   Runtime: {int(runtime)}s\n\n"
            buttons.append([InlineKeyboardButton(
                text=f"🛑 Stop {info['file_name'][:15]}",
                callback_data=f"stop_script:{script_callback_id(script_key)}"
            )])

    buttons.append([InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")])
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_premium_users")
async def callback_admin_premium_users(callback: types.CallbackQuery):
    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    premium_users = [(u, data) for u, data in user_subscriptions.items() if data['expiry'] > datetime.now()]

    if not premium_users:
        text = """
╔═══════════════════════╗
    💎 <b>PREMIUM USERS</b> 💎
╚═══════════════════════╝

No active premium subscriptions.
"""
    else:
        text = f"""
╔═══════════════════════╗
    💎 <b>PREMIUM ({len(premium_users)})</b> 💎
╚═══════════════════════╝

"""
        for user_id, data in premium_users:
            expiry_date = data['expiry'].strftime('%Y-%m-%d')
            text += f"💎 User <code>{user_id}</code>\n   Expires: {expiry_date}\n\n"

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Add Premium", callback_data="add_premium")],
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_analytics")
async def callback_admin_analytics(callback: types.CallbackQuery):
    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    text = f"""
╔═══════════════════════╗
    📊 <b>BOT ANALYTICS</b> 📊
╚═══════════════════════╝

<b>📈 GLOBAL STATS:</b>

📤 Total Uploads: {bot_stats.get('total_uploads', 0)}
📥 Total Downloads: {bot_stats.get('total_downloads', 0)}
▶️ Script Runs: {bot_stats.get('total_runs', 0)}
👥 Total Users: {len(active_users)}
📁 Total Files: {sum(len(files) for files in user_files.values())}
🚀 Running Now: {len(bot_scripts)}
⭐ Total Favorites: {sum(len(favs) for favs in user_favorites.values())}

<b>💎 PREMIUM:</b>
Active: {len([u for u in user_subscriptions if user_subscriptions[u]['expiry'] > datetime.now()])}
Expired: {len([u for u in user_subscriptions if user_subscriptions[u]['expiry'] <= datetime.now()])}

<b>🛡️ SECURITY:</b>
Banned Users: {len(banned_users)}
Admins: {len(admin_ids)}
Bot Status: {'🔒 Locked' if bot_locked else '✅ Active'}
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_system_status")
async def callback_admin_system_status(callback: types.CallbackQuery):
    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    cpu = psutil.cpu_percent(interval=1)
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage('/')

    text = f"""
╔═══════════════════════╗
    ⚙️ <b>SYSTEM STATUS</b> ⚙️
╚═══════════════════════╝

<b>💻 CPU:</b>
Usage: {cpu}%
{'🟢 Normal' if cpu < 70 else '🟡 High' if cpu < 90 else '🔴 Critical'}

<b>🧠 MEMORY:</b>
Used: {memory.percent}%
Free: {memory.available / (1024**3):.1f} GB
Total: {memory.total / (1024**3):.1f} GB

<b>💾 DISK:</b>
Used: {disk.percent}%
Free: {disk.free / (1024**3):.1f} GB
Total: {disk.total / (1024**3):.1f} GB

<b>🤖 BOT STATUS:</b>
Status: {'🔒 Locked' if bot_locked else '✅ Running'}
Scripts: {len(bot_scripts)} active
Uptime: ✅ Online
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Refresh", callback_data="admin_system_status")],
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_add_admin")
async def callback_admin_add_admin(callback: types.CallbackQuery):
    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    text = """
╔═══════════════════════╗
    ➕ <b>ADD ADMIN</b> ➕
╚═══════════════════════╝

To add a new admin, use:
<code>/addadmin USER_ID</code>

<b>Example:</b>
<code>/addadmin 123456789</code>

The user will get full admin privileges!
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_remove_admin")
async def callback_admin_remove_admin(callback: types.CallbackQuery):
    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    text = f"""
╔═══════════════════════╗
    ➖ <b>REMOVE ADMIN</b> ➖
╚═══════════════════════╝

<b>Current Admins ({len(admin_ids)}):</b>

"""

    for admin_id in admin_ids:
        text += f"👑 <code>{admin_id}</code>\n"

    text += "\n<b>To remove:</b>\n<code>/removeadmin USER_ID</code>"

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_ban_user")
async def callback_admin_ban_user(callback: types.CallbackQuery):
    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    text = f"""
╔═══════════════════════╗
    🚫 <b>BAN USER</b> 🚫
╚═══════════════════════╝

<b>Currently Banned:</b> {len(banned_users)} users

To ban a user, use:
<code>/ban USER_ID REASON</code>

<b>Example:</b>
<code>/ban 123456789 Spam</code>

Banned users cannot use the bot!
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_unban_user")
async def callback_admin_unban_user(callback: types.CallbackQuery):
    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    text = f"""
╔═══════════════════════╗
    ✅ <b>UNBAN USER</b> ✅
╚═══════════════════════╝

<b>Banned Users:</b> {len(banned_users)}

"""

    if banned_users:
        text += "<b>List:</b>\n"
        for ban_id in list(banned_users)[:10]:
            text += f"🚫 <code>{ban_id}</code>\n"

    text += "\n<b>To unban:</b>\n<code>/unban USER_ID</code>"

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "lock_bot")
async def callback_lock_bot(callback: types.CallbackQuery):
    global bot_locked

    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    bot_locked = not bot_locked
    status = "🔒 LOCKED" if bot_locked else "🔓 UNLOCKED"

    await callback.answer(f"Bot is now {status}!", show_alert=True)
    await callback_admin_panel(callback)

@dp.callback_query(F.data == "broadcast")
async def callback_broadcast(callback: types.CallbackQuery):
    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    text = f"""
╔═══════════════════════╗
    📢 <b>BROADCAST</b> 📢
╚═══════════════════════╝

Send a message to all users!

<b>Total Recipients:</b> {len(active_users)}

<b>Command:</b>
<code>/broadcast Your message here</code>

⚠️ Use this feature responsibly!
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "add_premium")
async def callback_add_premium(callback: types.CallbackQuery):
    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    text = """
╔═══════════════════════╗
    💎 <b>ADD PREMIUM</b> 💎
╚═══════════════════════╝

Give premium access to users!

<b>Command:</b>
<code>/addpremium USER_ID DAYS</code>

<b>Examples:</b>
<code>/addpremium 123456789 30</code> (30 days)
<code>/addpremium 987654321 7</code> (7 days)

Premium benefits:
• 50 file limit (vs 20)
• Priority support
• Premium badge
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_clean_files")
async def callback_admin_clean_files(callback: types.CallbackQuery):
    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    text = """
╔═══════════════════════╗
    🗑️ <b>CLEAN FILES</b> 🗑️
╚═══════════════════════╝

Clean old or unused files from the system.

<b>Options:</b>
• Delete files older than 30 days
• Remove files from banned users
• Clean temp/log files

<b>Command:</b>
<code>/clean OPTION</code>

⚠️ This action cannot be undone!
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_backup_db")
async def callback_admin_backup_db(callback: types.CallbackQuery):
    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    try:
        backup_path = IROTECH_DIR / f"backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"

        conn = sqlite3.connect(DATABASE_PATH)
        backup_conn = sqlite3.connect(backup_path)
        conn.backup(backup_conn)
        backup_conn.close()
        conn.close()

        await callback.answer("✅ Database backed up!", show_alert=True)

        await callback.message.answer_document(
            FSInputFile(backup_path),
            caption="💾 <b>Database Backup</b>\n\nCreated: " + datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            parse_mode="HTML"
        )

        backup_path.unlink()

    except Exception as e:
        logger.error(f"Backup error: {e}")
        await callback.answer(f"❌ Backup failed: {str(e)}", show_alert=True)

@dp.callback_query(F.data == "admin_view_logs")
async def callback_admin_view_logs(callback: types.CallbackQuery):
    if callback.from_user.id not in admin_ids:
        await callback.answer("❌ Admin only!", show_alert=True)
        return

    text = """
╔═══════════════════════╗
    📝 <b>SYSTEM LOGS</b> 📝
╚═══════════════════════╝

View bot logs and activity.

<b>Available Logs:</b>
• Error logs
• User activity
• Script executions
• Admin actions

Logs are stored in the system directory.
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "admin_restart_bot")
async def callback_admin_restart_bot(callback: types.CallbackQuery):
    if callback.from_user.id != OWNER_ID:
        await callback.answer("❌ Owner only!", show_alert=True)
        return

    text = """
╔═══════════════════════╗
    🔄 <b>RESTART BOT</b> 🔄
╚═══════════════════════╝

⚠️ <b>WARNING:</b>
This will restart the entire bot!

All running scripts will be stopped.
Users may experience brief downtime.

<b>Only use if necessary!</b>

Use <code>/restart</code> to confirm.
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Admin Panel", callback_data="admin_panel")]
    ])

    await callback.message.edit_text(text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

@dp.message(Command("addadmin"))
async def cmd_add_admin(message: types.Message):
    if message.from_user.id not in admin_ids:
        await message.answer("❌ Permission denied!")
        return

    try:
        args = message.text.split()
        if len(args) != 2:
            await message.answer("Usage: /addadmin USER_ID")
            return

        new_admin_id = int(args[1])

        if new_admin_id in admin_ids:
            await message.answer(f"✅ User {new_admin_id} is already an admin!")
            return

        admin_ids.add(new_admin_id)

        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        c.execute('INSERT OR IGNORE INTO admins (user_id) VALUES (?)', (new_admin_id,))
        conn.commit()
        conn.close()

        await message.answer(f"✅ User <code>{new_admin_id}</code> added as admin!", parse_mode="HTML")

    except ValueError:
        await message.answer("❌ Invalid USER_ID!")
    except Exception as e:
        logger.error(f"Error adding admin: {e}")
        await message.answer(f"❌ Error: {str(e)}")

@dp.message(Command("removeadmin"))
async def cmd_remove_admin(message: types.Message):
    if message.from_user.id != OWNER_ID:
        await message.answer("❌ Only owner can remove admins!")
        return

    try:
        args = message.text.split()
        if len(args) != 2:
            await message.answer("Usage: /removeadmin USER_ID")
            return

        remove_admin_id = int(args[1])

        if remove_admin_id == OWNER_ID:
            await message.answer("❌ Cannot remove owner!")
            return

        if remove_admin_id not in admin_ids:
            await message.answer(f"❌ User {remove_admin_id} is not an admin!")
            return

        admin_ids.remove(remove_admin_id)

        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        c.execute('DELETE FROM admins WHERE user_id = ?', (remove_admin_id,))
        conn.commit()
        conn.close()

        await message.answer(f"✅ User <code>{remove_admin_id}</code> removed from admins!", parse_mode="HTML")

    except ValueError:
        await message.answer("❌ Invalid USER_ID!")
    except Exception as e:
        logger.error(f"Error removing admin: {e}")
        await message.answer(f"❌ Error: {str(e)}")

@dp.message(Command("addpremium"))
async def cmd_add_premium(message: types.Message):
    if message.from_user.id not in admin_ids:
        await message.answer("❌ Permission denied!")
        return

    try:
        args = message.text.split()
        if len(args) != 3:
            await message.answer("Usage: /addpremium USER_ID DAYS")
            return

        user_id = int(args[1])
        days = int(args[2])

        if days <= 0:
            await message.answer("❌ Days must be greater than 0!")
            return

        expiry = datetime.now() + timedelta(days=days)
        user_subscriptions[user_id] = {'expiry': expiry}

        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        c.execute('INSERT OR REPLACE INTO subscriptions (user_id, expiry) VALUES (?, ?)',
                  (user_id, expiry.isoformat()))
        conn.commit()
        conn.close()

        await message.answer(
            f"✅ <b>Premium Added!</b>\n\n"
            f"User: <code>{user_id}</code>\n"
            f"Duration: {days} days\n"
            f"Expires: {expiry.strftime('%Y-%m-%d %H:%M')}",
            parse_mode="HTML"
        )

    except ValueError:
        await message.answer("❌ Invalid input!")
    except Exception as e:
        logger.error(f"Error adding premium: {e}")
        await message.answer(f"❌ Error: {str(e)}")

@dp.message(Command("ban"))
async def cmd_ban_user(message: types.Message):
    if message.from_user.id not in admin_ids:
        await message.answer("❌ Permission denied!")
        return

    try:
        args = message.text.split(maxsplit=2)
        if len(args) < 2:
            await message.answer("Usage: /ban USER_ID [REASON]")
            return

        ban_user_id = int(args[1])
        reason = args[2] if len(args) > 2 else "No reason provided"

        if ban_user_id in admin_ids:
            await message.answer("❌ Cannot ban an admin!")
            return

        banned_users.add(ban_user_id)

        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        c.execute('INSERT OR REPLACE INTO banned_users (user_id, banned_date, reason) VALUES (?, ?, ?)',
                  (ban_user_id, datetime.now().isoformat(), reason))
        conn.commit()
        conn.close()

        await message.answer(f"🚫 User <code>{ban_user_id}</code> has been banned!\n\nReason: {reason}", parse_mode="HTML")

    except ValueError:
        await message.answer("❌ Invalid USER_ID!")
    except Exception as e:
        logger.error(f"Error banning user: {e}")
        await message.answer(f"❌ Error: {str(e)}")

@dp.message(Command("unban"))
async def cmd_unban_user(message: types.Message):
    if message.from_user.id not in admin_ids:
        await message.answer("❌ Permission denied!")
        return

    try:
        args = message.text.split()
        if len(args) != 2:
            await message.answer("Usage: /unban USER_ID")
            return

        unban_user_id = int(args[1])

        if unban_user_id not in banned_users:
            await message.answer(f"❌ User {unban_user_id} is not banned!")
            return

        banned_users.remove(unban_user_id)

        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        c.execute('DELETE FROM banned_users WHERE user_id = ?', (unban_user_id,))
        conn.commit()
        conn.close()

        await message.answer(f"✅ User <code>{unban_user_id}</code> has been unbanned!", parse_mode="HTML")

    except ValueError:
        await message.answer("❌ Invalid USER_ID!")
    except Exception as e:
        logger.error(f"Error unbanning user: {e}")
        await message.answer(f"❌ Error: {str(e)}")

@dp.message(Command("broadcast"))
async def cmd_broadcast(message: types.Message):
    if message.from_user.id not in admin_ids:
        await message.answer("❌ Permission denied!")
        return

    try:
        broadcast_text = message.text.replace("/broadcast", "", 1).strip()

        if not broadcast_text:
            await message.answer("Usage: /broadcast Your message here")
            return

        sent_count = 0
        failed_count = 0

        status_msg = await message.answer(f"📢 Broadcasting to {len(active_users)} users...")

        for user_id in active_users:
            if user_id in banned_users:
                continue

            try:
                await bot.send_message(user_id, f"📢 <b>Announcement:</b>\n\n{broadcast_text}", parse_mode="HTML")
                sent_count += 1
                await asyncio.sleep(0.05)
            except Exception as e:
                logger.error(f"Failed to send to {user_id}: {e}")
                failed_count += 1

        await status_msg.edit_text(
            f"✅ <b>Broadcast Complete!</b>\n\n"
            f"✅ Sent: {sent_count}\n"
            f"❌ Failed: {failed_count}",
            parse_mode="HTML"
        )

    except Exception as e:
        logger.error(f"Error broadcasting: {e}")
        await message.answer(f"❌ Error: {str(e)}")

@dp.message(Command("search"))
async def cmd_search_files(message: types.Message):
    user_id = message.from_user.id

    try:
        args = message.text.split(maxsplit=1)
        if len(args) < 2:
            await message.answer("Usage: /search filename")
            return

        search_term = args[1].lower()
        user_file_list = user_files.get(user_id, [])

        matches = [f for f in user_file_list if search_term in f[0].lower()]

        if not matches:
            await message.answer(f"🔍 No files found matching '<code>{search_term}</code>'", parse_mode="HTML")
            return

        text = f"🔍 <b>Search Results ({len(matches)}):</b>\n\n"

        for file_name, file_type in matches:
            icon = "🐍" if file_type == "py" else "🟨" if file_type == "js" else "📦"
            text += f"{icon} <code>{file_name}</code>\n"

        await message.answer(text, parse_mode="HTML")

    except Exception as e:
        logger.error(f"Search error: {e}")
        await message.answer(f"❌ Error: {str(e)}")

@dp.message(Command("help"))
async def cmd_help(message: types.Message):
    text = """
╔═══════════════════════╗
    ℹ️ <b>HELP & INFO</b> ℹ️
╚═══════════════════════╝

<b>🎯 HOW TO USE:</b>

1️⃣ <b>Upload Files:</b>
   • Click 'Upload File'
   • Send any file and reply with a folder name
   • Reuse the same name to add more files

2️⃣ <b>Run Scripts:</b>
   • Go to 'My Files'
   • Open My Files → folder → Run a .py or .js file
   • Monitor script execution

3️⃣ <b>Manage Files:</b>
   • View all files in 'My Files'
   • Add to favorites with ⭐
   • Delete unwanted files

4️⃣ <b>Search:</b>
   • Use /search [filename]
   • Quick file lookup

━━━━━━━━━━━━━━━━━━━━
<b>💡 COMMANDS:</b>

/start - Start the bot
/help - Show this help
/search - Search files
/stats - Your statistics
/premium - Free info

<b>Need help? Contact owner! 💬</b>
"""

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎯 Features", callback_data="all_features")],
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])

    await message.answer(text, reply_markup=back_keyboard, parse_mode="HTML")

@dp.message(Command("stats"))
async def cmd_stats(message: types.Message):
    user_id = message.from_user.id
    user_file_count = len(user_files.get(user_id, []))
    user_fav_count = len(user_favorites.get(user_id, []))
    is_premium = user_id in user_subscriptions and user_subscriptions[user_id]['expiry'] > datetime.now()

    text = f"""
╔═══════════════════════╗
    📊 <b>YOUR STATISTICS</b> 📊
╚═══════════════════════╝

<b>👤 USER INFO:</b>

🆔 User ID: <code>{user_id}</code>
👤 Name: {message.from_user.full_name}
📦 Files Uploaded: {user_file_count} (Unlimited ♾️)
⭐ Favorites: {user_fav_count}
💎 Account: Free 🆓 (Unlimited ♾️)
🚀 Running: {sum(1 for k in bot_scripts if k.startswith(f"{user_id}_"))}

━━━━━━━━━━━━━━━━━━━━
📈 <b>USAGE:</b>

📤 Uploads: {bot_stats.get('total_uploads', 0)}
📥 Downloads: {bot_stats.get('total_downloads', 0)}
▶️ Script Runs: {bot_stats.get('total_runs', 0)}

{'✅ Bot Status: Active' if not bot_locked else '🔒 Bot: Maintenance'}
"""

    if user_id in admin_ids:
        text += f"\n━━━━━━━━━━━━━━━━━━━━\n👑 <b>ADMIN STATS:</b>\n"
        text += f"👥 Total Users: {len(active_users)}\n"
        text += f"📁 Total Files: {sum(len(files) for files in user_files.values())}\n"

    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])

    await message.answer(text, reply_markup=back_keyboard, parse_mode="HTML")



def _stop_script(key):
    info = bot_scripts.get(key)
    if not info:
        return False
    try:
        lf = info.get('log_file')
        if lf and not lf.closed:
            lf.close()
        parent = psutil.Process(info['process'].pid)
        for ch in parent.children(recursive=True):
            ch.terminate()
        parent.terminate()
    except Exception:
        pass
    bot_scripts.pop(key, None)
    return True

async def main():
    logger.info("Starting Telegram-only hosting bot...")
    await dp.start_polling(bot)
if __name__ == "__main__":
    asyncio.run(main())
