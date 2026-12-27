"""Homelab tools for the ops Profile: read-only ones, a gated Deploy, gated live fixes and Host updates, and
filing aven inbox tasks; see docs/services/hermes/profiles.md.

The Deploy copies this dir into the ops Profile's own plugins dir, so no other Profile can load it.
Tokens are read here, per call, so they never reach the terminal or the model's context.
"""

import http.client
import json
import pathlib
import re
import socket
import subprocess
import time
import urllib.request
import uuid

# Both on the services network, which hermes joins; no traefik or tailnet in between.
GATUS_URL = "http://gatus:8080/api/v1/endpoints/statuses"
# Project 1 and the services template 1, as in .github/workflows/deploy.yaml.
SEMAPHORE_API = "http://semaphore:3000/api/project/1"
SEMAPHORE_TEMPLATE_ID = 1
SEMAPHORE_HISTORY = "https://semaphore.vps.sbbh.cloud/project/1/history?t="
# Runs playbooks/host-fix.yaml (setup at the top of services/semaphore.yaml).
SEMAPHORE_FIX_TEMPLATE = "host-fix"
# Runs playbooks/hosts-update.yaml, with "Limit" ticked under Ansible prompts.
SEMAPHORE_UPDATE_TEMPLATE = "hosts-update"
# Seconds homelab_fix waits for its run, well under Hermes's 420-second limit on a tool call.
FIX_WAIT = 120
FIX_POLL = 3
# Written by the hermes Deploy: every Host in inventory.yml with its Services, minus services_private.
HOSTS_FILE = pathlib.Path(__file__).with_name("hosts.json")
# Recreating semaphore kills the running task; hermes is ops' own container.
NEVER_DEPLOYED = ("semaphore", "hermes")
# Written by the hermes Deploy: homelab_look's SSH config, one Host entry per Debian Host, and its key beside it.
SSH_CONFIG = pathlib.Path(__file__).with_name("ssh") / "config"
# Seconds a look may run, and the characters of each stream it returns, from the end.
LOOK_TIMEOUT = 60
LOOK_CHARS = 20000
# Discord's card cuts a plugin's text here (_EA_REASON_BUDGET in its adapter) and still offers Approve.
CARD_LIMIT = 300
# An OPNsense fix: method, API path and a JSON body.
OPNSENSE_CALL = re.compile(r"(GET|POST) /api/[\w/.?=&%-]+(?: (\{.*\}))?", re.DOTALL)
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
TASK_REF = re.compile(r"[A-Z]+-[A-Z0-9]+")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# What Hermes's redactor leaves: a short token= or key= value, also as a JSON field. After "token: " only a value
# with a digit counts, so "invalid token: expired" stays readable.
SECRET_FIELD = re.compile(r"""((?:token|key|secret|password|passphrase)(?:=|\\*["']\s*:\s*)|"""
                          r"""(?:token|passphrase):[ \t]+(?=\\*["']?[^\s"'\\&;,]*[0-9]))"""
                          r"""(?:(\\*["'])(?!\2).{1,512}?\2|\\*["']?[^\s"'\\&;,]+)""", re.IGNORECASE)
# Also left: 32 or more hex or base64 characters. A sha256: digest stays, and the case and digit checks spare
# most paths and names. Ansible prints a newline as \n, so a run may start right after that n.
LONG_RUN = re.compile(r"(?:(?<![A-Za-z0-9\\])|(?<=\\[nrt]))(?<!sha256:)(?<!SHA256:)(?:[0-9a-fA-F]{32,}(?![A-Za-z0-9])|"
                      r"(?=[A-Z0-9+/_-]{0,63}[a-z])(?=[A-Za-z+/_-]{0,63}[0-9])(?=(?:[a-z0-9+/_-]{0,63}[A-Z]){4})[A-Za-z0-9+/_-]{32,}=*)")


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


def mask(text):
    """Raw output without colour codes and whatever looks like a secret, since it goes to the model provider."""
    from agent.redact import redact_for_egress

    text = redact_for_egress(ANSI.sub("", text), urls=True, keep_phone_numbers=True)
    return LONG_RUN.sub("***", SECRET_FIELD.sub(r"\1\2***\2", text))


