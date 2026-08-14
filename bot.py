# -*- coding: utf-8 -*-
import os
import sqlite3
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, CommandHandler, CallbackQueryHandler, ContextTypes

# ============ CONFIGURATION ============
BOT_TOKEN = os.environ.get("BOT_TOKEN")
CHANNEL_USERNAME = "@khwarizmiacademy"
CHANNEL_LINK = "https://t.me/khwarizmiacademy"
POINTS_PER_REFERRAL = 1
DB_FILE = "referrals.db"
MIN_SECONDS_BETWEEN_REFERRALS = 30
MAX_REFERRALS_PER_DAY = 20
ADMIN_USER_IDS = [8874640822]
# ========================================

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)


def init_db():
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            referred_by INTEGER,
            points INTEGER DEFAULT 0,
            joined_channel INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now')),
            confirmed_at TEXT,
            flagged INTEGER DEFAULT 0
        )
    """)
    conn.commit()
    conn.close()


def get_user(user_id):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    conn.close()
    return row


def add_user(user_id, username, referred_by=None):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("INSERT OR IGNORE INTO users (user_id, username, referred_by) VALUES (?, ?, ?)", (user_id, username, referred_by))
    conn.commit()
    conn.close()


def mark_joined_channel(user_id):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("UPDATE users SET joined_channel = 1 WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()


def award_point_if_new(user_id):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("SELECT referred_by, confirmed_at FROM users WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    if not row or row[0] is None or row[1] is not None:
        conn.close()
        return "skipped"
    referrer_id = row[0]
    cur.execute("SELECT COUNT(*) FROM users WHERE referred_by = ? AND confirmed_at >= datetime('now', '-1 day')", (referrer_id,))
    recent_count = cur.fetchone()[0]
    cur.execute("SELECT confirmed_at FROM users WHERE referred_by = ? AND confirmed_at IS NOT NULL ORDER BY confirmed_at DESC LIMIT 1", (referrer_id,))
    last_row = cur.fetchone()
    too_fast = False
    if last_row and last_row[0]:
        cur.execute("SELECT (strftime('%s','now') - strftime('%s', ?))", (last_row[0],))
        diff = cur.fetchone()[0]
        if diff is not None and diff < MIN_SECONDS_BETWEEN_REFERRALS:
            too_fast = True
    cur.execute("UPDATE users SET confirmed_at = datetime('now') WHERE user_id = ?", (user_id,))
    if recent_count >= MAX_REFERRALS_PER_DAY:
        cur.execute("UPDATE users SET flagged = 1 WHERE user_id = ?", (referrer_id,))
        conn.commit()
        conn.close()
        return "capped"
    cur.execute("UPDATE users SET points = points + ? WHERE user_id = ?", (POINTS_PER_REFERRAL, referrer_id))
    if too_fast:
        cur.execute("UPDATE users SET flagged = 1 WHERE user_id = ?", (referrer_id,))
        conn.commit()
        conn.close()
        return "flagged_fast"
    conn.commit()
    conn.close()
    return "awarded"


def get_stats(user_id):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("SELECT points FROM users WHERE user_id = ?", (user_id,))
    p = cur.fetchone()
    cur.execute("SELECT COUNT(*) FROM users WHERE referred_by = ? AND joined_channel = 1", (user_id,))
    r = cur.fetchone()
    conn.close()
    return (p[0] if p else 0), (r[0] if r else 0)


def get_flagged_users():
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("SELECT user_id, username, points FROM users WHERE flagged = 1 ORDER BY points DESC")
    rows = cur.fetchall()
    conn.close()
    return rows


async def is_member(bot, user_id):
    try:
        member = await bot.get_chat_member(chat_id=CHANNEL_USERNAME, user_id=user_id)
        return member.status in ("member", "administrator", "creator")
    except Exception as e:
        logger.warning(f"Membership check failed for {user_id}: {e}")
        return False


def join_required_markup():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📢 Join Channel", url=CHANNEL_LINK)],
        [InlineKeyboardButton("✅ I've Joined", callback_data="check_membership")]
    ])


async def send_welcome(message, user_id, username, context):
    bot_username = (await context.bot.get_me()).username
    referral_link = f"https://t.me/{bot_username}?start={user_id}"
    points, referrals = get_stats(user_id)
    await message.reply_text(
        f"✅ You're all set, {username}!\n\n"
        f"🔗 Your referral link:\n{referral_link}\n\n"
        f"Share this with friends. When they join the channel through your link "
        f"you earn {POINTS_PER_REFERRAL} point(s) per friend!\n\n"
        f"📊 Your stats:\n"
        f"• Points: {points}\n"
        f"• Friends referred: {referrals}\n\n"
        f"Use /stats anytime to check your progress."
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    user_id = user.id
    username = user.username or user.first_name
    referred_by = None
    if context.args:
        try:
            ref_id = int(context.args[0])
            if ref_id != user_id:
                referred_by = ref_id
        except ValueError:
            pass
    if not get_user(user_id):
        add_user(user_id, username, referred_by)
    if not await is_member(context.bot, user_id):
        await update.message.reply_text(
            "👋 Welcome to Khwarizmi Academy Bot!\n\n"
            "To use this bot, you must first join our channel.\n"
            "Tap the button below, join, then press \"I've Joined\".",
            reply_markup=join_required_markup()
        )
        return
    mark_joined_channel(user_id)
    award_point_if_new(user_id)
    await send_welcome(update.message, user_id, username, context)


async def check_membership_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user_id = query.from_user.id
    username = query.from_user.username or query.from_user.first_name
    if await is_member(context.bot, user_id):
        mark_joined_channel(user_id)
        award_point_if_new(user_id)
        await query.answer("✅ Membership confirmed!")
        await query.message.delete()
        await send_welcome(query.message, user_id, username, context)
    else:
        await query.answer("❌ You haven't joined the channel yet. Please join first.", show_alert=True)


async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await is_member(context.bot, user_id):
        await update.message.reply_text("You need to join the channel first.", reply_markup=join_required_markup())
        return
    points, referrals = get_stats(user_id)
    bot_username = (await context.bot.get_me()).username
    referral_link = f"https://t.me/{bot_username}?start={user_id}"
    await update.message.reply_text(
        f"📊 Your stats:\n"
        f"• Points: {points}\n"
        f"• Friends referred: {referrals}\n\n"
        f"🔗 Your referral link:\n{referral_link}"
    )


async def flagged(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_USER_IDS:
        return
    rows = get_flagged_users()
    if not rows:
        await update.message.reply_text("✅ No flagged accounts right now.")
        return
    lines = ["⚠️ Flagged accounts (review manually):\n"]
    for uid, uname, pts in rows:
        lines.append(f"• {uname or 'unknown'} (id: {uid}) — {pts} pts")
    await update.message.reply_text("\n".join(lines))


async def users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_USER_IDS:
        return
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("""
        SELECT username, points,
               (SELECT COUNT(*) FROM users u2 WHERE u2.referred_by = u1.user_id AND u2.joined_channel = 1) as referrals
        FROM users u1
        ORDER BY points DESC
    """)
    rows = cur.fetchall()
    conn.close()
    if not rows:
        await update.message.reply_text("No users yet.")
        return
    lines = [f"👥 All users ({len(rows)} total):\n"]
    for i, (uname, pts, refs) in enumerate(rows, 1):
        lines.append(f"{i}. {uname or 'unknown'} — {pts} pts ({refs} referrals)")
    await update.message.reply_text("\n".join(lines))


def main():
    init_db()
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(CommandHandler("flagged", flagged))
    app.add_handler(CommandHandler("users", users))
    app.add_handler(CallbackQueryHandler(check_membership_callback, pattern="^check_membership$"))
    logger.info("Bot is starting...")
    import threading
    import http.server
    def run_server():
        server = http.server.HTTPServer(('0.0.0.0', 8080), http.server.BaseHTTPRequestHandler)
        server.serve_forever()
    threading.Thread(target=run_server, daemon=True).start()
    app.run_polling()


if __name__ == "__main__":
    main()
