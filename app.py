import os, json, time, random, threading, queue, traceback, re
from datetime import datetime, timedelta
from pathlib import Path
from io import BytesIO

from flask import Flask, request, jsonify, Response, send_from_directory
from flask_cors import CORS
from PIL import Image, ImageDraw, ImageFont
from dotenv import load_dotenv
from apscheduler.schedulers.background import BackgroundScheduler
import anthropic, requests as req

load_dotenv()

app     = Flask(__name__, static_folder="static")
CORS(app)

GENERATED = Path("static/generated")
GENERATED.mkdir(parents=True, exist_ok=True)
STATE_FILE = Path("state.json")

# ─────────────────────────────────────────────────────────────────────────────
# Global state
# ─────────────────────────────────────────────────────────────────────────────
DEFAULT_STATE = {
    "status": "idle",
    "username": "",
    "logged_in": False,
    "posts": [],
    "logs": [],
    "stats": {"reach": 0, "likes": 0, "comments": 0, "posts": 0, "followers": 0, "following": 0},
    "settings": {"post_time": "08:00", "niche": "General Trending", "style": "Cinematic", "language": "English"},
}

def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            pass
    return DEFAULT_STATE.copy()

STATE = load_state()

def save_state():
    try:
        STATE_FILE.write_text(json.dumps(STATE, indent=2, default=str))
    except Exception:
        pass

# SSE broadcast queues
_sse_queues = []
_sse_lock   = threading.Lock()

def broadcast(entry: dict):
    with _sse_lock:
        dead = []
        for q in _sse_queues:
            try:
                q.put_nowait(entry)
            except Exception:
                dead.append(q)
        for d in dead:
            _sse_queues.remove(d)

def log(msg: str, level: str = "info"):
    ts    = datetime.now().strftime("%H:%M:%S")
    entry = {"msg": msg, "level": level, "ts": ts}
    STATE["logs"].append(entry)
    STATE["logs"] = STATE["logs"][-300:]
    save_state()
    print(f"[{ts}] [{level.upper()}] {msg}")
    broadcast(entry)

# ─────────────────────────────────────────────────────────────────────────────
# Instagram client (lazy init)
# ─────────────────────────────────────────────────────────────────────────────
_ig_client = None

def get_ig_client():
    return _ig_client

def instagram_login(username: str, password: str) -> dict:
    global _ig_client
    log(f"🔐 Logging into Instagram as @{username}…", "info")
    try:
        from instagrapi import Client
        from instagrapi.exceptions import (
            LoginRequired, ChallengeRequired,
            TwoFactorRequired, BadPassword, UnknownError
        )
        cl = Client()
        cl.delay_range = [2, 4]
        session_path = f"session_{username}.json"

        if os.path.exists(session_path):
            try:
                cl.load_settings(session_path)
                cl.login(username, password)
                cl.get_timeline_feed()
                _ig_client = cl
                info = cl.account_info()
                STATE.update({"username": username, "logged_in": True})
                STATE["stats"]["followers"] = info.follower_count
                STATE["stats"]["following"] = info.following_count
                save_state()
                log(f"✅ Session restored! Followers: {info.follower_count:,}", "success")
                return {"ok": True, "username": username, "followers": info.follower_count}
            except Exception:
                log("Saved session expired — fresh login…", "warn")

        cl2 = Client()
        cl2.delay_range = [2, 4]
        cl2.login(username, password)
        cl2.dump_settings(session_path)
        _ig_client = cl2
        info = cl2.account_info()
        STATE.update({"username": username, "logged_in": True})
        STATE["stats"]["followers"] = info.follower_count
        STATE["stats"]["following"] = info.following_count
        save_state()
        log(f"✅ Logged in! @{username} — {info.follower_count:,} followers", "success")
        return {"ok": True, "username": username, "followers": info.follower_count}

    except Exception as e:
        msg = str(e)
        log(f"❌ Login error: {msg}", "error")
        if "password" in msg.lower() or "incorrect" in msg.lower():
            return {"ok": False, "error": "Wrong password. Please check your Instagram password."}
        if "challenge" in msg.lower() or "verify" in msg.lower():
            return {"ok": False, "error": "Instagram wants to verify it's you. Open the Instagram app on your phone, complete the security check, then try again here."}
        if "two_factor" in msg.lower() or "2fa" in msg.lower():
            return {"ok": False, "error": "Two-Factor Authentication is on. Go to Instagram → Settings → Security → Two-Factor Auth → turn it OFF, then try again."}
        if "few minutes" in msg.lower() or "wait" in msg.lower():
            return {"ok": False, "error": "Too many login attempts. Wait 5 minutes and try again."}
        return {"ok": False, "error": f"Login failed: {msg[:200]}"}