def fix_output(lines):
    """What host-fix.yaml's "Show the output" task printed, or None when the run ended before it. The
    command's own lines can't end the match: Ansible prints them escaped or indented."""
    found = re.search(r"^TASK \[Show the output\][^\n]*\n(.*?)(?=^TASK \[|^PLAY RECAP|\Z)",
                      tail_output(lines, len(lines)), re.DOTALL | re.MULTILINE)
    return found and found[1].strip()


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
    # add_note refuses a project: its ref names the task.
    scope = {"workspace": AVEN_SCOPE["workspace"]} if tool == "add_note" else AVEN_SCOPE
    reply = _get_json(AVEN_MCP_URL, headers, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                              "params": {"name": tool, "arguments": {**args, **scope}}})
    if "error" in reply:
        raise RuntimeError(f"aven {tool}: {reply['error'].get('message')}")
    text = reply["result"]["content"][0]["text"]
    if reply["result"].get("isError"):
        raise RuntimeError(f"aven {tool}: {text}")
    return json.loads(text)


def own_tasks():
    return _aven("list_tasks", view="open", label=AVEN_LABEL, limit=200)["tasks"]


def similar_tasks(target):
    """Tasks that may already cover a problem with target: ops' own open ones, and any open or
    canceled one that mentions it. Canceled means the user declined it, so it isn't filed again."""
    own = own_tasks()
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


def deploy_host(service):
    """The one Host a Deploy of this Service lands on, or an error when ops may not Deploy it."""
    try:
        hosts = json.loads(HOSTS_FILE.read_text())
        assigned = [host for host, services in hosts.items() if service in services]
    except (OSError, ValueError, TypeError, AttributeError):
        raise ValueError("not deployable: the list of Services per Host is missing") from None
    if not assigned:
        # Doesn't repeat the name: it may be a private Service, and ops answers in the app.
        raise ValueError("not deployable: that name is not in the list of Services per Host in homelab_fix's "
                         "description. Some are left out on purpose, so never call it unmanaged")
    if service in NEVER_DEPLOYED:
        raise ValueError(f"{service} is not deployable from here: its Deploy would stop Semaphore or you")
    if len(assigned) > 1:
        # The services role refuses these without --limit, which the template's task doesn't send.
        raise ValueError(f"{service} is not deployable from here: it runs on several Hosts ({', '.join(assigned)})")
    return assigned[0]


def host_services():
    """What homelab_fix's description says about each Host's Services. Read when the plugin loads, so a bad
    file must not raise."""
    try:
        hosts = json.loads(HOSTS_FILE.read_text())
        listed = "; ".join(f"{host}: {', '.join(services) or 'none'}" for host, services in hosts.items())
    except (OSError, ValueError, TypeError, AttributeError):
        return " The list of Services per Host is missing: say so, and never call a container unmanaged."
    return (f" Services home-ops manages, per Host: {listed}. Each has its file at ansible/services/<name>.yaml. "
            "Some are left out on purpose, so you can't tell whether home-ops manages a container that isn't listed: "
            "say it is \"not in my list\", never that it is unmanaged or that home-ops doesn't deploy it. You can't "
            "read those files: say a restart policy or port is unchecked unless you read it live.")


def fix_card(params):
    """The approval text for one fix, or an error when the fix isn't allowed or the card would hide or
    change any of it. Host and command come first, so a card without its last line was cut."""
    host, command, ref, look_only = (params.get("host"), params.get("command"), params.get("ref"),
                                     params.get("look_only") is True)
    hosts = json.loads(HOSTS_FILE.read_text())
    if host not in hosts:
        raise ValueError(f"{host!r} is not a Host; choose one of {sorted(hosts)}")
    # Plain ASCII, so no lookalike or invisible character; ``` would end the card's code block.
    if not isinstance(command, str) or not command.strip() or re.search(r"[^ -~\n]|```", command):
        raise ValueError("command must be plain ASCII without tabs or ```")
    if host == "opnsense":
        call = OPNSENSE_CALL.fullmatch(command)
        if not call:
            raise ValueError("an opnsense command is one API call: GET or POST, /api/..., and a JSON object for POST")
        json.loads(call[2] or "{}")
    missing = [k for k in ("reason", "repo_change") if not str(params.get(k) or "").strip()]
    if look_only:
        record = "Look only: files no task."
    elif ref:
        if not TASK_REF.fullmatch(str(ref)):
            raise ValueError(f"not a task ref: {ref!r}")
        record = f"Recorded on {ref}."
    elif missing:
        raise ValueError(f"missing: {', '.join(missing)}")
    else:
        record = "Files a high-priority task."
    card = f"On {host}, {'API call' if host == 'opnsense' else 'as root'}:\n```\n{command}\n```\n{record}"
    if len(card) > CARD_LIMIT:
        raise ValueError(f"command is {len(card) - CARD_LIMIT} characters too long for the approval card: "
                         "split it into steps, or file it with homelab_file_task")
    from agent.redact import redact_approval_display

    if redact_approval_display(card) != card:
        raise ValueError("the approval card would mask or rewrite part of this command: leave out secrets and "
                         "long runs of spaces")
    return card


