# 📸 InstaFlow AI — Instagram Auto-Poster

> Just enter your Instagram login → click Start → done.

---

## 🚀 Deploy in 5 Minutes (Free)

### Step 1 — Put this on GitHub
1. Go to **github.com** → click **"New repository"** → name it `instaflow`
2. Click **"uploading an existing file"** → drag all these files in → click **Commit**

### Step 2 — Deploy to Railway (free hosting)
1. Go to **railway.app** → sign up free with your GitHub
2. Click **"New Project"** → **"Deploy from GitHub repo"** → select `instaflow`
3. Railway auto-detects Python and deploys it (takes ~2 min)
4. Click **"Generate Domain"** under Settings → you get a live URL like `instaflow.up.railway.app`

### Step 3 — Add your Claude AI key (optional but recommended)
1. In Railway → your project → **Variables** tab
2. Add: `ANTHROPIC_API_KEY` = your key from console.anthropic.com
3. Without this, pre-written content is used (still works fine)

### Step 4 — Open your app & log in
1. Open your Railway URL in browser
2. Enter your Instagram **username** and **password**
3. Click **"Connect Instagram"**
4. Click **"▶ Start"**
5. Done — it posts every day automatically!

---

## ⚠️ Instagram Account Tips

- Use a **Creator** or **Business** Instagram account (not personal)
  - Instagram app → Profile → Menu → Settings → Account → Switch to Professional
- If Instagram asks you to verify after login, open the Instagram app on your phone, complete the check, then try again
- Don't use your main personal account — use a dedicated posting account

---

## 🔧 What It Does

Every day at your chosen time:
1. **AI writes** a trending caption + hashtags (Claude AI)
2. **Creates a 1080×1080 image** with the topic and visuals
3. **Posts it** to your Instagram automatically
4. **Shows metrics** in the dashboard (likes, comments)

---

## 📋 Files

| File | What it does |
|------|-------------|
| `app.py` | The whole backend — Instagram login, AI, image gen, scheduler, API |
| `static/index.html` | The dashboard UI |
| `requirements.txt` | Python packages |
| `Procfile` | Tells Railway how to run the app |