# ─────────────────────────────────────────────────────────────────────────────
# AI Content
# ─────────────────────────────────────────────────────────────────────────────
FALLBACK = {
    "General Trending":   ["THE WORLD JUST CHANGED FOREVER", "EVERYONE IS TALKING ABOUT THIS", "YOU NEED TO SEE THIS NOW"],
    "Tech & AI":          ["AI JUST BROKE ANOTHER RECORD", "THIS TECH WILL REPLACE EVERYTHING", "THE FUTURE ARRIVED EARLY"],
    "Fashion & Lifestyle":["THE TREND TAKING OVER IN 2026", "STYLE SECRETS GOING VIRAL", "THIS LOOK IS EVERYWHERE RIGHT NOW"],
    "Finance & Crypto":   ["THE MARKET SIGNAL NOBODY NOTICED", "SMART MONEY IS MOVING HERE", "THE WEALTH SHIFT OF 2026"],
    "Health & Wellness":  ["THE HABIT CHANGING MILLIONS OF LIVES", "SCIENCE JUST CONFIRMED THIS", "THE WELLNESS SECRET OF 2026"],
    "Entertainment":      ["NOBODY SAW THIS COMING", "THE COLLAB THAT BROKE THE INTERNET", "THE MOST TALKED ABOUT MOMENT"],
}
FALLBACK_CAPTIONS = [
    "🚀 This is the moment everyone's been waiting for.\n\nThe world is shifting fast — and those who stay informed stay ahead. Save this post and share it with someone who needs to see it!\n\n💬 What's your take? Drop it below 👇",
    "💡 Most people scroll past this without realising what it means.\n\nBut the ones who stop and pay attention? They're already three steps ahead. Double-tap if this hit different! ❤️\n\n🔥 Tag a friend who needs to know this!",
    "⚡ This is happening RIGHT NOW and the internet can't stop talking about it.\n\nStay informed. Stay ahead. This is the content that matters in 2026.\n\n👇 Tell me your thoughts in the comments!",
]
FALLBACK_TAGS = "#trending #viral #explore #reels #fyp #instagram #2026 #motivation #mindset #growth #daily #instagood"

def ai_generate(niche: str, language: str) -> dict:
    api_key = os.getenv("ANTHROPIC_API_KEY", "")
    if api_key:
        try:
            client = anthropic.Anthropic(api_key=api_key)
            lang   = f"Write in {language} language." if language != "English" else ""
            res    = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=600,
                messages=[{"role": "user", "content": f"""Expert Instagram viral content creator.
Niche: {niche}. {lang}
Return ONLY valid JSON, no markdown:
{{"topic":"TRENDING HEADLINE MAX 7 WORDS ALL CAPS","caption":"3 sentence caption with emojis and call to action","hashtags":"#tag1 #tag2 #tag3 #tag4 #tag5 #tag6 #tag7 #tag8 #tag9 #tag10","viral_score":88}}"""}]
            )
            raw  = res.content[0].text.strip().replace("```json","").replace("```","").strip()
            data = json.loads(raw)
            log(f"✦ AI content ready (viral score: {data.get('viral_score','?')})", "ai")
            return data
        except Exception as e:
            log(f"AI error: {e} — using fallback", "warn")

    pool = FALLBACK.get(niche, FALLBACK["General Trending"])
    return {
        "topic":       random.choice(pool),
        "caption":     random.choice(FALLBACK_CAPTIONS),
        "hashtags":    FALLBACK_TAGS,
        "viral_score": 74,
    }

