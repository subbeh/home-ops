"""The default Profile's go-models cron job (docs/services/hermes/profiles.md#cron-jobs).

Compares OpenCode Go's chat models, prices and allowances with the last run's, checks that it still
lists every Profile's model, and prints what is new for the model to write up. With nothing new
there is no model call and no post. It only reads: the user applies any change. A failure makes
Hermes post the error.
"""

import importlib
import json
from pathlib import Path

import profile_io

# Lives next to this script; its name isn't importable with an import statement.
usage = importlib.import_module("go-usage")

# The last run's models and the unlisted ones already reported; survives a Deploy.
SEEN = Path(__file__).with_suffix(".seen.json")
DOCS = "https://opencode.ai/docs/go/"


def facts(m):
    go = m.get("go") or {}
    return {
        "name": m["name"],
        "version": m.get("canonical_id"),  # changes when an update ships under the same id
        "family": m.get("family"),
        "released": m.get("release_date"),
        "cost": m["cost"],
        "allowances": go.get("monthly_usage") or {},
        "trains on requests": go.get("training"),
    }


def shown(f, plan):
    """The facts with the allowance of the user's plan only, so another plan's change isn't news."""
    return {k: v for k, v in f.items() if k != "allowances"} | {"allowance": f["allowances"].get(plan)}


def line(model, f, plan):
    return f"- {model}: " + ", ".join(f"{k} {json.dumps(v)}" for k, v in shown(f, plan).items())


def changes(old, new, plan):
    out = [line(m, new[m], plan).replace("- ", "- NEW ", 1) for m in new if m not in old]
    out += [f"- GONE {m}" for m in old if m not in new]
    for m in new.keys() & old.keys():
        before, after = shown(old[m], plan), shown(new[m], plan)
        out += [f"- CHANGED {m}: {k} {json.dumps(before.get(k))} -> {json.dumps(v)}" for k, v in after.items() if before.get(k) != v]
    return sorted(out)


def main():
    plan = usage.console("go/status")["product"]
    models = {m["id"]: facts(m) for m in usage.catalog() if m["type"] == "chat"}
    homes = sorted((profile_io.HOME / "profiles").glob("*/config.yaml"))
    profiles = {p: profile_io.profile_model(p) for p in ["default"] + [h.parent.name for h in homes]}

    seen = json.loads(SEEN.read_text()) if SEEN.exists() else None
    changed = changes(seen["models"], models, plan) if seen else []
    missing = [f"- {p}: {m}" for p, m in profiles.items() if m not in models]
    news = changed or set(missing) - set((seen or {}).get("missing", []))
    SEEN.write_text(json.dumps({"models": models, "missing": missing}))
    if not news:
        print(json.dumps({"wakeAgent": False}))
        return

    print(f"OpenCode Go ({DOCS}), plan {plan}. Prices are dollars per 1M tokens, allowances dollars a month.")
    print("\nChanged since the last check:", *(changed or ["- nothing"]), sep="\n")
    print("\nProfiles whose model isn't listed:", *(missing or ["- none"]), sep="\n")
    print("\nModel per Profile:", *(f"- {p}: {m}" for p, m in profiles.items()), sep="\n")
    print("\nThose models now:", *(line(m, models[m], plan) for m in sorted(set(profiles.values()) & models.keys())), sep="\n")


if __name__ == "__main__":
    main()
