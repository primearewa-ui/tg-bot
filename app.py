import io, os, json, logging, asyncio, subprocess, tempfile
import imageio_ffmpeg
import httpx
from fastapi import FastAPI, Request, HTTPException
from PIL import Image, ImageDraw, ImageFont, ImageOps

TOKEN = os.environ["BOT_TOKEN"]
SECRET = os.environ["WEBHOOK_SECRET"]
API = f"https://api.telegram.org/bot{TOKEN}"
app = FastAPI()
http = httpx.AsyncClient(timeout=30)

async def tg(method, data=None, files=None):
    kw = {"data": data, "files": files} if files else {"json": data or {}}
    r = (await http.post(f"{API}/{method}", **kw)).json()
    if not r.get("ok"):
        logging.warning("%s: %s", method, r.get("description"))
    return r

async def say(chat, text, buttons=None):
    data = {"chat_id": chat, "text": text, "parse_mode": "HTML"}
    if buttons:
        data["reply_markup"] = {"inline_keyboard": buttons}
    await tg("sendMessage", data)

def make_sticker(raw, caption):
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGBA")
    img = ImageOps.contain(img, (488, 488), Image.LANCZOS)
    w, h = img.width + 24, img.height + 24
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, img.width - 1, img.height - 1), 36, fill=255)
    card = Image.new("RGBA", (w, h))
    ImageDraw.Draw(card).rounded_rectangle((0, 0, w - 1, h - 1), 46, fill="white")
    card.paste(img, (12, 12), Image.composite(img.getchannel("A"), mask, mask))
    # Telegram needs one side to be exactly 512
    card = ImageOps.contain(card, (512, 512), Image.LANCZOS)
    if caption:
        draw = ImageDraw.Draw(card)
        text = " ".join(caption.split())[:60].upper()
        for size in range(56, 13, -3):
            font = ImageFont.load_default(size)
            lines = [""]
            for word in text.split():
                trial = f"{lines[-1]} {word}".strip()
                if lines[-1] and draw.textlength(trial, font=font) > card.width - 36:
                    lines.append(word)
                else:
                    lines[-1] = trial
            box = draw.multiline_textbbox((0, 0), "\n".join(lines), font=font, stroke_width=5)
            if box[2] - box[0] <= card.width - 24 and box[3] - box[1] <= card.height * 0.45:
                break
        draw.multiline_text((card.width / 2, card.height - 20), "\n".join(lines), font=font,
                            anchor="md", align="center", fill="white",
                            stroke_width=5, stroke_fill="black")
    return card

def webp(img, limit):
    for quality in (95, 85, 75, 60, 45, 30, 15):
        out = io.BytesIO()
        img.save(out, "WEBP", quality=quality)
        if out.tell() <= limit:
            break
    return out.getvalue()

async def add_to_pack(user, data, fmt="static"):
    bot = (await tg("getMe"))["result"]["username"]
    sticker = {"sticker": "attach://file", "format": fmt, "emoji_list": ["😀"]}
    files = {"file": ("s.webm" if fmt == "video" else "s.webp", data)}
    for n in range(1, 11):
        name = f"u{user['id']}_{n}_by_{bot}"
        pack = await tg("getStickerSet", {"name": name})
        if not pack["ok"]:
            r = await tg("createNewStickerSet", {
                "user_id": user["id"], "name": name,
                "title": f"{user.get('first_name', 'My')[:30]}'s stickers {n}",
                "stickers": json.dumps([sticker])}, files)
        elif len(pack["result"]["stickers"]) < 120:
            r = await tg("addStickerToSet", {"user_id": user["id"], "name": name,
                                             "sticker": json.dumps(sticker)}, files)
        else:
            continue
        return f"https://t.me/addstickers/{name}" if r["ok"] else None

