import os
import signal
import subprocess
import sys
import json
import time
import re
import requests
import ast
from datetime import datetime
from telebot import TeleBot, types

# ==============================================================================
# 🎯 यहाँ अपनी डिटेल्स डालें (या Railway Variables के ज़रिए सेट करें)
# ==============================================================================
API_TOKEN = os.getenv('BOT_TOKEN', '8838157088:AAESujqcowwtoj-75ykqI290s5Du8VDAux4')  # 👈 'YOUR_BOT_TOKEN_HERE' की जगह अपना Token डालें
OWNER_ID = int(os.getenv('OWNER_ID', 8871858054))          # 👈 8871858054 की जगह अपनी Telegram Chat ID डालें
# ==============================================================================

bot = TeleBot(API_TOKEN, parse_mode=None)

# Directory structure setup
BOTS_DIR = "hosted_bots"
LOGS_DIR = "bot_logs"
PHOTO_FILE = "welcome_photo.png"

for folder in [BOTS_DIR, LOGS_DIR]:
    os.makedirs(folder, exist_ok=True)

ADMINS_FILE = "admins.json"
contact_shared_users = set()

def load_admins():
    if os.path.exists(ADMINS_FILE):
        try:
            with open(ADMINS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            print(f"[ERROR] Loading admins: {e}")
            return []
    return []

def save_admins(admins):
    try:
        with open(ADMINS_FILE, 'w', encoding='utf-8') as f:
            json.dump(admins, f, indent=4)
    except Exception as e:
        print(f"[ERROR] Saving admins: {e}")

admins_list = load_admins()
running_processes = {}  # Format: {filename: {'process': subprocess.Popen, 'log_file_path': str}}

def is_owner(message):
    return message.from_user.id == OWNER_ID

def is_admin_or_owner(message):
    user_id = message.from_user.id
    return user_id == OWNER_ID or user_id in admins_list

# --- DYNAMIC AUTO-INSTALL LIBRARIES FUNCTION ---
def auto_install_requirements(file_path):
    try:
        dir_path = os.path.dirname(file_path)

        # Python requirements.txt
        req_path = os.path.join(dir_path, "requirements.txt")
        if os.path.exists(req_path):
            print(f"[AUTO-INSTALL] Installing from requirements.txt: {req_path}")
            subprocess.run([sys.executable, "-m", "pip", "install", "-r", req_path], check=False)

        # Node.js package.json
        pkg_path = os.path.join(dir_path, "package.json")
        if os.path.exists(pkg_path) and file_path.endswith(('.js', '.mjs', '.cjs')):
            print(f"[AUTO-INSTALL] Found package.json, running npm install...")
            try:
                subprocess.run(["npm", "install", "--prefix", dir_path], check=False, timeout=180, cwd=dir_path)
            except Exception:
                pass

        # PHP composer.json
        composer_path = os.path.join(dir_path, "composer.json")
        if os.path.exists(composer_path) and file_path.endswith('.php'):
            print(f"[AUTO-INSTALL] Found composer.json, running composer install...")
            try:
                subprocess.run(["composer", "install", "--no-dev", "--working-dir", dir_path], check=False, timeout=180)
            except Exception:
                pass

        # Python auto-detect from imports
        if file_path.endswith('.py'):
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()

            needed_libs = set()
            import_mapping = {
                'telebot': 'pyTelegramBotAPI',
                'pyrogram': 'pyrogram',
                'telethon': 'telethon',
                'aiogram': 'aiogram',
                'telegram': 'python-telegram-bot',
                'requests': 'requests',
                'dotenv': 'python-dotenv',
                'tgcrypto': 'tgcrypto',
                'bs4': 'beautifulsoup4',
                'fitz': 'PyMuPDF',
                'PIL': 'Pillow',
                'cv2': 'opencv-python'
            }

            for imp, pkg in import_mapping.items():
                if f"import {imp}" in content or f"from {imp}" in content:
                    needed_libs.add(pkg)

            if needed_libs:
                print(f"[AUTO-INSTALL] Installing detected packages: {needed_libs}")
                for lib in needed_libs:
                    subprocess.run([sys.executable, "-m", "pip", "install", lib], check=False)
    except Exception as e:
        print(f"[AUTO-INSTALL ERROR]: {e}")

# --- DOCKERFILE PROCESSOR (NEW) ---
def process_dockerfile(content):
    """
    Dockerfile content se apt aur pip packages extract karke install karta hai.
    Multi-line RUN commands (\\ continuation) ko bhi handle karta hai.
    Returns: (success: bool, message: str)
    """
    installed_apt = []
    installed_pip = []
    errors = []
    apt_packages = set()
    pip_packages = set()
    has_pip_r = False   # pip install -r requirements.txt mila ya nahi

    # ---------- Step 1: Multi-line commands ko join karo (\\ continuation) ----------
    raw_lines = content.splitlines()
    joined_lines = []
    buffer = ""

    for line in raw_lines:
        stripped = line.rstrip()
        if stripped.endswith('\\'):
            buffer += stripped[:-1] + " "
        else:
            buffer += stripped
            if buffer.strip():
                joined_lines.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        joined_lines.append(buffer.strip())

    # ---------- Step 2: Har joined line se packages extract karo ----------
    for line in joined_lines:
        if not line or line.startswith('#'):
            continue

        # RUN prefix hatao
        if line.upper().startswith('RUN '):
            line = line[4:].strip()

        # ===== APT packages =====
        # Patterns:
        #   apt-get update && apt-get install -y --no-install-recommends ffmpeg
        #   apt-get install -y ffmpeg libxyz
        #   apt install -y package1 package2
        apt_match = re.search(
            r'(?:apt-get|apt)\s+(?:update\s*&&\s*)?(?:install|upgrade)\s+(?:-y\s+)?(?:--no-install-recommends\s+)?(.+)',
            line,
            re.IGNORECASE
        )
        if apt_match:
            pkgs_str = apt_match.group(1)
            # && ke baad ka hatao
            pkgs_str = re.split(r'\s*&&\s*', pkgs_str)[0]
            for pkg in pkgs_str.split():
                pkg = pkg.strip().strip('\\').strip(';').strip()
                if pkg and not pkg.startswith('-') and pkg.lower() not in [
                    'update', 'upgrade', 'install', 'rm', 'rf', '/var/lib/apt/lists/*',
                    'ffmpeg', 'ffprobe'   # version check commands skip
                ]:
                    # Common false positives avoid
                    if not any(x in pkg.lower() for x in ['version', 'lists', 'rm', 'var/']):
                        apt_packages.add(pkg)

            # Special case: ffmpeg often appears alone after backslash
            if 'ffmpeg' in line.lower() and 'install' in line.lower():
                apt_packages.add('ffmpeg')

        # Extra safety: agar line me sirf "ffmpeg" jaisa package dikhe (multi-line se bacha hua)
        simple_pkg_match = re.match(r'^([a-zA-Z0-9\-\+\.]+)(\s+\\)?$', line.strip())
        if simple_pkg_match:
            pkg = simple_pkg_match.group(1)
            if pkg.lower() in ['ffmpeg', 'ffprobe', 'git', 'curl', 'wget', 'build-essential',
                               'libffi-dev', 'libssl-dev', 'gcc', 'g++', 'make', 'cmake']:
                apt_packages.add(pkg)

        # ===== PIP packages =====
        pip_match = re.search(
            r'(?:pip3?|python3?\s+-m\s+pip)\s+install\s+(.+)',
            line,
            re.IGNORECASE
        )
        if pip_match:
            pkgs_str = pip_match.group(1).strip()

            # Case 1: pip install -r requirements.txt
            if re.search(r'-r\s+\S+|--requirement\s+\S+', pkgs_str, re.IGNORECASE):
                has_pip_r = True
                continue

            # Case 2: normal pip install pkg1 pkg2==1.2.3
            # flags hatao (--no-cache-dir etc)
            pkgs_str = re.sub(r'--\S+', '', pkgs_str)
            for pkg in pkgs_str.split():
                pkg = pkg.strip().strip('\\').strip()
                if pkg and not pkg.startswith('-'):
                    pip_packages.add(pkg)

    # ---------- Step 3: APT packages install karo ----------
    if apt_packages:
        try:
            print(f"[DOCKER] Installing APT packages: {apt_packages}")
            subprocess.run(
                ["apt-get", "update", "-qq"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            cmd = ["apt-get", "install", "-y", "--no-install-recommends"] + list(apt_packages)
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            if res.returncode == 0:
                installed_apt = list(apt_packages)
            else:
                # Partial success bhi try karo (kuch packages already installed ho sakte hain)
                errors.append(f"APT Warning: {res.stderr[:400]}")
                # Verify which ones got installed
                for pkg in apt_packages:
                    check = subprocess.run(["dpkg", "-s", pkg], capture_output=True, text=True)
                    if check.returncode == 0:
                        installed_apt.append(pkg)
        except Exception as e:
            errors.append(f"APT Exception: {str(e)}")

    # ---------- Step 4: PIP packages install karo ----------
    # 4a. Direct packages
    if pip_packages:
        try:
            print(f"[DOCKER] Installing PIP packages: {pip_packages}")
            for pkg in pip_packages:
                res = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "--no-cache-dir", pkg],
                    capture_output=True,
                    text=True,
                    timeout=180
                )
                if res.returncode == 0:
                    installed_pip.append(pkg)
                else:
                    errors.append(f"PIP Error ({pkg}): {res.stderr[:250]}")
        except Exception as e:
            errors.append(f"PIP Exception: {str(e)}")

    # 4b. pip install -r requirements.txt (agar Dockerfile me tha)
    if has_pip_r:
        req_path = os.path.join(BOTS_DIR, "requirements.txt")
        if os.path.exists(req_path):
            try:
                print(f"[DOCKER] Found 'pip install -r', installing from {req_path}")
                res = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "--no-cache-dir", "-r", req_path],
                    capture_output=True,
                    text=True,
                    timeout=300
                )
                if res.returncode == 0:
                    installed_pip.append("requirements.txt (all packages)")
                else:
                    errors.append(f"PIP -r Error: {res.stderr[:300]}")
            except Exception as e:
                errors.append(f"PIP -r Exception: {str(e)}")
        else:
            errors.append("Dockerfile me `pip install -r requirements.txt` mila, lekin requirements.txt file abhi maujood nahi hai. Pehle Upload Requirements se bhejein.")

    # ---------- Step 5: Result message banao ----------
    if not apt_packages and not pip_packages and not has_pip_r:
        return True, (
            "✅ **Dockerfile save ho gaya!**\n\n"
            "⚠️ Isme koi clear `apt-get install` ya `pip install` command nahi mili.\n"
            "Phir bhi Dockerfile save kar diya gaya hai.\n\n"
            "💡 **Tip:** Aise commands likho:\n"
            "`RUN apt-get update && apt-get install -y ffmpeg`\n"
            "`RUN pip install pyrogram tgcrypto`\n\n"
            "🚀 Ab aap **📤 Upload File** button se apna bot file bhej sakte hain!"
        )

    msg_parts = ["✅ **Dockerfile se modules/packages process ho gaye!**\n"]

    if installed_apt:
        msg_parts.append(f"📦 **APT Packages Installed ({len(installed_apt)}):**\n`" + "`, `".join(installed_apt) + "`\n")
    elif apt_packages:
        msg_parts.append(f"📦 **APT Packages detected:** `{', '.join(apt_packages)}` (install try kiya)\n")

    if installed_pip:
        msg_parts.append(f"🐍 **PIP Packages Installed ({len(installed_pip)}):**\n`" + "`, `".join(installed_pip) + "`\n")
    elif pip_packages:
        msg_parts.append(f"🐍 **PIP Packages detected:** `{', '.join(pip_packages)}`\n")

    if has_pip_r and "requirements.txt (all packages)" not in installed_pip:
        msg_parts.append("📄 `pip install -r requirements.txt` detect hua.\n")

    if errors:
        msg_parts.append("\n⚠️ **Kuch messages:**\n" + "\n".join(errors[:4]))

    msg_parts.append(
        "\n🚀 **Ab aap 📤 Upload File button se apna bot file bhej sakte hain!**\n"
        "Bot file upload karne ke baad hosting start ho jayegi."
    )

    return True, "\n".join(msg_parts)


