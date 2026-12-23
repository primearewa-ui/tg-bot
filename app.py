import io, os, json, time, html, random, logging, asyncio, subprocess, tempfile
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

FX = {"party": "5046509860389126442", "fire": "5104841245755180586", "love": "5159385139981059251", "like": "5107584321108051014"}
GROUP = "https://t.me/ReceiptGenOfficial"

async def say(chat, text, buttons=None, effect=None, keyboard=None):
    data = {"chat_id": chat, "text": text, "parse_mode": "HTML"}
    if buttons:
        data["reply_markup"] = {"inline_keyboard": buttons}
    if keyboard:
        data["reply_markup"] = {"keyboard": keyboard, "resize_keyboard": True, "is_persistent": True}
    if not effect and int(chat) > 0:
        effect = random.choice(list(FX))
    if effect:
        data["message_effect_id"] = FX[effect]
    r = await tg("sendMessage", data)
    if effect and not r.get("ok"):
        del data["message_effect_id"]
        await tg("sendMessage", data)

def make_sticker(raw, caption, style="rounded"):
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGBA")
    if style == "plain":
        card = ImageOps.contain(img, (512, 512), Image.LANCZOS)
    else:
        round_ = style == "circle"
        img = (ImageOps.fit if round_ else ImageOps.contain)(img, (488, 488), Image.LANCZOS)
        w, h = img.width + 24, img.height + 24
        def shape(size, radius):
            m = Image.new("L", size, 0)
            d = ImageDraw.Draw(m)
            box = (0, 0, size[0] - 1, size[1] - 1)
            d.ellipse(box, fill=255) if round_ else d.rounded_rectangle(box, radius, fill=255)
            return m
        card = Image.new("RGBA", (w, h))
        card.paste((255, 255, 255, 255), (0, 0), shape((w, h), 46))
        card.paste(img, (12, 12), Image.composite(img.getchannel("A"), shape(img.size, 36), shape(img.size, 36)))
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
    files = {"file": ("s.webm", data, "video/webm") if fmt == "video" else ("s.webp", data, "image/webp")}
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
        if r["ok"]:
            return f"https://t.me/addstickers/{name}"
        # Show the owner Telegram's reason
        if user["id"] == ADMIN:
            await say(user["id"], f"Pack error: {html.escape(r.get('description', 'unknown'))}")
        return None

async def download(file_id):
    info = (await tg("getFile", {"file_id": file_id}))["result"]
    return (await http.get(f"https://api.telegram.org/file/bot{TOKEN}/{info['file_path']}")).content

def btn(text, data):
    return {"text": text, "callback_data": data}

MENU = [[btn("🎨 Style", "style"), btn("📦 My Pack", "pack")],
        [btn("⭐ Premium", "premium"), btn("❓ Help", "help")],
        [btn("📣 Share", "share")]]

KEYS = [["✨ Create", "✍️ Text Sticker"], ["📦 My Pack", "🎨 Style"],
        ["👤 Profile", "🎁 Invite"], ["⭐ Premium", "❓ Help"], ["📢 Updates Group"]]

async def welcome(chat):
    await say(chat, "💎 <b>S T I C K O R A</b> 💎\n<i>Your photos. Your stickers.</i>\n\n"
                    "📸 Send a <b>photo</b> for a sticker\n✍️ Send <b>words</b> for a text sticker\n"
                    "🎬 <b>⭐ Premium:</b> videos and GIFs become animated stickers, no ads\n"
                    "🎁 Invite 3 friends, get 3 days Premium free\n\n👇 Use the menu below",
              effect="party", keyboard=KEYS)