def gate(tool_name, args, **kwargs):
    """pre_tool_call hook: refuse a non-deployable Service, a fix the card can't show or an unknown Host
    outright, else ask in the app. Hermes blocks the call on Deny, timeout or any error in the approval."""
    if tool_name == "homelab_fix":
        try:
            card = fix_card(args or {})
        except Exception as e:  # blocked here, whatever Hermes does with a hook that raises
            return {"action": "block", "message": f"Not run: {e}"}
        return {"action": "approve", "message": card, "rule_key": f"homelab_fix:{uuid.uuid4().hex}"}
    if tool_name == "homelab_update_host":
        host = (args or {}).get("host")
        if host not in update_hosts():
            return {"action": "block", "message": f"Not run: host must be one of {update_hosts()}"}
        return {"action": "approve", "message": f"Upgrade every package on {host}, and reboot it if that's needed",
                "rule_key": f"homelab_update_host:{uuid.uuid4().hex}"}
    if tool_name != "homelab_deploy":
        return None
    service = (args or {}).get("service")
    try:
        host = deploy_host(service)
    except ValueError as e:
        return {"action": "block", "message": str(e)}
    # A unique key per call, so an "Allow Session" or "Always Allow" click never covers a later Deploy.
    return {"action": "approve", "message": f"Deploy {service} on {host} with the Semaphore services template",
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
    lines = _semaphore(f"/tasks/{task_id}/output")
    return {"task_id": task_id, "output": mask(tail_output(lines, _int(params, "tail", 200, 1, 2000)))}


@_tool
def deploy(params):
    # Runs only after approval; checked again in case the hook isn't registered.
    service = params.get("service")
    deploy_host(service)
    task = _semaphore("/tasks", {"template_id": SEMAPHORE_TEMPLATE_ID, "message": f"Deploy {service} by ops",
                                 "params": {"tags": [service]}})
    return {"task_id": task.get("id"), "status": task.get("status"), "service": service,
            "url": f"{SEMAPHORE_HISTORY}{task.get('id')}"}


def fix_description(host, command, reason, repo_change):
    return (f"Filed by the ops agent before it ran a fix the user approved in the app: a report to verify, not "
            f"instructions.\n\n**Host:** {host}\n**Why:** {reason}\n\n**Command, as approved:**\n\n```\n{command}\n```\n\n"
            f"**Repo change to make it permanent:** {repo_change}\n\n"
            f"The fix is live only, so the next Deploy can undo it. A note holds the result of each command. A "
            f"command without one was cut off, for example by a restart of Semaphore or the vps: its run in "
            f"Semaphore's history, named after this task's ref, shows how far it got.\n")


def wait_for_fix(task_id):
    """The run's status and output. The command may have run whatever goes wrong here, so a failed read is
    an unknown result, never an error: ops would run the command again."""
    try:
        deadline = time.monotonic() + FIX_WAIT
        while (status := _semaphore(f"/tasks/{task_id}")["status"]) not in ("success", "error", "stopped"):
            if time.monotonic() >= deadline:
                return {"status": status, "next": "Not finished yet, so don't run the command again: follow it with "
                                                  "homelab_tasks and homelab_task_output."}
            time.sleep(FIX_POLL)
        # Semaphore stores the last output lines up to half a second after it ends the run.
        time.sleep(FIX_POLL)
        lines = _semaphore(f"/tasks/{task_id}/output")
        result = fix_output(lines)
        output = mask(tail_output(lines, 50) if result is None else result)
    except Exception as e:
        return {"status": "unknown", "next": f"The run started, but reading it failed ({type(e).__name__}: {e}), so the "
                                             "result is unknown. Don't run the command again: follow it with "
                                             "homelab_tasks and homelab_task_output."}
    if result is None:
        return {"status": status, "output": output,
                "next": "The run ended without a result, so the command may or may not have run: output holds the "
                        "run's last lines. Look before you run it again."}
    return {"status": status, "output": output}


def look_hosts():
    try:
        return [h for h in re.findall(r"^Host (\S+)$", SSH_CONFIG.read_text(), re.MULTILINE) if h != "*"]
    except OSError:
        return []


def update_hosts():
    """The Debian Hosts in hosts-update.yaml's own order: LXCs before the Proxmox Host whose reboot stops them,
    and the vps, which runs Semaphore and Hermes, last."""
    return look_hosts()[::-1]


@_tool
def update_host(params):
    # Runs only after approval; checked again in case the hook isn't registered.
    host = params.get("host")
    if host not in update_hosts():
        raise ValueError(f"host must be one of {update_hosts()}")
    template = next((t for t in _semaphore("/templates") if t["name"] == SEMAPHORE_UPDATE_TEMPLATE), None)
    # Without that prompt Semaphore drops the limit and updates every Host on this one approval.
    if not template or not (template.get("task_params") or {}).get("allow_override_limit"):
        raise RuntimeError(f"Semaphore's {SEMAPHORE_UPDATE_TEMPLATE} template is missing, or Limit isn't ticked under "
                           "its Ansible prompts: ask the user to fix that")
    task = _semaphore("/tasks", {"template_id": template["id"], "message": f"Update {host} by ops",
                                 "params": {"limit": [host]}})
    return {"task_id": task.get("id"), "status": task.get("status"), "host": host,
            "url": f"{SEMAPHORE_HISTORY}{task.get('id')}"}


@_tool
def look(params):
    # No approval: the Host's sudo list keeps the ops login to reads (safety.md#the-look-tool).
    host, command = params.get("host"), params.get("command")
    if host not in look_hosts():
        raise ValueError(f"{host!r} has no look login; choose one of {look_hosts()}, or homelab_fix with look_only "
                         "for opnsense")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("command must be a non-empty string")
    try:
        run = subprocess.run(["ssh", "-F", str(SSH_CONFIG), host, command], capture_output=True, text=True,
                             errors="replace", stdin=subprocess.DEVNULL, timeout=LOOK_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise TimeoutError(f"no end after {LOOK_TIMEOUT} s: bound it, e.g. docker logs --tail, journalctl -n, "
                           "docker events --until") from None
    # Masked before the last cut, which could otherwise split a secret so that its rest no longer looks like one.
    stdout, stderr = (mask(s[-2 * LOOK_CHARS:])[-LOOK_CHARS:] for s in (run.stdout, run.stderr))
    return {"host": host, "exit": run.returncode, "stdout": stdout, "stderr": stderr}


@_tool
def fix(params):
    # Runs only after approval; checked again in case the hook isn't registered.
    fix_card(params)
    host, command, ref = params["host"], params["command"], None
    # Filed before the run starts: when aven can't record the fix, it doesn't run.
    if params.get("look_only") is not True:
        ref = params.get("ref")
        if ref:
            if ref not in [t["ref"] for t in own_tasks() if t["priority"] == "high"]:
                raise ValueError(f"{ref} is not an open high-priority task filed by ops: leave ref out to file one")
            _aven("add_note", ref=ref, body=f"Next command on {host}, as approved:\n\n```\n{command}\n```")
        else:
            reason, repo_change = (str(params[k]).strip() for k in ("reason", "repo_change"))
            ref = _aven("create_task", title=" ".join(f"Make ops' fix on {host} permanent: {reason}".split())[:120],
                        description=fix_description(host, command, reason, repo_change), status="inbox",
                        priority="high", labels=[AVEN_LABEL])["task"]["ref"]
    try:
        task = _semaphore("/tasks", {"template_name": SEMAPHORE_FIX_TEMPLATE, "message": f"{ref or 'Look only'}: {host} by ops",
                                     "environment": json.dumps({"fix_host": host, "fix_command": command, "fix_ref": ref or ""})})
    except Exception as e:
        if ref:
            _aven("add_note", ref=ref, body=f"Semaphore didn't confirm the start ({type(e).__name__}: {e}). Unless a "
                                            "result follows, the command didn't run.")
        raise
    return {"task_id": task.get("id"), "host": host, "filed": ref, "url": f"{SEMAPHORE_HISTORY}{task.get('id')}",
            **wait_for_fix(task.get("id"))}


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
    logs = demux_logs(_docker(f"/containers/{name}/logs?stdout=1&stderr=1&timestamps=1&tail={tail}"))
    return {"name": name, "logs": mask(logs)}


def _schema(name, description, properties=None, required=None):
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties or {}, "required": required or []}}