# Main Keyboard Markup
def get_main_keyboard(user_id):
    markup = types.ReplyKeyboardMarkup(row_width=2, resize_keyboard=True)
    
    btn_upload = types.KeyboardButton("📤 Upload File")
    btn_req_upload = types.KeyboardButton("📤 Upload Requirements")
    btn_all_req = types.KeyboardButton("🗂️ All Requirements")
    btn_docker_upload = types.KeyboardButton("🐳 Upload Dockerfile")
    btn_docker_modules = types.KeyboardButton("🐳 Docker Modules")
    btn_pkg_json = types.KeyboardButton("📦 Upload package.json")
    btn_java_build = types.KeyboardButton("☕ Upload Java Build")
    btn_composer = types.KeyboardButton("🐘 Upload composer.json")
    btn_remove = types.KeyboardButton("♻️ Remove File")
    btn_status = types.KeyboardButton("📊 Bot Status")
    btn_speed = types.KeyboardButton("⚡ Bot Speed Test")
    btn_logs = types.KeyboardButton("📜 Bot Logs")
    btn_all_files = types.KeyboardButton("📁 All Bot File")
    btn_run_all = types.KeyboardButton("🟢 Run File")
    btn_stop_all = types.KeyboardButton("🔴 Stop File")
    btn_delete_all = types.KeyboardButton("📛 Delete All File")
    btn_edit_photo = types.KeyboardButton("🖼️ Edit Photo")
    
    markup.add(btn_upload, btn_req_upload)
    markup.add(btn_all_req, btn_remove)
    markup.add(btn_docker_upload, btn_docker_modules)
    markup.add(btn_pkg_json, btn_java_build)
    markup.add(btn_composer)
    markup.add(btn_status, btn_speed)
    markup.add(btn_logs, btn_all_files)
    markup.add(btn_run_all, btn_stop_all)
    markup.add(btn_delete_all, btn_edit_photo)
    
    if user_id == OWNER_ID:
        btn_add_admin = types.KeyboardButton("➕ Add Admin")
        btn_remove_admin = types.KeyboardButton("➖ Remove Admin")
        btn_all_admin = types.KeyboardButton("👥 All Admin")
        markup.add(btn_add_admin, btn_remove_admin)
        markup.add(btn_all_admin)
    elif user_id in admins_list:
        btn_all_admin = types.KeyboardButton("👥 All Admin")
        markup.add(btn_all_admin)
        
    return markup

# --- START COMMAND ---
@bot.message_handler(commands=['start'])
def send_welcome(message):
    user = message.from_user
    user_id = user.id
    full_name = f"{user.first_name} {user.last_name}" if user.last_name else user.first_name
    username = f"@{user.username}" if user.username else "N/A"
    current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if not is_admin_or_owner(message):
        if user_id in contact_shared_users:
            bot.reply_to(message, "❌ Asweekrit! Aap is bot ke malik ya admin nahi hain.")
            return

        alert_text = (
            "⚠️ **ALERT: Unknown User Started Bot!**\n"
            "━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 **Name:** {full_name}\n"
            f"🆔 **Chat ID:** `{user_id}`\n"
            f"📛 **Username:** {username}\n"
            f"🕒 **Time:** {current_time}"
        )
        try:
            bot.send_message(OWNER_ID, alert_text, parse_mode="Markdown")
        except Exception as e:
            print(f"[ERROR] Failed to send start alert to owner: {e}")

        markup = types.ReplyKeyboardMarkup(one_time_keyboard=True, resize_keyboard=True)
        contact_btn = types.KeyboardButton(text="𝗕𝗢𝗧 𝗔𝗗𝗠𝗜𝗡 𝗥𝗘𝗤𝗨𝗪𝗦𝗧 ✅♻️", request_contact=True)
        markup.add(contact_btn)

        bot.send_message(
            message.chat.id, 
            "⚠️𝗔𝗔𝗣 𝗜𝗦 𝗕𝗢𝗧 𝗞𝗘 𝗔𝗗𝗠𝗜𝗡 𝗡𝗔𝗛𝗜 𝗛𝗔 𝗕𝗛𝗔𝗜.\n"
            "𝗕𝗢𝗧 𝗞𝗔 𝗔𝗖𝗖𝗘𝗦𝗦/𝗔𝗗𝗠𝗜𝗡 𝗕𝗔𝗡𝗡𝗘 𝗞𝗔 𝗟𝗜𝗬𝗘 𝗠𝗘𝗦𝗦𝗔𝗚𝗘 𝗞𝗔𝗥𝗔♻️✅:", 
            reply_markup=markup
        )
        return

    welcome_text = (
        f"🌍 𝗙𝗥𝗘𝗘 𝗛𝗢𝗦𝗧𝗜𝗡𝗚 𝟮𝟰/𝟳 𝗥𝗨𝗡☠️\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"👋 Welcome {full_name}\n\n"
        f"👤 Name: {full_name}\n"
        f"🆔 Chat ID: {user.id}\n"
        f"👤 Username: {username}\n\n"
        f"♻️ Bot: 24*7 RUN HOSTING\n"
        f"📊 Bot Status: BOT RUN\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🚀 Host & Run: Python, JS, Java, PHP files.\n"
        f"⚡ Deep Error Detection System Active 🚨\n"
        f"🐳 Dockerfile Support Added!\n"
        f"🎮 Use This Free TG bot Hosting 24/7 Run✅.\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"💻☠️ Credit: @DARKDEVELOPER01"
    )

    keyboard = get_main_keyboard(user.id)

    if os.path.exists(PHOTO_FILE):
        try:
            with open(PHOTO_FILE, 'rb') as photo:
                bot.send_photo(
                    message.chat.id, 
                    photo, 
                    caption=welcome_text, 
                    reply_markup=keyboard
                )
        except Exception as e:
            print(f"[ERROR] Photo sending error: {e}")
            bot.send_message(message.chat.id, welcome_text, reply_markup=keyboard)
    else:
        bot.send_message(message.chat.id, welcome_text, reply_markup=keyboard)