def text_sticker(text):
    text = " ".join(text.split())[:80]
    grad = Image.new("RGB", (2, 2))
    grad.putdata([(91, 33, 182), (147, 45, 180), (147, 45, 180), (236, 72, 153)])
    img = grad.resize((512, 384), Image.BILINEAR).convert("RGBA")
    d = ImageDraw.Draw(img)
    for size in range(84, 19, -4):
        font, lines = ImageFont.load_default(size), [""]
        for word in text.split():
            trial = f"{lines[-1]} {word}".strip()
            if lines[-1] and d.textlength(trial, font=font) > 440:
                lines.append(word)
            else:
                lines[-1] = trial
        box = d.multiline_textbbox((0, 0), "\n".join(lines), font=font)
        if box[2] - box[0] <= 450 and box[3] - box[1] <= 310:
            break
    d.multiline_text((256, 192), "\n".join(lines), font=font, anchor="mm", align="center",
                     fill="white", stroke_width=2, stroke_fill="white")
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, 511, 383), 56, fill=255)
    img.putalpha(mask)
    return img

AD_BLOCK = os.getenv("ADSGRAM_BLOCK_ID", "").removeprefix("bot-")
AD_TOKEN = os.getenv("ADSGRAM_TOKEN", "")
LINE = "━━━━━━━━━━━━━━"

async def show_ad(chat, uid):
    # No ads for Premium or the owner, and at most one per user every 10 minutes
    if not (AD_BLOCK and AD_TOKEN) or uid == ADMIN or await redis("EXISTS", f"pro:{uid}"):
        return
    if not await redis("SET", f"adwait:{uid}", 1, "NX", "EX", 600):
        return
    try:
        r = await http.get("https://api.adsgram.ai/advbot", timeout=8,
                           params={"tgid": uid, "blockid": AD_BLOCK, "language": "en", "token": AD_TOKEN})
        ad = r.json()
        rows = [[{"text": ad["button_name"], "url": ad["click_url"]}]]
        data = {"chat_id": chat, "parse_mode": "HTML", "protect_content": True,
                "reply_markup": {"inline_keyboard": rows}}
        if ad.get("image_url"):
            await tg("sendPhoto", {**data, "photo": ad["image_url"], "caption": ad["text_html"]})
        else:
            await tg("sendMessage", {**data, "text": ad["text_html"]})
        await redis("INCR", "stats:ads")
    except Exception:
        logging.info("no ad available")

async def finish(chat, user, img):
    data = webp(img, 500_000)
    keys = {"inline_keyboard": [[btn("🟢 WhatsApp", "wa"), btn("🎨 Style", "style")]]}
    await tg("sendSticker", {"chat_id": chat, "reply_markup": json.dumps(keys)},
             {"sticker": ("s.webp", data, "image/webp")})
    await redis("INCR", "stats:stickers")
    count = await redis("INCR", f"made:{user['id']}")
    link = await add_to_pack(user, data)
    if not link:
        return await say(chat, "I couldn't save it to your pack. Please try again.")
    rows = [[{"text": "📦 Open my pack", "url": link}]]
    note = f"💎 <b>STICKER READY</b>\n{LINE}\n✅ Saved to your pack"
    if count % 3 == 1 and not await redis("EXISTS", f"pro:{user['id']}"):
        note += "\n\n💎 <i>Want it to move? Premium makes animated stickers.</i>"
        rows.append([btn("⭐ See Premium", "premium")])
    await say(chat, note, rows, effect="party")
    if count % 3 == 0:
        await show_ad(chat, user['id'])

async def handle(m):
    chat, user = m["chat"]["id"], m["from"]
    doc = m.get("document", {})
    if m.get("photo"):
        file_id = m["photo"][-1]["file_id"]
    elif doc.get("mime_type") in ("image/png", "image/jpeg", "image/webp"):
        file_id = doc["file_id"]
    else:
        text = m.get("text", "")
        if not text or text.startswith("/"):
            return await welcome(chat)
        return await finish(chat, user, text_sticker(text))
    if doc.get("file_size", 0) > 8_000_000:
        return await say(chat, "That file is too big. Send it as a normal photo.")
    await tg("sendChatAction", {"chat_id": chat, "action": "choose_sticker"})
    style = await redis("GET", f"style:{user['id']}") or "rounded"
    await finish(chat, user, make_sticker(await download(file_id), m.get("caption", ""), style))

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

