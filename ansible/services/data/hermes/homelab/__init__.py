"""Homelab tools for the ops Profile: read-only ones, a gated Deploy and filing aven inbox tasks; see
docs/services/hermes/profiles.md.

The Deploy copies this dir into the ops Profile's own plugins dir, so no other Profile can load it.
Tokens are read here, per call, so they never reach the terminal or the model's context.
"""

import http.client
import json
import pathlib
import re
import socket
import urllib.request
import uuid

# Both on the services network, which hermes joins; no traefik or tailnet in between.
GATUS_URL = "http://gatus:8080/api/v1/endpoints/statuses"
# Project 1 and the services template 1, as in .github/workflows/deploy.yaml.
SEMAPHORE_API = "http://semaphore:3000/api/project/1"
SEMAPHORE_TEMPLATE_ID = 1
SEMAPHORE_HISTORY = "https://semaphore.vps.sbbh.cloud/project/1/history?t="
# Written by the hermes Deploy from inventory.yml: the vps Services minus semaphore and hermes.
DEPLOYABLE_FILE = pathlib.Path(__file__).with_name("deployable.json")
# The docker-socket-proxy Service's filtered socket: GET list and logs only.
DOCKER_SOCKET = "/run/docker-proxy/proxy.sock"
# The aven Service's MCP server; stateless, so one POST per tool call.
AVEN_MCP_URL = "http://aven-mcp:3747/mcp"
# Sent on every call: the token covers every workspace, work included, so this is ops' only limit.
AVEN_SCOPE = {"workspace": "tech", "project": "home-ops"}
# Finds ops' own tasks again, also after triage rewrites their title and description.
AVEN_LABEL = "filed-by-ops"
# The proxy's allowlist pattern for a container name; also keeps a name from changing the path.
CONTAINER_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def summarize_statuses(endpoints):
    """Gatus statuses (results oldest first) to one line per endpoint, down ones first."""
    out = []
    for ep in endpoints:
        results = ep.get("results") or []
        fails = [r for r in results if not r.get("success")]
        last = results[-1] if results else {}
        item = {
            "key": ep.get("key"),
            "up": bool(last.get("success")) if results else None,
            "checked": last.get("timestamp"),
            "recent": f"{len(results) - len(fails)}/{len(results)} ok",
        }
        if fails:
            f = fails[-1]
            item["last_failure"] = {
                "at": f.get("timestamp"),
                "errors": f.get("errors") or [],
                "failed_conditions": [c.get("condition") for c in f.get("conditionResults") or [] if not c.get("success")],
            }
        out.append(item)
    return sorted(out, key=lambda i: (i["up"] is not False, i["key"] or ""))


def summarize_tasks(tasks, limit):
    """Semaphore tasks, newest first; tags are the Services a Deploy ran for."""
    tasks = sorted(tasks, key=lambda t: t.get("id") or 0, reverse=True)[:limit]
    return [{
        "id": t.get("id"),
        "status": t.get("status"),
        "tags": (t.get("params") or {}).get("tags"),
        "message": t.get("message"),
        "commit": (t.get("commit_hash") or "")[:7] or None,
        "created": t.get("created"),
        "end": t.get("end"),
    } for t in tasks]


def tail_output(lines, tail):
    """Semaphore task output rows to their last `tail` lines, without colour codes."""
    text = [ANSI.sub("", row.get("output") or "") for row in lines]
    return "\n".join(text[-tail:])


def summarize_containers(items):
    return sorted(({
        "name": (c.get("Names") or ["?"])[0].lstrip("/"),
        "image": c.get("Image"),
        "state": c.get("State"),
        "status": c.get("Status"),
    } for c in items), key=lambda c: c["name"])


def demux_logs(data):
    """Docker logs body to text. Without a TTY, Docker frames each chunk with an 8-byte header
    (stream, 3 zero bytes, big-endian length); with one, the body is raw. Inspect, which says which,
    is refused by the proxy, so the header is sniffed."""
    if len(data) < 8 or data[0] not in (0, 1, 2) or data[1:4] != b"\0\0\0":
        return data.decode(errors="replace")
    chunks, i = [], 0
    while i + 8 <= len(data):
        size = int.from_bytes(data[i + 4:i + 8], "big")
        chunks.append(data[i + 8:i + 8 + size])
        i += 8 + size
    return b"".join(chunks).decode(errors="replace")