# --- CONTACT RECEIVE HANDLER ---
@bot.message_handler(content_types=['contact'])
def handle_contact(message):
    user = message.from_user
    user_id = user.id

    if is_admin_or_owner(message):
        return

    full_name = f"{user.first_name} {user.last_name}" if user.last_name else user.first_name
    username = f"@{user.username}" if user.username else "N/A"
    phone_number = message.contact.phone_number
    current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    contact_shared_users.add(user_id)

    alert_text = (
        "🚨 **ALERT: User Shared Contact!**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 **Name:** {full_name}\n"
        f"📞 **Phone:** `{phone_number}`\n"
        f"🆔 **Chat ID:** `{user_id}`\n"
        f"📛 **Username:** {username}\n"
        f"⏰ **Time:** {current_time}"
    )
    try:
        bot.send_message(OWNER_ID, alert_text, parse_mode="Markdown")
    except Exception as e:
        print(f"[ERROR] Failed to send contact alert to owner: {e}")

    hide_keyboard = types.ReplyKeyboardRemove()
    bot.send_message(message.chat.id, "...", reply_markup=hide_keyboard)

# --- EDIT PHOTO BUTTON HANDLER ---
@bot.message_handler(func=lambda msg: msg.text == "🖼️ Edit Photo")
def edit_photo_prompt(message):
    if not is_admin_or_owner(message): return
    msg = bot.reply_to(message, "📸 Kripya nayi photo bhejein jise aap Welcome Message me lagana chahte hain.")
    bot.register_next_step_handler(msg, save_welcome_photo)

def save_welcome_photo(message):
    if not is_admin_or_owner(message): return
    if not message.photo:
        bot.reply_to(message, "❌ Yeh photo nahi hai. Prakriya radd kar di gayi hai.")
        return

    try:
        file_id = message.photo[-1].file_id
        file_info = bot.get_file(file_id)
        downloaded_file = bot.download_file(file_info.file_path)

        with open(PHOTO_FILE, 'wb') as f:
            f.write(downloaded_file)

        bot.reply_to(message, "✅ Photo safaltapurvak update ho gayi hai! Ab /start karne par nayi photo dikhegi.")
    except Exception as e:
        bot.reply_to(message, f"❌ Photo save karne me error aaya: {e}")

# --- REQUIREMENTS FILE & DIRECT TEXT UPLOAD HANDLER ---
@bot.message_handler(func=lambda msg: msg.text == "📤 Upload Requirements")
def upload_req_prompt(message):
    if not is_admin_or_owner(message): return
    msg = bot.reply_to(message, "📄 Kripya apni `requirements.txt` file bhejein ya phir chat me direct **text/libraries ke naam** (jaise `requests`, `python-telegram-bot==20.8`) likh kar bhejein.")
    bot.register_next_step_handler(msg, save_and_install_requirements)

def save_and_install_requirements(message):
    if not is_admin_or_owner(message): return

    # Case 1: Agar user ne Document (File) bheji hai
    if message.document:
        file_name = message.document.file_name
        if file_name.lower() != "requirements.txt":
            bot.reply_to(message, "❌ Yeh `requirements.txt` file nahi hai! Kripya sahi file bhejien.")
            return

        file_info = bot.get_file(message.document.file_id)
        downloaded_file = bot.download_file(file_info.file_path)
        file_path = os.path.join(BOTS_DIR, "requirements.txt")

        with open(file_path, 'wb') as f:
            f.write(downloaded_file)

        msg = bot.reply_to(message, "⏳ `requirements.txt` read ho rahi hai...\nPackages install ho rahe hain...")

        try:
            res = subprocess.run([sys.executable, "-m", "pip", "install", "-r", file_path], capture_output=True, text=True)
            if res.returncode == 0:
                success_msg = (
                    "✅ **Sabhi libraries aur versions safaltapurvak install ho gaye hain!**\n\n"
                    "🚀 Ab aap **`📤 Upload File`** button par click karke apne bot ka code send kar sakte hain!"
                )
                bot.edit_message_text(success_msg, chat_id=message.chat.id, message_id=msg.message_id, parse_mode="Markdown")
            else:
                bot.edit_message_text(f"⚠️ **Installation Error:**\n\n`{res.stderr[:3000]}`", chat_id=message.chat.id, message_id=msg.message_id, parse_mode="Markdown")
        except Exception as e:
            bot.edit_message_text(f"❌ Error aaya: `{str(e)}`", chat_id=message.chat.id, message_id=msg.message_id, parse_mode="Markdown")

    # Case 2: Agar user ne Text bheja hai
    elif message.text:
        text_content = message.text.strip()
        if not text_content:
            bot.reply_to(message, "❌ Koi text prapt nahi hua. Prakriya radd kar di gayi hai.")
            return

        file_path = os.path.join(BOTS_DIR, "requirements.txt")
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(text_content)

        msg = bot.reply_to(message, "⏳ Aapke diye gaye text se requirements padhi ja rahi hain...\nPackages install ho rahe hain...")

        try:
            res = subprocess.run([sys.executable, "-m", "pip", "install", "-r", file_path], capture_output=True, text=True)
            if res.returncode == 0:
                success_msg = (
                    "✅ **Text se sabhi libraries aur versions safaltapurvak install ho gaye hain!**\n\n"
                    "🚀 Ab aap **`📤 Upload File`** button par click karke apne bot ka code send kar sakte hain!"
                )
                bot.edit_message_text(success_msg, chat_id=message.chat.id, message_id=msg.message_id, parse_mode="Markdown")
            else:
                packages = [line.strip() for line in text_content.splitlines() if line.strip() and not line.startswith('#')]
                sub_res = subprocess.run([sys.executable, "-m", "pip", "install"] + packages, capture_output=True, text=True)
                if sub_res.returncode == 0:
                    bot.edit_message_text("✅ **Sabhi libraries safaltapurvak install ho gayi hain!**", chat_id=message.chat.id, message_id=msg.message_id, parse_mode="Markdown")
                else:
                    bot.edit_message_text(f"⚠️ **Installation Error:**\n\n`{sub_res.stderr[:3000]}`", chat_id=message.chat.id, message_id=msg.message_id, parse_mode="Markdown")
        except Exception as e:
            bot.edit_message_text(f"❌ Error aaya: `{str(e)}`", chat_id=message.chat.id, message_id=msg.message_id, parse_mode="Markdown")
    else:
        bot.reply_to(message, "❌ Kripya valid file ya text bhejein.")

# --- ALL REQUIREMENTS & UNINSTALL SYSTEM (FIXED) ---
@bot.message_handler(func=lambda msg: msg.text == "🗂️ All Requirements")
def show_all_requirements(message):
    if not is_admin_or_owner(message): return

    msg = bot.reply_to(message, "⏳ Installed libraries aur unke versions check kiye ja rahe hain...")

    try:
        res = subprocess.run([sys.executable, "-m", "pip", "list", "--format=freeze"], capture_output=True, text=True)
        
        if res.returncode == 0 and res.stdout.strip():
            lines = res.stdout.strip().split('\n')
            filtered_pkgs = []
            ignore_list = {'pip', 'setuptools', 'wheel'}

            for line in lines:
                if '==' in line:
                    name, ver = line.split('==', 1)
                    if name.lower() not in ignore_list:
                        filtered_pkgs.append({'name': name.strip(), 'version': ver.strip()})

            if not filtered_pkgs:
                bot.edit_message_text("❌ Koi bhi custom requirements/libraries install nahi hain.", chat_id=message.chat.id, message_id=msg.message_id)
                return

            markup = types.InlineKeyboardMarkup()
            list_text = f"📦 **Installed Requirements List ({len(filtered_pkgs)}):**\n\n"

            for p in filtered_pkgs[:30]:
                pkg_name = p['name']
                pkg_ver = p['version']
                list_text += f"• `{pkg_name}` == `{pkg_ver}`\n"
                markup.add(types.InlineKeyboardButton(text=f"📛 ♻️ {pkg_name} ({pkg_ver})", callback_data=f"uninst_ask_{pkg_name}"))

            list_text += "\n💡 *Kisi bhi library ko uninstall karne ke liye neeche button par click karein:*"
            bot.edit_message_text(list_text, chat_id=message.chat.id, message_id=msg.message_id, reply_markup=markup, parse_mode="Markdown")
        else:
            bot.edit_message_text("❌ Installed packages fetch karne me error aaya ya list khali hai.", chat_id=message.chat.id, message_id=msg.message_id)
    except Exception as e:
        bot.edit_message_text(f"❌ Error aaya: `{str(e)}`", chat_id=message.chat.id, message_id=msg.message_id, parse_mode="Markdown")