async def handle(m):
    chat, user = m["chat"]["id"], m["from"]
    doc = m.get("document", {})
    if m.get("photo"):
        file_id = m["photo"][-1]["file_id"]
    elif doc.get("mime_type") in ("image/png", "image/jpeg", "image/webp"):
        file_id = doc["file_id"]
    else:
        return await say(chat, "✨ <b>Stickora</b>\n\n📸 Send me a photo.\n"
                               "✍️ Add a caption to put text on it.\n"
                               "📦 I'll save it to your own sticker pack.\n\n"
                               "Only use photos you have permission to share.",
                         [[{"text": "⭐ Premium: animated stickers", "callback_data": "buy"}]])
    await tg("sendChatAction", {"chat_id": chat, "action": "choose_sticker"})
    info = (await tg("getFile", {"file_id": file_id}))["result"]
    if info.get("file_size", 0) > 8_000_000:
        return await say(chat, "That file is too big. Send it as a normal photo.")
    raw = (await http.get(f"https://api.telegram.org/file/bot{TOKEN}/{info['file_path']}")).content
    img = make_sticker(raw, m.get("caption", ""))
    data = webp(img, 500_000)
    await tg("sendSticker", {"chat_id": chat}, {"sticker": ("s.webm" if fmt == "video" else "s.webp", data)})

    # Square PNG file for making the sticker in WhatsApp
    square = Image.new("RGBA", (512, 512))
    square.paste(img, ((512 - img.width) // 2, (512 - img.height) // 2))
    png = io.BytesIO()
    square.save(png, "PNG", optimize=True)
    await tg("sendDocument", {"chat_id": chat, "caption":
             "🟢 WhatsApp: save this image, open the sticker tray, tap Create, "
             "choose it, then use Add to sticker pack."},
             {"document": ("whatsapp-sticker.png", png.getvalue(), "image/png")})

    link = await add_to_pack(user, data)
    if link:
        await say(chat, "✅ Saved to your pack!", [[{"text": "📦 Open my pack", "url": link}]])
    else:
        await say(chat, "I made the sticker but couldn't save it to a pack. Please try again.")

ADMIN = int(os.getenv("ADMIN_ID", "0"))
PRICE = 100  # Stars per 30 days
R_URL = os.getenv("KV_REST_API_URL") or os.environ["UPSTASH_REDIS_REST_URL"]
R_TOKEN = os.getenv("KV_REST_API_TOKEN") or os.environ["UPSTASH_REDIS_REST_TOKEN"]

async def redis(*cmd):
    r = await http.post(R_URL, json=[str(c) for c in cmd],
                        headers={"Authorization": f"Bearer {R_TOKEN}"})
    r.raise_for_status()
    return r.json()["result"]

async def buy(chat):
    r = await tg("createInvoiceLink", {
        "title": "Stickora Premium", "description": "Animated stickers from videos and GIFs",
        "payload": "pro", "currency": "XTR", "subscription_period": 2592000,
        "prices": [{"label": "Premium", "amount": PRICE}]})
    await say(chat, "⭐ <b>Premium</b>\nTurn short videos and GIFs into moving stickers. "
                    "Renews every 30 days until cancelled.",
              [[{"text": f"Pay {PRICE} Stars / month", "url": r["result"]}]])

def to_webm(raw):
    with tempfile.TemporaryDirectory() as d:
        src, out = f"{d}/in", f"{d}/out.webm"
        with open(src, "wb") as f:
            f.write(raw)
        for rate in ("500k", "300k", "150k"):
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-i", src, "-t", "2.9",
                "-an", "-vf", "fps=30,scale=512:512:force_original_aspect_ratio=decrease",
                "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", rate,
                "-deadline", "realtime", "-cpu-used", "6", out],
                check=True, capture_output=True, timeout=40)
            if os.path.getsize(out) <= 256_000:
                with open(out, "rb") as f:
                    return f.read()
    raise ValueError("video too complex")

