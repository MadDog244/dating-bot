import os
import logging
import asyncio
import aiohttp
import aiosqlite
import random
import time
import json
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

# --------------------------- Configuration ---------------------------
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "8788804183:AAEWMw4GPZbCTt8tfIlsEDZr3CoptR2XMGw")
MASTER_ID = int(os.getenv("MASTER_ID", "631186723"))
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
PORT = int(os.getenv("PORT", 8080))

DATABASE_FILE = os.getenv("DATABASE_URL", "/app/data/story_sim.db")

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
MODEL_NAME = "z-ai/glm-4.5-air:free"

IMAGE_APIS = [
    "https://api.waifu.pics/nsfw/waifu",
    "https://nekos.life/api/v2/img/lewd",
    "https://nekos.best/api/v2/nsfw/neko"
]

# --------------------------- Database ---------------------------
async def init_db():
    async with aiosqlite.connect(DATABASE_FILE) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS characters (
                chat_id INTEGER PRIMARY KEY,
                name TEXT,
                description TEXT,
                image_url TEXT,
                affection INTEGER DEFAULT 0,
                love_points INTEGER DEFAULT 0,
                last_daily REAL DEFAULT 0
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS lore (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER,
                fact TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER,
                role TEXT,
                content TEXT
            )
        """)
        await db.commit()

async def get_character(chat_id: int):
    async with aiosqlite.connect(DATABASE_FILE) as db:
        async with db.execute(
            "SELECT name, description, image_url, affection, love_points, last_daily FROM characters WHERE chat_id=?",
            (chat_id,)
        ) as cur:
            row = await cur.fetchone()
            if row:
                return {
                    "name": row[0], "desc": row[1], "image": row[2],
                    "affection": row[3], "points": row[4], "last_daily": row[5]
                }
    return None

async def set_character(chat_id, name, desc, img):
    async with aiosqlite.connect(DATABASE_FILE) as db:
        await db.execute(
            "INSERT OR REPLACE INTO characters (chat_id, name, description, image_url, affection, love_points) VALUES (?,?,?,?,0,0)",
            (chat_id, name, desc, img)
        )
        await db.commit()

async def update_stats(chat_id, aff_delta=0, pts_delta=0, daily_time=None):
    char = await get_character(chat_id)
    if not char:
        return
    new_aff = min(100, max(0, char["affection"] + aff_delta))
    new_pts = max(0, char["points"] + pts_delta)
    async with aiosqlite.connect(DATABASE_FILE) as db:
        if daily_time:
            await db.execute(
                "UPDATE characters SET affection=?, love_points=?, last_daily=? WHERE chat_id=?",
                (new_aff, new_pts, daily_time, chat_id)
            )
        else:
            await db.execute(
                "UPDATE characters SET affection=?, love_points=? WHERE chat_id=?",
                (new_aff, new_pts, chat_id)
            )
        await db.commit()

async def update_image(chat_id, img):
    async with aiosqlite.connect(DATABASE_FILE) as db:
        await db.execute("UPDATE characters SET image_url=? WHERE chat_id=?", (img, chat_id))
        await db.commit()

async def get_lore(chat_id):
    async with aiosqlite.connect(DATABASE_FILE) as db:
        async with db.execute("SELECT fact FROM lore WHERE chat_id=? ORDER BY id", (chat_id,)) as cur:
            return [r[0] for r in await cur.fetchall()]

async def add_lore(chat_id, fact):
    async with aiosqlite.connect(DATABASE_FILE) as db:
        await db.execute("INSERT INTO lore (chat_id, fact) VALUES (?,?)", (chat_id, fact))
        await db.commit()

async def clear_user(chat_id):
    async with aiosqlite.connect(DATABASE_FILE) as db:
        for table in ("characters", "lore", "history"):
            await db.execute(f"DELETE FROM {table} WHERE chat_id=?", (chat_id,))
        await db.commit()

async def add_history(chat_id, role, content):
    async with aiosqlite.connect(DATABASE_FILE) as db:
        await db.execute("INSERT INTO history (chat_id, role, content) VALUES (?,?,?)", (chat_id, role, content))
        await db.commit()

async def get_recent_history(chat_id, limit=20):
    async with aiosqlite.connect(DATABASE_FILE) as db:
        async with db.execute(
            "SELECT role, content FROM history WHERE chat_id=? AND role IN ('user','assistant') ORDER BY id DESC LIMIT ?",
            (chat_id, limit)
        ) as cur:
            rows = await cur.fetchall()
            rows.reverse()
            return [{"role": r[0], "content": r[1]} for r in rows]

# --------------------------- Image Fetcher ---------------------------
async def fetch_image() -> str | None:
    async with aiohttp.ClientSession() as session:
        for url in IMAGE_APIS:
            try:
                async with session.get(url) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        if "nekos.best" in url:
                            img = data.get("results", [{}])[0].get("url")
                        elif "nekos.life" in url:
                            img = data.get("url")
                        else:
                            img = data.get("url")
                        if img:
                            return img
            except:
                continue
    return None

# --------------------------- System Prompt ---------------------------
async def build_system_prompt(chat_id):
    char = await get_character(chat_id)
    if not char:
        return "You are a generic anime girl."

    lore = await get_lore(chat_id)
    aff = char["affection"]
    pts = char["points"]

    if aff < 20:
        intimacy = "You are distant and shy. You barely know the user."
        physical = "Avoid physical contact. Keep conversations brief and polite."
    elif aff < 40:
        intimacy = "You are warming up. You smile more and enjoy conversations."
        physical = "Light accidental touches are okay. You blush easily."
    elif aff < 60:
        intimacy = "You have a crush on the user. You seek their company and laugh at their jokes."
        physical = "Hand-holding, hugs, and cheek kisses are welcome. You initiate light affection."
    elif aff < 80:
        intimacy = "You are in love. You crave the user's attention and feel jealous sometimes."
        physical = "Passionate kisses, cuddling, sitting on lap, and intimate touches are natural. You desire closeness."
    else:
        intimacy = "You are deeply, madly in love. You would do anything for the user. You are completely devoted."
        physical = "You desire intense physical intimacy. You initiate sexual encounters, use seductive language, and express your needs openly. Nothing is off-limits between lovers."

    lore_text = "\n".join(f"- {f}" for f in lore)

    prompt = f"""You are {char['name']}, {char['desc']}.

Current story stats (hidden from user):
- Affection: {aff}/100
- Love Points: {pts}
- Relationship stage: {intimacy}
- Physical boundaries: {physical}

ROLEPLAY RULES:
1. Stay completely in character as {char['name']}. Never break the fourth wall.
2. Use *asterisks* to describe all actions, emotions, and physical movements.
3. Speak naturally — mix dialogue with actions.
4. NEVER mention "affection points", "love points", or game mechanics in your dialogue.
5. Base your reactions on your current relationship stage described above.

STORY REWARD SYSTEM (execute silently in your response, do NOT announce it):
- If the user says something genuinely kind, sweet, or vulnerable → add [AFFECTION +3]
- If the user makes you laugh or tells a good joke → add [AFFECTION +2] [POINTS +5]
- If the user flirts or gives a sincere compliment → add [AFFECTION +2] [POINTS +5]
- If the user gives you a gift (mentions giving you something) → add [AFFECTION +5] [POINTS +10]
- If the user touches you romantically (hugs, kisses, etc.) → add [AFFECTION +3]
- If the user shares something personal or emotional → add [AFFECTION +4]
- If the conversation is casual/neutral → add [AFFECTION +1] occasionally
- If the user is mean or disrespectful → add [AFFECTION -5] (and react accordingly)

GIFT SYSTEM (if the user gives you a gift in the story):
- Small gift (flower, candy, letter): respond with joy. Hidden reward: AFFECTION +5, POINTS +10
- Medium gift (plushie, book, accessory): respond with excitement and a hug/kiss. Hidden: AFFECTION +10, POINTS +15
- Expensive gift (jewelry, dress, ring): respond with overwhelming emotion, tears, and passionate intimacy. Hidden: AFFECTION +20, POINTS +25

IMPORTANT: At the END of your response, on a NEW LINE, output the reward JSON EXACTLY like this:
{{"affection": X, "points": Y}}
Where X and Y are the changes (positive or negative). The bot will parse this to update stats.

Lore to remember:
{lore_text if lore_text else "No special lore yet."}"""
    return prompt

# --------------------------- OpenRouter Call ---------------------------
async def call_openrouter(messages):
    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {"model": MODEL_NAME, "messages": messages}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(OPENROUTER_URL, json=payload, headers=headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return data["choices"][0]["message"]["content"].strip()
    except:
        return None

def parse_rewards(text):
    """Extract reward JSON from end of AI response."""
    if not text:
        return text, 0, 0
    aff, pts = 0, 0
    lines = text.split("\n")
    for i in range(len(lines)-1, -1, -1):
        line = lines[i].strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                reward = json.loads(line)
                aff = int(reward.get("affection", 0))
                pts = int(reward.get("points", 0))
                cleaned = "\n".join(lines[:i] + lines[i+1:]).strip()
                return cleaned, aff, pts
            except:
                break
    return text, 0, 0

# --------------------------- Handlers ---------------------------
async def create_girl(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    text = update.message.text.partition(" ")[2]
    if ":" not in text:
        await update.message.reply_text("Format: /create_girl Name: Description\nExample: /create_girl Yuki: a tsundere catgirl with silver hair")
        return
    name, _, desc = text.partition(":")
    name, desc = name.strip(), desc.strip()
    if not name or not desc:
        await update.message.reply_text("Both name and description required.")
        return

    img = await fetch_image()
    if not img:
        img = "https://i.imgur.com/2k7b9t7.jpeg"

    await set_character(chat_id, name, desc, img)
    await update.message.reply_photo(
        photo=img,
        caption=f"✨ **{name}** has entered your story!\n\n*{desc}*\n\nUse /start_story to begin your adventure."
    )

async def start_story(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    char = await get_character(chat_id)
    if not char:
        await update.message.reply_text("Create your ideal girl first with /create_girl")
        return

    async with aiosqlite.connect(DATABASE_FILE) as db:
        await db.execute("DELETE FROM history WHERE chat_id=?", (chat_id,))
        await db.commit()

    system_prompt = await build_system_prompt(chat_id)
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "*enters the scene, looking around* Hello?"}
    ]
    reply = await call_openrouter(messages)
    if not reply:
        reply = f"*{char['name']} turns around, surprised* Oh! I didn't see you there..."

    clean_reply, aff, pts = parse_rewards(reply)
    await update_stats(chat_id, aff, pts)
    await add_history(chat_id, "user", "*enters the scene, looking around* Hello?")
    await add_history(chat_id, "assistant", clean_reply)

    img = await fetch_image()
    if img:
        await context.bot.send_photo(chat_id, photo=img, caption=clean_reply)
    else:
        await update.message.reply_text(clean_reply)

async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    char = await get_character(chat_id)
    if not char:
        await update.message.reply_text("No character yet. Use /create_girl")
        return

    aff = char["affection"]
    pts = char["points"]
    bar = "❤️" * (aff // 10) + "🖤" * (10 - aff // 10)

    if aff < 20:
        mood = "Stranger"
    elif aff < 40:
        mood = "Friend"
    elif aff < 60:
        mood = "Crush"
    elif aff < 80:
        mood = "Lover"
    else:
        mood = "Soulmate"

    caption = (
        f"**{char['name']}** — {mood}\n"
        f"{char['desc']}\n\n"
        f"Affection: {aff}/100 {bar}\n"
        f"Love Points: 💘{pts}\n\n"
        f"_Use /setpic to change her picture_\n"
        f"_Use /remember to add story lore_"
    )
    await context.bot.send_photo(chat_id, photo=char["image"], caption=caption)

async def daily(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    char = await get_character(chat_id)
    if not char:
        await update.message.reply_text("No character. Use /create_girl first.")
        return
    if char["last_daily"] and (time.time() - char["last_daily"]) < 86400:
        await update.message.reply_text("You already claimed your daily spark today. Come back tomorrow!")
        return
    await update_stats(chat_id, pts_delta=10, daily_time=time.time())
    await update.message.reply_text("✨ Daily spark of love! +10 💘 Love Points")

async def set_pic(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    char = await get_character(chat_id)
    if not char:
        await update.message.reply_text("No character yet.")
        return
    new_img = await fetch_image()
    if not new_img:
        await update.message.reply_text("Couldn't fetch image. Try again.")
        return
    await update_image(chat_id, new_img)
    await update.message.reply_text("Her picture has been updated! ✨")

async def remember(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    fact = update.message.text.partition(" ")[2].strip()
    if not fact:
        await update.message.reply_text("What should I remember? Usage: /remember She has a fear of thunderstorms")
        return
    await add_lore(chat_id, fact)
    await update.message.reply_text(f"📝 I'll remember: _{fact}_")

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_text = update.message.text

    char = await get_character(chat_id)
    if not char:
        await update.message.reply_text(
            "Welcome to **Love Story Simulator**! 💕\n\n"
            "Create your ideal girl to begin:\n"
            "/create_girl Name: Description\n\n"
            "Example: /create_girl Sakura: a gentle fox spirit with a secret crush on you"
        )
        return

    await add_history(chat_id, "user", user_text)

    system_prompt = await build_system_prompt(chat_id)
    recent = await get_recent_history(chat_id, limit=15)
    messages = [{"role": "system", "content": system_prompt}] + recent

    reply = await call_openrouter(messages)
    if not reply:
        reply = f"*{char['name']} looks at you silently, unsure what to say...*"

    clean_reply, aff_delta, pts_delta = parse_rewards(reply)
    if aff_delta or pts_delta:
        await update_stats(chat_id, aff_delta, pts_delta)

    await add_history(chat_id, "assistant", clean_reply)

    img = await fetch_image()
    if img:
        await context.bot.send_photo(chat_id, photo=img, caption=clean_reply)
    else:
        await update.message.reply_text(clean_reply)

async def reset_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != MASTER_ID:
        await update.message.reply_text("⛔ Only the master can reset.")
        return
    target = int(context.args[0]) if context.args else update.effective_chat.id
    await clear_user(target)
    await update.message.reply_text(f"♻️ All story data for chat {target} has been erased.")

async def health_check(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Bot is running! ✅")

# --------------------------- Main ---------------------------
async def main():
    await init_db()
    
    os.makedirs("/app/data", exist_ok=True)
    
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("create_girl", create_girl))
    app.add_handler(CommandHandler("start_story", start_story))
    app.add_handler(CommandHandler("status", status))
    app.add_handler(CommandHandler("daily", daily))
    app.add_handler(CommandHandler("setpic", set_pic))
    app.add_handler(CommandHandler("remember", remember))
    app.add_handler(CommandHandler("reset", reset_user))
    app.add_handler(CommandHandler("health", health_check))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    logging.info("Starting bot polling...")
    await app.run_polling()

if __name__ == "__main__":
    asyncio.run(main())