async def bot_name():
    return (await tg("getMe"))["result"]["username"]

async def premium(chat, uid):
    ttl = await redis("TTL", f"pro:{uid}")
    if uid == ADMIN or ttl > 0:
        left = "Owner access" if uid == ADMIN else f"{ttl // 86400 + 1} days left"
        return await say(chat, f"⭐ <b>Premium active</b> ({left})\nSend a short video or GIF.", effect="fire")
    await buy(chat)

async def give(target, days):
    uid = target if target.isdigit() else await redis("GET", f"name:{target.lstrip('@').lower()}")
    if not uid:
        return await say(ADMIN, "User not found. They must message the bot first.")
    if days:
        seconds = max(days * 86400, await redis("TTL", f"pro:{uid}"))
        await redis("SET", f"pro:{uid}", 1, "EX", seconds)
        await redis("ZADD", "pros", int(time.time()) + seconds, uid)
        await say(int(uid), f"🎁 You've received {days} days of <b>Premium</b>!")
    else:
        await redis("DEL", f"pro:{uid}")
        await redis("ZREM", "pros", uid)
    await say(ADMIN, "✅ Done.")

async def admin(chat):
    now = int(time.time())
    users = await redis("SCARD", "users")
    today = await redis("ZCOUNT", "seen", now - 86400, "+inf")
    made = await redis("GET", "stats:stickers") or 0
    pros = await redis("ZCOUNT", "pros", now, "+inf")
    await say(chat, f"🛠 <b>ADMIN DASHBOARD</b>\n\n👥 Users: <b>{users}</b>\n🔥 Active 24h: <b>{today}</b>\n"
                    f"🖼 Stickers: <b>{made}</b>\n⭐ Premium: <b>{pros}</b>\n📢 Ads shown: <b>{await redis('GET', 'stats:ads') or 0}</b>\n\n"
                    "<code>/give @username 30</code>\n<code>/remove @username</code>\n"
                    "<code>/group LINK</code> change the updates group\n"
                    "Reply to a message with /broadcast",
              [[btn("👥 Users", "users:0"), btn("🔄 Refresh", "admin")]], effect="fire")

async def user_list(page):
    ids = await redis("ZREVRANGE", "seen", page * 20, page * 20 + 19)
    if not ids:
        return await say(ADMIN, "No more users.")
    names = await redis("HMGET", "names", *ids)
    lines = [f"{page * 20 + i + 1}. {html.escape(n or 'unknown')} · <code>{u}</code>"
             for i, (u, n) in enumerate(zip(ids, names))]
    await say(ADMIN, "👥 <b>Recent users</b>\n\n" + "\n".join(lines),
              [[btn("Next ▶️", f"users:{page + 1}")]] if len(ids) == 20 else None)

async def profile(chat, uid):
    made = await redis("GET", f"made:{uid}") or 0
    invites = await redis("GET", f"refs:{uid}") or 0
    ttl = await redis("TTL", f"pro:{uid}")
    plan = "💎 Premium" if ttl > 0 or uid == ADMIN else "🆓 Free"
    await say(chat, f"👤 <b>Your profile</b>\n\nPlan: {plan}\n🖼 Stickers made: {made}\n🎁 Friends invited: {invites}")

async def invite(chat, uid):
    link = f"https://t.me/{await bot_name()}?start=ref_{uid}"
    url = f"https://t.me/share/url?url={link}&text=Make%20your%20own%20stickers"
    await say(chat, f"🎁 <b>Invite 3 friends = 3 days Premium</b>\n\n{link}",
              [[{"text": "📣 Share my link", "url": url}]], effect="love")

async def referred(uid, ref):
    if not ref.isdigit() or int(ref) == uid or not await redis("SISMEMBER", "users", ref):
        return
    count = await redis("INCR", f"refs:{ref}")
    if count % 3 == 0 and count <= 30:
        seconds = max(await redis("TTL", f"pro:{ref}"), 0) + 3 * 86400
        await redis("SET", f"pro:{ref}", 1, "EX", seconds)
        await redis("ZADD", "pros", int(time.time()) + seconds, ref)
        await say(int(ref), "🎉 3 friends joined. You got <b>3 days of Premium</b>!", effect="party")

