"""Run one Eli Markets bot account through the website, like a person would.

Demo accounts (--mode random) trade, forecast and comment at random. Handsome
Dan (--mode dan) posts his pre-written forecasts and trades only when a
market's price is far from his estimate. Everything goes through the real
pages and forms, CSRF tokens included, so every trade uses the real buy path.

Reads BOT_PASSWORD and ELI_BASE_URL from .env. Example:
    python3 scripts/bot.py --email elimarkets-demo01@yale.edu --market 1 --actions 5
"""

import argparse
import html
import json
import os
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

SCRIPTS = Path(__file__).resolve().parent
TIMEOUT = 90                  # Render can take a minute
MIN_BALANCE = 25              # below this a bot stops trading (in coins)
BOT_EMAIL = re.compile(r"elimarkets-(demo\d{2}|dan)@yale\.edu")


class LoggedOut(Exception):
    """The site sent the bot to the login page: its session expired."""


class LoginFailed(Exception):
    """The login itself didn't work (wrong password, account missing)."""


def hidden_value(page, name):
    """Return the value of the <input> named name, or None. Works whatever the attribute order."""
    for tag in re.findall(r"<input\b[^>]*>", page):
        if re.search(rf'\bname="{re.escape(name)}"', tag):
            match = re.search(r'\bvalue="([^"]*)"', tag)
            return html.unescape(match.group(1)) if match else None
    return None


def notices(page):
    """Return the flash messages shown on a page."""
    found = re.findall(r'<div class="notice[^"]*" role="status">(.*?)</div>', page, re.S)
    return [html.unescape(text.strip()) for text in found]


def balance(page):
    """Return the coin balance in the header, or None if it isn't there."""
    match = re.search(r'class="balance">\s*([\d,.]+) coins', page)
    return float(match.group(1).replace(",", "")) if match else None


def checked(response):
    """Fail loudly on server errors, and notice when the session has expired."""
    response.raise_for_status()
    if response.url.rstrip("/").endswith("/login"):
        raise LoggedOut()
    return response.text


def login(s, email, password):
    """Log in through the login form; raise LoginFailed if it doesn't work."""
    base = s.base
    page = s.get(f"{base}/login", timeout=TIMEOUT).text
    r = s.post(f"{base}/login", timeout=TIMEOUT, data={
        "csrf_token": hidden_value(page, "csrf_token"),
        "email": email,
        "password": password,
    })
    r.raise_for_status()
    if "You are now logged in." not in r.text:
        raise LoginFailed(f"login as {email} failed: {notices(r.text) or 'no message'}")


def open_market_ids(s):
    """Return the ids of the open questions listed on the home page."""
    base = s.base
    page = checked(s.get(f"{base}/", timeout=TIMEOUT))
    ids = re.findall(r'href="/markets/(\d+)"', page)
    return list(dict.fromkeys(int(i) for i in ids))      


def read_market(s, market_id):
    """Return a question's text, odds (0 to 1), CSRF token, whether it's open, and the balance."""
    base = s.base
    page = checked(s.get(f"{base}/markets/{market_id}", timeout=TIMEOUT))
    title = re.search(r"<h1>(.*?)</h1>", page, re.S)
    odds = re.search(r'<p class="price">Yes: ([\d.]+)%', page)
    return {
        "question": html.unescape(title.group(1).strip()) if title else "",
        "odds": float(odds.group(1)) / 100 if odds else None,
        "csrf": hidden_value(page, "csrf_token"),
        "open": '/preview"' in page,
        "balance": balance(page),
    }


def buy(s, market_id, side, shares, csrf):
    """Preview, then confirm, a purchase. Return the flash messages."""
    base = s.base
    preview = checked(s.post(f"{base}/markets/{market_id}/preview", timeout=TIMEOUT,
                             data={"csrf_token": csrf, "side": side, "shares": shares}))
    if hidden_value(preview, "charge") is None:          # sent back to the question page
        return notices(preview) or ["preview failed"]
    page = checked(s.post(f"{base}/markets/{market_id}/trade", timeout=TIMEOUT, data={
        name: hidden_value(preview, name) for name in ("csrf_token", "side", "shares", "charge")
    }))
    return notices(page)


def post_forecast(s, market_id, percent, reason, csrf):
    """Post a forecast. Return the flash messages."""
    base = s.base
    page = checked(s.post(f"{base}/markets/{market_id}/forecast", timeout=TIMEOUT,
                          data={"csrf_token": csrf, "probability": percent, "justification": reason}))
    return notices(page)


def post_comment(s, market_id, body, csrf):
    """Post a comment. Return the flash messages, or whether the comment now shows."""
    base = s.base
    page = checked(s.post(f"{base}/markets/{market_id}/comments", timeout=TIMEOUT,
                          data={"csrf_token": csrf, "body": body}))
    return notices(page) or (["comment posted"] if body in html.unescape(page) else ["comment not shown"])