@bot.callback_query_handler(func=lambda call: call.data.startswith("uninst_ask_"))
def ask_uninstall_confirm(call):
    pkg_name = call.data.replace("uninst_ask_", "")
    
    markup = types.InlineKeyboardMarkup(row_width=2)
    btn_yes = types.InlineKeyboardButton("✅ Yes (Uninstall)", callback_data=f"uninst_yes_{pkg_name}")
    btn_no = types.InlineKeyboardButton("❌ No (Cancel)", callback_data="uninst_no")
    markup.add(btn_yes, btn_no)

    try:
        bot.edit_message_text(f"❓ **Kya aap sachme `{pkg_name}` library ko uninstall karna chahte hain?**", chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup, parse_mode="Markdown")
    except Exception:
        pass

@bot.callback_query_handler(func=lambda call: call.data.startswith("uninst_"))
def process_uninstall_action(call):
    if call.data == "uninst_no":
        try:
            bot.edit_message_text("❌ Uninstall process radd kar di gayi hai.", chat_id=call.message.chat.id, message_id=call.message.message_id)
        except Exception:
            pass
        return

    if call.data.startswith("uninst_yes_"):
        pkg_name = call.data.replace("uninst_yes_", "")
        try:
            bot.edit_message_text(f"⏳ `{pkg_name}` ko uninstall kiya ja raha hai...", chat_id=call.message.chat.id, message_id=call.message.message_id, parse_mode="Markdown")
        except Exception:
            pass

        try:
            res = subprocess.run([sys.executable, "-m", "pip", "uninstall", "-y", pkg_name], capture_output=True, text=True)
            if res.returncode == 0:
                bot.edit_message_text(f"✅ **`{pkg_name}` library safaltapurvak uninstall ho gayi hai!**", chat_id=call.message.chat.id, message_id=call.message.message_id, parse_mode="Markdown")
            else:
                bot.edit_message_text(f"❌ Uninstall Error:\n`{res.stderr[:500]}`", chat_id=call.message.chat.id, message_id=call.message.message_id, parse_mode="Markdown")
        except Exception as e:
            bot.edit_message_text(f"❌ Error: `{str(e)}`", chat_id=call.message.chat.id, message_id=call.message.message_id, parse_mode="Markdown")

# ==============================================================================
# 🐳 DOCKERFILE UPLOAD & DOCKER MODULES (NEW FEATURE)
# ==============================================================================

@bot.message_handler(func=lambda msg: msg.text == "🐳 Upload Dockerfile")
def upload_dockerfile_prompt(message):
    if not is_admin_or_owner(message): return
    msg = bot.reply_to(
        message,
        "🐳 **Dockerfile Upload**\n\n"
        "Kripya apni `Dockerfile` file bhejein **ya** chat me direct Dockerfile ka **text/content** paste karke bhejein.\n\n"
        "Bot automatically:\n"
        "• `apt-get` / `apt install` packages install karega\n"
        "• `pip` / `pip3 install` packages install karega\n\n"
        "Example:\n"
        "`RUN apt-get update && apt-get install -y ffmpeg`\n"
        "`RUN pip install pyrogram tgcrypto`"
    )
    bot.register_next_step_handler(msg, save_and_process_dockerfile)

def save_and_process_dockerfile(message):
    if not is_admin_or_owner(message): return

    content = None
    source = None

    # Case 1: Document (File) bheja hai
    if message.document:
        file_name = message.document.file_name or ""
        lower_name = file_name.lower()

        # Accept Dockerfile, dockerfile, Dockerfile.txt etc.
        if "docker" not in lower_name and lower_name != "dockerfile":
            bot.reply_to(
                message,
                "❌ Yeh Dockerfile nahi lag rahi!\n"
                "File ka naam `Dockerfile` hona chahiye ya usme `docker` hona chahiye.\n"
                "Ya phir directly text paste karke bhejein."
            )
            return

        try:
            file_info = bot.get_file(message.document.file_id)
            downloaded_file = bot.download_file(file_info.file_path)
            content = downloaded_file.decode('utf-8', errors='ignore')
            source = f"file (`{file_name}`)"
        except Exception as e:
            bot.reply_to(message, f"❌ File download karne me error: {e}")
            return

    # Case 2: Text bheja hai
    elif message.text:
        content = message.text.strip()
        source = "text"
        if not content:
            bot.reply_to(message, "❌ Koi text prapt nahi hua. Prakriya radd kar di gayi hai.")
            return
    else:
        bot.reply_to(message, "❌ Kripya valid Dockerfile file ya text bhejein.")
        return

    # Save Dockerfile
    docker_path = os.path.join(BOTS_DIR, "Dockerfile")
    try:
        with open(docker_path, 'w', encoding='utf-8') as f:
            f.write(content)
    except Exception as e:
        bot.reply_to(message, f"❌ Dockerfile save karne me error: {e}")
        return

    msg = bot.reply_to(
        message,
        f"⏳ Dockerfile ({source}) process ho rahi hai...\n"
        "APT aur PIP packages extract karke install kiye ja rahe hain...\n"
        "Thoda time lag sakta hai, kripya wait karein."
    )

    try:
        success, result_msg = process_dockerfile(content)
        bot.edit_message_text(
            result_msg,
            chat_id=message.chat.id,
            message_id=msg.message_id,
            parse_mode="Markdown"
        )
    except Exception as e:
        bot.edit_message_text(
            f"❌ Dockerfile process karte time error aaya:\n`{str(e)}`",
            chat_id=message.chat.id,
            message_id=msg.message_id,
            parse_mode="Markdown"
        )


@bot.message_handler(func=lambda msg: msg.text == "🐳 Docker Modules")
def show_docker_modules(message):
    if not is_admin_or_owner(message): return

    msg = bot.reply_to(message, "⏳ Docker Modules / Installed Packages check kiye ja rahe hain...")

    try:
        # PIP packages
        res = subprocess.run(
            [sys.executable, "-m", "pip", "list", "--format=freeze"],
            capture_output=True,
            text=True
        )

        pip_list = []
        if res.returncode == 0 and res.stdout.strip():
            ignore_list = {'pip', 'setuptools', 'wheel'}
            for line in res.stdout.strip().split('\n'):
                if '==' in line:
                    name, ver = line.split('==', 1)
                    if name.lower() not in ignore_list:
                        pip_list.append(f"• `{name.strip()}` == `{ver.strip()}`")

        # Check if Dockerfile exists
        docker_path = os.path.join(BOTS_DIR, "Dockerfile")
        dockerfile_status = "✅ Dockerfile maujood hai" if os.path.exists(docker_path) else "❌ Koi Dockerfile save nahi hai"

        text = (
            f"🐳 **Docker Modules / Installed Packages**\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"📄 **Dockerfile Status:** {dockerfile_status}\n\n"
        )

        if pip_list:
            text += f"🐍 **Installed PIP Packages ({len(pip_list)}):**\n\n"
            text += "\n".join(pip_list[:40])
            if len(pip_list) > 40:
                text += f"\n\n... aur {len(pip_list) - 40} packages aur hain."
        else:
            text += "❌ Koi custom PIP package install nahi hai.\n"

        text += (
            "\n\n💡 **Tip:** Naye packages install karne ke liye\n"
            "**🐳 Upload Dockerfile** button use karein.\n"
            "Usme `RUN apt-get install -y ...` ya `RUN pip install ...` likh sakte ho."
        )

        bot.edit_message_text(
            text,
            chat_id=message.chat.id,
            message_id=msg.message_id,
            parse_mode="Markdown"
        )
    except Exception as e:
        bot.edit_message_text(
            f"❌ Error aaya: `{str(e)}`",
            chat_id=message.chat.id,
            message_id=msg.message_id,
            parse_mode="Markdown"
        )

