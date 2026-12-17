"""Публичный Телеграм-бот (webhook) для сервера Render.

Присылаешь фото файлом -> получаешь JPEG с метаданными iPhone.
Настройки каждого человека хранятся в закреплённом сообщении в его чате,
поэтому базе данных не нужно, а сервер может спокойно перезапускаться.
"""
import hashlib
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from flask import Flask, abort, request

from meta import MODELS, make_iphone_jpeg

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
log = logging.getLogger("bot")

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
PUBLIC_URL = (os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").rstrip("/")
API = f"https://api.telegram.org/bot{TOKEN}"
SECRET = hashlib.sha256(("hook" + TOKEN).encode()).hexdigest()[:48]

TIMEZONES = {
    "Нью-Йорк": "America/New_York",
    "Чикаго": "America/Chicago",
    "Лос-Анджелес": "America/Los_Angeles",
    "Москва": "Europe/Moscow",
}
DEFAULT = {"model": "iPhone 15 Pro", "camera": "back",
           "timezone": "America/New_York", "gps": None}
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".bmp", ".tif", ".tiff")
SETTINGS_HEAD = "⚙️ Настройки"

HELP = ("👋 Я меняю метаданные фото на метаданные iPhone.\n\n"
        "1. Пришли фото <b>файлом</b> (скрепка → Файл). Можно сразу пачкой.\n"
        "2. Я сотру все старые метаданные (в том числе следы нейросетей и ComfyUI) "
        "и запишу данные iPhone: модель, объектив, выдержку, ISO, дату.\n\n"
        "📍 Место съёмки: скрепка → Геопозиция → выбери точку на карте.\n"
        "⚙️ Модель, камера, часовой пояс: кнопки в закреплённом сообщении или /settings")

app = Flask(__name__)
pool = ThreadPoolExecutor(max_workers=3)
cache = {}            # chat_id -> {"s": settings, "pin": message_id | None}
seen = []             # последние update_id, чтобы не обработать дважды
seen_lock = threading.Lock()


# ---------- Телеграм ----------
def tg(method, files=None, timeout=60, **params):
    data = params if files else None
    r = requests.post(f"{API}/{method}", data=data, json=None if files else params,
                      files=files, timeout=timeout)
    js = r.json()
    log.info("tg %s ok=%s", method, js.get("ok"))
    if not js.get("ok"):
        log.warning("%s failed: %s", method, js.get("description"))
    return js


def send(chat_id, text, **kw):
    return tg("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML",
              disable_web_page_preview=True, **kw)


# ---------- Настройки (живут в закреплённом сообщении) ----------
def tz_name(tz):
    return next((k for k, v in TIMEZONES.items() if v == tz), tz)


def settings_text(s):
    cam = "основная" if s["camera"] == "back" else "селфи"
    gps = "выкл" if not s["gps"] else f"{s['gps'][0]:.5f}, {s['gps'][1]:.5f}"
    return (f"{SETTINGS_HEAD}\n📱 Модель: {s['model']}\n📷 Камера: {cam}\n"
            f"🕒 Время: {tz_name(s['timezone'])}\n📍 GPS: {gps}")


def parse_settings(text):
    s = dict(DEFAULT)
    if not text or not text.startswith(SETTINGS_HEAD):
        return None
    m = re.search(r"Модель: (.+)", text)
    if m and m.group(1).strip() in MODELS:
        s["model"] = m.group(1).strip()
    if "Камера: селфи" in text:
        s["camera"] = "front"
    m = re.search(r"Время: (.+)", text)
    if m and m.group(1).strip() in TIMEZONES:
        s["timezone"] = TIMEZONES[m.group(1).strip()]
    m = re.search(r"GPS: (-?\d+\.\d+), (-?\d+\.\d+)", text)
    if m:
        s["gps"] = [float(m.group(1)), float(m.group(2))]
    return s


def settings_kb(s):
    rows, row = [], []
    for m in MODELS:
        row.append({"text": ("✅ " if m == s["model"] else "") + m.replace("iPhone ", ""),
                    "callback_data": f"m|{m}"})
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([
        {"text": ("✅ " if s["camera"] == "back" else "") + "Основная", "callback_data": "c|back"},
        {"text": ("✅ " if s["camera"] == "front" else "") + "Селфи", "callback_data": "c|front"},
    ])
    tz = [{"text": ("✅ " if v == s["timezone"] else "") + k, "callback_data": f"t|{v}"}
          for k, v in TIMEZONES.items()]
    rows += [tz[:2], tz[2:]]
    if s["gps"]:
        rows.append([{"text": "❌ Убрать GPS", "callback_data": "g|off"}])
    return {"inline_keyboard": rows}


def get_state(chat_id):
    if chat_id in cache:
        return cache[chat_id]
    st = {"s": dict(DEFAULT), "pin": None}
    pm = (tg("getChat", chat_id=chat_id).get("result") or {}).get("pinned_message")
    if pm and pm.get("from", {}).get("is_bot"):
        s = parse_settings(pm.get("text"))
        if s:
            st = {"s": s, "pin": pm["message_id"]}
    cache[chat_id] = st
    return st


def save_state(chat_id, s, msg_id=None):
    """Обновляет закреплённое сообщение с настройками (или создаёт и закрепляет)."""
    st = get_state(chat_id)
    st["s"] = s
    target = msg_id or st["pin"]
    if target:
        tg("editMessageText", chat_id=chat_id, message_id=target,
           text=settings_text(s), reply_markup=settings_kb(s))
    else:
        target = (send(chat_id, settings_text(s), reply_markup=settings_kb(s))
                  .get("result") or {}).get("message_id")
    if target and target != st["pin"]:
        tg("pinChatMessage", chat_id=chat_id, message_id=target, disable_notification=True)
        st["pin"] = target


