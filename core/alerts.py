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
    """Each kind of alert runs on its own, so one failing source cannot silence the others."""
    sent = list(store.setting("alerts_sent", []))

    def once(key, title, body):
        """Remembered as soon as it is sent, so a later error cannot make it repeat."""
        if key in sent:
            return
        notify(title, body)
        sent.append(key)
        store.set_setting("alerts_sent", sent[-200:])

    def dip_alerts():
        for d in dips_due():
            c = d["call"]
            if f"dip|{d['ticker']}|{c['date'][:7]}" in sent:  # already sent by an older version (once per month)
                continue
            until = f"{dt.date.fromisoformat(c['until']):%d %b}".lstrip("0")
            once(f"dip|{d['ticker']}|{c['date']}", f"Dip-buy call: {d['ticker']} ({d['drawdown']:.0%})",
                 f"Rule suggests up to S${d['suggested_sgd']:.0f} from savings. Open until {until}, so no need to rush. "
                 f"Historically 1 in 10 such dips lagged VOO by 40%+. Open Pivot > Plan > Dip buys.")

    def plan_alert():  # once a month, when the deposit shows up in moomoo (or on the fallback day)
        p = plan_due()
        if p:
            lines = ", ".join(f"S${l['sgd']:.0f} {l['ticker']}" for l in p["lines"])
            notify("Monthly plan ready", p.get("memo_text") or f"{lines}. Open Pivot > Plan for the reasons.")

    def signals():
        # TRIM / ADD are grade D (Pivot's own tests: coin flip / no edge), so they no longer push alerts; they stay on Portfolio
        store.set_setting("last_signals", {p["code"]: p["signal"] for p in get_snapshot()["positions"]})

    def macro():
        now = dt.datetime.now(dt.timezone.utc)
        for _, e in get_calendar().iterrows():
            when = e["when"].to_pydatetime()
            if BIG.search(e["event"]) and dt.timedelta(0) < when - now <= dt.timedelta(hours=24):
                when_sgt = when.astimezone(SGT)
                prefix = "Today" if when_sgt.date() == now.astimezone(SGT).date() else "Tomorrow"
                once(f"{e['event']}|{when.isoformat()}", f"{prefix}: {e['event']}", f"{when_sgt.strftime('%a %H:%M')} SGT. Expect market-wide moves.")

    for name, job in (("dip", dip_alerts if dips_due else None), ("plan", plan_alert if plan_due else None),
                      ("signals", signals), ("calendar", macro)):
        try:
            if job:
                job()
        except Exception as e:
            log.warning("%s alert check failed: %s", name, e)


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
