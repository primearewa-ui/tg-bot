import io, os, json, logging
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

async def add_to_pack(user, data):
    bot = (await tg("getMe"))["result"]["username"]
    sticker = {"sticker": "attach://file", "format": "static", "emoji_list": ["😀"]}
    files = {"file": ("s.webp", data, "image/webp")}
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
        return await say(chat, "✨ <b>Sticker Studio</b>\n\n📸 Send me a photo.\n"
                               "✍️ Add a caption to put text on it.\n"
                               "📦 I'll save it to your own sticker pack.\n\n"
                               "Only use photos you have permission to share.")
    await tg("sendChatAction", {"chat_id": chat, "action": "choose_sticker"})
    info = (await tg("getFile", {"file_id": file_id}))["result"]
    if info.get("file_size", 0) > 8_000_000:
        return await say(chat, "That file is too big. Send it as a normal photo.")
    raw = (await http.get(f"https://api.telegram.org/file/bot{TOKEN}/{info['file_path']}")).content
    img = make_sticker(raw, m.get("caption", ""))
    data = webp(img, 500_000)
    await tg("sendSticker", {"chat_id": chat}, {"sticker": ("s.webp", data, "image/webp")})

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

@app.post("/webhook")
async def webhook(req: Request):
    if req.headers.get("x-telegram-bot-api-secret-token") != SECRET:
        raise HTTPException(403)
    m = (await req.json()).get("message")
    if m and m["chat"]["type"] == "private":
        try:
            await handle(m)
        except Exception:
            logging.exception("handler failed")
            await say(m["chat"]["id"], "Something went wrong. Try another photo.")
    return {}
