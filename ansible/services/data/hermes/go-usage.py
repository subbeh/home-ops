"""The morning-brief cron job's pre-check script (docs/services/hermes/profiles.md#cron-jobs).

Prints the OpenCode Go plan's usage meters and this billing month's spend per model, for the brief
to copy. It reads the console API the Billing drawer uses, with Hermes's own Go key. It always
exits 0 and says when OpenCode can't be read, so the brief still posts.
"""

import json
from datetime import datetime

import profile_io

FLAG = 0.75
# Undocumented; the models list below it is documented, and needs no key.
API = "https://opencode.ai/console/api/"
MODELS = "https://opencode.ai/inference/go/v1/models"


def console(path):
    return json.loads(profile_io.read(API + path, f"Bearer {profile_io.key('OPENCODE_GO_API_KEY')}"))


def catalog():
    return json.loads(profile_io.read(MODELS))["data"]


def allowance(model, plan):
    """A model's monthly allowance in dollars on the plan; None for a free model."""
    return ((model.get("go") or {}).get("monthly_usage") or {}).get(plan)


def dollars(micro_cents):
    return int(micro_cents) / 1e8


def meter_line(name, m):
    used, limit = dollars(m["usedMicroCents"]), dollars(m["limitMicroCents"])
    resets = datetime.fromisoformat(m["resetsAt"].replace("Z", "+00:00")).astimezone()  # the container's TZ is local
    flag = " ⚠ over 75%" if used > FLAG * limit else ""
    return f"- {name}: ${used:.2f} of ${limit:.0f} ({used / limit:.0%}), resets {resets:%a %d %b %H:%M}{flag}"


def report(status, models, allowances):
    meters = status["access"]["meters"]
    lines = [f"OpenCode Go usage ({status['product']}), shared by all models:"]
    if dollars(meters["fiveHour"]["usedMicroCents"]) > FLAG * dollars(meters["fiveHour"]["limitMicroCents"]):
        lines.append(meter_line("5 hours", meters["fiveHour"]))
    lines += [meter_line("Week", meters["week"]), meter_line("Month", meters["month"]), "This billing month per model:"]
    for item in models:
        cost, cap = dollars(item["totalCostMicroCents"]), allowances.get(item["model"])
        if cap is None:
            lines.append(f"- {item['model']}: ${cost:.2f} (no allowance listed)")
        else:
            flag = " ⚠ over 75%" if cost > FLAG * cap else ""
            lines.append(f"- {item['model']}: ${cost:.2f} of ${cap} ({cost / cap:.0%}){flag}")
    if not models:
        lines.append("- No usage yet.")
    return "\n".join(lines)


def main():
    try:
        status = console("go/status")
        # shortcut: from= takes a date, so the billing month's first day counts whole; fine for a brief.
        since, today = status["access"]["startsAt"][:10], datetime.now().date().isoformat()
        models = console(f"usage/models?range=30d&from={since}&to={today}&page=1&pageSize=50&costOrder=desc")["items"]
        # What blocks is the plan's shared meters; the per-model lines only show which model is spending.
        allowances = {m["id"]: allowance(m, status["product"]) for m in catalog()}
        print(report(status, models, allowances))
    except Exception as e:  # any failure, a bad key included: the brief posts without usage
        print(f"OpenCode Go usage unavailable: the console API couldn't be read ({type(e).__name__}).")


if __name__ == "__main__":
    main()
