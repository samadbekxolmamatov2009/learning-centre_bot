import os
import time

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
# Har safar server qayta ishga tushganda (masalan Render'da yangi deploy bo'lganda) o'zgaradi -
# Mini App havolasiga shu qo'shilib yuboriladi, shunda Telegram eski (keshlangan) sahifani emas,
# har doim yangi kodni ko'rsatadi.
APP_BUILD = str(int(time.time()))
DIRECTOR_IDS = {int(x) for x in os.getenv("DIRECTOR_IDS", "").split(",") if x.strip()}
DB_PATH = os.getenv("DB_PATH", "center.db")
TURSO_URL = os.getenv("TURSO_DATABASE_URL", "")
TURSO_TOKEN = os.getenv("TURSO_AUTH_TOKEN", "")
TZ_OFFSET = int(os.getenv("TZ_OFFSET", "5"))  # Toshkent UTC+5
REMINDER_HOUR = int(os.getenv("REMINDER_HOUR", "9"))
PORT = int(os.getenv("PORT", "0") or 0)  # Render Web Service o'zi beradi; 0 bo'lsa veb-server ishga tushmaydi
WEBAPP_URL = (os.getenv("WEBAPP_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")
BOT_USERNAME = ""  # main.py bot.get_me() orqali ishga tushganda to'ldiradi
CENTER_NAME = os.getenv("CENTER_NAME", "O'quv markazi")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CHECKIN_RADIUS_M = int(os.getenv("CHECKIN_RADIUS_M", "300"))  # filialdan ruxsat etilgan masofa (metr)