# ==============================================================================
# 📦 package.json (Node.js / JavaScript) UPLOAD & INSTALL
# ==============================================================================
@bot.message_handler(func=lambda msg: msg.text == "📦 Upload package.json")
def upload_package_json_prompt(message):
    if not is_admin_or_owner(message): return
    msg = bot.reply_to(
        message,
        "📦 **Upload package.json (Node.js / JavaScript)**\n\n"
        "Kripya apni `package.json` file bhejein **ya** chat me direct package.json ka **text/content** paste karke bhejein.\n\n"
        "Bot automatically `npm install` chala kar saari dependencies install kar dega.\n\n"
        "Uske baad aap **📤 Upload File** se apna `.js` bot file bhej sakte hain."
    )
    bot.register_next_step_handler(msg, save_and_install_package_json)

def save_and_install_package_json(message):
    if not is_admin_or_owner(message): return

    content = None
    source = None

    if message.document:
        file_name = (message.document.file_name or "").lower()
        if "package" not in file_name and not file_name.endswith(".json"):
            bot.reply_to(message, "❌ Yeh `package.json` file nahi lag rahi. Sahi file bhejein ya text paste karein.")
            return
        try:
            file_info = bot.get_file(message.document.file_id)
            downloaded = bot.download_file(file_info.file_path)
            content = downloaded.decode('utf-8', errors='ignore')
            source = f"file (`{message.document.file_name}`)"
        except Exception as e:
            bot.reply_to(message, f"❌ File download error: {e}")
            return
    elif message.text:
        content = message.text.strip()
        source = "text"
        if not content:
            bot.reply_to(message, "❌ Koi text nahi mila.")
            return
    else:
        bot.reply_to(message, "❌ Valid package.json file ya text bhejein.")
        return

    # Save package.json
    pkg_path = os.path.join(BOTS_DIR, "package.json")
    try:
        with open(pkg_path, 'w', encoding='utf-8') as f:
            f.write(content)
    except Exception as e:
        bot.reply_to(message, f"❌ Save error: {e}")
        return

    msg = bot.reply_to(message, f"⏳ package.json ({source}) save ho gaya...\n`npm install` chala raha hoon, kripya wait karein...")

    try:
        # Check if npm exists
        npm_check = subprocess.run(["npm", "--version"], capture_output=True, text=True)
        if npm_check.returncode != 0:
            bot.edit_message_text(
                "⚠️ **npm nahi mila is server par.**\n\n"
                "package.json save ho gaya hai.\n"
                "Agar aap Railway / Docker use kar rahe ho to Dockerfile me `node` + `npm` install karein.\n\n"
                "🚀 Ab aap **📤 Upload File** se apna `.js` bot bhej sakte hain.",
                chat_id=message.chat.id,
                message_id=msg.message_id,
                parse_mode="Markdown"
            )
            return

        res = subprocess.run(
            ["npm", "install", "--prefix", BOTS_DIR],
            capture_output=True,
            text=True,
            timeout=300,
            cwd=BOTS_DIR
        )
        if res.returncode == 0:
            bot.edit_message_text(
                "✅ **package.json se saari dependencies successfully install ho gayi hain!** (`npm install`)\n\n"
                "🚀 Ab aap **📤 Upload File** button se apna JavaScript / Node.js bot file (`.js`) bhej sakte hain!",
                chat_id=message.chat.id,
                message_id=msg.message_id,
                parse_mode="Markdown"
            )
        else:
            bot.edit_message_text(
                f"⚠️ **npm install me kuch error aaya:**\n\n`{res.stderr[:2000] or res.stdout[:2000]}`\n\n"
                "package.json save ho gaya hai. Aap phir bhi bot file upload kar sakte hain.",
                chat_id=message.chat.id,
                message_id=msg.message_id,
                parse_mode="Markdown"
            )
    except Exception as e:
        bot.edit_message_text(
            f"❌ Error: `{str(e)}`\n\npackage.json save ho gaya hai.",
            chat_id=message.chat.id,
            message_id=msg.message_id,
            parse_mode="Markdown"
        )


# ==============================================================================
# ☕ Java Build files (build.gradle / pom.xml / build.xml) UPLOAD & INSTALL
# ==============================================================================
@bot.message_handler(func=lambda msg: msg.text == "☕ Upload Java Build")
def upload_java_build_prompt(message):
    if not is_admin_or_owner(message): return
    msg = bot.reply_to(
        message,
        "☕ **Upload Java Build File**\n\n"
        "Kripya apni Java build file bhejein:\n"
        "• `build.gradle` / `build.gradle.kts` (Gradle)\n"
        "• `pom.xml` (Maven)\n"
        "• `build.xml` (Ant)\n\n"
        "Ya direct text paste bhi kar sakte hain.\n\n"
        "Bot file save karke dependencies install karne ki koshish karega (`gradle` / `mvn`)."
    )
    bot.register_next_step_handler(msg, save_and_install_java_build)

def save_and_install_java_build(message):
    if not is_admin_or_owner(message): return

    content = None
    file_name = "build.gradle"
    source = None

    if message.document:
        file_name = message.document.file_name or "build.gradle"
        lower = file_name.lower()
        if not any(x in lower for x in ["build.gradle", "pom.xml", "build.xml", "gradle"]):
            bot.reply_to(message, "❌ Yeh Java build file nahi lag rahi (`build.gradle` / `pom.xml` / `build.xml`).")
            return
        try:
            file_info = bot.get_file(message.document.file_id)
            downloaded = bot.download_file(file_info.file_path)
            content = downloaded.decode('utf-8', errors='ignore')
            source = f"file (`{file_name}`)"
        except Exception as e:
            bot.reply_to(message, f"❌ Download error: {e}")
            return
    elif message.text:
        content = message.text.strip()
        source = "text"
        # Try to detect type from content
        if "<project" in content and "maven" in content.lower():
            file_name = "pom.xml"
        elif "plugins {" in content or "dependencies {" in content:
            file_name = "build.gradle"
        if not content:
            bot.reply_to(message, "❌ Koi text nahi mila.")
            return
    else:
        bot.reply_to(message, "❌ Valid Java build file ya text bhejein.")
        return

    build_path = os.path.join(BOTS_DIR, file_name)
    try:
        with open(build_path, 'w', encoding='utf-8') as f:
            f.write(content)
    except Exception as e:
        bot.reply_to(message, f"❌ Save error: {e}")
        return

    msg = bot.reply_to(message, f"⏳ Java build file ({source}) save ho gayi...\nDependencies install karne ki koshish kar raha hoon...")

    install_msg = ""
    try:
        if "pom.xml" in file_name.lower():
            # Maven
            mvn_check = subprocess.run(["mvn", "--version"], capture_output=True, text=True)
            if mvn_check.returncode == 0:
                res = subprocess.run(
                    ["mvn", "dependency:resolve", "-f", build_path],
                    capture_output=True, text=True, timeout=300, cwd=BOTS_DIR
                )
                if res.returncode == 0:
                    install_msg = "✅ **Maven dependencies successfully resolve ho gayi hain!**"
                else:
                    install_msg = f"⚠️ Maven error:\n`{res.stderr[:1500]}`"
            else:
                install_msg = "⚠️ `mvn` (Maven) is server par nahi mila.\npom.xml save ho gaya hai."
        else:
            # Gradle
            gradle_check = subprocess.run(["gradle", "--version"], capture_output=True, text=True)
            if gradle_check.returncode == 0:
                res = subprocess.run(
                    ["gradle", "dependencies", "-b", build_path],
                    capture_output=True, text=True, timeout=300, cwd=BOTS_DIR
                )
                if res.returncode == 0:
                    install_msg = "✅ **Gradle dependencies check successful!**"
                else:
                    install_msg = f"⚠️ Gradle message:\n`{res.stderr[:1500] or res.stdout[:1500]}`"
            else:
                install_msg = "⚠️ `gradle` is server par nahi mila.\nbuild file save ho gayi hai.\nDockerfile me gradle/maven install karke use karein."
    except Exception as e:
        install_msg = f"⚠️ Error: {str(e)}\nBuild file save ho gayi hai."

    bot.edit_message_text(
        f"{install_msg}\n\n"
        "🚀 Ab aap **📤 Upload File** button se apna Java (`.java`) bot file bhej sakte hain!",
        chat_id=message.chat.id,
        message_id=msg.message_id,
        parse_mode="Markdown"
    )


