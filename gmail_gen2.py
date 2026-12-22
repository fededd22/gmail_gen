#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gmail Account Generator + Auto Registration
-------------------------------------------
Generates fresh Gmail usernames and drives Google's real sign-up flow
(Playwright) to register accounts with US locale / US timezone.
"""

import argparse
import json
import os
import random
import re
import string
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


# --------------------------------------------------------------------------
# 0. Auto-Install Dependencies
# --------------------------------------------------------------------------

def install_package(pkg: str):
    print(f"[*] Installing missing package: {pkg} ...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--upgrade", pkg])


def ensure_dependencies():
    try:
        import requests  # noqa: F401
    except ImportError:
        install_package("requests")

    try:
        import playwright  # noqa: F401
    except ImportError:
        install_package("playwright")

    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser_path = p.chromium.executable_path
            if not os.path.exists(browser_path):
                print("[*] Installing Playwright Chromium browser ...")
                subprocess.check_call(
                    [sys.executable, "-m", "playwright", "install", "chromium"]
                )
                if sys.platform.startswith("linux"):
                    print("[*] Installing Playwright system dependencies ...")
                    try:
                        subprocess.check_call(
                            ["sudo", sys.executable, "-m", "playwright", "install-deps", "chromium"]
                        )
                    except Exception:
                        subprocess.check_call(
                            [sys.executable, "-m", "playwright", "install-deps", "chromium"]
                        )
    except Exception as e:
        print(f"[!] Warning during Playwright browser check: {e}")


ensure_dependencies()

try:
    import requests
except ImportError:
    requests = None


SIGNUP_URL = (
    "https://accounts.google.com/signup/v2/createaccount"
    "?flowName=GlifWebSignIn&flowEntry=SignUp"
)
AI_STUDIO_URL = "https://aistudio.google.com/"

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
            r = requests.get(
                f"{self.BASE}/user/check/{activation_id}",
                headers=self.headers, timeout=30,
            )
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
            requests.get(f"{self.BASE}/user/finish/{activation_id}",
                         headers=self.headers, timeout=20)
        except Exception:
            pass

    def cancel(self, activation_id):
        try:
            requests.get(f"{self.BASE}/user/cancel/{activation_id}",
                         headers=self.headers, timeout=20)
        except Exception:
            pass


def build_sms_provider(name: str, key: str):
    if not name or not key:
        return None
    if name.lower() == "5sim":
        return FiveSimProvider(key)
    raise ValueError(f"unsupported sms provider: {name} (supported: 5sim)")


# --------------------------------------------------------------------------
# 3. Playwright sign-up flow (Robust Selectors)
# --------------------------------------------------------------------------

def _first_visible(page, selectors, timeout=15000):
    """Try several selectors, return the first one that appears and is visible."""
    deadline = time.time() + timeout / 1000.0
    while time.time() < deadline:
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_visible():
                    return loc
            except Exception:
                continue
        page.wait_for_timeout(400)
    return None


def _safe_fill(page, selectors, value, timeout=10000) -> bool:
    """Safely find an input field and fill it. Returns True on success."""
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
        "button:has-text('التالي')",
        "#next",
        "div[role='button']:has-text('Next')",
        "button[jsname='V67aGc']",
    ], timeout=15000)
    if btn:
        try:
            btn.click()
            page.wait_for_timeout(3000)
            return True
        except Exception:
            return False
    return False


def register_account(pw, cand: dict, proxy: dict, sms: SmsProvider,
                     headless: bool = True, screenshot_dir: str = "screens") -> dict:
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
    if proxy:
        ctx_kwargs["proxy"] = proxy

    context = browser.new_context(**ctx_kwargs)
    page = context.new_page()
    activation_id = None

    try:
        page.goto(SIGNUP_URL, timeout=60000, wait_until="domcontentloaded")
        page.wait_for_timeout(3000)

        # --- Step 1: name ---
        first_box = _first_visible(page, [
            "input[name='firstName']",
            "#firstName",
            "input[aria-label*='First name']",
            "input[type='text']"
        ], timeout=15000)
        if not first_box:
            title = page.title()
            body_snippet = page.locator("body").inner_text()[:300].replace("\n", " ")
            result["status"] = f"blocked_before_form | title={title} | body={body_snippet}"
            return result

        # Fill first name
        try:
            first_box.fill(cand["first"])
        except Exception as e:
            result["status"] = f"error_fill_first: {type(e).__name__}"
            return result

        # Fill last name
        last_box = _first_visible(page, [
            "input[name='lastName']",
            "#lastName",
            "input[aria-label*='Last name']",
            "input[type='text'] >> nth=1"
        ], timeout=10000)
        if not last_box:
            result["status"] = "last_name_not_found"
            return result
        last_box.fill(cand["last"])

        _click_next(page)
        page.wait_for_timeout(4000)  # Wait longer for username field transition

        # --- Step 1.5: username ---
        username_box = _first_visible(page, [
            "input[name='Username']",
            "#username",
            "input[aria-label*='Username']",
            "input[aria-label*='username']",
            "input[type='text']",
            "input[type='email']"
        ], timeout=15000)

        if not username_box:
            body = page.locator("body").inner_text()[:300].replace("\n", " ")
            result["status"] = f"username_field_not_found | url={page.url} | body={body}"
            return result

        try:
            username_box.click()
            username_box.fill(cand["username"])
        except Exception as e:
            result["status"] = f"error_fill_username: {type(e).__name__}"
            return result

        _click_next(page)
        page.wait_for_timeout(3000)

        # --- Step 1.6: password ---
        if not _safe_fill(page, [
            "input[name='Passwd']",
            "#passwd",
            "input[aria-label*='Password']",
            "input[type='password']"
        ], cand["password"], timeout=12000):
            result["status"] = "password_field_not_found"
            return result

        _click_next(page)
        page.wait_for_timeout(3000)

        # Confirm password (if separate field exists)
        _safe_fill(page, [
            "input[name='ConfirmPasswd']",
            "#confirm-passwd",
            "input[aria-label*='Confirm']"
        ], cand["password"], timeout=5000)

        _click_next(page)
        page.wait_for_timeout(3500)

        # --- Check username taken ---
        body = page.locator("body").inner_text().lower()
        if "username is taken" in body or "already taken" in body:
            result["status"] = "username_taken"
            return result

        # --- Step 2: phone verification ---
        phone_box = _first_visible(page, [
            "input[type='tel']",
            "#phoneNumberId",
            "input[aria-label*='Phone']"
        ], timeout=12000)

        if not phone_box:
            result["status"] = "no_phone_step"
            _verify_ai_studio(page, result, screenshot_dir)
            return result

        if sms is None:
            result["status"] = "needs_sms_key"
            return result

        number, activation_id = sms.get_number()
        if not _safe_fill(page, [
            "input[type='tel']",
            "#phoneNumberId",
            "input[aria-label*='Phone']"
        ], number, timeout=5000):
            sms.cancel(activation_id)
            activation_id = None
            result["status"] = "phone_field_not_found"
            return result

        _click_next(page)
        page.wait_for_timeout(3000)

        body = page.locator("body").inner_text()
        if "cannot be used" in body.lower() or "not valid" in body.lower():
            sms.cancel(activation_id)
            activation_id = None
            result["status"] = "phone_rejected"
            return result

        # --- Step 3: SMS code ---
        code_box = _first_visible(page, [
            "input[name='code']",
            "#code",
            "input[type='tel']",
            "input[aria-label*='code']"
        ], timeout=15000)
        if not code_box:
            result["status"] = "no_code_field"
            return result

        code = sms.get_code(activation_id)
        if not _safe_fill(page, [
            "input[name='code']",
            "#code",
            "input[type='tel']"
        ], code, timeout=5000):
            result["status"] = "code_field_not_found"
            return result

        _click_next(page)
        page.wait_for_timeout(4000)

        # --- Step 4: birthday / gender ---
        for _ in range(3):
            birthday = _first_visible(page, ["#day", "input[aria-label*='Day']"], timeout=2500)
            if birthday and birthday.is_visible():
                try:
                    month = _first_visible(page, ["#month"], timeout=2500)
                    if month:
                        month.click()
                        page.wait_for_timeout(500)
                        page.locator("li[data-value='4']").first.click()
                except Exception:
                    pass
                try:
                    birthday.fill(str(random.randint(1, 28)))
                    year_box = _first_visible(page, ["#year"], timeout=2500)
                    if year_box:
                        year_box.fill(str(random.randint(1988, 2000)))
                except Exception:
                    pass
                _click_next(page)
                page.wait_for_timeout(2500)
                continue

            gender = _first_visible(page, ["select#gender", "select[aria-label*='Gender']"], timeout=2500)
            if gender and gender.is_visible():
                try:
                    gender.select_option(index=random.randint(1, 2))
                except Exception:
                    pass
                _click_next(page)
                page.wait_for_timeout(2500)
                continue
            break

        body = page.locator("body").inner_text().lower()
        if any(k in body for k in ("couldn't verify", "try again", "this phone number")):
            result["status"] = "verification_failed"
            return result

        result["status"] = "registered"
        if activation_id:
            sms.finish(activation_id)
            activation_id = None

        _verify_ai_studio(page, result, screenshot_dir)
        return result

    except Exception as e:
        result["status"] = f"error: {type(e).__name__}: {str(e)[:120]}"
        if activation_id and sms:
            sms.cancel(activation_id)
        return result
    finally:
        try:
            context.close()
        except Exception:
            pass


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
# 4. Main
# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="Gmail account generator / auto registrar")
    ap.add_argument("--count", type=int, default=5, help="how many accounts")
    ap.add_argument("--dry-run", action="store_true", help="only print candidate emails")
    ap.add_argument("--proxy", default=os.getenv("GMGEN_PROXY", ""),
                    help="US residential proxy URL, e.g. http://user:pass@host:port")
    ap.add_argument("--sms-provider", default="5sim", help="sms provider (5sim)")
    ap.add_argument("--sms-key", default=os.getenv("GMGEN_SMS_KEY", ""),
                    help="SMS activation API key")
    ap.add_argument("--headful", action="store_true", help="show the browser window")
    ap.add_argument("--out", default="registered.json")
    ap.add_argument("--screens", default="screens")
    args = ap.parse_args()

    candidates = [gen_candidate() for _ in range(args.count)]

    if args.dry_run:
        print("# candidates (dry run, nothing is registered)")
        for c in candidates:
            print(f"{c['email']}    {c['password']}    {c['first']} {c['last']}")
        return

    from playwright.sync_api import sync_playwright

    proxy = None
    if args.proxy:
        u = re.match(r"^(?:https?://)?(?:([^:@]+):([^@]+)@)?([^:]+):(\d+)$", args.proxy.strip())
        if not u:
            print("bad --proxy format, expected http://user:pass@host:port")
            sys.exit(1)
        proxy = {"server": f"http://{u.group(3)}:{u.group(4)}"}
        if u.group(1):
            proxy["username"] = u.group(1)
            proxy["password"] = u.group(2)

    sms = build_sms_provider(args.sms_provider, args.sms_key)

    results = []
    units_file = Path(args.out)
    with sync_playwright() as pw:
        for i, cand in enumerate(candidates, 1):
            print(f"[{i}/{len(candidates)}] registering {cand['email']} ...")
            res = register_account(
                pw, cand, proxy, sms,
                headless=not args.headful, screenshot_dir=args.screens,
            )
            res["time"] = datetime.now(timezone.utc).isoformat()
            results.append(res)
            print(f"    -> {res['status']}  ai_studio_ok={res.get('ai_studio_ok')}")

            with open("accounts.txt", "a", encoding="utf-8") as f:
                f.write(f"{res['email']}:{res['password']}:{res['status']}\n")

            units_file.write_text(
                json.dumps(results, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            time.sleep(random.randint(20, 45))

    ok = sum(1 for r in results if r["status"] == "registered")
    print(f"\nDone. registered {ok}/{len(results)}. See accounts.txt / {args.out}")


if __name__ == "__main__":
    main()