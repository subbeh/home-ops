"""The default Profile's go-models cron job (docs/services/hermes/profiles.md#cron-jobs).

Compares OpenCode Go's chat models, prices and allowances with the last run's, and Langfuse's
opencode-go prices with Go's, and prints what is new for the model to write up. With nothing new
there is no model call and no post. It only reads: the user applies any change. A failure makes
Hermes post the error.
"""

import importlib
import json
import re
from pathlib import Path

# Both live next to this script; their names aren't importable with an import statement.
alerts = importlib.import_module("quota-alerts")
usage = importlib.import_module("go-usage")

# The last run's models and the Langfuse mismatches already reported; survives a Deploy.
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


def go_prices(cost):
    """Go's off-peak prices per 1M tokens, under the usage types the langfuse plugin sends."""
    # shortcut: leaves out long-context prices, and takes the first of several cache-write prices; upgrade when a Profile runs a model that has them.
    text = cost["text"]
    cache = text["input"].get("cache", {})
    write = cache.get("write")
    return {
        "input": text["input"]["price"],
        "output": text["output"]["price"],
        "output_reasoning_tokens": text["output"]["price"],
        "cache_read_input_tokens": cache.get("read"),
        "cache_creation_input_tokens": next(iter(write.values())) if isinstance(write, dict) else write,
    }


def mismatches(models, definitions, used):
    """Where Langfuse's opencode-go definitions and Go disagree; used: the models the Profiles run."""
    out = [f"- {m}: a Profile runs it, but OpenCode Go doesn't list it" for m in sorted(used - models.keys())]
    ours = sorted((d for d in definitions if "opencode-go" in d["matchPattern"]), key=lambda d: d.get("startDate") or "")
    for m, f in models.items():
        matching = [d for d in ours if re.search(d["matchPattern"], m)]
        if not matching:
            if m in used:
                out.append(f"- {m}: a Profile runs it, but Langfuse has no price for it")
            continue
        prices = matching[-1]["prices"]  # Langfuse applies the newest
        for kind, want in go_prices(f["cost"]).items():
            have = round(prices.get(kind, {}).get("price", 0) * 1e6, 6)
            if have != (want or 0):
                out.append(f"- {m} {kind}: Langfuse ${have:g}, OpenCode Go ${want or 0:g} per 1M tokens")
    return out


def definitions():
    out, page, pages, keys = [], 1, 1, alerts.langfuse_keys()
    while page <= pages:
        data = alerts.langfuse("models", {"page": page, "limit": 100}, keys)
        out, page, pages = out + data["data"], page + 1, data["meta"]["totalPages"]
    return out


def main():
    plan = usage.get(usage.API + "go/status", usage.read_key())["product"]
    models = {m["id"]: facts(m) for m in usage.get(usage.MODELS)["data"] if m["type"] == "chat"}
    homes = sorted((alerts.DATA / "profiles").glob("*/config.yaml"))
    profiles = {p: alerts.profile_model(p) for p in ["default"] + [h.parent.name for h in homes]}

    seen = json.loads(SEEN.read_text()) if SEEN.exists() else None
    changed = changes(seen["models"], models, plan) if seen else []
    wrong = mismatches(models, definitions(), set(profiles.values()))
    news = changed or set(wrong) - set(seen["mismatches"] if seen else [])
    SEEN.write_text(json.dumps({"models": models, "mismatches": wrong}))
    if not news:
        print(json.dumps({"wakeAgent": False}))
        return

    print(f"OpenCode Go ({DOCS}), plan {plan}. Prices are dollars per 1M tokens, allowances dollars a month.")
    print("\nChanged since the last check:", *(changed or ["- nothing"]), sep="\n")
    print("\nLangfuse prices that don't match:", *(wrong or ["- none"]), sep="\n")
    print("\nModel per Profile:", *(f"- {p}: {m}" for p, m in profiles.items()), sep="\n")
    print("\nThose models now:", *(line(m, models[m], plan) for m in sorted(set(profiles.values()) & models.keys())), sep="\n")


if __name__ == "__main__":
    main()
