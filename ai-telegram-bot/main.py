import os
import logging
import itertools
import threading
from datetime import datetime, timedelta
from telegram import Update
from telegram.ext import (
    ApplicationBuilder, ContextTypes, MessageHandler,
    filters, CommandHandler
)
from openai import OpenAI

# ── تنظیمات ──
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
OPENAI_API_KEYS=***
    k.strip()
    for k in os.environ.get("OPENAI_API_KEYS", "").split(",")
    if k.strip()
]
if not OPENAI_API_KEYS:
    single = os.environ.get("OPENAI_API_KEY", "")
    if single:
        OPENAI_API_KEYS=***

MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o")
SYSTEM_PROMPT = os.environ.get(
    "SYSTEM_PROMPT",
    "تو یک دستیار هوش مصنوعی فارسی‌زبان هستی. "
    "مودب، دقیق و کمک‌کننده پاسخ بده."
)
MAX_HISTORY = int(os.environ.get("MAX_HISTORY", "20"))
INACTIVE_DAYS = int(os.environ.get("INACTIVE_DAYS", "30"))
TIMEOUT = int(os.environ.get("REQUEST_TIMEOUT", "60"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

# ── توزیع کلیدها بین کاربران ──
class KeyBalancer:
    def __init__(self, keys):
        self.keys = keys
        self.cycle = itertools.cycle(range(len(keys)))
        self.lock = threading.Lock()
        self.fails = {i: 0 for i in range(len(keys))}

    def next_key(self):
        with self.lock:
            for _ in range(len(self.keys)):
                idx = next(self.cycle)
                if self.fails[idx] < 5:
                    return idx, self.keys[idx]
            self.fails = {i: 0 for i in range(len(self.keys))}
            idx = next(self.cycle)
            return idx, self.keys[idx]

    def success(self, idx):
        with self.lock:
            self.fails[idx] = 0

    def fail(self, idx):
        with self.lock:
            self.fails[idx] += 1

balancer = KeyBalancer(OPENAI_API_KEYS)
logger.info(f"🔑 {len(OPENAI_API_KEYS)} API key loaded")

# ── حافظه مکالمات ──
histories = {}
last_active = {}

# ── دستورات ──
async def cmd_start(update, ctx):
    name = update.effective_user.first_name
    await update.message.reply_text(
        f"سلام {name}! 👋\n"
        f"من ربات هوش مصنوعی هستم.\n"
        f"هر پیامی بفرستی، جواب میدم.\n\n"
        f"📋 دستورات:\n"
        f"/new - مکالمه جدید\n"
        f"/model - مدل فعلی"
    )

async def cmd_new(update, ctx):
    uid = update.effective_user.id
    histories.pop(uid, None)
    await update.message.reply_text("🔄 مکالمه جدید شروع شد!")

async def cmd_model(update, ctx):
    await update.message.reply_text(f"🤖 مدل: {MODEL}")

# ── پردازش پیام ──
async def handle_msg(update, ctx):
    uid = update.effective_user.id
    text = update.message.text
    last_active[uid] = datetime.utcnow()

    if uid not in histories:
        histories[uid] = [{"role": "system", "content": SYSTEM_PROMPT}]

    history = histories[uid]
    history.append({"role": "user", "content": text})

    if len(history) > MAX_HISTORY + 1:
        history[:] = [history[0]] + history[-(MAX_HISTORY):]

    await update.message.chat.send_action("typing")

    reply = None
    for _ in range(len(OPENAI_API_KEYS)):
        idx, key = balancer.next_key()
        try:
            client = OpenAI(api_key=key, timeout=TIMEOUT)
            resp = client.chat.completions.create(
                model=MODEL,
                messages=history,
                temperature=0.7,
                max_tokens=2000,
            )
            reply = resp.choices[0].message.content
            balancer.success(idx)
            history.append({"role": "assistant", "content": reply})
            break
        except Exception as e:
            balancer.fail(idx)
            logger.error(f"Key #{idx} error: {e}")
            continue

    if not reply:
        await update.message.reply_text("❌ همه کلیدها خطا دادن!")
        return

    if len(reply) > 4000:
        for i in range(0, len(reply), 4000):
            await update.message.reply_text(reply[i : i + 4000])
    else:
        await update.message.reply_text(reply)

# ── پاکسازی خودکار ──
async def cleanup(ctx):
    cutoff = datetime.utcnow() - timedelta(days=INACTIVE_DAYS)
    for uid in list(last_active):
        if last_active[uid] < cutoff:
            histories.pop(uid, None)
            last_active.pop(uid, None)

# ── اجرا ──
def main():
    if not TELEGRAM_TOKEN:
        raise ValueError("TELEGRAM_TOKEN missing!")
    if not OPENAI_API_KEYS:
        raise ValueError("OPENAI_API_KEYS missing!")

    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("new", cmd_new))
    app.add_handler(CommandHandler("model", cmd_model))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_msg)
    )
    app.job_queue.run_repeating(cleanup, interval=3600, first=60)
    logger.info("🚀 Bot started!")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
