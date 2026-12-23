"""Background alerts: monthly plan ready, dip-buy rule met, or a market-moving macro event within 24 hours.
Delivered as a Windows notification, and to Telegram when a bot token is set in .env."""
import datetime as dt
import logging
import re
import threading
import time
from zoneinfo import ZoneInfo

import requests

from core import store
from core.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID

log = logging.getLogger("pivot.alerts")
BIG = re.compile(r"FOMC|CPI|Nonfarm|Non-Farm|Core PCE|Unemployment Rate|GDP", re.I)
SGT = ZoneInfo("Asia/Singapore")


def notify(title, body):
    try:
        from winotify import Notification
        Notification(app_id="Pivot", title=title, msg=body, duration="long").show()
    except Exception as e:
        log.debug("toast failed: %s", e)
    if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
        try:
            requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
                          json={"chat_id": TELEGRAM_CHAT_ID, "text": f"{title}\n{body}"}, timeout=10)
        except Exception as e:
            log.debug("telegram failed: %s", e)
    history = store.setting("alert_history", [])
    store.set_setting("alert_history", ([{"t": time.time(), "title": title, "body": body}] + history)[:50])


def check(get_snapshot, get_calendar, plan_due=None, dips_due=None):
    sent = set(store.setting("alerts_sent", []))
    if dips_due:
        for d in dips_due():
            key = f"dip|{d['ticker']}|{dt.date.today().strftime('%Y-%m')}"
            if key not in sent:
                notify(f"Dip-buy rule met: {d['ticker']} ({d['drawdown']:.0%})",
                       f"Still above its 200-day average. Rule suggests S${d['suggested_sgd']:.0f} from savings. "
                       f"Historically 1 in 10 such dips lagged VOO by 40%+. Open Pivot > Plan > Dip buys.")
                sent.add(key)
    if plan_due:  # once a month, when the deposit shows up in moomoo (or on the fallback day)
        p = plan_due()
        if p:
            lines = ", ".join(f"S${l['sgd']:.0f} {l['ticker']}" for l in p["lines"])
            notify("Monthly plan ready", p.get("memo_text") or f"{lines}. Open Pivot > Plan for the reasons.")
    # TRIM / ADD are grade D (Pivot's own tests: coin flip / no edge), so they no longer push alerts; they stay on Portfolio
    snap = get_snapshot()
    current = {p["code"]: p["signal"] for p in snap["positions"]}
    store.set_setting("last_signals", current)

    now = dt.datetime.now(dt.timezone.utc)
    now_sgt = now.astimezone(SGT)
    cal = get_calendar()
    for _, e in cal.iterrows():
        when = e["when"].to_pydatetime()
        key = f"{e['event']}|{when.isoformat()}"
        if BIG.search(e["event"]) and dt.timedelta(0) < when - now <= dt.timedelta(hours=24) and key not in sent:
            when_sgt = when.astimezone(SGT)
            prefix = "Today" if when_sgt.date() == now_sgt.date() else "Tomorrow"
            notify(f"{prefix}: {e['event']}", f"{when_sgt.strftime('%a %H:%M')} SGT. Expect market-wide moves.")
            sent.add(key)
    store.set_setting("alerts_sent", list(sent)[-200:])


def start(get_snapshot, get_calendar, plan_due=None, dips_due=None, every=600):
    def loop():
        time.sleep(30)  # let the first data load finish
        while True:
            try:
                check(get_snapshot, get_calendar, plan_due, dips_due)
            except Exception as e:
                log.warning("alert check failed: %s", e)
            time.sleep(every)
    threading.Thread(target=loop, daemon=True, name="alerts").start()