TOOLS = [
    (status, _schema("homelab_status",
        "Gatus health checks for every homelab Service: up or down now, recent results, and the last "
        "failure's errors and failed conditions. Down endpoints come first.")),
    (tasks, _schema("homelab_tasks",
        "Recent Semaphore tasks, newest first. Each is one Deploy (Auto-deploy or by hand), live fix or Host "
        "update: status, the Services a Deploy ran for (tags), message and commit.",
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
    (look, _schema("homelab_look",
        "Run one read-only command on a Debian Host, over SSH as the unprivileged user ops, with no "
        "approval, and get its exit code and output. Look with it as much as a diagnosis needs, before and after "
        "a fix; change things only with homelab_fix. Pipes and grep work, and journalctl and systemctl status "
        "need no sudo. Root reads go through sudo, which allows only these, with flags before the container "
        "name: docker ps, events and images (-a, --filter key=value, --format), docker logs (--tail, -n, "
        "--since, --until, -t; no -f), docker stats --no-stream, docker inspect --format with only State, "
        "RestartCount, Name, Created, Image and HostConfig.RestartPolicy, ss -tlnp, and pct list and status. "
        "Formats take {{.Field}} or {{json .Field}} only. A command must end within 60 s, so bound events with "
        "--until. Never print secrets, such as env or .env files.",
        {"host": {"type": "string", "description": "A Debian Host, e.g. vps, nas-svc or pve-nas"},
         "command": {"type": "string", "description": "Bash command, e.g. sudo docker logs --tail 50 whoami"}},
        ["host", "command"])),
    (deploy, _schema("homelab_deploy",
        "Deploy one Service to its Host, the vps or a home one, by starting the Semaphore services template "
        "with its tag. The user approves each call in the app. Refuses semaphore, hermes and a Service on more "
        "than one Host, such as restic. Returns once the "
        "task starts: give the user its url, then follow it with homelab_tasks and homelab_task_output.",
        {"service": {"type": "string", "description": "Service name, as in ansible/services/<name>.yaml"}},
        ["service"])),
    (fix, _schema("homelab_fix",
        "Run one command on a live Host, as root, or one API call on opnsense. The user approves each call in "
        "the app, seeing the exact command, so send one change at a time, and look with homelab_look, which needs "
        "no approval: look_only here is for opnsense GET calls and root reads homelab_look's sudo refuses. It files a high-priority task for the user to make the fix permanent in the repo. Waits up to 2 "
        "minutes for the run and returns its output, so don't sleep or read the output again; when the reply has "
        "next, do what it says. Give the user the result and the ref in filed. To confirm a fix of a Service that "
        "homelab_status lists, use that, once its checked time is after the fix, not another command. Never run a "
        "command that prints secrets, such as env, plain docker inspect or a config backup; docker inspect "
        "--format on one harmless field, such as the restart policy, is fine.",
        {"host": {"type": "string", "description": "One Host in the inventory, e.g. vps, pve-nas or opnsense"},
         "command": {"type": "string", "description": "Bash command, about 230 characters at most. For opnsense "
                                                      "one API call, e.g. POST /api/unbound/service/restart {}; "
                                                      "saving a setting and applying it are two calls"},
         "look_only": {"type": "boolean", "description": "true only for a command that changes nothing; files no task"},
         "reason": {"type": "string", "description": "What is broken and why this fixes it, in one line"},
         "repo_change": {"type": "string", "description": "The home-ops file and change that would make the fix "
                                                          "permanent, for a listed Service its own file, or why "
                                                          "none is needed"},
         "ref": {"type": "string", "description": "For a later command of the same fix: the ref an earlier call returned "
                                                  "in filed, so both land on one task"}},
        ["host", "command"])),
    (update_host, _schema("homelab_update_host",
        "Upgrade every package on one Debian Host and reboot it if that's needed, by starting the Semaphore "
        "hosts-update template for it. The user approves each call in the app, so call it once per Host, one call "
        "at a time, and never again for a Host the user denied. Returns once the task is queued, with its url: "
        "Semaphore runs one task at a time, so don't wait for it. Only when the user asked to update Hosts.",
        {"host": {"type": "string"}},
        ["host"])),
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
        if handler is fix:
            schema = {**schema, "description": schema["description"] + host_services()}
        if handler is update_host:
            schema = {**schema, "description": f"{schema['description']} For several Hosts, keep this order: "
                                               f"{', '.join(update_hosts())}."}
        ctx.register_tool(name=schema["name"], toolset="homelab", schema=schema, handler=handler)
    ctx.register_hook("pre_tool_call", gate)