def random_action(s, market_ids, comments, log):
    """One demo-bot turn: trade 70%, forecast 20%, comment 10%."""
    market_id = random.choice(market_ids)
    m = read_market(s, market_id)
    if not m["open"]:
        log(f"skip market={market_id} -> closed")
        return
    roll = random.random()
    if roll < 0.7:
        if m["balance"] is not None and m["balance"] < MIN_BALANCE:
            log(f"skip trade market={market_id} -> balance {m['balance']:.2f}")
            return
        side, shares = random.choice(("yes", "no")), random.randint(1, 15)
        log(f"buy market={market_id} {side} x{shares} -> {'; '.join(buy(s, market_id, side, shares, m['csrf']))}")
    elif roll < 0.9:
        percent = min(99, max(1, round(random.gauss(m["odds"] * 100, 12))))
        log(f"forecast market={market_id} {percent}% -> {'; '.join(post_forecast(s, market_id, percent, '', m['csrf']))}")
    else:
        body = random.choice(comments)
        log(f"comment market={market_id} -> {'; '.join(post_comment(s, market_id, body, m['csrf']))}")


def dan_pass(s, market_ids, estimates, forecasted, log):
    """One pass over every open question: forecast once per run, trade on gaps over 5 points."""
    for market_id in market_ids:
        m = read_market(s, market_id)
        estimate = estimates.get(m["question"])
        if not m["open"] or estimate is None:
            continue
        if market_id not in forecasted:
            result = post_forecast(s, market_id, estimate["probability"], estimate["reason"], m["csrf"])
            forecasted.add(market_id)
            log(f"forecast market={market_id} {estimate['probability']}% -> {'; '.join(result)}")
            m = read_market(s, market_id)          # fresh page after the redirect
        gap = estimate["probability"] - m["odds"] * 100
        if abs(gap) <= 5:
            continue
        if m["balance"] is not None and m["balance"] < MIN_BALANCE:
            log(f"skip trade market={market_id} -> balance {m['balance']:.2f}")
            continue
        side, shares = ("yes" if gap > 0 else "no"), min(10, round(abs(gap)))
        log(f"buy market={market_id} {side} x{shares} (gap {gap:+.1f}) -> {'; '.join(buy(s, market_id, side, shares, m['csrf']))}")


def load_json(name):
    """Load a JSON file from the scripts folder."""
    with open(SCRIPTS / name, encoding="utf-8") as f:
        return json.load(f)


def parse_args():
    """Read and check the command line, refusing any account that isn't a bot."""
    parser = argparse.ArgumentParser(description="Run one Eli Markets bot account.")
    parser.add_argument("--email", required=True, help="bot account to run as")
    parser.add_argument("--mode", choices=("random", "dan"), default="random")
    parser.add_argument("--actions", type=int, default=0, help="stop after this many actions (0 = until Ctrl-C)")
    parser.add_argument("--market", type=int, help="only act on this question id")
    parser.add_argument("--min-wait", type=float, help="seconds (default 5, or 300 for dan)")
    parser.add_argument("--max-wait", type=float, help="seconds (default 30, or 900 for dan)")
    args = parser.parse_args()

    args.email = args.email.strip().lower()
    if not BOT_EMAIL.fullmatch(args.email):
        sys.exit(f"Refusing to run: {args.email} is not a bot account (elimarkets-demoNN or elimarkets-dan).")
    if args.mode == "dan" and args.email != "elimarkets-dan@yale.edu":
        sys.exit("--mode dan only runs as elimarkets-dan@yale.edu.")
    dan = args.mode == "dan"
    if args.min_wait is None:
        args.min_wait = 300 if dan else 5
    if args.max_wait is None:
        args.max_wait = 900 if dan else 30
    return args


def run(s, args, password, log):
    """Act, pause, repeat, until --actions is reached or Ctrl-C. Return how many actions ran."""
    if args.mode == "dan":
        estimates = {e["question"]: e for e in load_json("dan_estimates.json")}
        forecasted = set()
    else:
        comments = load_json("demo_comments.json")

    done = 0
    try:
        while args.actions == 0 or done < args.actions:
            try:
                market_ids = [args.market] if args.market else open_market_ids(s)
                if not market_ids:
                    log("no open questions")
                elif args.mode == "dan":
                    dan_pass(s, market_ids, estimates, forecasted, log)
                else:
                    random_action(s, market_ids, comments, log)
            except LoggedOut:
                log("session expired, logging in again")
                try:
                    login(s, args.email, password)
                except Exception as exc:  # pylint: disable=broad-except
                    log(f"error: {type(exc).__name__}: {exc}")
            except Exception as exc:  # pylint: disable=broad-except
                # Any failure is logged and the bot carries on with its next action
                log(f"error: {type(exc).__name__}: {exc}")
            done += 1
            if args.actions == 0 or done < args.actions:
                time.sleep(random.uniform(args.min_wait, args.max_wait))
    except KeyboardInterrupt:
        pass
    return done


def main():
    """Check the arguments, log in, and run the bot."""
    args = parse_args()
    load_dotenv()
    password = os.environ.get("BOT_PASSWORD")
    if not password:
        sys.exit("BOT_PASSWORD is not set. Add it to your .env.")

    name = args.email.split("@")[0].removeprefix("elimarkets-")

    def log(message):
        print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {name} {message}", flush=True)

    s = requests.Session()
    s.base = os.environ.get("ELI_BASE_URL", "http://127.0.0.1:5000").rstrip("/")
    s.headers["User-Agent"] = "EliMarketsBot/1.0"
    try:
        login(s, args.email, password)
    except (LoginFailed, requests.RequestException) as exc:
        sys.exit(f"Could not log in: {exc}")
    log(f"logged in at {s.base}")
    log(f"stopped after {run(s, args, password, log)} actions")


if __name__ == "__main__":
    main()