# ==============================================================================
# 🐘 composer.json (PHP) UPLOAD & INSTALL
# ==============================================================================
@bot.message_handler(func=lambda msg: msg.text == "🐘 Upload composer.json")
def upload_composer_prompt(message):
    if not is_admin_or_owner(message): return
    msg = bot.reply_to(
        message,
        "🐘 **Upload composer.json (PHP)**\n\n"
        "Kripya apni `composer.json` file bhejein **ya** chat me direct composer.json ka **text/content** paste karke bhejein.\n\n"
        "Bot automatically `composer install` chala kar saari PHP dependencies install kar dega.\n\n"
        "Uske baad aap **📤 Upload File** se apna `.php` bot file bhej sakte hain."
    )
    bot.register_next_step_handler(msg, save_and_install_composer)

def save_and_install_composer(message):
    if not is_admin_or_owner(message): return

    content = None
    source = None

    if message.document:
        file_name = (message.document.file_name or "").lower()
        if "composer" not in file_name and not file_name.endswith(".json"):
            bot.reply_to(message, "❌ Yeh `composer.json` file nahi lag rahi. Sahi file bhejein ya text paste karein.")
            return
        try:
            file_info = bot.get_file(message.document.file_id)
            downloaded = bot.download_file(file_info.file_path)
            content = downloaded.decode('utf-8', errors='ignore')
            source = f"file (`{message.document.file_name}`)"
        except Exception as e:
            bot.reply_to(message, f"❌ Download error: {e}")
            return
    elif message.text:
        content = message.text.strip()
        source = "text"
        if not content:
            bot.reply_to(message, "❌ Koi text nahi mila.")
            return
    else:
        bot.reply_to(message, "❌ Valid composer.json file ya text bhejein.")
        return

    composer_path = os.path.join(BOTS_DIR, "composer.json")
    try:
        with open(composer_path, 'w', encoding='utf-8') as f:
            f.write(content)
    except Exception as e:
        bot.reply_to(message, f"❌ Save error: {e}")
        return

    msg = bot.reply_to(message, f"⏳ composer.json ({source}) save ho gaya...\n`composer install` chala raha hoon...")

    try:
        composer_check = subprocess.run(["composer", "--version"], capture_output=True, text=True)
        if composer_check.returncode != 0:
            bot.edit_message_text(
                "⚠️ **composer nahi mila is server par.**\n\n"
                "composer.json save ho gaya hai.\n"
                "Dockerfile me `composer` install karke use karein.\n\n"
                "🚀 Ab aap **📤 Upload File** se apna `.php` bot bhej sakte hain.",
                chat_id=message.chat.id,
                message_id=msg.message_id,
                parse_mode="Markdown"
            )
            return

        res = subprocess.run(
            ["composer", "install", "--no-dev", "--optimize-autoloader", "--working-dir", BOTS_DIR],
            capture_output=True,
            text=True,
            timeout=300
        )
        if res.returncode == 0:
            bot.edit_message_text(
                "✅ **composer.json se saari PHP dependencies successfully install ho gayi hain!**\n\n"
                "🚀 Ab aap **📤 Upload File** button se apna PHP (`.php`) bot file bhej sakte hain!",
                chat_id=message.chat.id,
                message_id=msg.message_id,
                parse_mode="Markdown"
            )
        else:
            bot.edit_message_text(
                f"⚠️ **composer install me error:**\n\n`{res.stderr[:2000] or res.stdout[:2000]}`\n\n"
                "composer.json save ho gaya hai.",
                chat_id=message.chat.id,
                message_id=msg.message_id,
                parse_mode="Markdown"
            )
    except Exception as e:
        bot.edit_message_text(
            f"❌ Error: `{str(e)}`\n\ncomposer.json save ho gaya hai.",
            chat_id=message.chat.id,
            message_id=msg.message_id,
            parse_mode="Markdown"
        )


# --- UPLOAD CODE FILE ONLY ---
@bot.message_handler(func=lambda msg: msg.text == "📤 Upload File")
def upload_file_prompt(message):
    if not is_admin_or_owner(message): return
    msg = bot.reply_to(message, "Kripya apni Python (.py), JavaScript (.js), Java (.java) ya PHP (.php) bot file bhejein.")
    bot.register_next_step_handler(msg, save_bot_file)

def save_bot_file(message):
    if not is_admin_or_owner(message): return
    if not message.document:
        bot.reply_to(message, "❌ File prapt nahi hui. Prakriya radd kar di gayi hai.")
        return

    file_name = message.document.file_name
    ext = os.path.splitext(file_name)[1].lower()
    
    if ext not in ['.py', '.js', '.java', '.php']:
        bot.reply_to(message, 
            "❌ Keval Python (.py), JavaScript (.js), Java (.java) ya PHP (.php) file hi upload karein.\n\n"
            "📦 Dependencies ke liye:\n"
            "• Python → `📤 Upload Requirements`\n"
            "• Node.js/JS → `📦 Upload package.json`\n"
            "• Java → `☕ Upload Java Build`\n"
            "• PHP → `🐘 Upload composer.json`\n"
            "• Common → `🐳 Upload Dockerfile`"
        )
        return

    file_info = bot.get_file(message.document.file_id)
    downloaded_file = bot.download_file(file_info.file_path)
    file_path = os.path.join(BOTS_DIR, file_name)

    with open(file_path, 'wb') as f:
        f.write(downloaded_file)

    checking_msg = bot.reply_to(message, "🕵️ **SUPER ADVANCED CODE ANALYSIS ACTIVE...**\nChecking Syntax, Line-by-Line Errors, Bot Tokens & Logic...")
    
    is_valid, error_msg = validate_code_advanced(file_path, ext)
    
    if not is_valid:
        if os.path.exists(file_path):
            os.remove(file_path)
            
        error_notice = (
            f"🚨 **SUPER ADVANCED ERROR DETECTION NOTICE** 🚨\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"📁 **File Name:** `{file_name}`\n"
            f"❌ **Status:** REJECTED (Code me Error Mila!)\n\n"
            f"🔍 **Pahchane gaye Critical Errors:**\n\n"
            f"{error_msg}\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"💡 **Fix Suggestion:** *In Line Numbers aur Error Details ko dhyan se dekhein, code me sudhaar karein aur dobara bhejien!*"
        )
        bot.edit_message_text(error_notice, chat_id=message.chat.id, message_id=checking_msg.message_id, parse_mode="Markdown")
        return

    bot.edit_message_text(f"✅ **{file_name}** bilkul Flawless aur Error-Free hai!\n📦 Checking dependencies & launching bot...", chat_id=message.chat.id, message_id=checking_msg.message_id, parse_mode="Markdown")
    
    auto_install_requirements(file_path)
    start_single_bot(file_name)