# ---------- Обработка ----------
def handle_photo(chat_id, msg_id, file_id, compressed):
    st = get_state(chat_id)
    info = tg("getFile", file_id=file_id).get("result")
    if not info:
        return send(chat_id, "❌ Не смог скачать файл. Если он больше 20 МБ, Телеграм не отдаёт его ботам.")
    src = requests.get(f"https://api.telegram.org/file/bot{TOKEN}/{info['file_path']}", timeout=120).content
    try:
        data, name, desc = make_iphone_jpeg(src, st["s"])
    except Exception as e:
        log.exception("processing failed")
        return send(chat_id, f"❌ Не смог открыть картинку: {e}", reply_to_message_id=msg_id)
    note = "\n\n⚠️ Ты прислал сжатое фото. Шли файлом, так качество не теряется." if compressed else ""
    tg("sendDocument", chat_id=chat_id, caption="✅ " + desc + note,
       reply_to_message_id=msg_id, disable_content_type_detection="true",
       files={"document": (name, data, "image/jpeg")}, timeout=120)


def handle_update(u):
    if "callback_query" in u:
        q = u["callback_query"]
        msg = q.get("message") or {}
        chat_id = msg.get("chat", {}).get("id")
        kind, val = q.get("data", "|").split("|", 1)
        s = parse_settings(msg.get("text")) or dict(get_state(chat_id)["s"])
        if kind == "m" and val in MODELS:
            s["model"] = val
        elif kind == "c" and val in ("back", "front"):
            s["camera"] = val
        elif kind == "t" and val in TIMEZONES.values():
            s["timezone"] = val
        elif kind == "g":
            s["gps"] = None
        tg("answerCallbackQuery", callback_query_id=q["id"], text="Сохранено")
        save_state(chat_id, s, msg.get("message_id"))
        return

    m = u.get("message")
    if not m or m.get("chat", {}).get("type") != "private":
        return
    chat_id, msg_id = m["chat"]["id"], m["message_id"]
    text = m.get("text", "")

    if text.startswith("/start") or text.startswith("/help"):
        send(chat_id, HELP)
        st = get_state(chat_id)
        if not st["pin"]:
            save_state(chat_id, st["s"])
    elif text.startswith("/settings"):
        s = get_state(chat_id)["s"]
        send(chat_id, settings_text(s), reply_markup=settings_kb(s))
    elif "location" in m:
        s = dict(get_state(chat_id)["s"])
        s["gps"] = [m["location"]["latitude"], m["location"]["longitude"]]
        save_state(chat_id, s)
        send(chat_id, "📍 Запомнил точку. Она будет в каждом фото "
                      "(с разбросом 10–15 м, как у настоящего GPS).")
    elif "document" in m:
        d = m["document"]
        name = (d.get("file_name") or "").lower()
        if not ((d.get("mime_type") or "").startswith("image/") or name.endswith(IMG_EXT)):
            return send(chat_id, "Это не картинка. Пришли фото файлом.")
        if d.get("file_size", 0) > 20 * 1024 * 1024:
            return send(chat_id, "Файл больше 20 МБ, Телеграм не даёт ботам такие скачивать.")
        handle_photo(chat_id, msg_id, d["file_id"], False)
    elif "photo" in m:
        handle_photo(chat_id, msg_id, m["photo"][-1]["file_id"], True)
    else:
        send(chat_id, "Пришли фото файлом (скрепка → Файл). Помощь: /help")


def safe(u):
    try:
        handle_update(u)
        log.info("update %s done", u.get("update_id"))
    except Exception:
        log.exception("update failed")


# ---------- Веб-часть ----------
@app.get("/")
def index():
    return "ok"


@app.post("/hook")
def hook():
    if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != SECRET:
        abort(403)
    u = request.get_json(silent=True) or {}
    uid = u.get("update_id")
    with seen_lock:
        if uid in seen:
            return "ok"
        seen.append(uid)
        del seen[:-500]
    log.info("update %s: %s", uid, ",".join(k for k in u if k != "update_id"))
    safe(u)  # обрабатываем сразу: фоновые потоки на Render не запускались
    return "ok"


def startup():
    if not TOKEN:
        log.error("Нет BOT_TOKEN в переменных окружения")
        return
    if PUBLIC_URL:
        r = tg("setWebhook", url=f"{PUBLIC_URL}/hook", secret_token=SECRET,
               allowed_updates=["message", "callback_query"], max_connections=10)
        log.info("webhook: %s", r)
    tg("setMyCommands", commands=[
        {"command": "start", "description": "Как пользоваться"},
        {"command": "settings", "description": "Модель iPhone, камера, часовой пояс"},
    ])
    tg("setMyDescription", description=(
        "Меняю метаданные фото на метаданные iPhone. Стираю следы нейросетей и ComfyUI. "
        "Нажми «Старт» и пришли фото файлом."))
    tg("setMyShortDescription", short_description="Метаданные фото → как с iPhone")
    # Бесплатный сервер засыпает через 15 минут тишины. Будим себя каждые 10 минут.
    while PUBLIC_URL:
        time.sleep(600)
        try:
            requests.get(PUBLIC_URL + "/", timeout=30)
        except Exception:
            pass


if os.environ.get("NO_STARTUP") != "1":
    threading.Thread(target=startup, daemon=True).start()