# ─────────────────────────────────────────────────────────────────────────────
# Image generation — Pillow 1080×1080
# ─────────────────────────────────────────────────────────────────────────────
PALETTES = [
    [(8,8,20),(45,15,90),(100,30,140)],
    [(5,15,50),(20,40,110),(50,90,200)],
    [(60,10,35),(150,25,75),(220,70,110)],
    [(10,45,20),(25,110,55),(35,175,85)],
    [(50,30,8),(130,75,18),(210,140,40)],
    [(20,8,60),(90,40,130),(155,85,210)],
    [(80,10,10),(160,30,30),(230,80,60)],
    [(15,40,55),(30,100,130),(50,170,200)],
]

def gradient_image(size, colors):
    w, h = size
    img  = Image.new("RGB", (w, h))
    pix  = img.load()
    c1, c2, c3 = colors
    for y in range(h):
        t = y / h
        if t < 0.5:
            f = t * 2
            row = tuple(int(c1[i] + (c2[i]-c1[i])*f) for i in range(3))
        else:
            f = (t-0.5)*2
            row = tuple(int(c2[i] + (c3[i]-c2[i])*f) for i in range(3))
        for x in range(w):
            pix[x, y] = row
    return img

def draw_circles(img, alpha=22):
    ov  = Image.new("RGBA", img.size, (0,0,0,0))
    d   = ImageDraw.Draw(ov)
    W, H = img.size
    for _ in range(5):
        cx = random.randint(-150, W+150)
        cy = random.randint(-150, H+150)
        r  = random.randint(120, 420)
        d.ellipse([cx-r,cy-r,cx+r,cy+r], outline=(255,255,255,alpha), width=random.randint(25,90))
    base = img.convert("RGBA")
    return Image.alpha_composite(base, ov).convert("RGB")

def text_wrapped(text, max_chars):
    words, lines, line = text.split(), [], ""
    for w in words:
        test = (line+" "+w).strip()
        if len(test) <= max_chars:
            line = test
        else:
            if line: lines.append(line)
            line = w
    if line: lines.append(line)
    return lines

