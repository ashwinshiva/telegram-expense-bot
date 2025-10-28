import os
import sqlite3
import pytz
from datetime import datetime, timedelta
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

# ---------------- Settings ----------------
BOT_TOKEN = os.getenv("BOT_TOKEN")  # set this in your Run Configuration
TZ = pytz.timezone("Asia/Singapore")
CURRENCY = "SGD"
CATEGORIES = [
    "food", "transport", "groceries", "shopping", "bills",
    "entertainment", "school", "health", "other"
]
DB_PATH = "expenses.db"


# ---------------- Database ----------------
def db():
    """Open DB and ensure tables exist."""
    conn = sqlite3.connect(DB_PATH)
    # expenses
    conn.execute(
        """CREATE TABLE IF NOT EXISTS expenses(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            category TEXT,
            note TEXT,
            ts INTEGER NOT NULL,
            currency TEXT NOT NULL
        )"""
    )
    # budgets (monthly)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS budgets(
            user_id INTEGER NOT NULL,
            category TEXT NOT NULL,
            amount REAL NOT NULL,
            period TEXT NOT NULL DEFAULT 'monthly',
            PRIMARY KEY (user_id, category, period)
        )"""
    )
    return conn


# ---------------- Helpers ----------------
def now_epoch() -> int:
    return int(datetime.now(TZ).timestamp())


def epoch_to_str(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, TZ).strftime("%d %b %Y, %H:%M")


def month_bounds(dt: datetime | None = None) -> tuple[int, int]:
    """Return (start_ts, end_ts) for the current month of dt."""
    dt = dt or datetime.now(TZ)
    start = dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if start.month == 12:
        nxt = start.replace(year=start.year + 1, month=1)
    else:
        nxt = start.replace(month=start.month + 1)
    end = nxt - timedelta(seconds=1)
    return int(start.timestamp()), int(end.timestamp())


# ---------------- Commands ----------------
async def start(update: Update, _: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 *SpendSmart Expense Bot*\n\n"
        "Log expenses and track budgets.\n\n"
        "• `/add 5 food lunch`\n"
        "• `/list`  (last 10)\n"
        "• `/sum week` or `/sum month [category]`\n"
        "• `/bycat`  (this month by category)\n"
        "• `/setbudget 300 food`\n"
        "• `/budget`  (progress vs budgets)\n"
        "• `/categories`\n",
        parse_mode="Markdown",
    )


async def categories(update: Update, _: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Valid categories:\n" + ", ".join(CATEGORIES))


async def add(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /add <amount> <category> [note...]
    """
    args = context.args
    if len(args) < 2:
        await update.message.reply_text("❗ Usage: /add <amount> <category> [note]")
        return

    # amount
    try:
        amount = float(args[0])
    except ValueError:
        await update.message.reply_text("❗ Amount must be a number.")
        return

    # category
    category = args[1].lower()
    if category not in CATEGORIES:
        await update.message.reply_text("❗ Invalid category. Use /categories to see valid ones.")
        return

    # note
    note = " ".join(args[2:]) if len(args) > 2 else ""

    with db() as conn:
        conn.execute(
            "INSERT INTO expenses (user_id, amount, category, note, ts, currency) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (update.effective_user.id, amount, category, note, now_epoch(), CURRENCY),
        )

    await update.message.reply_text(
        f"✅ Added {CURRENCY} {amount:.2f} • *{category}*"
        + (f" • {note}" if note else ""),
        parse_mode="Markdown",
    )