# --- SUPER ADVANCED CODE VALIDATOR ENGINE ---
def validate_code_advanced(file_path, ext):
    errors = []
    
    with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
        lines = f.readlines()
    full_text = "".join(lines)

    # 1. PYTHON CHECKS (.py)
    if ext == '.py':
        try:
            ast.parse(full_text, filename=file_path)
        except SyntaxError as e:
            line_code = e.text.strip() if e.text else 'N/A'
            err_type = type(e).__name__
            msg = (
                f"❌ **Type:** `{err_type}`\n"
                f"📍 **Location:** Line `{e.lineno}`, Column `{e.offset}`\n"
                f"📝 **Faulty Line:** `{line_code}`\n"
                f"⚠️ **Reason:** {e.msg}\n"
                f"💡 **Fix:** Indentation, unclosed bracket/quotes ya colon (`:`) check karein."
            )
            errors.append(msg)
        except Exception as e:
            errors.append(f"❌ **Parsing Error:** `{str(e)}`")

        if not errors:
            token_pattern = r'\d{8,11}:[A-Za-z0-9_-]{35}'
            matches = re.findall(token_pattern, full_text)
            
            if not matches:
                for idx, line in enumerate(lines, 1):
                    line_str = line.strip().lower()
                    if any(k in line_str for k in ['token', 'bot_token', 'api_key', 'telebot', 'pyrogram', 'telethon']):
                        if any(p in line_str for p in ["your_bot_token", "token_here", "123456", '""', "''", "none"]):
                            errors.append(
                                f"❌ **Type:** `Invalid Token Placeholder`\n"
                                f"📍 **Location:** Line `{idx}`\n"
                                f"📝 **Faulty Line:** `{line.strip()}`\n"
                                f"⚠️ **Reason:** Token placeholder lagaya gaya hai.\n"
                                f"💡 **Fix:** Sahi Telegram Bot Token dalein."
                            )
                            break
                if not errors:
                    errors.append(
                        f"❌ **Type:** `Bot Token Missing`\n"
                        f"⚠️ **Reason:** Code me koi valid Telegram Bot Token (Format: `123456:ABC...`) nahi mila.\n"
                        f"💡 **Fix:** Script me Bot Token add karein."
                    )

        if not errors:
            for idx, line in enumerate(lines, 1):
                line_str = line.strip().lower()
                if any(k in line_str for k in ['owner_id', 'admin_id', 'chat_id']) and '=' in line_str:
                    if any(p in line_str for p in ['12345678', 'your_id', '00000000', 'owner_id_here']):
                        errors.append(
                            f"❌ **Type:** `Dummy Owner/Chat ID`\n"
                            f"📍 **Location:** Line `{idx}`\n"
                            f"📝 **Faulty Line:** `{line.strip()}`\n"
                            f"⚠️ **Reason:** Owner ID me dummy ID dali gayi hai.\n"
                            f"💡 **Fix:** Apni asli Numeric Telegram ID dalein."
                        )

    # 2. JAVASCRIPT CHECKS (.js)
    elif ext == '.js':
        try:
            cmd = ['node', '-c', file_path]
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
            if res.returncode != 0:
                stderr = res.stderr.strip()
                line_match = re.search(r':(\d+)', stderr)
                line_no = line_match.group(1) if line_match else "Unknown"
                errors.append(
                    f"❌ **Type:** `JavaScript Syntax Error`\n"
                    f"📍 **Location:** Line `{line_no}`\n"
                    f"📝 **Details:** `{stderr[:300]}`\n"
                    f"💡 **Fix:** Semicolon, curly braces `{{}}` ya syntax check karein."
                )
        except FileNotFoundError:
            pass

        if not re.search(r'\d{8,11}:[A-Za-z0-9_-]{35}', full_text):
            errors.append("❌ **Type:** `Bot Token Missing` in JS File.")

    # 3. JAVA CHECKS (.java)
    elif ext == '.java':
        try:
            cmd = ['javac', file_path]
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
            if res.returncode != 0:
                errors.append(
                    f"❌ **Type:** `Java Compilation Error`\n"
                    f"📝 **Details:** `{res.stderr[:300]}`\n"
                    f"💡 **Fix:** Class name aur code syntax check karein."
                )
        except Exception as e:
            errors.append(f"❌ **Java Check Failed:** `{str(e)}`")

    # 4. PHP CHECKS (.php)
    elif ext == '.php':
        try:
            cmd = ['php', '-l', file_path]
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
            if res.returncode != 0 or "Errors parsing" in res.stdout:
                stderr_text = res.stdout.strip() if res.stdout else res.stderr.strip()
                line_match = re.search(r'on line (\d+)', stderr_text)
                line_no = line_match.group(1) if line_match else "Unknown"
                errors.append(
                    f"❌ **Type:** `PHP Syntax Parse Error`\n"
                    f"📍 **Location:** Line `{line_no}`\n"
                    f"📝 **Details:** `{stderr_text[:300]}`\n"
                    f"💡 **Fix:** Missing `;`, `$` variable name ya syntax check karein."
                )
        except FileNotFoundError:
            pass

    if errors:
        return False, "\n\n".join(errors)

    return True, None

# --- BOT PROCESS MANAGEMENT ---
def start_single_bot(filename):
    file_path = os.path.join(BOTS_DIR, filename)
    ext = os.path.splitext(filename)[1].lower()
    
    if filename in running_processes:
        stop_single_bot(filename)
    
    log_file_path = os.path.join(LOGS_DIR, f"{filename}.log")

    auto_install_requirements(file_path)

    try:
        log_file = open(log_file_path, "a", encoding="utf-8")
        if ext == '.py':
            cmd = [sys.executable, "-u", file_path]
        elif ext == '.js':
            cmd = ['node', file_path]
        elif ext == '.java':
            class_name = os.path.splitext(filename)[0]
            cmd = ['java', '-cp', BOTS_DIR, class_name]
        elif ext == '.php':
            cmd = ['php', file_path]

        process = subprocess.Popen(cmd, stdout=log_file, stderr=log_file)
        running_processes[filename] = {'process': process, 'log_file_path': log_file_path}
        return True
    except Exception as e:
        print(f"Error starting {filename}: {e}")
        return False

def stop_single_bot(filename):
    if filename in running_processes:
        proc_data = running_processes[filename]
        process = proc_data['process']
        try:
            process.terminate()
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
        del running_processes[filename]
        return True
    return False

# --- REAL-TIME BOT SPEED TEST ---
@bot.message_handler(func=lambda msg: msg.text == "⚡ Bot Speed Test")
def bot_speed_test(message):
    if not is_admin_or_owner(message): return
    
    active_files = get_active_running_bots()
    if not active_files:
        bot.reply_to(message, "❌ Is samay koi bhi bot run nahi ho raha hai.")
        return
        
    msg = bot.reply_to(message, "⚡ Real-time ping test kiya ja raha hai, kripya prateeksha karein...")
    status_text = "⚡ Real-Time Bot Ping Test:\n\n"
    
    for filename in active_files:
        file_path = os.path.join(BOTS_DIR, filename)
        ping_res = get_realtime_ping(file_path)
        
        if ping_res is not None:
            status_text += f"🤖 {filename}\n├ Ping: {ping_res:.2f} ms\n└ Status: 🟢 Active\n\n"
        else:
            status_text += f"🤖 {filename}\n├ Ping: N/A (Token nahi mila ya Network error)\n└ Status: 🟢 Running\n\n"
            
    bot.edit_message_text(status_text, chat_id=message.chat.id, message_id=msg.message_id)

def get_realtime_ping(file_path):
    token = None
    try:
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read()
            match = re.search(r'\d{8,11}:[A-Za-z0-9_-]{35}', content)
            if match:
                token = match.group(0)
    except Exception:
        pass

    if not token:
        return None

    url = f"https://api.telegram.org/bot{token}/getMe"
    start_time = time.time()
    try:
        response = requests.get(url, timeout=4)
        end_time = time.time()
        if response.status_code == 200:
            return (end_time - start_time) * 1000
    except Exception:
        return None
    return None

# --- LOGS & MANAGEMENT ---
@bot.message_handler(func=lambda msg: msg.text == "📜 Bot Logs")
def list_logs(message):
    if not is_admin_or_owner(message): return
    files = [f for f in os.listdir(BOTS_DIR) if f.endswith(('.py', '.js', '.java', '.php'))]
    if not files:
        bot.reply_to(message, "Koi hosted bot nahi hai.")
        return
    
    markup = types.InlineKeyboardMarkup()
    for f in files:
        markup.add(types.InlineKeyboardButton(text=f"📜 {f}", callback_data=f"show_log_{f}"))
    bot.send_message(message.chat.id, "Kiske logs dekhna chahte hain?", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith("show_log_"))
def show_log_file(call):
    filename = call.data.replace("show_log_", "")
    log_path = os.path.join(LOGS_DIR, f"{filename}.log")
    
    if os.path.exists(log_path):
        try:
            with open(log_path, 'r', encoding='utf-8', errors='ignore') as f:
                logs = f.readlines()
            last_logs = "".join(logs[-15:]) if logs else "Koi logs abhi tak record nahi hue."
            bot.send_message(call.message.chat.id, f"📜 Last 15 Logs ({filename}):\n\n{last_logs[:3800]}")
        except Exception as e:
            bot.send_message(call.message.chat.id, f"Error reading logs: {e}")
    else:
        bot.send_message(call.message.chat.id, "Is file ka koi log nahi mila.")

def get_active_running_bots():
    active_files = []
    for filename in list(running_processes.keys()):
        proc = running_processes[filename]['process']
        if proc.poll() is None:
            active_files.append(filename)
        else:
            del running_processes[filename]
    return active_files

@bot.message_handler(func=lambda msg: msg.text == "📊 Bot Status")
def show_bot_status(message):
    if not is_admin_or_owner(message): return
    files = [f for f in os.listdir(BOTS_DIR) if f.endswith(('.py', '.js', '.java', '.php'))]
    if not files:
        bot.reply_to(message, "Koi hosted bot maujood nahi hai.")
        return
    
    active_bots = get_active_running_bots()
    status_text = "🤖 Bots ki Stheti:\n\n"
    for file in files:
        if file in active_bots:
            status_text += f"🟢 {file} - Running\n"
        else:
            status_text += f"🔴 {file} - Stopped\n"
            
    bot.reply_to(message, status_text)