def make_image(topic: str, caption: str, hashtags: str, username: str) -> str:
    S      = 1080
    pal    = random.choice(PALETTES)
    img    = gradient_image((S,S), pal)
    img    = draw_circles(img)
    draw   = ImageDraw.Draw(img, "RGBA")

    # ── dark overlay top + bottom ────────────────────────────────────────────
    draw.rectangle([0, 0, S, 110], fill=(0,0,0,140))
    draw.rectangle([0, S-150, S, S], fill=(0,0,0,140))

    # ── top bar: username + date ──────────────────────────────────────────────
    draw.text((54, 38), f"@{username}", fill=(255,255,255,220))
    date_str = datetime.now().strftime("%d %b %Y  •  %I:%M %p")
    draw.text((54, 68), date_str, fill=(255,255,255,120))

    # ── centre topic (big text, wrapped) ─────────────────────────────────────
    lines    = text_wrapped(topic, 16)
    line_h   = 110
    total_h  = len(lines) * line_h
    start_y  = (S - total_h) // 2 - 30

    for i, line in enumerate(lines):
        # estimate width for centering (approx 52px per char at size 90)
        est_w = len(line) * 52
        x     = max(40, (S - est_w) // 2)
        y     = start_y + i * line_h
        # shadow
        draw.text((x+4, y+4), line, fill=(0,0,0,160))
        draw.text((x, y), line, fill=(255,255,255,245))

    # ── divider ──────────────────────────────────────────────────────────────
    div_y = start_y + total_h + 28
    draw.rectangle([120, div_y, S-120, div_y+2], fill=(255,255,255,60))

    # ── caption teaser ────────────────────────────────────────────────────────
    teaser = caption[:90].rstrip() + ("…" if len(caption)>90 else "")
    cap_lines = text_wrapped(teaser, 36)
    for j, cl in enumerate(cap_lines[:2]):
        draw.text((54, div_y+22 + j*38), cl, fill=(255,255,255,170))

    # ── hashtags (bottom) ────────────────────────────────────────────────────
    tags_short = " ".join(hashtags.split()[:5])
    draw.text((54, S-106), tags_short, fill=(180,140,255,200))

    # ── trending badge ───────────────────────────────────────────────────────
    draw.rounded_rectangle([S-200, S-106, S-34, S-66], radius=18, fill=(225,48,108,220))
    draw.text((S-193, S-100), "🔥 TRENDING", fill=(255,255,255,255))

    fname = f"post_{int(time.time()*1000)}.jpg"
    fpath = GENERATED / fname
    img.save(fpath, "JPEG", quality=92)
    log(f"🖼  Image created: {fname}", "success")
    return str(fpath)

# ─────────────────────────────────────────────────────────────────────────────
# Posting cycle
# ─────────────────────────────────────────────────────────────────────────────
_posting_lock = threading.Lock()

def run_post_cycle():
    if not _posting_lock.acquire(blocking=False):
        log("⚠️  Cycle already running — skipping", "warn")
        return
    try:
        _run_post_cycle_inner()
    finally:
        _posting_lock.release()

def _run_post_cycle_inner():
    cl = get_ig_client()
    if cl is None:
        log("❌ Not logged in — skipping cycle", "error")
        return

    s      = STATE["settings"]
    niche  = s.get("niche", "General Trending")
    lang   = s.get("language", "English")
    user   = STATE.get("username", "user")

    log("🚀 Starting content cycle…", "info")

    # 1. AI content
    log("✦ Claude AI writing content…", "ai")
    content = ai_generate(niche, lang)
    topic   = content["topic"]
    caption = content["caption"]
    tags    = content["hashtags"]
    full_caption = f"{caption}\n\n{tags}"
    log(f"📝 Topic: {topic}", "success")

    # 2. Image
    log("🎨 Generating image…", "info")
    img_path = make_image(topic, caption, tags, user)

    # 3. Post to Instagram
    log("📤 Uploading to Instagram…", "info")
    try:
        media = cl.photo_upload(
            img_path,
            caption=full_caption,
        )
        media_id  = str(media.pk)
        media_url = f"https://www.instagram.com/p/{media.code}/"
        log(f"🎉 Posted! instagram.com/p/{media.code}/", "success")

        post_entry = {
            "id":        media_id,
            "code":      media.code,
            "url":       media_url,
            "topic":     topic,
            "caption":   caption,
            "hashtags":  tags,
            "image":     Path(img_path).name,
            "status":    "posted",
            "reach":     0,
            "likes":     0,
            "comments":  0,
            "posted_at": datetime.now().isoformat(),
        }
        STATE["posts"].insert(0, post_entry)
        STATE["posts"] = STATE["posts"][:50]
        STATE["stats"]["posts"] += 1
        save_state()

        # 4. Fetch metrics after 30s (in background)
        threading.Thread(target=fetch_metrics, args=(media_id, len(STATE["posts"])-1), daemon=True).start()

    except Exception as e:
        err = str(e)
        log(f"❌ Upload failed: {err}", "error")
        STATE["posts"].insert(0, {
            "topic": topic, "caption": caption, "image": Path(img_path).name,
            "status": "failed", "error": err, "posted_at": datetime.now().isoformat()
        })
        save_state()

def fetch_metrics(media_id: str, post_idx: int):
    time.sleep(30)
    cl = get_ig_client()
    if cl is None: return
    try:
        info = cl.media_info(media_id)
        if post_idx < len(STATE["posts"]):
            STATE["posts"][post_idx]["likes"]    = info.like_count or 0
            STATE["posts"][post_idx]["comments"] = info.comment_count or 0
            STATE["stats"]["likes"]    += info.like_count or 0
            STATE["stats"]["comments"] += info.comment_count or 0
            save_state()
            log(f"📊 Metrics: ❤️ {info.like_count} likes · 💬 {info.comment_count} comments", "success")
    except Exception as e:
        log(f"Metrics fetch: {e}", "warn")

# ─────────────────────────────────────────────────────────────────────────────
# Scheduler
# ─────────────────────────────────────────────────────────────────────────────
_scheduler = BackgroundScheduler(timezone="Asia/Kolkata")
_scheduler.start()
_job        = None

def _reschedule():
    global _job
    if _job:
        try: _scheduler.remove_job(_job.id)
        except Exception: pass
    t    = STATE["settings"].get("post_time", "08:00")
    h, m = map(int, t.split(":"))
    _job = _scheduler.add_job(run_post_cycle, "cron", hour=h, minute=m, id="daily_post", replace_existing=True)
    log(f"⏰ Scheduler set: daily at {t} IST", "info")

# ─────────────────────────────────────────────────────────────────────────────
# Flask routes
# ─────────────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return send_from_directory("static", "index.html")

@app.route("/static/generated/<path:name>")
def generated(name):
    return send_from_directory("static/generated", name)

# ── Login ─────────────────────────────────────────────────────────────────────
@app.route("/api/login", methods=["POST"])
def api_login():
    data = request.json or {}
    username = data.get("username", "").strip().lstrip("@")
    password = data.get("password", "").strip()
    if not username or not password:
        return jsonify({"ok": False, "error": "Enter both username and password."}), 400
    result = instagram_login(username, password)
    return jsonify(result)

# ── State ─────────────────────────────────────────────────────────────────────
@app.route("/api/state")
def api_state():
    return jsonify({
        "status":    STATE["status"],
        "username":  STATE["username"],
        "logged_in": STATE["logged_in"],
        "stats":     STATE["stats"],
        "settings":  STATE["settings"],
        "posts":     STATE["posts"][:20],
        "logs":      STATE["logs"][-60:],
    })

# ── Start ─────────────────────────────────────────────────────────────────────
@app.route("/api/start", methods=["POST"])
def api_start():
    if not STATE["logged_in"]:
        return jsonify({"ok": False, "error": "Login first"}), 400
    data = request.json or {}
    STATE["settings"].update({
        "post_time": data.get("post_time", STATE["settings"]["post_time"]),
        "niche":     data.get("niche",     STATE["settings"]["niche"]),
        "style":     data.get("style",     STATE["settings"]["style"]),
        "language":  data.get("language",  STATE["settings"]["language"]),
    })
    STATE["status"] = "running"
    save_state()
    _reschedule()
    log("▶ Automation started — will post daily at " + STATE["settings"]["post_time"] + " IST", "success")
    # Post immediately for demo
    threading.Thread(target=run_post_cycle, daemon=True).start()
    return jsonify({"ok": True})

@app.route("/api/pause", methods=["POST"])
def api_pause():
    STATE["status"] = "paused"
    if _job:
        try: _scheduler.pause_job(_job.id)
        except Exception: pass
    save_state()
    log("⏸ Automation paused", "warn")
    return jsonify({"ok": True})

@app.route("/api/resume", methods=["POST"])
def api_resume():
    STATE["status"] = "running"
    if _job:
        try: _scheduler.resume_job(_job.id)
        except Exception: pass
    save_state()
    log("▶ Automation resumed", "success")
    return jsonify({"ok": True})

@app.route("/api/stop", methods=["POST"])
def api_stop():
    STATE["status"] = "idle"
    if _job:
        try: _scheduler.remove_job(_job.id)
        except Exception: pass
    save_state()
    log("⏹ Automation stopped", "warn")
    return jsonify({"ok": True})

@app.route("/api/post-now", methods=["POST"])
def api_post_now():
    if not STATE["logged_in"]:
        return jsonify({"ok": False, "error": "Login first"}), 400
    threading.Thread(target=run_post_cycle, daemon=True).start()
    return jsonify({"ok": True})

@app.route("/api/settings", methods=["POST"])
def api_settings():
    STATE["settings"].update(request.json or {})
    save_state()
    if STATE["status"] == "running":
        _reschedule()
    return jsonify({"ok": True})

@app.route("/api/logout", methods=["POST"])
def api_logout():
    global _ig_client
    _ig_client = None
    STATE.update({"username": "", "logged_in": False, "status": "idle"})
    save_state()
    log("Logged out", "warn")
    return jsonify({"ok": True})

# ── SSE stream ────────────────────────────────────────────────────────────────
@app.route("/api/stream")
def api_stream():
    q = queue.Queue()
    with _sse_lock:
        _sse_queues.append(q)

    def generate():
        yield "data: {\"msg\":\"connected\",\"level\":\"info\",\"ts\":\"now\"}\n\n"
        while True:
            try:
                entry = q.get(timeout=20)
                yield f"data: {json.dumps(entry)}\n\n"
            except queue.Empty:
                yield ": heartbeat\n\n"
            except GeneratorExit:
                break

    return Response(generate(), mimetype="text/event-stream",
                    headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})

if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