async def list_expenses(update: Update, _: ContextTypes.DEFAULT_TYPE):
    """List last 10 expenses for the user."""
    with db() as conn:
        rows = conn.execute(
            "SELECT amount, category, note, ts "
            "FROM expenses WHERE user_id = ? "
            "ORDER BY ts DESC LIMIT 10",
            (update.effective_user.id,),
        ).fetchall()

    if not rows:
        await update.message.reply_text("No recent expenses found.")
        return

    lines = ["🧾 *Last 10 Expenses:*\n"]
    for amt, cat, note, ts in rows:
        note_str = f" - {note}" if note else ""
        lines.append(f"• {epoch_to_str(ts)} — {CURRENCY} {amt:.2f} ({cat}){note_str}")
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def sum_expenses(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /sum week
    /sum month
    /sum month food  (single category)
    """
    args = [a.lower() for a in context.args]
    if not args:
        await update.message.reply_text("❗ Usage: /sum week | /sum month [category]")
        return

    period = args[0]
    category = args[1] if len(args) > 1 else None

    now = datetime.now(TZ)
    if period == "week":
        start_ts = int((now - timedelta(days=7)).timestamp())
        end_ts = int(now.timestamp())
        label = "last 7 days"
    elif period == "month":
        start_ts, end_ts = month_bounds(now)
        label = "this month"
    else:
        await update.message.reply_text("❗ Invalid period. Use /sum week or /sum month [category].")
        return

    with db() as conn:
        if category:
            total = conn.execute(
                "SELECT COALESCE(SUM(amount),0) FROM expenses "
                "WHERE user_id = ? AND ts BETWEEN ? AND ? AND category = ?",
                (update.effective_user.id, start_ts, end_ts, category),
            ).fetchone()[0] or 0.0

            await update.message.reply_text(
                f"💰 Total {label} in *{category}*: *{CURRENCY} {total:.2f}*",
                parse_mode="Markdown",
            )
        else:
            total = conn.execute(
                "SELECT COALESCE(SUM(amount),0) FROM expenses "
                "WHERE user_id = ? AND ts BETWEEN ? AND ?",
                (update.effective_user.id, start_ts, end_ts),
            ).fetchone()[0] or 0.0

            # breakdown
            by_cat = conn.execute(
                "SELECT category, SUM(amount) FROM expenses "
                "WHERE user_id = ? AND ts BETWEEN ? AND ? "
                "GROUP BY category ORDER BY SUM(amount) DESC",
                (update.effective_user.id, start_ts, end_ts),
            ).fetchall()

    text = f"💰 Total {label}: *{CURRENCY} {total:.2f}*"
    if not category and by_cat:
        text += "\n\nBy category:\n" + "\n".join(
            f"• {c}: {CURRENCY} {amt:.2f}" for c, amt in by_cat
        )
    await update.message.reply_text(text, parse_mode="Markdown")


async def bycat(update: Update, _: ContextTypes.DEFAULT_TYPE):
    """Quick monthly by-category breakdown."""
    start_ts, end_ts = month_bounds(datetime.now(TZ))
    with db() as conn:
        rows = conn.execute(
            "SELECT category, SUM(amount) FROM expenses "
            "WHERE user_id = ? AND ts BETWEEN ? AND ? "
            "GROUP BY category ORDER BY SUM(amount) DESC",
            (update.effective_user.id, start_ts, end_ts),
        ).fetchall()

    if not rows:
        await update.message.reply_text("No expenses recorded this month.")
        return

    text = "📊 *This month by category:*\n\n" + "\n".join(
        f"• {c}: {CURRENCY} {amt:.2f}" for c, amt in rows
    )
    await update.message.reply_text(text, parse_mode="Markdown")


async def setbudget(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /setbudget <amount> <category>
    """
    if len(context.args) < 2:
        await update.message.reply_text("Usage: /setbudget <amount> <category>")
        return
    try:
        amount = float(context.args[0])
    except ValueError:
        await update.message.reply_text("Amount must be a number.")
        return

    category = context.args[1].lower()
    if category not in CATEGORIES:
        await update.message.reply_text("Invalid category. Use /categories.")
        return

    with db() as conn:
        conn.execute(
            "INSERT INTO budgets(user_id, category, amount, period) "
            "VALUES(?,?,?,'monthly') "
            "ON CONFLICT(user_id, category, period) "
            "DO UPDATE SET amount=excluded.amount",
            (update.effective_user.id, category, amount),
        )

    await update.message.reply_text(
        f"✅ Monthly budget set: *{category}* → {CURRENCY} {amount:.2f}",
        parse_mode="Markdown",
    )


async def budget(update: Update, _: ContextTypes.DEFAULT_TYPE):
    """Show monthly spend vs budgets per category."""
    uid = update.effective_user.id
    start_ts, end_ts = month_bounds(datetime.now(TZ))

    with db() as conn:
        budgets = dict(
            conn.execute(
                "SELECT category, amount FROM budgets "
                "WHERE user_id = ? AND period = 'monthly'",
                (uid,),
            ).fetchall()
        )
        spent_rows = conn.execute(
            "SELECT category, COALESCE(SUM(amount),0) FROM expenses "
            "WHERE user_id = ? AND ts BETWEEN ? AND ? "
            "GROUP BY category",
            (uid, start_ts, end_ts),
        ).fetchall()

    if not budgets:
        await update.message.reply_text("No budgets set. Use /setbudget <amount> <category>.")
        return

    spent_map = dict(spent_rows)
    lines = []
    for cat, limit_amt in sorted(budgets.items()):
        s = float(spent_map.get(cat, 0.0))
        pct = (s / limit_amt * 100) if limit_amt > 0 else 0.0
        lines.append(f"• {cat}: {CURRENCY} {s:.2f} / {CURRENCY} {limit_amt:.2f}  ({pct:.0f}%)")

    await update.message.reply_text("🎯 *Monthly budgets*\n\n" + "\n".join(lines), parse_mode="Markdown")


# ---------------- Main ----------------
def main():
    if not BOT_TOKEN:
        print("❌ ERROR: BOT_TOKEN environment variable not set.")
        return

    app = Application.builder().token(BOT_TOKEN).build()

    # command handlers
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("categories", categories))
    app.add_handler(CommandHandler("add", add))
    app.add_handler(CommandHandler("list", list_expenses))
    app.add_handler(CommandHandler("sum", sum_expenses))
    app.add_handler(CommandHandler("bycat", bycat))
    app.add_handler(CommandHandler("setbudget", setbudget))
    app.add_handler(CommandHandler("budget", budget))

    print("✅ Bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