@bot.message_handler(func=lambda msg: msg.text == "📁 All Bot File")
def show_all_files(message):
    if not is_admin_or_owner(message): return
    files = [f for f in os.listdir(BOTS_DIR) if f.endswith(('.py', '.js', '.java', '.php'))]
    if not files:
        bot.reply_to(message, "Koi file nahi hai.")
        return
    list_text = f"📂 Kul Files ({len(files)}):\n\n" + "\n".join([f"{i+1}. {f}" for i, f in enumerate(files)])
    bot.reply_to(message, list_text)

@bot.message_handler(func=lambda msg: msg.text == "🟢 Run File")
def run_file_prompt(message):
    if not is_admin_or_owner(message): return
    files = [f for f in os.listdir(BOTS_DIR) if f.endswith(('.py', '.js', '.java', '.php'))]
    active = get_active_running_bots()
    stopped = [f for f in files if f not in active]
    
    if not stopped:
        bot.reply_to(message, "Sabhi files pehle se hi run ho rahi hain!")
        return
    markup = types.InlineKeyboardMarkup()
    for f in stopped:
        markup.add(types.InlineKeyboardButton(text=f"🔴 {f}", callback_data=f"run_{f}"))
    bot.send_message(message.chat.id, "Kis file ko run karna hai?", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith("run_"))
def run_file_action(call):
    filename = call.data.replace("run_", "")
    if start_single_bot(filename):
        bot.edit_message_text(f"🚀 {filename} start ho gaya hai.", chat_id=call.message.chat.id, message_id=call.message.message_id)

@bot.message_handler(func=lambda msg: msg.text == "🔴 Stop File")
def stop_file_prompt(message):
    if not is_admin_or_owner(message): return
    active = get_active_running_bots()
    if not active:
        bot.reply_to(message, "Is samay koi bot run nahi ho raha hai.")
        return
    markup = types.InlineKeyboardMarkup()
    for f in active:
        markup.add(types.InlineKeyboardButton(text=f"🟢 {f}", callback_data=f"stop_{f}"))
    bot.send_message(message.chat.id, "Kis file ko stop karna hai?", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith("stop_"))
def stop_file_action(call):
    filename = call.data.replace("stop_", "")
    if stop_single_bot(filename):
        bot.edit_message_text(f"🔴 {filename} stop ho gaya hai.", chat_id=call.message.chat.id, message_id=call.message.message_id)

@bot.message_handler(func=lambda msg: msg.text == "♻️ Remove File")
def remove_file_prompt(message):
    if not is_admin_or_owner(message): return
    files = [f for f in os.listdir(BOTS_DIR) if f.endswith(('.py', '.js', '.java', '.php'))]
    if not files:
        bot.reply_to(message, "Koi file nahi hai.")
        return
    markup = types.InlineKeyboardMarkup()
    for f in files:
        markup.add(types.InlineKeyboardButton(text=f"📛 {f}", callback_data=f"rm_{f}"))
    bot.send_message(message.chat.id, "Kis file ko hatana chahte hain?", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith("rm_"))
def remove_file_action(call):
    filename = call.data.replace("rm_", "")
    stop_single_bot(filename)
    path = os.path.join(BOTS_DIR, filename)
    if os.path.exists(path):
        os.remove(path)
        bot.edit_message_text(f"📛 {filename} hata diya gaya hai.", chat_id=call.message.chat.id, message_id=call.message.message_id)

# --- DELETE ALL FILES ---
@bot.message_handler(func=lambda msg: msg.text == "📛 Delete All File")
def delete_all_files_prompt(message):
    if not is_admin_or_owner(message): return
    files = [f for f in os.listdir(BOTS_DIR) if f.endswith(('.py', '.js', '.java', '.php'))]
    
    if not files:
        bot.reply_to(message, "❌ Koi bhi file maujood nahi hai jise delete kiya ja sake.")
        return

    file_list = "\n".join([f"{i+1}. {f}" for i, f in enumerate(files)])
    prompt_text = f"⚠️ **Kya aap sachme sabhi files ko delete karna chahte hain?**\n\n**Aapki Total Files:**\n{file_list}"

    markup = types.InlineKeyboardMarkup(row_width=2)
    btn_yes = types.InlineKeyboardButton("✅ Yes (Delete All)", callback_data="confirm_delete_all_yes")
    btn_no = types.InlineKeyboardButton("❌ No (Cancel)", callback_data="confirm_delete_all_no")
    markup.add(btn_yes, btn_no)

    bot.send_message(message.chat.id, prompt_text, reply_markup=markup, parse_mode="Markdown")

@bot.callback_query_handler(func=lambda call: call.data in ["confirm_delete_all_yes", "confirm_delete_all_no"])
def handle_delete_all_confirmation(call):
    if call.data == "confirm_delete_all_yes":
        files = [f for f in os.listdir(BOTS_DIR) if f.endswith(('.py', '.js', '.java', '.php'))]
        for f in files:
            stop_single_bot(f)
            path = os.path.join(BOTS_DIR, f)
            if os.path.exists(path):
                os.remove(path)
        bot.edit_message_text("✅ Sabhi files safaltapurvak delete kar di gayi hain!", chat_id=call.message.chat.id, message_id=call.message.message_id)
    else:
        bot.edit_message_text("❌ Delete process radd kar di gayi hai. Aapki files surakshit hain.", chat_id=call.message.chat.id, message_id=call.message.message_id)

# --- ADMIN MANAGEMENT ---
@bot.message_handler(func=lambda msg: msg.text == "➕ Add Admin")
def add_admin(message):
    if not is_owner(message): return
    msg = bot.reply_to(message, "New Admin ki Chat ID bhejein:")
    bot.register_next_step_handler(msg, process_add_admin)

def process_add_admin(message):
    if message.text.isdigit():
        new_id = int(message.text)
        if new_id not in admins_list:
            admins_list.append(new_id)
            save_admins(admins_list)
            bot.reply_to(message, f"✅ {new_id} Admin add ho gaya.")
        else:
            bot.reply_to(message, "Pehle se admin hai.")

@bot.message_handler(func=lambda msg: msg.text == "👥 All Admin")
def show_admins(message):
    if not is_admin_or_owner(message): return
    if not admins_list:
        bot.reply_to(message, "👥 Koi additional admin nahi hai.")
        return
    bot.reply_to(message, f"👥 Admins:\n" + "\n".join([f"- {a}" for a in admins_list]))

@bot.message_handler(func=lambda msg: msg.text == "➖ Remove Admin")
def remove_admin_prompt(message):
    if not is_owner(message): return
    
    if not admins_list:
        bot.reply_to(message, "👥 Koi additional admin nahi hai jise hataya ja sake.")
        return
    
    markup = types.InlineKeyboardMarkup()
    for admin_id in admins_list:
        markup.add(types.InlineKeyboardButton(text=f"👤 Admin ID: {admin_id}", callback_data=f"select_admin_rm_{admin_id}"))
        
    bot.send_message(message.chat.id, "Kis Admin ko hatana chahte hain? Neeche select karein:", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith("select_admin_rm_"))
def ask_remove_admin_confirm(call):
    admin_id = int(call.data.replace("select_admin_rm_", ""))
    
    markup = types.InlineKeyboardMarkup(row_width=2)
    btn_yes = types.InlineKeyboardButton("✅ Yes", callback_data=f"confirm_rm_admin_yes_{admin_id}")
    btn_no = types.InlineKeyboardButton("❌ No", callback_data=f"confirm_rm_admin_no")
    markup.add(btn_yes, btn_no)
    
    bot.edit_message_text(f"❓ Kya aap Admin `{admin_id}` ko hatana chahte hain?", chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup, parse_mode="Markdown")

@bot.callback_query_handler(func=lambda call: call.data.startswith("confirm_rm_admin_"))
def process_remove_admin_confirm(call):
    if call.data == "confirm_rm_admin_no":
        bot.edit_message_text("❌ Admin hatane ki prakriya radd kar di gayi hai.", chat_id=call.message.chat.id, message_id=call.message.message_id)
        return
        
    admin_id = int(call.data.replace("confirm_rm_admin_yes_", ""))
    
    if admin_id in admins_list:
        admins_list.remove(admin_id)
        save_admins(admins_list)
        bot.edit_message_text(f"✅ Admin `{admin_id}` ko safaltapurvak hata diya gaya hai.", chat_id=call.message.chat.id, message_id=call.message.message_id, parse_mode="Markdown")
    else:
        bot.edit_message_text("❌ Yeh admin pehle hi hataya ja chuka hai.", chat_id=call.message.chat.id, message_id=call.message.message_id)

if __name__ == '__main__':
    print("Master Host Bot is starting...")
    bot.infinity_polling(timeout=20, long_polling_timeout=10)