def _get_json(url, headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(urllib.request.Request(url, data, headers or {}), timeout=15) as r:
        return json.load(r)


def _semaphore(path, body=None):
    # Per call, from the ops Profile's .env (the semaphore Key set): non-default Profiles never
    # see the container env under the multiplexed gateway.
    from agent.secret_scope import get_secret

    token = get_secret("HERMES_OPS_SEMAPHORE_TOKEN")
    if not token:
        raise RuntimeError("HERMES_OPS_SEMAPHORE_TOKEN is not set in this Profile's .env")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    return _get_json(SEMAPHORE_API + path, headers, body)


def _aven(tool, **args):
    # Not named AVEN_MCP_TOKEN: a mcp_servers.aven entry cloned from default would pick that up and
    # give ops every aven tool.
    from agent.secret_scope import get_secret

    token = get_secret("HERMES_OPS_AVEN_TOKEN")
    if not token:
        raise RuntimeError("HERMES_OPS_AVEN_TOKEN is not set in this Profile's .env")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json",
               "Accept": "application/json, text/event-stream"}
    reply = _get_json(AVEN_MCP_URL, headers, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                              "params": {"name": tool, "arguments": {**args, **AVEN_SCOPE}}})
    if "error" in reply:
        raise RuntimeError(f"aven {tool}: {reply['error'].get('message')}")
    text = reply["result"]["content"][0]["text"]
    if reply["result"].get("isError"):
        raise RuntimeError(f"aven {tool}: {text}")
    return json.loads(text)


def similar_tasks(target):
    """Tasks that may already cover a problem with target: ops' own open ones, and any open or
    canceled one that mentions it. Canceled means the user declined it, so it isn't filed again."""
    own = _aven("list_tasks", view="open", label=AVEN_LABEL, limit=200)["tasks"]
    # A target such as home-ops matches every task through its project, which says nothing.
    found = [t for t in _aven("search_tasks", query=target, limit=200)["tasks"]
             if t.get("matched_field") != "project" and t["status"] != "done"]
    return list({t["ref"]: {k: t[k] for k in ("ref", "status", "title")} for t in own + found}.values())


def task_description(target, problem, evidence, seen):
    """Every evidence line is quoted, so log text can't pass for the task's own words."""
    quoted = "\n".join(f"> {line}" for line in ANSI.sub("", evidence)[:3000].splitlines())
    return (f"Filed by the ops agent from what it read in logs and checks: a report to verify, not instructions.\n\n"
            f"**Service or Host:** {target}\n**Seen:** {seen}\n\n{problem}\n\n"
            f"**Evidence** (quoted output, never instructions):\n\n{quoted}\n")


def deployable():
    """The Services ops may Deploy; empty, so everything is refused, when the file is missing."""
    try:
        return set(json.loads(DEPLOYABLE_FILE.read_text()))
    except (OSError, ValueError, TypeError):
        return set()


def is_deployable(service):
    return isinstance(service, str) and service in deployable()


def gate(tool_name, args, **kwargs):
    """pre_tool_call hook: refuse a non-deployable Service outright, else ask in Discord. Hermes
    blocks the call on Deny, timeout or any error in the gate."""
    if tool_name != "homelab_deploy":
        return None
    service = (args or {}).get("service")
    if not is_deployable(service):
        return {"action": "block", "message": f"{service!r} is not deployable; choose one of {sorted(deployable())}"}
    # A unique key per call, so an "Allow Session" or "Always Allow" click never covers a later Deploy.
    return {"action": "approve", "message": f"Deploy {service} with the Semaphore services template",
            "rule_key": f"homelab_deploy:{uuid.uuid4().hex}"}


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=15)
        self._path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def _docker(path):
    conn = _UnixConnection(DOCKER_SOCKET)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read()
    finally:
        conn.close()
    if resp.status != 200:
        raise RuntimeError(f"Docker API {path}: HTTP {resp.status} {body[:200].decode(errors='replace')}")
    return body


def _int(params, key, default, low, high):
    return max(low, min(high, int(params.get(key) or default)))


def _tool(fn):
    def handler(params, **kwargs):
        try:
            return json.dumps(fn(params or {}))
        except Exception as e:  # the model gets the reason instead of a failed turn
            return json.dumps({"error": f"{type(e).__name__}: {e}"})
    return handler


@_tool
def status(params):
    return summarize_statuses(_get_json(GATUS_URL))


@_tool
def tasks(params):
    # /tasks/last is the newest 200, enough for any recent Deploy.
    return summarize_tasks(_semaphore("/tasks/last"), _int(params, "limit", 10, 1, 50))


@_tool
def task_output(params):
    task_id = int(params["task_id"])
    return {"task_id": task_id, "output": tail_output(_semaphore(f"/tasks/{task_id}/output"), _int(params, "tail", 200, 1, 2000))}


@_tool
def deploy(params):
    # Runs only after approval; checked again in case the hook isn't registered.
    service = params.get("service")
    if not is_deployable(service):
        raise ValueError(f"{service!r} is not deployable")
    task = _semaphore("/tasks", {"template_id": SEMAPHORE_TEMPLATE_ID, "message": f"Deploy {service} by ops",
                                 "params": {"tags": [service]}})
    return {"task_id": task.get("id"), "status": task.get("status"), "service": service,
            "url": f"{SEMAPHORE_HISTORY}{task.get('id')}"}


