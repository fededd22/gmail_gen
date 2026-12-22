#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gmail Account Generator + Auto Registration (Dynamic Flow + Hardcoded Oxylabs Proxy)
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


# --------------------------------------------------------------------------
# 0.5 Hardcoded Proxy Configuration (Oxylabs Residential US)
# --------------------------------------------------------------------------

OXYLABS_USERNAME = "resi_ccbf35f0"
OXYLABS_PASSWORD = "YGl7Yx~_Fp_5"
OXYLABS_COUNTRY = "us"
OXYLABS_ENTRY = (
    f"http://customer-{OXYLABS_USERNAME}-cc-{OXYLABS_COUNTRY}:"
    f"{OXYLABS_PASSWORD}@pr.oxylabs.io:7777"
)

# Default proxy dict used by Playwright
DEFAULT_PROXY_DICT = {
    "server": "http://pr.oxylabs.io:7777",
    "username": f"customer-{OXYLABS_USERNAME}-cc-{OXYLABS_COUNTRY}",
    "password": OXYLABS_PASSWORD,
}


def test_proxy():
    """Verify the hardcoded proxy works and print IP location."""
    print("[*] Testing Oxylabs proxy connection ...")
    try:
        proxies = {"http": OXYLABS_ENTRY, "https": OXYLABS_ENTRY}
        r = requests.get("https://ip.oxylabs.io/location", proxies=proxies, timeout=30)
        print(f"[+] Proxy OK -> {r.text.strip()}")
    except Exception as e:
        print(f"[!] Proxy test failed: {e}")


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
# 3. Playwright helpers (Dynamic Flow)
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
        "#day",
        "input[aria-label*='Day']",
        "input[name='day']",
        "input[type='text'][maxlength='2']",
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

    gender = _first_visible(page, [
        "select#gender",
        "select[aria-label*='Gender']",
        "#gender",
    ], timeout=3000)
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
        "input[name='Username']",
        "#username",
        "input[aria-label*='Username']",
        "input[aria-label*='username']",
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
        "input[name='Passwd']",
        "#passwd",
        "input[aria-label*='Password']",
        "input[type='password']",
    ], timeout=5000)
    if not pw_box:
        return False
    try:
        pw_box.click()
        pw_box.fill(cand["password"])
    except Exception:
        return False

    confirm = _first_visible(page, [
        "input[name='ConfirmPasswd']",
        "#confirm-passwd",
        "input[aria-label*='Confirm']",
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

        # --- Initial Step: First name + Last name ---
        first_box = _first_visible(page, [
            "input[name='firstName']",
            "#firstName",
            "input[aria-label*='First name']",
        ], timeout=15000)
        if not first_box:
            result["status"] = f"blocked_before_form | {_debug_page(page, 'blocked')}"
            return result

        first_box.fill(cand["first"])

        if not _safe_fill(page, [
            "input[name='lastName']",
            "#lastName",
            "input[aria-label*='Last name']",
        ], cand["last"], timeout=5000):
            result["status"] = f"last_name_not_found | {_debug_page(page, 'no_last')}"
            return result

        _click_next(page)
        page.wait_for_timeout(3500)

        # --------------------------------------------------------------
        # Dynamic loop
        # --------------------------------------------------------------
        phone_done = False
        loop_guard = 0

        while loop_guard < 10:
            loop_guard += 1
            body = page.locator("body").inner_text().lower()

            if "username is taken" in body or "already taken" in body:
                result["status"] = "username_taken"
                return result

            if _handle_birthday_gender(page):
                continue

            if _handle_username(page, cand):
                continue

            if _handle_password(page, cand):
                continue

            phone_box = _first_visible(page, [
                "input[type='tel']",
                "#phoneNumberId",
                "input[aria-label*='Phone']",
            ], timeout=4000)

            if phone_box and not phone_done:
                if sms is None:
                    result["status"] = "needs_sms_key"
                    return result

                number, activation_id = sms.get_number()
                try:
                    phone_box.click()
                    phone_box.fill(number)
                except Exception as e:
                    sms.cancel(activation_id)
                    activation_id = None
                    result["status"] = f"error_fill_phone: {type(e).__name__}"
                    return result

                _click_next(page)
                page.wait_for_timeout(3000)

                body = page.locator("body").inner_text().lower()
                if "cannot be used" in body or "not valid" in body:
                    sms.cancel(activation_id)
                    activation_id = None
                    result["status"] = "phone_rejected"
                    return result

                code_box = _first_visible(page, [
                    "input[name='code']",
                    "#code",
                    "input[type='tel']",
                    "input[aria-label*='code']",
                ], timeout=12000)
                if not code_box:
                    result["status"] = f"no_code_field | {_debug_page(page, 'no_code')}"
                    return result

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
            return result

        result["status"] = "registered"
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
    ap.add_argument("--proxy", default="", help="Optional override proxy URL (default: hardcoded Oxylabs)")
    ap.add_argument("--no-proxy", action="store_true", help="Disable proxy completely")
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

    # --- Proxy resolution ---
    if args.no_proxy:
        proxy = None
        print("[*] Proxy disabled by user.")
    elif args.proxy:
        u = re.match(r"^(?:https?://)?(?:([^:@]+):([^@]+)@)?([^:]+):(\d+)$", args.proxy.strip())
        if not u:
            print("bad --proxy format, expected http://user:pass@host:port")
            sys.exit(1)
        proxy = {"server": f"http://{u.group(3)}:{u.group(4)}"}
        if u.group(1):
            proxy["username"] = u.group(1)
            proxy["password"] = u.group(2)
    else:
        # Use hardcoded Oxylabs proxy
        proxy = DEFAULT_PROXY_DICT
        test_proxy()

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