async def button(c):
    data, uid, msg = c["data"], c["from"]["id"], c["message"]
    chat = msg["chat"]["id"]
    if data == "premium" or data == "buy":
        await premium(chat, uid)
    elif data == "help":
        await say(chat, "📸 Send a photo, with a caption if you like.\n"
                        "🟢 <b>WhatsApp:</b> tap the button, save the image, open stickers, tap Create, "
                        "pick it, then Add to sticker pack.\n"
                        "🗑 <b>Delete:</b> send me a sticker from your pack.")
    elif data == "style":
        await say(chat, "Choose a style, then send a photo:",
                  [[btn("▢ Rounded", "st:rounded"), btn("◯ Circle", "st:circle"), btn("Plain", "st:plain")]])
    elif data.startswith("st:"):
        await redis("SET", f"style:{uid}", data[3:])
        await say(chat, "✅ Style saved. Send a photo.")
    elif data == "pack":
        bot, rows = await bot_name(), []
        for n in range(1, 11):
            name = f"u{uid}_{n}_by_{bot}"
            if not (await tg("getStickerSet", {"name": name}))["ok"]:
                break
            rows.append([{"text": f"📦 Pack {n}", "url": f"https://t.me/addstickers/{name}"}])
        await say(chat, "Your packs:" if rows else "No pack yet. Send a photo!", rows or None)
    elif data == "share":
        url = f"https://t.me/share/url?url=https://t.me/{await bot_name()}&text=Make%20your%20own%20stickers"
        await say(chat, "Invite your friends 💜", [[{"text": "📣 Share Stickora", "url": url}]])
    elif data == "wa" and msg.get("sticker"):
        img = Image.open(io.BytesIO(await download(msg["sticker"]["file_id"]))).convert("RGBA")
        square = Image.new("RGBA", (512, 512))
        square.paste(img, ((512 - img.width) // 2, (512 - img.height) // 2))
        png = io.BytesIO()
        square.save(png, "PNG", optimize=True)
        await tg("sendDocument", {"chat_id": chat, "caption": "Save this, then in WhatsApp: stickers → Create → Add to sticker pack."},
                 {"document": ("whatsapp-sticker.png", png.getvalue(), "image/png")})
    elif data == "del":
        sticker = msg.get("reply_to_message", {}).get("sticker", {})
        if sticker.get("set_name", "").startswith(f"u{uid}_"):
            r = await tg("deleteStickerFromSet", {"sticker": sticker["file_id"]})
            await say(chat, "🗑 Deleted." if r["ok"] else "Already removed.")
    elif data == "admin" and uid == ADMIN:
        await admin(chat)
    elif data.startswith("users:") and uid == ADMIN:
        await user_list(int(data[6:]))
    elif data.startswith("bc:") and uid == ADMIN:
        _, msg_id, cursor = data.split(":")
        await broadcast(int(msg_id), cursor)

async def route(m):
    chat, uid, text = m["chat"]["id"], m["from"]["id"], m.get("text", "")
    new = await redis("SADD", "users", uid)
    name = m["from"].get("username")
    if name:
        await redis("SET", f"name:{name.lower()}", uid)
    label = f"@{name}" if name else m["from"].get("first_name", "no name")[:30]
    await redis("HSET", "names", uid, label)
    await redis("ZADD", "seen", int(time.time()), uid)
    if new and text.startswith("/start ref_"):
        await referred(uid, text[11:])
    doc = m.get("document", {})
    v = m.get("video") or m.get("animation") or (doc if doc.get("mime_type", "").startswith("video/") else None)
    if v:
        return await video(m, v)
    if sticker := m.get("sticker"):
        if not sticker.get("set_name", "").startswith(f"u{uid}_"):
            return await say(chat, "I can only delete stickers from your own pack.")
        return await tg("sendMessage", {"chat_id": chat, "text": "Delete this sticker from your pack?",
            "reply_to_message_id": m["message_id"],
            "reply_markup": {"inline_keyboard": [[btn("🗑 Delete", "del")]]}})
    parts = text.split()
    cmd = parts[0] if parts else ""
    if text == "📢 Updates Group":
        link = await redis("GET", "group") or GROUP
        return await say(chat, "📢 <b>Stay updated</b>\nNew features and news are posted here.",
                         [[{"text": "✨ Join our group", "url": link}]], effect="party")
    if uid == ADMIN and cmd == "/group":
        if len(parts) == 2 and parts[1].startswith("https://t.me/"):
            await redis("SET", "group", parts[1])
            return await say(chat, "✅ Group link updated.")
        return await say(chat, "Use: <code>/group https://t.me/yourgroup</code>")
    if text == "✨ Create":
        return await say(chat, "📸 Send me a photo. Add a caption if you like.")
    if text == "✍️ Text Sticker":
        return await say(chat, "✍️ Type your words and send them.")
    if text == "📦 My Pack":
        return await button({"data": "pack", "from": m["from"], "message": m})
    if text == "🎨 Style":
        return await button({"data": "style", "from": m["from"], "message": m})
    if text == "❓ Help":
        return await button({"data": "help", "from": m["from"], "message": m})
    if text == "👤 Profile" or cmd == "/profile":
        return await profile(chat, uid)
    if text == "🎁 Invite" or cmd == "/invite":
        return await invite(chat, uid)
    if text == "⭐ Premium":
        return await premium(chat, uid)
    if cmd == "/setup" and uid == ADMIN:
        cmds = {"start": "Menu", "premium": "Premium", "profile": "My profile",
                "invite": "Free Premium", "terms": "Terms", "paysupport": "Payment help"}
        await tg("setMyCommands", {"commands": [{"command": k, "description": v} for k, v in cmds.items()]})
        return await say(chat, "✅ Commands updated.")
    if cmd == "/id":
        return await say(chat, f"Your ID: <code>{uid}</code>")
    if cmd == "/premium":
        return await premium(chat, uid)
    if cmd == "/terms":
        return await say(chat, "Paid Premium renews every 30 days until cancelled in Telegram settings. "
                               "We store your Telegram ID, name or username to run the bot. "
                               "We show sponsored messages and share your Telegram ID with our ad partner, AdsGram. "
                               "Only upload content you may use.")
    if cmd == "/paysupport":
        return await say(chat, f"Payment problem? Contact {os.getenv('SUPPORT_CONTACT', 'the bot owner')}")
    if uid == ADMIN:
        if cmd == "/admin":
            return await admin(chat)
        if cmd == "/give" and len(parts) >= 2:
            days = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 30
            return await give(parts[1], days)
        if cmd == "/remove" and len(parts) == 2:
            return await give(parts[1], 0)
        if cmd == "/broadcast":
            target = m.get("reply_to_message")
            if not target:
                return await say(chat, "Reply to a message with /broadcast.")
            return await say(chat, "Send that message to all users?",
                             [[btn("✅ Send", f"bc:{target['message_id']}:0")]])
    await handle(m)

# AdsGram requires a reward address. Nothing is rewarded.
@app.get("/reward")
def reward():
    return {"ok": True}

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
        await redis("ZADD", "pros", p["subscription_expiration_date"], m["from"]["id"])
        await say(m["chat"]["id"], "✅ Premium is active. Send me a short video or GIF.")
        return {}
    if not await redis("SET", f"upd:{u['update_id']}", 1, "NX", "EX", 86400):
        return {}
    if c := u.get("callback_query"):
        await tg("answerCallbackQuery", {"callback_query_id": c["id"]})
        await button(c)
    elif m and m["chat"]["type"] == "private":
        try:
            await route(m)
        except Exception:
            logging.exception("handler failed")
            await say(m["chat"]["id"], "Something went wrong. Please try another file.")
    return {}
