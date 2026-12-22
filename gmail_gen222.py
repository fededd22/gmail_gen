#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gmail Account Manager & Inbox Viewer - Flask Web App (NO PROXY)
"""

import argparse
import json
import os
import random
import re
import string
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from flask import Flask, render_template_string, request, jsonify, redirect, url_for

# --------------------------------------------------------------------------
# 0. Auto-Install Dependencies
# --------------------------------------------------------------------------

def install_package(pkg: str):
    print(f"[*] Installing missing package: {pkg} ...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--upgrade", pkg])


def ensure_dependencies():
    for pkg, mod in [("flask", "flask"), ("requests", "requests"), ("playwright", "playwright"), ("beautifulsoup4", "bs4")]:
        try:
            __import__(mod)
        except ImportError:
            install_package(pkg)

    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser_path = p.chromium.executable_path
            if not os.path.exists(browser_path):
                print("[*] Installing Playwright Chromium browser ...")
                subprocess.check_call([sys.executable, "-m", "playwright", "install", "chromium"])
                if sys.platform.startswith("linux"):
                    print("[*] Installing Playwright system dependencies ...")
                    try:
                        subprocess.check_call(["sudo", sys.executable, "-m", "playwright", "install-deps", "chromium"])
                    except Exception:
                        subprocess.check_call([sys.executable, "-m", "playwright", "install-deps", "chromium"])
    except Exception as e:
        print(f"[!] Warning during Playwright browser check: {e}")


ensure_dependencies()

try:
    import requests
except ImportError:
    requests = None

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

from playwright.sync_api import sync_playwright

SIGNUP_URL = (
    "https://accounts.google.com/signup/v2/createaccount"
    "?flowName=GlifWebSignIn&flowEntry=SignUp"
)
AI_STUDIO_URL = "https://aistudio.google.com/"
GMAIL_INBOX_URL = "https://mail.google.com/mail/u/0/#inbox"
GMAIL_LOGIN_URL = "https://accounts.google.com/signin"

FIRST_NAMES = [
    "james", "michael", "david", "daniel", "chris", "kevin", "brian", "jason",
    "ryan", "tyler", "noah", "ethan", "logan", "lucas", "mason", "carter",
    "emily", "sarah", "ashley", "jessica", "lauren", "megan", "hannah", "olivia",
    "emma", "sophia", "grace", "chloe", "natalie", "brooke", "morgan", "kayla",
]
LAST_NAMES = [
    "smith", "johnson", "williams", "brown", "jones", "miller", "davis", "wilson",
    "moore", "taylor", "anderson", "thomas", "jackson", "white", "harris", "martin",
    "thompson", "garcia", "martinez", "robinson", "clark", "lewis", "walker", "young",
    "allen", "king", "wright", "scott", "green", "baker", "adams", "nelson",
]

ACCOUNTS_FILE = "accounts.txt"
REGISTERED_FILE = "registered.json"

# Global lock for browser operations (single Playwright instance)
BROWSER_LOCK = threading.Lock()


# --------------------------------------------------------------------------
# 1. Username / email generation
# --------------------------------------------------------------------------

def gen_username(first: str, last: str) -> str:
    patterns = [
        f"{first}.{last}",
        f"{first}{last}",
        f"{first}.{last}{random.randint(10, 999)}",
        f"{first}{last}{random.randint(10, 9999)}",
        f"{first}_{last}{random.randint(1, 99)}",
        f"{first}{last[0]}{random.randint(100, 9999)}",
        f"{first}.{last}{random.randint(1960, 2005)}",
        f"{last}.{first}{random.randint(10, 99)}",
    ]
    base = random.choice(patterns).lower()
    base = re.sub(r"[^a-z0-9._]", "", base)
    while len(base) < 6:
        base += random.choice(string.digits)
    return base[:30]


def gen_candidate() -> dict:
    first = random.choice(FIRST_NAMES)
    last = random.choice(LAST_NAMES)
    username = gen_username(first, last)
    password = (
        random.choice(string.ascii_uppercase)
        + "".join(random.choices(string.ascii_letters + string.digits, k=10))
        + random.choice("@#$%&!")
        + str(random.randint(10, 99))
    )
    return {
        "email": f"{username}@gmail.com",
        "username": username,
        "password": password,
        "first": first.capitalize(),
        "last": last.capitalize(),
    }


# --------------------------------------------------------------------------
# 2. SMS activation providers
# --------------------------------------------------------------------------

class SmsProvider:
    def get_number(self) -> tuple:
        raise NotImplementedError

    def get_code(self, activation_id, timeout: int = 300) -> str:
        raise NotImplementedError

    def finish(self, activation_id):
        pass

    def cancel(self, activation_id):
        pass


class FiveSimProvider(SmsProvider):
    BASE = "https://5sim.net/v1"

    def __init__(self, api_key: str, country: str = "usa", operator: str = "any"):
        if requests is None:
            raise RuntimeError("requests library is missing")
        self.headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        self.country = country
        self.operator = operator

    def get_number(self) -> tuple:
        url = f"{self.BASE}/user/buy/activation/{self.country}/{self.operator}/google"
        r = requests.get(url, headers=self.headers, timeout=30)
        r.raise_for_status()
        data = r.json()
        number = str(data.get("phone", "")).lstrip("+")
        if not number:
            raise RuntimeError(f"no number in response: {data}")
        return number, str(data["id"])

    def get_code(self, activation_id, timeout: int = 300) -> str:
        deadline = time.time() + timeout
        while time.time() < deadline:
            r = requests.get(f"{self.BASE}/user/check/{activation_id}", headers=self.headers, timeout=30)
            if r.ok:
                data = r.json()
                sms = data.get("sms") or []
                if sms:
                    code = re.search(r"\d{4,8}", str(sms[0].get("text", "")))
                    if code:
                        return code.group(0)
            time.sleep(6)
        raise TimeoutError("no SMS code received")

    def finish(self, activation_id):
        try:
            requests.get(f"{self.BASE}/user/finish/{activation_id}", headers=self.headers, timeout=20)
        except Exception:
            pass

    def cancel(self, activation_id):
        try:
            requests.get(f"{self.BASE}/user/cancel/{activation_id}", headers=self.headers, timeout=20)
        except Exception:
            pass


def build_sms_provider(name: str, key: str):
    if not name or not key:
        return None
    if name.lower() == "5sim":
        return FiveSimProvider(key)
    raise ValueError(f"unsupported sms provider: {name} (supported: 5sim)")


# --------------------------------------------------------------------------
# 3. Playwright helpers
# --------------------------------------------------------------------------

def _debug_page(page, label="debug"):
    try:
        os.makedirs("screens", exist_ok=True)
        shot = f"screens/{label}_{int(time.time())}.png"
        page.screenshot(path=shot)
        txt = page.locator("body").inner_text()[:400].replace("\n", " ")
        return f"url={page.url} | body={txt} | shot={shot}"
    except Exception as e:
        return f"debug_failed: {e}"


def _first_visible(page, selectors, timeout=12000):
    deadline = time.time() + timeout / 1000.0
    while time.time() < deadline:
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_visible():
                    return loc
            except Exception:
                continue
        page.wait_for_timeout(350)
    return None


def _safe_fill(page, selectors, value, timeout=8000) -> bool:
    box = _first_visible(page, selectors, timeout=timeout)
    if box is None:
        return False
    try:
        box.click()
        box.fill(str(value))
        return True
    except Exception:
        try:
            box.fill(str(value))
            return True
        except Exception:
            return False


def _click_next(page):
    btn = _first_visible(page, [
        "#accountDetailsNext button",
        "button:has-text('Next')",
        "#next",
        "div[role='button']:has-text('Next')",
        "button[jsname='V67aGc']",
        "button:has-text('التالي')",
    ], timeout=10000)
    if btn:
        try:
            btn.click()
            page.wait_for_timeout(2500)
            return True
        except Exception:
            return False
    return False


def _handle_birthday_gender(page) -> bool:
    day_box = _first_visible(page, [
        "#day", "input[aria-label*='Day']", "input[name='day']", "input[type='text'][maxlength='2']",
    ], timeout=5000)
    if not day_box:
        return False

    try:
        month = _first_visible(page, ["#month", "select[aria-label*='Month']"], timeout=3000)
        if month:
            try:
                month.select_option(index=random.randint(1, 12))
            except Exception:
                month.click()
                page.wait_for_timeout(400)
                page.locator("li[data-value='4']").first.click()
    except Exception:
        pass

    try:
        day_box.fill(str(random.randint(1, 28)))
    except Exception:
        pass

    year_box = _first_visible(page, ["#year", "input[aria-label*='Year']"], timeout=3000)
    if year_box:
        try:
            year_box.fill(str(random.randint(1988, 2000)))
        except Exception:
            pass

    gender = _first_visible(page, ["select#gender", "select[aria-label*='Gender']", "#gender"], timeout=3000)
    if gender:
        try:
            gender.select_option(index=random.randint(1, 2))
        except Exception:
            pass

    _click_next(page)
    page.wait_for_timeout(3000)
    return True


def _handle_username(page, cand: dict) -> bool:
    username_box = _first_visible(page, [
        "input[name='Username']", "#username", "input[aria-label*='Username']", "input[aria-label*='username']",
    ], timeout=5000)
    if not username_box:
        return False
    try:
        username_box.click()
        username_box.fill(cand["username"])
    except Exception:
        return False
    _click_next(page)
    page.wait_for_timeout(3000)
    return True


def _handle_password(page, cand: dict) -> bool:
    pw_box = _first_visible(page, [
        "input[name='Passwd']", "#passwd", "input[aria-label*='Password']", "input[type='password']",
    ], timeout=5000)
    if not pw_box:
        return False
    try:
        pw_box.click()
        pw_box.fill(cand["password"])
    except Exception:
        return False

    confirm = _first_visible(page, [
        "input[name='ConfirmPasswd']", "#confirm-passwd", "input[aria-label*='Confirm']",
    ], timeout=2500)
    if confirm:
        try:
            confirm.click()
            confirm.fill(cand["password"])
        except Exception:
            pass

    _click_next(page)
    page.wait_for_timeout(3000)
    return True


def register_account(pw, cand: dict, sms: SmsProvider,
                     headless: bool = True, screenshot_dir: str = "screens",
                     keep_context: bool = False):
    result = {"email": cand["email"], "password": cand["password"], "status": "unknown"}

    launch_args = ["--disable-blink-features=AutomationControlled"]
    browser = pw.chromium.launch(headless=headless, args=launch_args)
    ctx_kwargs = {
        "locale": "en-US",
        "timezone_id": "America/New_York",
        "viewport": {"width": 1280, "height": 900},
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
    }
    context = browser.new_context(**ctx_kwargs)
    page = context.new_page()
    activation_id = None

    try:
        page.goto(SIGNUP_URL, timeout=60000, wait_until="domcontentloaded")
        page.wait_for_timeout(3000)

        first_box = _first_visible(page, [
            "input[name='firstName']", "#firstName", "input[aria-label*='First name']",
        ], timeout=15000)
        if not first_box:
            result["status"] = f"blocked_before_form | {_debug_page(page, 'blocked')}"
            return result, None

        first_box.fill(cand["first"])

        if not _safe_fill(page, [
            "input[name='lastName']", "#lastName", "input[aria-label*='Last name']",
        ], cand["last"], timeout=5000):
            result["status"] = f"last_name_not_found | {_debug_page(page, 'no_last')}"
            return result, None

        _click_next(page)
        page.wait_for_timeout(3500)

        phone_done = False
        loop_guard = 0

        while loop_guard < 10:
            loop_guard += 1
            body = page.locator("body").inner_text().lower()

            if "username is taken" in body or "already taken" in body:
                result["status"] = "username_taken"
                return result, None

            if _handle_birthday_gender(page):
                continue

            if _handle_username(page, cand):
                continue

            if _handle_password(page, cand):
                continue

            phone_box = _first_visible(page, [
                "input[type='tel']", "#phoneNumberId", "input[aria-label*='Phone']",
            ], timeout=4000)

            if phone_box and not phone_done:
                if sms is None:
                    result["status"] = "needs_sms_key"
                    return result, None

                number, activation_id = sms.get_number()
                try:
                    phone_box.click()
                    phone_box.fill(number)
                except Exception as e:
                    sms.cancel(activation_id)
                    activation_id = None
                    result["status"] = f"error_fill_phone: {type(e).__name__}"
                    return result, None

                _click_next(page)
                page.wait_for_timeout(3000)

                body = page.locator("body").inner_text().lower()
                if "cannot be used" in body or "not valid" in body:
                    sms.cancel(activation_id)
                    activation_id = None
                    result["status"] = "phone_rejected"
                    return result, None

                code_box = _first_visible(page, [
                    "input[name='code']", "#code", "input[type='tel']", "input[aria-label*='code']",
                ], timeout=12000)
                if not code_box:
                    result["status"] = f"no_code_field | {_debug_page(page, 'no_code')}"
                    return result, None

                code = sms.get_code(activation_id)
                code_box.click()
                code_box.fill(code)
                _click_next(page)
                page.wait_for_timeout(4000)

                sms.finish(activation_id)
                activation_id = None
                phone_done = True
                continue

            if phone_done or not _first_visible(page, ["input[type='password']", "input[type='text']", "input[type='tel']"], timeout=3000):
                break

        body = page.locator("body").inner_text().lower()
        if any(k in body for k in ("couldn't verify", "try again", "this phone number")):
            result["status"] = "verification_failed"
            return result, None

        result["status"] = "registered"
        _verify_ai_studio(page, result, screenshot_dir)

        if keep_context:
            return result, (browser, context, page)
        else:
            try:
                context.close()
                browser.close()
            except Exception:
                pass
            return result, None

    except Exception as e:
        result["status"] = f"error: {type(e).__name__}: {str(e)[:120]}"
        if activation_id and sms:
            sms.cancel(activation_id)
        try:
            context.close()
            browser.close()
        except Exception:
            pass
        return result, None


def _verify_ai_studio(page, result: dict, screenshot_dir: str):
    try:
        os.makedirs(screenshot_dir, exist_ok=True)
        page.goto(AI_STUDIO_URL, timeout=60000, wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        url = page.url
        title = page.title()
        html = page.content()[:5000].lower()
        ok = ("aistudio.google.com" in url and
              ("sign in" not in html[:2000] or "google ai studio" in title.lower()))
        if "accounts.google.com" in url:
            ok = False
        result["ai_studio_ok"] = bool(ok)
        shot = os.path.join(screenshot_dir, result["email"].split("@")[0] + ".png")
        page.screenshot(path=shot)
        result["screenshot"] = shot
    except Exception as e:
        result["ai_studio_ok"] = None
        result["ai_studio_error"] = str(e)[:120]


# --------------------------------------------------------------------------
# 4. Inbox fetch + open message
# --------------------------------------------------------------------------

def _clean_text(html: str) -> str:
    if BeautifulSoup:
        soup = BeautifulSoup(html, "html.parser")
        return re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    return re.sub(r"<[^>]+>", " ", html)


def fetch_inbox(page, max_items=30):
    page.goto(GMAIL_INBOX_URL, timeout=60000, wait_until="domcontentloaded")
    page.wait_for_timeout(6000)
    if "accounts.google.com" in page.url:
        return None, "Not logged in or verification required."
    rows = page.locator("tr.zA")
    try:
        rows.first.wait_for(timeout=15000)
    except Exception:
        return None, "Inbox rows did not load."
    count = rows.count()
    messages = []
    for i in range(min(count, max_items)):
        row = rows.nth(i)
        try:
            sender = row.locator(".yW span").first.inner_text(timeout=2000).strip()
        except Exception:
            sender = "?"
        try:
            subject = row.locator(".bog").first.inner_text(timeout=2000).strip()
        except Exception:
            subject = "(no subject)"
        try:
            snippet = row.locator(".y2").first.inner_text(timeout=2000).strip()
        except Exception:
            snippet = ""
        unread = row.get_attribute("class") or ""
        messages.append({
            "index": i + 1,
            "unread": "zE" in unread,
            "sender": sender,
            "subject": subject,
            "snippet": snippet,
        })
    return messages, None


def open_message_by_index(page, idx: int):
    rows = page.locator("tr.zA")
    count = rows.count()
    if idx < 1 or idx > count:
        return None, f"Invalid index {idx}. Valid: 1..{count}"
    row = rows.nth(idx - 1)
    try:
        row.click()
    except Exception as e:
        return None, f"Failed to click row: {e}"
    page.wait_for_timeout(3500)
    try:
        subj = page.locator("h2.hP").first.inner_text(timeout=5000).strip()
    except Exception:
        subj = "(unknown subject)"
    try:
        sender = page.locator("span.gD").first.inner_text(timeout=5000).strip()
    except Exception:
        sender = "(unknown sender)"
    try:
        body_html = page.locator("div.a3s").first.inner_html(timeout=5000)
        body_txt = _clean_text(body_html)
    except Exception:
        body_txt = "(no body)"
    page.go_back()
    page.wait_for_timeout(2500)
    return {"sender": sender, "subject": subj, "body": body_txt}, None


# --------------------------------------------------------------------------
# 5. Account file helpers
# --------------------------------------------------------------------------

def auto_cleanup_old_accounts():
    removed = []
    for fn in [ACCOUNTS_FILE, REGISTERED_FILE]:
        if os.path.exists(fn):
            try:
                os.remove(fn)
                removed.append(fn)
            except Exception:
                pass
    return removed


def load_accounts():
    accounts = []
    if os.path.exists(ACCOUNTS_FILE):
        with open(ACCOUNTS_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.count(":") < 2:
                    continue
                parts = line.split(":", 2)
                accounts.append({"email": parts[0], "password": parts[1], "status": parts[2]})
    return accounts


# --------------------------------------------------------------------------
# 6. Flask App
# --------------------------------------------------------------------------

app = Flask(__name__)

# Cache of logged-in browser contexts per email
SESSION_CONTEXTS = {}


INDEX_HTML = """
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Gmail Manager & Inbox Viewer</title>
<link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
<style>
body { background: #f5f7fa; }
.table-wrapper { max-height: 300px; overflow-y: auto; }
.msg-table-wrapper { max-height: 400px; overflow-y: auto; }
.card { border-radius: 12px; box-shadow: 0 4px 12px rgba(0,0,0,.06); }
pre.body-box { white-space: pre-wrap; max-height: 400px; overflow-y: auto; background: #fafafa; padding: 12px; border-radius: 8px; }
</style>
</head>
<body class="container py-4">
  <h2 class="mb-4">Gmail Account Manager & Inbox Viewer</h2>

  <div class="card p-3 mb-4">
    <div class="d-flex justify-content-between align-items-center mb-2">
      <h5 class="mb-0">Saved Accounts</h5>
      <div>
        <button class="btn btn-primary btn-sm" onclick="registerNew()">Register New Account</button>
        <button class="btn btn-secondary btn-sm" onclick="location.reload()">Refresh</button>
      </div>
    </div>
    <div class="table-wrapper">
      <table class="table table-hover table-sm align-middle" id="accountsTable">
        <thead><tr><th>Email</th><th>Password</th><th>Status</th><th>Actions</th></tr></thead>
        <tbody></tbody>
      </table>
    </div>
  </div>

  <div class="row g-4">
    <div class="col-md-6">
      <div class="card p-3">
        <h5>Inbox Messages</h5>
        <div id="inboxError" class="text-danger small"></div>
        <div class="msg-table-wrapper">
          <table class="table table-hover table-sm" id="inboxTable">
            <thead><tr><th>#</th><th>Sender</th><th>Subject</th><th>Snippet</th></tr></thead>
            <tbody></tbody>
          </table>
        </div>
      </div>
    </div>
    <div class="col-md-6">
      <div class="card p-3">
        <h5>Message Content</h5>
        <div id="msgMeta" class="small text-muted mb-2"></div>
        <pre id="msgBody" class="body-box">Select a message to read.</pre>
      </div>
    </div>
  </div>

<script>
let currentEmail = null;

async function loadAccounts() {
  const res = await fetch('/api/accounts');
  const data = await res.json();
  const tbody = document.querySelector('#accountsTable tbody');
  tbody.innerHTML = '';
  data.accounts.forEach((a, i) => {
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td>${a.email}</td>
      <td>${a.password}</td>
      <td>${a.status}</td>
      <td>
        <button class="btn btn-success btn-sm me-1" onclick="openInbox('${a.email}')">Open Inbox</button>
        <button class="btn btn-danger btn-sm" onclick="deleteAccount('${a.email}')">Delete</button>
      </td>`;
    tbody.appendChild(tr);
  });
}

async function deleteAccount(email) {
  if (!confirm(`Delete ${email}?`)) return;
  await fetch('/api/delete_account', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({email})
  });
  loadAccounts();
}

async function openInbox(email) {
  currentEmail = email;
  const tbody = document.querySelector('#inboxTable tbody');
  tbody.innerHTML = '<tr><td colspan="4">Loading...</td></tr>';
  const res = await fetch('/api/inbox', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({email})
  });
  const data = await res.json();
  if (data.error) {
    document.getElementById('inboxError').innerText = data.error;
    tbody.innerHTML = '';
    return;
  }
  document.getElementById('inboxError').innerText = '';
  tbody.innerHTML = '';
  data.messages.forEach(m => {
    const tr = document.createElement('tr');
    tr.style.cursor = 'pointer';
    tr.innerHTML = `<td>${m.index}</td><td>${m.unread ? '*' : ''}${m.sender}</td><td>${m.subject}</td><td>${m.snippet}</td>`;
    tr.onclick = () => openMessage(email, m.index);
    tbody.appendChild(tr);
  });
}

async function openMessage(email, idx) {
  document.getElementById('msgBody').innerText = 'Loading...';
  document.getElementById('msgMeta').innerText = '';
  const res = await fetch('/api/message', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({email, index: idx})
  });
  const data = await res.json();
  if (data.error) {
    document.getElementById('msgBody').innerText = data.error;
    return;
  }
  document.getElementById('msgMeta').innerText = `From: ${data.sender} | Subject: ${data.subject}`;
  document.getElementById('msgBody').innerText = data.body;
}

async function registerNew() {
  if (!confirm('Start registering a new Gmail account? This will open a headless browser and may take 1-2 minutes.')) return;
  const res = await fetch('/api/register', {method: 'POST'});
  const data = await res.json();
  alert(data.message || 'Done');
  loadAccounts();
  if (data.email) {
    openInbox(data.email);
  }
}

loadAccounts();
</script>
</body>
</html>
"""


@app.route("/")
def index():
    return render_template_string(INDEX_HTML)


@app.route("/api/accounts", methods=["GET"])
def api_accounts():
    return jsonify({"accounts": load_accounts()})


@app.route("/api/delete_account", methods=["POST"])
def api_delete_account():
    email = request.json.get("email")
    accounts = [a for a in load_accounts() if a["email"] != email]
    with open(ACCOUNTS_FILE, "w", encoding="utf-8") as f:
        for a in accounts:
            f.write(f"{a['email']}:{a['password']}:{a['status']}\n")
    # Close any cached context for this email
    sess = SESSION_CONTEXTS.pop(email, None)
    if sess:
        try:
            sess["context"].close()
            sess["browser"].close()
        except Exception:
            pass
    return jsonify({"ok": True})


@app.route("/api/register", methods=["POST"])
def api_register():
    with BROWSER_LOCK:
        sms = build_sms_provider(APP_ARGS.sms_provider, APP_ARGS.sms_key)
        cand = gen_candidate()
        with sync_playwright() as pw:
            res, kept = register_account(
                pw, cand, sms,
                headless=not APP_ARGS.headful,
                screenshot_dir=APP_ARGS.screens,
                keep_context=False,
            )
        with open(ACCOUNTS_FILE, "a", encoding="utf-8") as f:
            f.write(f"{res['email']}:{res['password']}:{res['status']}\n")
        return jsonify({
            "email": res["email"],
            "status": res["status"],
            "message": f"Registered {res['email']} -> {res['status']}"
        })


@app.route("/api/inbox", methods=["POST"])
def api_inbox():
    email = request.json.get("email")
    acc = next((a for a in load_accounts() if a["email"] == email), None)
    if not acc:
        return jsonify({"error": "Account not found"})

    # Ensure logged in session
    sess = SESSION_CONTEXTS.get(email)
    if not sess:
        with BROWSER_LOCK:
            pw = sync_playwright().start()
            browser = pw.chromium.launch(headless=not APP_ARGS.headful,
                                         args=["--disable-blink-features=AutomationControlled"])
            context = browser.new_context(
                locale="en-US",
                timezone_id="America/New_York",
                viewport={"width": 1280, "height": 900},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
            )
            page = context.new_page()
            page.goto(GMAIL_LOGIN_URL, timeout=60000, wait_until="domcontentloaded")
            page.wait_for_timeout(2500)
            if not _safe_fill(page, ["input[type='email']", "#identifierId"], acc["email"], timeout=15000):
                browser.close()
                return jsonify({"error": "Email field not found"})
            _click_next(page)
            page.wait_for_timeout(3000)
            if not _safe_fill(page, ["input[type='password']", "input[name='Passwd']"], acc["password"], timeout=15000):
                browser.close()
                return jsonify({"error": "Password field not found"})
            _click_next(page)
            page.wait_for_timeout(6000)
            SESSION_CONTEXTS[email] = {"pw": pw, "browser": browser, "context": context, "page": page}
            sess = SESSION_CONTEXTS[email]

    with BROWSER_LOCK:
        msgs, err = fetch_inbox(sess["page"])
        if err:
            return jsonify({"error": err})
        return jsonify({"messages": msgs})


@app.route("/api/message", methods=["POST"])
def api_message():
    email = request.json.get("email")
    idx = request.json.get("index")
    sess = SESSION_CONTEXTS.get(email)
    if not sess:
        return jsonify({"error": "No active session. Open Inbox first."})
    with BROWSER_LOCK:
        res, err = open_message_by_index(sess["page"], idx)
        if err:
            return jsonify({"error": err})
        return jsonify(res)


# --------------------------------------------------------------------------
# 7. Main
# --------------------------------------------------------------------------

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Gmail Web Manager (Flask, NO proxy)")
    ap.add_argument("--host", default="0.0.0.0", help="Bind host")
    ap.add_argument("--port", type=int, default=8080, help="Bind port")
    ap.add_argument("--sms-provider", default="5sim", help="sms provider (5sim)")
    ap.add_argument("--sms-key", default=os.getenv("GMGEN_SMS_KEY", ""), help="SMS activation API key")
    ap.add_argument("--headful", action="store_true", help="show the browser window")
    ap.add_argument("--screens", default="screens")
    ap.add_argument("--no-cleanup", action="store_true", help="Do NOT auto-delete old accounts at startup")
    global APP_ARGS
    APP_ARGS = ap.parse_args()

    if not APP_ARGS.no_cleanup:
        removed = auto_cleanup_old_accounts()
        if removed:
            print(f"[*] Auto-cleaned old files: {', '.join(removed)}")

    print(f"[*] Starting Flask server on http://{APP_ARGS.host}:{APP_ARGS.port}")
    app.run(host=APP_ARGS.host, port=APP_ARGS.port, threaded=True)