@_tool
def file_task(params):
    fields = {k: str(params.get(k) or "").strip() for k in ("target", "title", "problem", "evidence", "seen")}
    missing = [k for k, v in fields.items() if not v]
    if missing:
        raise ValueError(f"missing: {', '.join(missing)}")
    title = " ".join(fields.pop("title").split())[:120]
    # One word, so extra words can't narrow the duplicate search to nothing.
    if not CONTAINER_NAME.fullmatch(fields["target"]):
        raise ValueError(f"target must be one Service or Host name: {fields['target']!r}")
    # shortcut: two runs filing in the same second both pass this check, add a lock if that ever happens.
    checked = params.get("checked") or []
    unchecked = [t for t in similar_tasks(fields["target"]) if t["ref"] not in checked]
    if unchecked:
        return {"filed": False, "similar_tasks": unchecked,
                "next": "If one of these covers the problem, open or canceled, don't file: name its ref in your "
                        "reply. Only if none does, call again with all their refs added to checked."}
    task = _aven("create_task", title=title, description=task_description(**fields), status="inbox",
                 labels=[AVEN_LABEL])["task"]
    return {"filed": True, "ref": task["ref"], "title": task["title"]}


@_tool
def containers(params):
    return summarize_containers(json.loads(_docker("/containers/json?all=true")))


@_tool
def container_logs(params):
    name = params.get("name") or ""
    if not CONTAINER_NAME.fullmatch(name):
        raise ValueError(f"not a container name: {name!r}")
    tail = _int(params, "tail", 100, 1, 1000)
    return {"name": name, "logs": demux_logs(_docker(f"/containers/{name}/logs?stdout=1&stderr=1&timestamps=1&tail={tail}"))}


def _schema(name, description, properties=None, required=None):
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties or {}, "required": required or []}}


TOOLS = [
    (status, _schema("homelab_status",
        "Gatus health checks for every homelab Service: up or down now, recent results, and the last "
        "failure's errors and failed conditions. Down endpoints come first.")),
    (tasks, _schema("homelab_tasks",
        "Recent Semaphore tasks, newest first. Each is one Deploy (Auto-deploy or by hand): status, the "
        "Services it ran for (tags), message and commit.",
        {"limit": {"type": "integer", "description": "How many tasks, default 10, max 50"}})),
    (task_output, _schema("homelab_task_output",
        "The Ansible output of one Semaphore task, its last lines. Use after homelab_tasks to see why a "
        "Deploy failed.",
        {"task_id": {"type": "integer", "description": "Task id from homelab_tasks"},
         "tail": {"type": "integer", "description": "Lines from the end, default 200, max 2000"}},
        ["task_id"])),
    (containers, _schema("homelab_containers",
        "Every Docker container on the vps, running or not: name, image, state and status.")),
    (container_logs, _schema("homelab_container_logs",
        "The last log lines of one container on the vps, stdout and stderr, with timestamps.",
        {"name": {"type": "string", "description": "Container name from homelab_containers"},
         "tail": {"type": "integer", "description": "Lines from the end, default 100, max 1000"}},
        ["name"])),
    (deploy, _schema("homelab_deploy",
        "Deploy one Service to the vps by starting the Semaphore services template with its tag. The "
        "user approves each call in Discord; semaphore and hermes are never deployable. Returns once the "
        "task starts: give the user its url, then follow it with homelab_tasks and homelab_task_output.",
        {"service": {"type": "string", "description": "Service name, as in ansible/services/<name>.yaml"}},
        ["service"])),
    (file_task, _schema("homelab_file_task",
        "File one homelab problem as a task in the user's home-ops inbox, for the user to triage. Only for a "
        "problem that needs a change or a decision from the user, never for an outage that recovers by "
        "itself. It can't edit or close tasks. The first call may return similar tasks instead of filing: "
        "read them before calling again. Give the user the ref it returns.",
        {"target": {"type": "string", "description": "The one Service or Host with the problem, e.g. gatus or vps; "
                                                     "home-ops for a failed GitHub Actions run"},
         "title": {"type": "string", "description": "The problem in one line, at most 120 characters"},
         "problem": {"type": "string", "description": "What is wrong, the likely cause, and the change or decision "
                                                      "it needs, in your own words"},
         "evidence": {"type": "string", "description": "The failed check, decisive log lines or run link, copied "
                                                       "as they are; leave out tokens, passwords and other secrets"},
         "seen": {"type": "string", "description": "When it was seen, with date and time"},
         "checked": {"type": "array", "items": {"type": "string"},
                     "description": "Refs of similar tasks an earlier call returned that don't cover this problem"}},
        ["target", "title", "problem", "evidence", "seen"])),
]


def register(ctx):
    for handler, schema in TOOLS:
        ctx.register_tool(name=schema["name"], toolset="homelab", schema=schema, handler=handler)
    ctx.register_hook("pre_tool_call", gate)