async def video(m, v):
    chat, user = m["chat"]["id"], m["from"]
    if user["id"] != ADMIN and not await redis("EXISTS", f"pro:{user['id']}"):
        return await buy(chat)
    if v.get("file_size", 0) > 8_000_000:
        return await say(chat, "Please send a shorter clip (under 8 MB).")
    await say(chat, "🎬 Making your animated sticker…")
    info = (await tg("getFile", {"file_id": v["file_id"]}))["result"]
    raw = (await http.get(f"https://api.telegram.org/file/bot{TOKEN}/{info['file_path']}")).content
    data = await asyncio.to_thread(to_webm, raw)
    await tg("sendSticker", {"chat_id": chat}, {"sticker": ("s.webm", data)})
    link = await add_to_pack(user, data, "video")
    if link:
        await say(chat, "✅ Saved!", [[{"text": "📦 Open my pack", "url": link}]])
    else:
        await say(chat, "I couldn't save it to your pack. Please try again.")

async def broadcast(msg_id, cursor):
    cursor, ids = await redis("SSCAN", "users", cursor, "COUNT", 100)
    sent = 0
    for uid in ids:
        r = await tg("copyMessage", {"chat_id": uid, "from_chat_id": ADMIN, "message_id": msg_id})
        if r["ok"]:
            sent += 1
        elif r.get("error_code") == 403:
            await redis("SREM", "users", uid)
        await asyncio.sleep(0.05)
    more = [[{"text": "▶️ Send next batch", "callback_data": f"bc:{msg_id}:{cursor}"}]]
    await say(ADMIN, f"Sent to {sent} users." + ("" if str(cursor) == "0" else " More remain."),
              None if str(cursor) == "0" else more)

async def route(m):
    chat, uid, text = m["chat"]["id"], m["from"]["id"], m.get("text", "")
    await redis("SADD", "users", uid)
    doc = m.get("document", {})
    v = m.get("video") or m.get("animation") or (doc if doc.get("mime_type", "").startswith("video/") else None)
    if v:
        return await video(m, v)
    if text == "/id":
        return await say(chat, f"Your ID: <code>{uid}</code>")
    if text == "/premium":
        return await buy(chat)
    if text == "/terms":
        return await say(chat, "Premium costs Stars every 30 days until cancelled in Telegram settings. "
                               "Only upload content you may use.")
    if text == "/paysupport":
        return await say(chat, f"Payment problem? Contact {os.getenv('SUPPORT_CONTACT', 'the bot owner')}")
    if uid == ADMIN and text == "/admin":
        return await say(chat, f"🛠 <b>Admin</b>\nUsers: {await redis('SCARD', 'users')}\n\n"
                               "To broadcast: send your message, reply to it with /broadcast.")
    if uid == ADMIN and text == "/broadcast":
        target = m.get("reply_to_message")
        if not target:
            return await say(chat, "Reply to the message you want to send with /broadcast.")
        return await say(chat, "Send that message to all users?", [[
            {"text": "✅ Send", "callback_data": f"bc:{target['message_id']}:0"}]])
    await handle(m)

@app.post("/webhook")
async def webhook(req: Request):
    if req.headers.get("x-telegram-bot-api-secret-token") != SECRET:
        raise HTTPException(403)
    u = await req.json()
    if q := u.get("pre_checkout_query"):
        await tg("answerPreCheckoutQuery", {"pre_checkout_query_id": q["id"], "ok": True})
        return {}
    m = u.get("message")
    if m and (p := m.get("successful_payment")):
        await redis("SET", f"pro:{m['from']['id']}", 1, "EXAT", p["subscription_expiration_date"])
        await say(m["chat"]["id"], "✅ Premium is active. Send me a short video or GIF.")
        return {}
    if not await redis("SET", f"upd:{u['update_id']}", 1, "NX", "EX", 86400):
        return {}
    if c := u.get("callback_query"):
        await tg("answerCallbackQuery", {"callback_query_id": c["id"]})
        if c["data"] == "buy":
            await buy(c["message"]["chat"]["id"])
        elif c["data"].startswith("bc:") and c["from"]["id"] == ADMIN:
            _, msg_id, cursor = c["data"].split(":")
            await broadcast(int(msg_id), cursor)
    elif m and m["chat"]["type"] == "private":
        try:
            await route(m)
        except Exception:
            logging.exception("handler failed")
            await say(m["chat"]["id"], "Something went wrong. Please try another file.")
    return {}
