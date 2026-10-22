"""task-harness core: ledgers, signatures, acceptance freezing and completion checks.

Shared by the platform hook adapters (claude-code/, opencode/), hook_logic.py, mcp_server.py (stdio MCP server)
and harness.py (CLI). Python 3.9+, standard library only.
"""
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sys
import time
import uuid
from pathlib import Path

VERSION = "0.3.0"
HERE = Path(__file__).resolve().parent
TEMPLATES = HERE.parent / "templates"
GUIDES = HERE.parent / "guides"
REPO_DIR = HERE.parent.parent
HARNESS_DIR = ".harness"
# Tools served by mcp_server.py. Each platform prefixes them in its own way.
HARNESS_TOOL_NAMES = ["harness_status", "harness_init", "capabilities", "evidence_list", "evidence_view",
                      "evidence_add_derived", "unknown_add", "unknown_update", "unknown_list", "acceptance_freeze",
                      "file_digest", "harness_check", "declare_incomplete"]

AUTHORITIES = ["primary-source", "controlled-replay", "historical-reference", "external-service", "analyst-inference"]
CONFIDENCES = ["observed", "derived", "inferred"]
UNKNOWN_STATUSES = ["open", "investigating", "blocked", "contradicted", "resolved"]
SEVERITIES = ["low", "medium", "high", "critical"]
DISPOSITIONS = ["verified", "withdrawn", "out-of-scope"]
RELATIONSHIP_TYPES = ["depends-on", "related-to", "contradicts"]
OBLIGATION_DISPOSITIONS = ["active", "blocked", "out-of-scope"]
NON_PASS = ["fail", "unknown", "unsupported", "truncated", "skipped"]
RESULT_STATUSES = ["pass"] + NON_PASS
SIZES = ["small", "medium", "long"]
EFFECT_KEYS = ["mutatesTarget", "mutatesSession", "writesFilesystem", "launchesProcess", "accessesNetwork",
               "changesUiState", "mayDiscardData", "executesForeignCode", "affectsSharedState", "idempotent"]
DESTRUCTIVE_KEYS = ["mayDiscardData", "executesForeignCode", "affectsSharedState"]
UNCACHEABLE_KEYS = ["mutatesTarget", "writesFilesystem", "mayDiscardData", "executesForeignCode", "affectsSharedState"]
RECOVERY_CLASSES = ["tool-missing", "registration", "client-approval", "unavailable", "path",
                    "host-timeout", "server-timeout", "invalid-input"]
CHECKPOINT_VERDICTS = ["established", "not-established", "negative"]
NEGATIVE_CONCLUSIONS = ["not-established", "regression"]
QUESTION_STATUSES = ["open", "answered", "partial", "unresolved"]


class Platform:
    """How one agent host names tools and passes them to hooks.

    meta_tools only operate the agent itself and are not task actions. file_tools take a single file path.
    shell_tools and patch_tools carry free text that can name any file, so it is scanned for harness paths.
    """

    def __init__(self, name, harness_tool_format, meta_tools, read_tools, file_tools, shell_tools, patch_tools,
                 normalize_names, claude_transcript, invalid_tools=()):
        self.name = name
        self.harness_tool_format = harness_tool_format
        self.normalize_names = normalize_names
        self.claude_transcript = claude_transcript
        self.meta_tools = {self.key(t) for t in meta_tools}
        self.read_tools = {self.key(t) for t in read_tools}
        self.file_tools = {self.key(t) for t in file_tools}
        self.shell_tools = {self.key(t) for t in shell_tools}
        self.patch_tools = {self.key(t) for t in patch_tools}
        # The host's own report of a call it could not run (unknown tool name or arguments that fail its schema).
        self.invalid_tools = {self.key(t) for t in invalid_tools}
        self.harness_tools = {self.key(harness_tool_format.format(t)) for t in HARNESS_TOOL_NAMES}

    def key(self, tool_name):
        """Comparison key. opencode names reach hooks through omO, which turns 'task-harness_x' into 'TaskHarnessX'."""
        name = (tool_name or "").strip()
        return re.sub(r"[-_\s]", "", name).lower() if self.normalize_names else name

    def tool_name(self, harness_tool):
        return self.harness_tool_format.format(harness_tool)

    def is_harness_tool(self, name):
        return self.key(name) in self.harness_tools

    def is_meta(self, name):
        return self.key(name) in self.meta_tools

    def is_invalid(self, name):
        return self.key(name) in self.invalid_tools

    def is_read(self, name):
        return self.key(name) in self.read_tools

    def is_file(self, name):
        return self.key(name) in self.file_tools

    def is_shell(self, name):
        return self.key(name) in self.shell_tools

    def is_patch(self, name):
        return self.key(name) in self.patch_tools

    @property
    def presets(self):
        return REPO_DIR / self.name / "tool-presets.json"


CLAUDE_CODE = Platform("claude-code", "mcp__task-harness__{}", meta_tools={"ToolSearch", "Skill", "TodoWrite"},
                       read_tools={"Read"}, file_tools={"Read", "Edit", "Write", "MultiEdit", "NotebookEdit"},
                       shell_tools={"Bash", "PowerShell"}, patch_tools=set(), normalize_names=False, claude_transcript=True)
# Names as opencode 1.x defines them; omO passes them to hooks in PascalCase, and key() makes both forms equal.
OPENCODE = Platform("opencode", "task-harness_{}", meta_tools={"skill", "todowrite", "todoread", "question"},
                    read_tools={"read"}, file_tools={"read", "edit", "write", "multiedit"},
                    shell_tools={"bash", "interactive_bash"}, patch_tools={"apply_patch", "patch"},
                    normalize_names=True, claude_transcript=False, invalid_tools={"invalid"})
PLATFORMS = {p.name: p for p in (CLAUDE_CODE, OPENCODE)}


def platform_of(name):
    if not name:
        return CLAUDE_CODE
    if name not in PLATFORMS:
        raise HarnessError(f"unknown platform '{name}'; expected one of {sorted(PLATFORMS)}")
    return PLATFORMS[name]

TEMPLATE_FILES = ["charter.md", "acceptance.json", "closure.json", "tools.json", "limits.md",
                  "recovery-log.md", "measurements.md", "lessons.md"]
APPEND_ONLY = ["recovery-log.md", "measurements.md", "lessons.md"]
# Written only by the harness (hooks, MCP server, CLI). Agents must not edit them directly.
PROTECTED_FILES = {"evidence.jsonl", "unknowns.jsonl", "state.json", "calls.jsonl", "hook.log",
                   "final-report.json", ".lock"}
PROTECTED_DIRS = {"frozen", ".snapshots"}
REQUIRED_FILES = {
    "small": ["charter.md", "acceptance.json"],
    "medium": ["charter.md", "acceptance.json", "tools.json", "recovery-log.md"],
    "long": ["charter.md", "acceptance.json", "tools.json", "recovery-log.md", "limits.md",
             "measurements.md", "lessons.md"],
}
REQUIRED_CHARTER_SECTIONS = {"small": [1, 3], "medium": [1, 3, 5, 7], "long": [1, 2, 3, 4, 5, 6, 7, 8, 9, 11]}
# Hook commands default to a 60 s timeout; waiting up to 20 s for the ledger lock leaves room for the write.
LOCK_TIMEOUT_S = 20
LOCK_STALE_S = 120

EV_RE = re.compile(r"\bev_[0-9a-f]{64}\b")
UNK_RE = re.compile(r"\bunk_[0-9a-f]{64}\b")
PH_RE = re.compile(r"\{\{[^{}]*\}\}")

NEXT_ACTION = {
    "unfilled_placeholder": "{{...}} 칸을 채운다. 근거가 없으면 unknown이라고 적는다.",
    "unknown_evidence": "장부에 있는 ev_ ID를 쓴다. 관찰 근거는 도구를 실행하면 hook이 기록한다.",
    "unknown_unknown": "unknowns.jsonl에 있는 unk_ ID를 쓴다.",
    "evidence_id_mismatch": "evidence.jsonl을 직접 고치지 않는다. 원래 내용으로 되돌린다.",
    "evidence_unauthenticated": "evidence.jsonl은 hook과 MCP 서버만 쓴다. 직접 추가한 줄을 지운다.",
    "observed_without_hook": "관찰(observed) 근거는 hook이 실제 도구 실행에서만 만든다. 도구를 실행해서 근거를 얻는다.",
    "unknown_chain_broken": "unknowns.jsonl을 직접 고치지 않는다. 변경은 unknown_update로만 한다.",
    "acceptance_changed_without_revision": "변경을 되돌리거나 acceptance_freeze(revise=true, reason)로 기록한다.",
    "acceptance_not_frozen": "실행 전에 acceptance_freeze로 완료 기준을 동결한다.",
    "acceptance_self_approved": "완료 기준을 쓴 에이전트가 아닌 사용자나 별도 에이전트의 검토를 받는다.",
    "append_only_violation": "고친 줄을 되돌린다. 의도한 수정이면 harness.py accept-edit로 이유를 기록한다.",
    "unaudited_tool": "tools.json에 도구를 등록한다.",
    "uncacheable_tool_marked_cacheable": "cacheable을 false로 바꾸거나 효과와 stateful 값을 다시 확인한다.",
    "unjustified_limit": "근거를 measured:ev_... / format: / protocol: / authority: 중 하나로 적는다.",
    "required_question_open": "질문에 답하거나, 완료가 아니라 미완료로 보고한다(declare_incomplete).",
    "no_binding": "closure.json bindings에 이 의무의 결과를 기록한다.",
    "owner_digest_missing": "file_digest 도구로 산출물의 sha256을 구해 owner.owner_sha256에 적는다.",
    "verifier_not_pass": "검증을 통과시키거나 의무를 열린 채로 보고한다.",
    "stage_check_missing": "closure.json stage_results에 이 체크의 결과를 한 번 기록한다.",
    "stage_check_not_pass": "fail / unknown / unsupported / truncated / skipped는 pass로 바꿀 수 없다. 원인을 해결하거나 미완료로 보고한다.",
    "duplicate_json_key": "같은 키를 두 번 쓰지 않는다. 앞의 값이 조용히 사라진다.",
}


class HarnessError(Exception):
    pass


# ---------------------------------------------------------------- utilities

def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def hdir(root):
    return Path(root) / HARNESS_DIR


def _reject_duplicates(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise HarnessError(f"duplicate JSON key '{k}'")
        out[k] = v
    return out


def load_json(path):
    """Strict JSON: duplicate keys are rejected instead of silently keeping the last value."""
    with open(path, encoding="utf-8") as f:
        try:
            return json.load(f, object_pairs_hook=_reject_duplicates)
        except json.JSONDecodeError as exc:
            raise HarnessError(f"{Path(path).name}: invalid JSON ({exc})")


def write_json(path, value):
    tmp = Path(str(path) + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read().replace("\r\n", "\n")


def read_jsonl(path):
    if not Path(path).exists():
        return []
    records = []
    with open(path, encoding="utf-8") as f:
        for number, line in enumerate(f, 1):
            if line.strip():
                try:
                    records.append(json.loads(line, object_pairs_hook=_reject_duplicates))
                except json.JSONDecodeError as exc:
                    raise HarnessError(f"{Path(path).name}:{number}: invalid JSON ({exc})")
    return records


def append_jsonl(path, value):
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(canonical(value) + "\n")


def strip_doc(value):
    if isinstance(value, dict):
        return {k: strip_doc(v) for k, v in value.items() if not k.startswith("_")}
    if isinstance(value, list):
        return [strip_doc(v) for v in value]
    return value


def is_ph(value):
    return isinstance(value, str) and PH_RE.search(value) is not None


def placeholders_in(value, path="$"):
    found = []
    if isinstance(value, dict):
        for k, v in value.items():
            if is_ph(k):
                found.append(f"{path}.{k}")
            found.extend(placeholders_in(v, f"{path}.{k}"))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            found.extend(placeholders_in(v, f"{path}[{i}]"))
    elif is_ph(value):
        found.append(path)
    return found


def json_pointer(document, pointer):
    if pointer == "":
        return True, document
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        return False, None
    current = document
    for raw in pointer[1:].split("/"):
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict) and token in current:
            current = current[token]
        elif isinstance(current, list) and token.isdigit() and int(token) < len(current):
            current = current[int(token)]
        else:
            return False, None
    return True, current


def same_json(a, b):
    return canonical(a) == canonical(b)


def is_subsequence(needle, haystack):
    it = iter(haystack)
    return all(any(item == candidate for candidate in it) for item in needle)


def find_root(start):
    """Walk up from start to the directory that holds .harness/state.json."""
    if not start:
        return None
    p = Path(start).resolve()
    for candidate in [p, *p.parents]:
        if (candidate / HARNESS_DIR / "state.json").is_file():
            return candidate
    return None


def path_in_harness(root, file_path):
    """Return the path relative to .harness/ when file_path lies inside it, else None."""
    if not file_path:
        return None
    try:
        p = Path(file_path)
        if not p.is_absolute():
            p = Path(root) / p
        return p.resolve().relative_to(hdir(root).resolve())
    except (ValueError, OSError):
        return None


def is_protected(rel):
    if rel is None:
        return False
    parts = rel.parts
    return bool(parts) and (parts[0] in PROTECTED_FILES or parts[0] in PROTECTED_DIRS)


# ---------------------------------------------------------------- state, key, lock

def load_state(root):
    path = hdir(root) / "state.json"
    if not path.exists():
        raise HarnessError(f"{hdir(root)} is not initialised; call harness_init first")
    return load_json(path)


def save_state(root, state):
    write_json(hdir(root) / "state.json", state)


def key_dir():
    return Path(os.environ.get("TASK_HARNESS_KEY_DIR") or (Path.home() / ".task-harness" / "keys"))


def load_key(state):
    path = key_dir() / f"{state['harness_id']}.key"
    if not path.exists():
        raise HarnessError(f"signing key not found: {path}")
    return bytes.fromhex(path.read_text(encoding="utf-8").strip())


def mac_of(key, record):
    body = {k: v for k, v in record.items() if k != "mac"}
    return hmac.new(key, canonical(body).encode("utf-8"), hashlib.sha256).hexdigest()


class LedgerLock:
    def __init__(self, root):
        self.path = hdir(root) / ".lock"

    def __enter__(self):
        deadline = time.monotonic() + LOCK_TIMEOUT_S
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.path) > LOCK_STALE_S:
                        os.remove(self.path)
                        continue
                except FileNotFoundError:
                    continue
                if time.monotonic() > deadline:
                    raise HarnessError("ledger lock is busy")
                time.sleep(0.05)

    def __exit__(self, *exc):
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass


def update_state(root, mutate):
    with LedgerLock(root):
        state = load_state(root)
        mutate(state)
        save_state(root, state)
        return state


def log_event(root, event):
    with open(hdir(root) / "hook.log", "a", encoding="utf-8", newline="\n") as f:
        f.write(canonical({"at": now(), **event}) + "\n")


def init_harness(root, size, platform=CLAUDE_CODE):
    if size not in SIZES:
        raise HarnessError(f"size must be one of {SIZES}")
    d = hdir(root)
    if d.exists() and any(d.iterdir()):
        raise HarnessError(f"{d} already exists. To resume, read its files instead of initialising again.")
    d.mkdir(parents=True, exist_ok=True)
    for name in TEMPLATE_FILES:
        shutil.copyfile(TEMPLATES / name, d / name)
    shutil.copyfile(platform.presets, d / "tool-presets.json")
    for name in ("evidence.jsonl", "unknowns.jsonl", "calls.jsonl", "hook.log"):
        (d / name).touch()
    harness_id = str(uuid.uuid4())
    kd = key_dir()
    kd.mkdir(parents=True, exist_ok=True)
    (kd / f"{harness_id}.key").write_text(secrets.token_hex(32), encoding="utf-8")
    save_state(root, {"harness_id": harness_id, "version": VERSION, "task_size": size, "created_at": now(),
                      "frozen": None, "log_edits": [], "declared_incomplete": None, "stop_blocks": 0,
                      "transcript_path": None, "session_id": None, "platform": platform.name})
    return {"root": str(Path(root).resolve()), "harness_dir": str(d.resolve()), "task_size": size,
            "platform": platform.name, "required_files": REQUIRED_FILES[size], "guides_dir": str(GUIDES)}


# ---------------------------------------------------------------- tools registry

def load_tools(root):
    path = hdir(root) / "tools.json"
    if not path.exists():
        return {}
    tools = strip_doc(load_json(path)).get("tools", {})
    return tools if isinstance(tools, dict) else {}


def registered_tool(tools, name, platform=CLAUDE_CODE):
    entry = tools.get(name)
    if entry is None and platform.normalize_names:
        matches = [k for k in tools if not k.startswith("_") and platform.key(k) == platform.key(name)]
        entry = tools[matches[0]] if len(matches) == 1 else None
    if entry is None or is_ph(name) or placeholders_in(entry):
        return None
    return entry


def tool_flags(entry):
    effects = entry.get("effects", {})
    unknown_effect = any(effects.get(k) == "unknown" for k in EFFECT_KEYS)
    domain = entry.get("domain_effects") or {}
    destructive = unknown_effect or any(effects.get(k) is True for k in DESTRUCTIVE_KEYS) or any(
        isinstance(v, dict) and v.get("destructive") and v.get("value") is not False for v in domain.values())
    read_only = not unknown_effect and not any(effects.get(k) is True for k in EFFECT_KEYS if k != "idempotent") and not any(
        isinstance(v, dict) and v.get("value") is not False for v in domain.values())
    return {"read_only": read_only, "destructive": destructive, "requires_user_approval": destructive,
            "idempotent": effects.get("idempotent") is True, "open_world": effects.get("launchesProcess") is True or effects.get("accessesNetwork") is True}


def live_availability(entry):
    """Recompute availability now: static declaration, then required executables and environment variables."""
    avail = entry.get("availability", {})
    static = avail.get("available")
    if static is False:
        return {"available": False, "reason": avail.get("reason"), "remediation": avail.get("remediation")}
    missing_exe = [x for x in entry.get("requires_executables") or [] if shutil.which(x) is None]
    if missing_exe:
        return {"available": False, "reason": f"executable not found on PATH: {', '.join(missing_exe)}",
                "remediation": avail.get("remediation")}
    missing_env = [x for x in entry.get("requires_env") or [] if not os.environ.get(x)]
    if missing_env:
        return {"available": False, "reason": f"environment variable not set: {', '.join(missing_env)}",
                "remediation": avail.get("remediation")}
    if static == "unknown":
        return {"available": "unknown", "reason": avail.get("reason") or "not verified", "remediation": avail.get("remediation")}
    return {"available": True, "reason": None, "remediation": None}


def capabilities(root):
    tools = load_tools(root)
    groups = {}
    unregistered = []
    for name, entry in tools.items():
        if registered_tool(tools, name) is None:
            unregistered.append(name)
            continue
        flags = tool_flags(entry)
        mode = os.environ.get("TASK_HARNESS_DESTRUCTIVE", "ask")
        approval = "not needed" if not flags["requires_user_approval"] else {
            "allow": "pre-approved by the operator (TASK_HARNESS_DESTRUCTIVE=allow); no prompt will appear",
            "deny": "denied by the operator (TASK_HARNESS_DESTRUCTIVE=deny)"}.get(mode, "the user is asked before each call")
        facts = {**live_availability(entry), **flags, "approval": approval,
                 "evidence_authority": entry.get("evidence_authority"),
                 "returns_external_content": entry.get("returns_external_content", True)}
        key = canonical(facts)
        groups.setdefault(key, {"names": [], **facts})["names"].append(name)
    return {"computed_at": now(), "groups": sorted(groups.values(), key=lambda g: g["names"][0]),
            "incomplete_entries": unregistered,
            "note": "Group names are the complete list of registered tools. A tool not listed here is not registered and will be denied."}


# ---------------------------------------------------------------- evidence

IDENTITY_KEYS = ("tool", "operation", "subject_unavailable_reason", "parameters", "result", "confidence", "authority",
                 "environment", "limitations", "coverage", "locations", "evidence_links", "untrusted_content", "truncated")


def evidence_identity(record):
    subject = record.get("subject")
    if subject is None:
        semantic_subject = None
    elif subject.get("digest"):
        semantic_subject = {"digest": subject["digest"]}
    else:
        semantic_subject = {"id": subject.get("id")}
    projection = {k: record.get(k) for k in IDENTITY_KEYS}
    projection["subject"] = semantic_subject
    return "ev_" + sha256_text(canonical(projection))


def environment_now():
    return {"platform": sys.platform, "isolation": "none"}


def file_subject(path):
    p = Path(path)
    if p.is_file():
        return {"id": str(p.resolve()), "digest": sha256_file(p), "display_path": str(p.resolve())}, None
    return None, f"file not present after the call: {path}"


def record_evidence(root, fields, provenance):
    """Append one evidence record. Returns (evidence_id, duplicate).

    Observed evidence is accepted only from hooks, which see the real tool input and output.
    Everything else must be a derivation or inference that links to recorded evidence."""
    state = load_state(root)
    key = load_key(state)
    record = {
        "tool": fields["tool"], "operation": fields["operation"],
        "subject": fields.get("subject"), "subject_unavailable_reason": fields.get("subject_unavailable_reason"),
        "parameters": fields.get("parameters") or {}, "result": fields.get("result"),
        "confidence": fields["confidence"], "authority": fields["authority"],
        "environment": fields.get("environment"), "limitations": fields.get("limitations") or [],
        "coverage": fields.get("coverage"), "locations": fields.get("locations") or [],
        "evidence_links": sorted(set(fields.get("evidence_links") or [])),
        "untrusted_content": bool(fields.get("untrusted_content", True)),
        "truncated": bool(fields.get("truncated", False)),
    }
    if record["subject"] is None and not record["subject_unavailable_reason"]:
        raise HarnessError("evidence without a subject needs subject_unavailable_reason")
    if record["confidence"] not in CONFIDENCES or record["authority"] not in AUTHORITIES:
        raise HarnessError("confidence or authority is not a known value")
    source = provenance.get("source", "")
    if not source.startswith("hook:"):
        if record["confidence"] == "observed":
            raise HarnessError("observed evidence is recorded only by hooks from real tool calls; run the tool instead")
        if record["authority"] != "analyst-inference":
            raise HarnessError("agent-authored evidence must use authority analyst-inference")
        if not record["evidence_links"]:
            raise HarnessError("a derivation or inference must link at least one recorded evidence ID")
    with LedgerLock(root):
        ledger = read_jsonl(hdir(root) / "evidence.jsonl")
        known = {r["evidence_id"] for r in ledger}
        missing = [e for e in record["evidence_links"] if e not in known]
        if missing:
            raise HarnessError(f"linked evidence not recorded: {missing}")
        evidence_id = evidence_identity(record)
        if evidence_id in known:
            return evidence_id, True
        full = {"evidence_id": evidence_id, **record, "provenance": provenance, "recorded_at": now()}
        full["mac"] = mac_of(key, full)
        append_jsonl(hdir(root) / "evidence.jsonl", full)
    return evidence_id, False


def list_evidence(root, tool=None, operation=None, offset=0, limit=None):
    rows = []
    for r in read_jsonl(hdir(root) / "evidence.jsonl"):
        if tool and r.get("tool") != tool:
            continue
        if operation and r.get("operation") != operation:
            continue
        subject = r.get("subject") or {}
        rows.append({"evidence_id": r["evidence_id"], "recorded_at": r.get("recorded_at"), "tool": r.get("tool"),
                     "operation": r.get("operation"), "authority": r.get("authority"), "confidence": r.get("confidence"),
                     "subject": subject.get("display_path") or subject.get("id"),
                     "source": (r.get("provenance") or {}).get("source"),
                     "result_chars": len(canonical(r.get("result"))), "untrusted_content": r.get("untrusted_content")})
    end = None if limit is None else offset + limit
    return {"total": len(rows), "offset": offset, "items": rows[offset:end],
            "next_offset": end if end is not None and end < len(rows) else None}


def view_evidence(root, evidence_id, pointer="", offset=0, length=4000):
    """Return part of a recorded result so large results need not enter the context whole."""
    for r in read_jsonl(hdir(root) / "evidence.jsonl"):
        if r["evidence_id"] == evidence_id:
            found, value = json_pointer(r.get("result"), pointer)
            if not found:
                raise HarnessError(f"pointer {pointer!r} does not exist in the result")
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1)
            chunk = text[offset:offset + length]
            meta = {k: r.get(k) for k in ("evidence_id", "tool", "operation", "authority", "confidence", "limitations",
                                          "coverage", "untrusted_content", "truncated", "recorded_at")}
            meta["subject"] = r.get("subject")
            return {"record": meta, "pointer": pointer, "offset": offset, "returned_chars": len(chunk),
                    "total_chars": len(text), "next_offset": offset + len(chunk) if offset + len(chunk) < len(text) else None,
                    "content": chunk}
    raise HarnessError(f"{evidence_id} is not in the evidence ledger")


# ---------------------------------------------------------------- unknowns

def stable_unknown_id(question, domain, scope_digest):
    return "unk_" + sha256_text(canonical({
        "domain": (domain or "").strip(),
        "question": re.sub(r"\s+", " ", question or "").strip(),
        "scope_digest": scope_digest,
    }))


def unknown_revision_digest(record):
    return sha256_text(canonical({k: v for k, v in record.items() if k not in ("revision_digest", "recorded_at", "mac")}))


def unknown_heads(records):
    heads = {}
    for r in records:
        heads[r["unknown_id"]] = r
    return heads


def validate_unknown(rec, evidence_ids, known_unknown_ids):
    errors = []
    if rec.get("unknown_id") != stable_unknown_id(rec.get("question", ""), rec.get("domain", ""), rec.get("scope_digest")):
        errors.append("unknown ID does not match its question, domain and scope")
    if not isinstance(rec.get("revision"), int) or rec["revision"] < 1:
        errors.append("revision must be an integer >= 1")
    elif (rec["revision"] == 1) != (rec.get("previous_revision_digest") is None):
        errors.append("only the first revision has no previous_revision_digest")
    if rec.get("status") not in UNKNOWN_STATUSES:
        errors.append(f"status must be one of {UNKNOWN_STATUSES}")
    if rec.get("severity") not in SEVERITIES:
        errors.append(f"severity must be one of {SEVERITIES}")
    if rec.get("required_confidence") not in CONFIDENCES:
        errors.append(f"required_confidence must be one of {CONFIDENCES}")
    if rec.get("required_authority") not in AUTHORITIES + [None]:
        errors.append(f"required_authority must be one of {AUTHORITIES} or null")
    if not (rec.get("question") or "").strip() or not (rec.get("domain") or "").strip():
        errors.append("question and domain must not be empty")
    if not (rec.get("change_reason") or "").strip():
        errors.append("change_reason must not be empty")
    resolution = rec.get("resolution")
    if (rec.get("status") == "resolved") != (resolution is not None):
        errors.append("only a resolved unknown has a resolution, and a resolved unknown must have one")
    if resolution is not None:
        if resolution.get("disposition") not in DISPOSITIONS:
            errors.append(f"resolution.disposition must be one of {DISPOSITIONS}")
        if not (resolution.get("rationale") or "").strip():
            errors.append("resolution.rationale must not be empty")
        if resolution.get("disposition") == "verified" and not resolution.get("evidence_ids"):
            errors.append("a verified resolution needs at least one evidence ID")
    supporting = rec.get("supporting_evidence_ids") or []
    contradicting = rec.get("contradicting_evidence_ids") or []
    if rec.get("status") == "contradicted" and not contradicting:
        errors.append("a contradicted unknown needs at least one contradicting evidence ID")
    for name, ids in (("supporting_evidence_ids", supporting), ("contradicting_evidence_ids", contradicting)):
        if len(ids) != len(set(ids)):
            errors.append(f"{name} has duplicates")
    if set(supporting) & set(contradicting):
        errors.append("the same evidence cannot both support and contradict")
    all_ev = supporting + contradicting + ((resolution or {}).get("evidence_ids") or []) + (rec.get("change_evidence_ids") or [])
    missing = [e for e in all_ev if e not in evidence_ids]
    if missing:
        errors.append(f"evidence not in ledger: {', '.join(missing)}")
    seen = set()
    for rel in rec.get("relationships") or []:
        if rel.get("type") not in RELATIONSHIP_TYPES:
            errors.append(f"relationship type must be one of {RELATIONSHIP_TYPES}")
        if rel.get("unknown_id") == rec.get("unknown_id"):
            errors.append("an unknown cannot relate to itself")
        elif rel.get("unknown_id") not in known_unknown_ids:
            errors.append(f"related unknown not recorded: {rel.get('unknown_id')}")
        key = (rel.get("type"), rel.get("unknown_id"))
        if key in seen:
            errors.append("relationships have duplicates")
        seen.add(key)
    for probe in rec.get("recommended_probes") or []:
        if not (probe.get("operation") or "").strip() or not (probe.get("rationale") or "").strip():
            errors.append("each recommended probe needs operation and rationale")
    return errors


def _commit_unknown(root, record, expected_head_revision):
    """Validate and append under the ledger lock, re-checking the head revision inside the lock."""
    state = load_state(root)
    key = load_key(state)
    with LedgerLock(root):
        d = hdir(root)
        heads = unknown_heads(read_jsonl(d / "unknowns.jsonl"))
        head = heads.get(record["unknown_id"])
        current = head["revision"] if head else None
        if current != expected_head_revision:
            raise HarnessError(f"revision-conflict: {record['unknown_id']} is at revision {current}, "
                               f"not {expected_head_revision}. Read the current record and retry with that revision.")
        evidence_ids = {r["evidence_id"] for r in read_jsonl(d / "evidence.jsonl")}
        errors = validate_unknown(record, evidence_ids, set(heads) | {record["unknown_id"]})
        if errors:
            raise HarnessError("unknown rejected: " + "; ".join(errors))
        record["revision_digest"] = unknown_revision_digest(record)
        record["recorded_at"] = now()
        record["mac"] = mac_of(key, record)
        append_jsonl(d / "unknowns.jsonl", record)
    return {"unknown_id": record["unknown_id"], "revision": record["revision"], "status": record["status"]}


def add_unknown(root, question, domain, required_confidence, scope=None, status="open", severity="medium",
                required_authority=None, required_environment=None, probes=None, relationships=None,
                supporting=None, contradicting=None, reason="initial record", change_evidence_ids=None):
    scope_digest = sha256_text(scope.strip()) if scope else None
    record = {
        "unknown_id": stable_unknown_id(question, domain, scope_digest), "revision": 1, "previous_revision_digest": None,
        "scope": scope, "scope_digest": scope_digest, "question": question, "domain": domain,
        "status": status, "severity": severity,
        "supporting_evidence_ids": sorted(set(supporting or [])),
        "contradicting_evidence_ids": sorted(set(contradicting or [])),
        "required_authority": required_authority, "required_confidence": required_confidence,
        "required_environment": required_environment,
        "recommended_probes": probes or [], "relationships": relationships or [],
        "resolution": None, "change_reason": reason, "change_evidence_ids": sorted(set(change_evidence_ids or [])),
    }
    if status == "resolved":
        raise HarnessError("a new unknown cannot start resolved")
    return _commit_unknown(root, record, None)


def update_unknown(root, unknown_id, expected_revision, reason, status=None, severity=None, support=None,
                   contradict=None, probes=None, relationships=None, resolve=None, rationale=None,
                   resolution_evidence=None, change_evidence_ids=None):
    heads = unknown_heads(read_jsonl(hdir(root) / "unknowns.jsonl"))
    head = heads.get(unknown_id)
    if head is None:
        raise HarnessError(f"{unknown_id} is not recorded")
    record = {k: v for k, v in head.items() if k not in ("revision_digest", "recorded_at", "mac")}
    record["revision"] = head["revision"] + 1
    record["previous_revision_digest"] = head["revision_digest"]
    record["change_reason"] = reason
    record["change_evidence_ids"] = sorted(set(change_evidence_ids or []))
    if severity:
        record["severity"] = severity
    for values, key in ((support, "supporting_evidence_ids"), (contradict, "contradicting_evidence_ids")):
        for e in values or []:
            if e in record[key]:
                raise HarnessError(f"{e} is already in {key}")
            record[key] = sorted(record[key] + [e])
    record["recommended_probes"] = record.get("recommended_probes", []) + (probes or [])
    record["relationships"] = record.get("relationships", []) + (relationships or [])
    if resolve:
        record["resolution"] = {"disposition": resolve, "rationale": rationale or "",
                                "evidence_ids": sorted(set(resolution_evidence or []))}
        record["status"] = status or "resolved"
    elif status:
        record["status"] = status
        if status != "resolved":
            record["resolution"] = None
    return _commit_unknown(root, record, expected_revision)


def list_unknowns(root, status=None):
    heads = unknown_heads(read_jsonl(hdir(root) / "unknowns.jsonl"))
    return [{k: h.get(k) for k in ("unknown_id", "revision", "status", "severity", "domain", "question",
                                   "supporting_evidence_ids", "contradicting_evidence_ids", "resolution", "recommended_probes")}
            for uid, h in sorted(heads.items()) if not status or h["status"] == status]


# ---------------------------------------------------------------- acceptance

def acceptance_digest(root):
    return sha256_text(canonical(strip_doc(load_json(hdir(root) / "acceptance.json"))))


def validate_acceptance(acc, known_unknowns):
    errors = []
    phs = placeholders_in(acc)
    levels = acc.get("authority_levels")
    if not isinstance(levels, list) or not levels:
        errors.append(("invalid_acceptance", "authority_levels must be a non-empty list"))
        levels = []
    elif len(levels) != len(set(map(str, levels))):
        errors.append(("invalid_acceptance", "authority_levels has duplicates"))
    case_kinds = acc.get("case_kinds")
    if not isinstance(case_kinds, list) or not case_kinds:
        errors.append(("invalid_acceptance", "case_kinds must be a non-empty list"))
        case_kinds = []
    obligations = acc.get("obligations")
    if not isinstance(obligations, list):
        errors.append(("invalid_acceptance", "obligations must be a list"))
        obligations = []
    ids = [o.get("obligation_id") for o in obligations]
    if len(ids) != len(set(ids)):
        errors.append(("invalid_acceptance", "obligation_id values must be unique"))
    for o in obligations:
        oid = o.get("obligation_id")
        for key in ("obligation_id", "title", "area", "family"):
            if not isinstance(o.get(key), str) or not o.get(key).strip():
                errors.append(("invalid_acceptance", f"{oid}: {key} must be a non-empty string"))
        if not isinstance(o.get("target"), dict) or not o["target"].get("location"):
            errors.append(("invalid_acceptance", f"{oid}: target.location is required"))
        for key in ("required", "requires_contract"):
            if not isinstance(o.get(key), bool):
                errors.append(("invalid_acceptance", f"{oid}: {key} must be true or false"))
        kinds = o.get("required_case_kinds")
        if not isinstance(kinds, list) or not kinds:
            errors.append(("invalid_acceptance", f"{oid}: required_case_kinds must be a non-empty list"))
        else:
            bad = [k for k in kinds if k not in case_kinds and not is_ph(k)]
            if bad:
                errors.append(("invalid_acceptance", f"{oid}: case kinds not in case_kinds: {bad}"))
        for key in ("required_original_authority", "required_fixture_authority", "required_verifier_authority"):
            v = o.get(key)
            if not is_ph(v) and v not in levels:
                errors.append(("invalid_acceptance", f"{oid}: {key} '{v}' is not in authority_levels"))
        for dep in o.get("dependency_obligation_ids") or []:
            if dep == oid or dep not in ids:
                errors.append(("invalid_acceptance", f"{oid}: dependency '{dep}' is not another obligation"))
        for uid in o.get("residual_unknown_ids") or []:
            if not is_ph(uid) and uid not in known_unknowns:
                errors.append(("unknown_unknown", f"{oid}: residual unknown {uid} is not recorded"))
        if o.get("disposition") not in OBLIGATION_DISPOSITIONS:
            errors.append(("invalid_acceptance", f"{oid}: disposition must be one of {OBLIGATION_DISPOSITIONS}"))
    stages = acc.get("stages")
    if not isinstance(stages, list) or not stages:
        errors.append(("invalid_acceptance", "stages must be a non-empty list"))
        stages = []
    names = [s.get("stage") for s in stages]
    if len(names) != len(set(names)):
        errors.append(("invalid_acceptance", "stage names must be unique"))
    for s in stages:
        checks = s.get("required_checks")
        if not isinstance(checks, list) or not checks or len(checks) != len(set(checks)):
            errors.append(("invalid_acceptance", f"stage {s.get('stage')}: required_checks must be a non-empty list without duplicates"))
    if not isinstance(acc.get("fail_closed_extra"), list):
        errors.append(("invalid_acceptance", "fail_closed_extra must be a list"))
    claims = acc.get("claims", [])
    if not isinstance(claims, list):
        errors.append(("invalid_acceptance", "claims must be a list"))
        claims = []
    claim_ids = [c.get("id") for c in claims]
    if len(claim_ids) != len(set(claim_ids)):
        errors.append(("invalid_acceptance", "claim ids must be unique"))
    for c in claims:
        cid = c.get("id")
        exp = c.get("expected") or {}
        kind = exp.get("kind")
        if not is_ph(kind):
            if kind not in ("value", "condition"):
                errors.append(("invalid_acceptance", f"claim {cid}: expected.kind must be value or condition"))
            elif kind == "value" and ("value" not in exp or "check" in exp):
                errors.append(("invalid_acceptance", f"claim {cid}: kind value needs expected.value and no expected.check"))
            elif kind == "condition" and (not exp.get("check") or "value" in exp):
                errors.append(("invalid_acceptance", f"claim {cid}: kind condition needs expected.check and no expected.value"))
        src = c.get("source") or {}
        if not src.get("operation"):
            errors.append(("invalid_acceptance", f"claim {cid}: source.operation is required"))
        if not is_ph(src.get("authority")) and src.get("authority") not in AUTHORITIES:
            errors.append(("invalid_acceptance", f"claim {cid}: source.authority must be one of {AUTHORITIES}"))
        if not is_ph(src.get("confidence")) and src.get("confidence") not in CONFIDENCES:
            errors.append(("invalid_acceptance", f"claim {cid}: source.confidence must be one of {CONFIDENCES}"))
        sel = src.get("select")
        if not isinstance(sel, str) or (sel and not sel.startswith("/") and not is_ph(sel)):
            errors.append(("invalid_acceptance", f"claim {cid}: source.select must be a JSON Pointer such as /stdout"))
        elif sel == "/":
            errors.append(("invalid_acceptance", f"claim {cid}: source.select '/' selects the key \"\"; use \"\" for the whole result"))
    gate = acc.get("gate")
    if gate is not None:
        efa = gate.get("expected_first_action")
        if efa is not None and not isinstance(efa, str):
            errors.append(("invalid_acceptance", "gate.expected_first_action must be a string or null"))
        if not isinstance(gate.get("required_action_subsequence", []), list):
            errors.append(("invalid_acceptance", "gate.required_action_subsequence must be a list"))
    return errors, phs


def freeze_acceptance(root, approved_by, revise=False, reason=None):
    if not approved_by:
        raise HarnessError("approved_by is required: user, agent:<name>, or self")
    d = hdir(root)
    acc = strip_doc(load_json(d / "acceptance.json"))
    heads = unknown_heads(read_jsonl(d / "unknowns.jsonl"))
    errors, phs = validate_acceptance(acc, set(heads))
    if phs:
        errors.append(("unfilled_placeholder", "unfilled: " + ", ".join(phs)))
    if errors:
        raise HarnessError("acceptance.json cannot be frozen: " + "; ".join(f"{c}: {m}" for c, m in errors))
    digest = acceptance_digest(root)
    with LedgerLock(root):
        state = load_state(root)
        frozen = state.get("frozen")
        if revise:
            if not frozen:
                raise HarnessError("nothing to revise; freeze first without revise")
            if not (reason or "").strip():
                raise HarnessError("revise needs a reason")
            if digest == frozen["sha256"]:
                raise HarnessError("acceptance.json has not changed since the last freeze")
            frozen["revisions"].append({"previous_sha256": frozen["sha256"], "sha256": digest, "reason": reason,
                                        "approved_by": approved_by, "at": now()})
            frozen["sha256"] = digest
            frozen["approved_by"] = approved_by
        else:
            if frozen:
                raise HarnessError("acceptance.json is already frozen; to change it, edit it and freeze with revise=true and a reason")
            state["frozen"] = {"sha256": digest, "frozen_at": now(), "approved_by": approved_by, "revisions": []}
        (d / "frozen").mkdir(exist_ok=True)
        shutil.copyfile(d / "acceptance.json", d / "frozen" / f"acceptance.{digest[:12]}.json")
        save_state(root, state)
    return {"sha256": digest, "approved_by": approved_by, "revision": len(state["frozen"]["revisions"]),
            "warning": "approved by the agent that wrote it; ask the user or a separate agent to review" if approved_by == "self" else None}


def declare_incomplete(root, reason):
    if not (reason or "").strip():
        raise HarnessError("reason is required")
    update_state(root, lambda s: s.__setitem__("declared_incomplete", {"reason": reason, "at": now()}))
    return {"declared_incomplete": True, "reason": reason,
            "note": "Stopping is now allowed. Report the work as incomplete and list what remains open."}


# ---------------------------------------------------------------- markdown parsing

def visible_lines(text):
    """Lines with HTML comments and fenced code blanked out, so templates' examples are ignored."""
    out = []
    in_comment = in_fence = False
    for line in text.split("\n"):
        stripped = line.strip()
        if in_fence:
            if stripped.startswith("```"):
                in_fence = False
            out.append("")
            continue
        if in_comment:
            if "-->" in line:
                in_comment = False
            out.append("")
            continue
        if stripped.startswith("```"):
            in_fence = True
            out.append("")
            continue
        if "<!--" in line:
            if "-->" not in line[line.index("<!--"):]:
                in_comment = True
            out.append("")
            continue
        out.append(line)
    return out


def md_sections(text):
    sections = {}
    current = None
    for line in visible_lines(text):
        m = re.match(r"^## (\d+)\.", line)
        if m:
            current = int(m.group(1))
            sections[current] = []
            continue
        if line.startswith("## "):
            current = None
            continue
        if current is not None:
            sections[current].append(line)
    return sections


def md_table(lines):
    rows = [l.strip() for l in lines if l.strip().startswith("|")]
    if len(rows) < 2:
        return []

    def split(r):
        return [c.strip() for c in r.strip().strip("|").split("|")]

    header = split(rows[0])
    table = []
    for row in rows[1:]:
        cells = split(row)
        if all(re.fullmatch(r":?-{3,}:?", c) for c in cells if c):
            continue
        table.append(dict(zip(header, cells + [""] * (len(header) - len(cells)))))
    return table


def md_entries(text):
    entries = []
    current = None
    for number, line in enumerate(visible_lines(text), 1):
        m = re.match(r"^### (폐기 )?([A-Z])-(\d+)\b(.*)$", line)
        if m:
            current = {"retire": bool(m.group(1)), "kind": m.group(2), "id": f"{m.group(2)}-{m.group(3)}",
                       "title": m.group(4).strip(), "line": number, "fields": {}}
            entries.append(current)
            continue
        if line.startswith("## ") or line.startswith("### "):
            current = None
            continue
        if current is not None:
            fm = re.match(r"^- ([^:]+):\s*(.*)$", line)
            if fm:
                current["fields"][fm.group(1).strip()] = fm.group(2).strip()
    return entries


# ---------------------------------------------------------------- transcript gate

SKILL_MARKERS = ["/.claude/skills/task-harness/", "/.opencode/skills/task-harness/"]


def path_in_skill(file_path):
    """True when file_path points into this skill's own folders (SKILL.md, core guides and templates)."""
    if not file_path:
        return False
    text = str(file_path).replace("\\", "/").lower()
    if not Path(file_path).is_absolute():
        return False
    if any(m in text for m in SKILL_MARKERS):
        return True
    try:
        Path(file_path).resolve().relative_to(REPO_DIR.resolve())
        return True
    except (ValueError, OSError):
        return False


def file_target(tool_input):
    return tool_input.get("file_path") or tool_input.get("notebook_path")


def is_task_action(root, tool_name, tool_input, platform=CLAUDE_CODE):
    """Calls that operate the harness or the agent itself are not task actions and are not recorded as evidence."""
    tool_input = tool_input or {}
    if not tool_name or platform.is_harness_tool(tool_name) or platform.is_meta(tool_name) or platform.is_invalid(tool_name):
        return False
    if platform.is_file(tool_name):
        target = file_target(tool_input)
        if path_in_harness(root, target) is not None or path_in_skill(target):
            return False
    if platform.is_shell(tool_name):
        command = (tool_input.get("command") or "").replace("\\", "/")
        if ".harness/" in command or "skills/task-harness" in command or REPO_DIR.as_posix() in command:
            return False
    return True


def hook_gate(root, transcript_path=None, platform=CLAUDE_CODE):
    """Count actions from what the PreToolUse hook saw, not from the agent's own report."""
    names, keys, denied, passed_ids = [], [], [], {}
    finished, invalid = set(), 0
    for c in read_jsonl(hdir(root) / "calls.jsonl"):
        if c.get("event") in ("post", "failure"):
            finished.add(c.get("tool_use_id"))
        if c.get("event") == "pre" and platform.is_invalid(c.get("tool_name")):
            invalid += 1
        if c.get("event") != "pre" or not c.get("task_action"):
            continue
        if c.get("decision") == "deny":
            denied.append(c["tool_name"])
            continue
        names.append(c["tool_name"])
        keys.append(c["input_key"])
        if c.get("tool_use_id"):
            passed_ids[c["tool_use_id"]] = c["tool_name"]
    seen, repeated = set(), 0
    for k in keys:
        if k in seen:
            repeated += 1
        seen.add(k)
    without_result = [n for i, n in passed_ids.items() if i not in finished]
    gate = {"measured_by": "hook-log:calls.jsonl", "first_action": names[0] if names else None,
            "clarification_passed": not names, "repeated_call_count": repeated, "action_sequence": names,
            "denied_calls": denied, "calls_without_result": without_result, "input_validation_failure_count": None,
            "limitations": ["counting starts when .harness/ exists; calls made before harness_init are not seen by the hooks"]}
    if without_result:
        gate["limitations"].append(
            f"{len(without_result)} allowed call(s) have no recorded result ({', '.join(without_result[:8])}); "
            + ("opencode's omO bridge runs no hook when a tool fails, so these calls most likely failed or were interrupted"
               if platform is OPENCODE else "the tool was interrupted or the post hook did not run"))
    if platform.invalid_tools:
        gate["input_validation_failure_count"] = invalid
        gate["limitations"].append(f"input_validation_failure_count counts the calls {platform.name} reported through its "
                                   f"'{', '.join(sorted(platform.invalid_tools))}' tool (unknown tool name or arguments that fail the schema)")
        return gate
    if not platform.claude_transcript:
        gate["limitations"].append(f"{platform.name} has no readable transcript for hooks; input validation failures were not counted")
        return gate
    if transcript_path and Path(transcript_path).is_file():
        try:
            gate["input_validation_failure_count"] = transcript_gate(root, transcript_path)["input_validation_failure_count"]
            gate["limitations"].append("input_validation_failure_count is read from the Claude Code transcript, whose format is internal and undocumented")
        except (OSError, ValueError) as exc:
            gate["limitations"].append(f"transcript could not be read: {exc}")
    else:
        gate["limitations"].append("no transcript; input validation failures are not visible to hooks and were not counted")
    return gate


def transcript_gate(root, transcript_path):
    """Best-effort count from the Claude Code transcript (internal format; used only for validation failures)."""
    names, keys, calls = [], [], []
    errors = {}
    with open(transcript_path, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            content = (obj.get("message") or {}).get("content")
            if not isinstance(content, list):
                continue
            for c in content:
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "tool_use":
                    calls.append((c.get("id"), c.get("name"), c.get("input") or {}))
                elif c.get("type") == "tool_result" and c.get("is_error"):
                    body = c.get("content")
                    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
                    errors[c.get("tool_use_id")] = text
    validation_failures = 0
    for call_id, name, inp in calls:
        if "InputValidationError" in errors.get(call_id, ""):
            validation_failures += 1
        if not name or CLAUDE_CODE.is_harness_tool(name) or CLAUDE_CODE.is_meta(name):
            continue
        if CLAUDE_CODE.is_file(name) and path_in_harness(root, file_target(inp)) is not None:
            continue
        names.append(name)
        keys.append(canonical([name, inp]))
    seen, repeated = set(), 0
    for k in keys:
        if k in seen:
            repeated += 1
        seen.add(k)
    return {"measured_by": f"transcript:{transcript_path}", "first_action": names[0] if names else None,
            "clarification_passed": not names, "repeated_call_count": repeated,
            "input_validation_failure_count": validation_failures, "action_sequence": names,
            "tool_errors": len(errors)}


# ---------------------------------------------------------------- check

class Report:
    def __init__(self):
        self.findings = []

    def add(self, severity, file, code, detail, evidence_ids=None, stage=None):
        self.findings.append({"severity": severity, "file": file, "stage": stage, "reason_code": code,
                              "detail": detail, "evidence_ids": evidence_ids or [], "next_action": NEXT_ACTION.get(code)})

    def error(self, *a, **k):
        self.add("error", *a, **k)

    def warn(self, *a, **k):
        self.add("warning", *a, **k)

    def pending(self, final, *a, **k):
        self.add("error" if final else "warning", *a, **k)

    @property
    def errors(self):
        return [f for f in self.findings if f["severity"] == "error"]


def _safe_load(report, path, name):
    try:
        return load_json(path)
    except HarnessError as exc:
        code = "duplicate_json_key" if "duplicate JSON key" in str(exc) else "invalid_json"
        report.error(name, code, str(exc))
        return None


def check_ids_in_text(report, name, text, evidence_ids, unknown_ids):
    body = "\n".join(visible_lines(text))
    for e in sorted(set(EV_RE.findall(body)) - evidence_ids):
        report.error(name, "unknown_evidence", f"{e} is not in the evidence ledger")
    for u in sorted(set(UNK_RE.findall(body)) - unknown_ids):
        report.error(name, "unknown_unknown", f"{u} is not in unknowns.jsonl")


def check_evidence_ledger(report, records, key):
    seen = set()
    for r in records:
        eid = r.get("evidence_id")
        if evidence_identity(r) != eid:
            report.error("evidence.jsonl", "evidence_id_mismatch", f"{eid}: content does not match its ID")
        if key is None or not hmac.compare_digest(r.get("mac") or "", mac_of(key, r)):
            report.error("evidence.jsonl", "evidence_unauthenticated", f"{eid}: signature missing or invalid; the record was not written by the harness")
        if eid in seen:
            report.error("evidence.jsonl", "duplicate_evidence_record", f"{eid} appears more than once")
        if r.get("authority") not in AUTHORITIES or r.get("confidence") not in CONFIDENCES:
            report.error("evidence.jsonl", "invalid_evidence", f"{eid}: authority or confidence is not a known value")
        source = (r.get("provenance") or {}).get("source", "")
        if r.get("confidence") == "observed" and not source.startswith("hook:"):
            report.error("evidence.jsonl", "observed_without_hook", f"{eid}: observed evidence not produced by a hook")
        if not source.startswith("hook:") and not r.get("evidence_links"):
            report.error("evidence.jsonl", "derivation_without_links", f"{eid}: agent-authored evidence links no recorded evidence")
        for link in r.get("evidence_links") or []:
            if link not in seen:
                report.error("evidence.jsonl", "unknown_evidence", f"{eid} links to {link}, which is not recorded before it")
        seen.add(eid)


def check_unknown_chains(report, records, evidence_ids, key):
    by_id = {}
    for r in records:
        by_id.setdefault(r.get("unknown_id"), []).append(r)
    all_ids = set(by_id)
    for uid, revisions in by_id.items():
        previous = None
        for expected_rev, r in enumerate(revisions, 1):
            if r.get("revision") != expected_rev:
                report.error("unknowns.jsonl", "unknown_chain_broken", f"{uid}: revision {r.get('revision')} where {expected_rev} was expected")
            if unknown_revision_digest(r) != r.get("revision_digest"):
                report.error("unknowns.jsonl", "unknown_chain_broken", f"{uid} revision {r.get('revision')}: content does not match revision_digest")
            if key is None or not hmac.compare_digest(r.get("mac") or "", mac_of(key, r)):
                report.error("unknowns.jsonl", "unknown_unauthenticated", f"{uid} revision {r.get('revision')}: signature missing or invalid")
            if r.get("previous_revision_digest") != (previous["revision_digest"] if previous else None):
                report.error("unknowns.jsonl", "unknown_chain_broken", f"{uid} revision {r.get('revision')}: previous_revision_digest does not match")
            for problem in validate_unknown(r, evidence_ids, all_ids):
                report.error("unknowns.jsonl", "invalid_unknown", f"{uid} revision {r.get('revision')}: {problem}")
            previous = r


def check_append_only(report, root):
    d = hdir(root)
    snaps = d / ".snapshots"
    snaps.mkdir(exist_ok=True)
    for name in APPEND_ONLY:
        path = d / name
        if not path.exists():
            continue
        current = read_text(path)
        snap = snaps / name
        if snap.exists() and not current.startswith(read_text(snap).rstrip()):
            report.error(name, "append_only_violation", "existing lines were changed or removed; this file only accepts additions")
            continue
        snap.write_text(current, encoding="utf-8", newline="\n")


def check_charter(report, text, size, final):
    sections = md_sections(text)
    for number in REQUIRED_CHARTER_SECTIONS[size]:
        lines = sections.get(number)
        if lines is None:
            report.error("charter.md", "missing_section", f"section {number} is missing")
            continue
        if PH_RE.search("\n".join(lines)):
            report.pending(final, "charter.md", "unfilled_placeholder", f"section {number} still has {{{{...}}}} fields")
    info = {row.get("항목"): row.get("값") for row in md_table(sections.get(1, []))}
    declared = info.get("task_size", "")
    if declared and not is_ph(declared) and declared != size:
        report.error("charter.md", "task_size_mismatch", f"charter says '{declared}' but the harness was initialised as '{size}'")
    questions = [q for q in md_table(sections.get(3, [])) if not is_ph(q.get("질문", ""))]
    if final and not questions:
        report.error("charter.md", "no_questions", "section 3 has no filled question")
    for q in questions:
        status = q.get("상태", "")
        if status not in QUESTION_STATUSES:
            report.error("charter.md", "invalid_question_status", f"{q.get('ID')}: status '{status}' is not one of {QUESTION_STATUSES}")
        if final and q.get("필수", "").lower() in ("yes", "y", "예", "필수") and status != "answered":
            report.error("charter.md", "required_question_open", f"{q.get('ID')} is {status}: {q.get('질문')}")


def check_tools(report, tools, required, final, evidence_records, size, platform=CLAUDE_CODE):
    approvals = []
    for name, t in tools.items():
        if is_ph(name):
            if required:
                report.pending(final, "tools.json", "unfilled_placeholder", "the template tool entry has not been replaced")
            continue
        phs = placeholders_in(t)
        if phs:
            if required:
                report.pending(final, "tools.json", "unfilled_placeholder", f"{name}: {', '.join(phs)}")
            continue
        effects = t.get("effects", {})
        for k in EFFECT_KEYS:
            if effects.get(k) not in (True, False, "unknown"):
                report.error("tools.json", "invalid_tools", f"{name}: effects.{k} must be true, false or \"unknown\"")
        for dname, dval in (t.get("domain_effects") or {}).items():
            if not isinstance(dval, dict) or dval.get("value") not in (True, False, "unknown") or not isinstance(dval.get("destructive"), bool):
                report.error("tools.json", "invalid_tools", f"{name}: domain_effects.{dname} needs value and destructive")
        if not isinstance(t.get("returns_external_content"), bool):
            report.error("tools.json", "invalid_tools", f"{name}: returns_external_content must be true or false")
        if t.get("evidence_authority") not in AUTHORITIES:
            report.error("tools.json", "invalid_tools", f"{name}: evidence_authority must be one of {AUTHORITIES}")
        if not isinstance(t.get("enumerates", False), bool):
            report.error("tools.json", "invalid_tools", f"{name}: enumerates must be true or false")
        avail = t.get("availability", {})
        if avail.get("available") not in (True, False, "unknown"):
            report.error("tools.json", "invalid_tools", f"{name}: availability.available must be true, false or \"unknown\"")
        elif avail.get("available") is not True and not avail.get("reason"):
            report.error("tools.json", "invalid_tools", f"{name}: availability.reason is required when the tool is not available")
        cache = t.get("cache", {})
        if not isinstance(cache.get("cacheable"), bool) or not isinstance(cache.get("stateful"), bool):
            report.error("tools.json", "invalid_tools", f"{name}: cache.cacheable and cache.stateful must be true or false")
        elif cache["cacheable"] and (cache["stateful"] or any(effects.get(k) is not False for k in UNCACHEABLE_KEYS)):
            report.error("tools.json", "uncacheable_tool_marked_cacheable", f"{name}: stateful or has target/filesystem/destructive/shared-state effects")
        if tool_flags(t)["requires_user_approval"]:
            approvals.append(name)
    for r in evidence_records:
        if (r.get("provenance") or {}).get("source", "").startswith("hook:") and \
                registered_tool(tools, r.get("tool"), platform) is None:
            (report.error if size in ("medium", "long") else report.warn)(
                "evidence.jsonl", "unaudited_tool", f"{r['evidence_id']} was produced by '{r.get('tool')}', which is not in tools.json")
    return approvals


def check_limits(report, text, required, final, evidence_ids):
    for row in md_table(md_sections(text).get(1, [])):
        basis = row.get("근거", "")
        if any(is_ph(v) for v in row.values()):
            if required:
                report.pending(final, "limits.md", "unfilled_placeholder", f"limit '{row.get('이름')}' has unfilled fields")
            continue
        m = re.match(r"^measured:(ev_[0-9a-f]{64})", basis)
        if m:
            if m.group(1) not in evidence_ids:
                report.error("limits.md", "unknown_evidence", f"limit '{row.get('이름')}' cites {m.group(1)}, which is not recorded")
        elif not re.match(r"^(format|protocol|authority):\s*\S", basis):
            report.error("limits.md", "unjustified_limit", f"limit '{row.get('이름')}' basis '{basis}' is not a measurement, format, protocol or authority constraint")


def _filled(entry, key):
    value = entry["fields"].get(key, "")
    return bool(value) and not is_ph(value)


def check_logs(report, d):
    if (d / "recovery-log.md").exists():
        for e in md_entries(read_text(d / "recovery-log.md")):
            if e["kind"] != "R":
                continue
            cls = e["fields"].get("분류", "")
            if cls not in RECOVERY_CLASSES and not re.match(r"^other:\s*\S", cls):
                report.error("recovery-log.md", "invalid_recovery_entry", f"{e['id']}: 분류 '{cls}' is not a known class or other:<description>")
            for key in ("관찰", "다음 행동", "하지 않은 것과 이유"):
                if not _filled(e, key):
                    report.error("recovery-log.md", "invalid_recovery_entry", f"{e['id']}: '{key}' is empty")
    if (d / "measurements.md").exists():
        for e in md_entries(read_text(d / "measurements.md")):
            if e["kind"] == "C":
                if not _filled(e, "주장할 수 없는 것"):
                    report.error("measurements.md", "missing_self_limitation", f"{e['id']}: '주장할 수 없는 것' is empty")
                verdict = e["fields"].get("판정", "")
                if verdict not in CHECKPOINT_VERDICTS:
                    report.error("measurements.md", "invalid_checkpoint", f"{e['id']}: 판정 must be one of {CHECKPOINT_VERDICTS}")
                count = e["fields"].get("관측 횟수", "")
                if not count.isdigit():
                    report.error("measurements.md", "invalid_checkpoint", f"{e['id']}: 관측 횟수 must be an integer")
                elif verdict == "established" and int(count) < 2:
                    report.warn("measurements.md", "single_observation", f"{e['id']}: established from {count} observation(s)")
                if not EV_RE.search(e["fields"].get("근거", "")):
                    report.error("measurements.md", "measurement_without_evidence", f"{e['id']}: 근거 has no ev_ ID")
            elif e["kind"] == "N":
                if not EV_RE.search(e["fields"].get("근거", "")):
                    report.error("measurements.md", "measurement_without_evidence", f"{e['id']}: 근거 has no ev_ ID")
                if e["fields"].get("결론", "") not in NEGATIVE_CONCLUSIONS:
                    report.error("measurements.md", "invalid_checkpoint", f"{e['id']}: 결론 must be one of {NEGATIVE_CONCLUSIONS}")
    if (d / "lessons.md").exists():
        entries = md_entries(read_text(d / "lessons.md"))
        recorded = {e["id"] for e in entries if not e["retire"]}
        for e in entries:
            if e["retire"]:
                if e["id"] not in recorded:
                    report.error("lessons.md", "invalid_lesson", f"폐기 {e['id']}: no such entry")
                if not _filled(e, "이유"):
                    report.error("lessons.md", "invalid_lesson", f"폐기 {e['id']}: '이유' is empty")
            elif e["kind"] == "L":
                if not EV_RE.search(e["fields"].get("근거", "")):
                    report.error("lessons.md", "lesson_without_evidence", f"{e['id']}: a lesson needs at least one ev_ ID")
                for key in ("관찰", "다음 작업에 적용할 규칙", "적용 범위", "폐기 조건"):
                    if not _filled(e, key):
                        report.error("lessons.md", "invalid_lesson", f"{e['id']}: '{key}' is empty")
            elif e["kind"] == "K":
                if not _filled(e, "근거"):
                    report.error("lessons.md", "lesson_without_evidence", f"{e['id']}: 근거 is empty")
                if e["fields"].get("확실도", "") not in CONFIDENCES:
                    report.error("lessons.md", "invalid_lesson", f"{e['id']}: 확실도 must be one of {CONFIDENCES}")


def cited_evidence(clo):
    ids = set()
    for b in clo.get("bindings", []):
        for x in b.get("original_cases", []) + b.get("fixtures", []):
            ids.update(x.get("evidence_ids") or ([x["evidence_id"]] if x.get("evidence_id") else []))
        if (b.get("verifier") or {}).get("result_evidence_id"):
            ids.add(b["verifier"]["result_evidence_id"])
    for r in clo.get("stage_results", []) + clo.get("fail_closed_review", []):
        ids.update(r.get("evidence_ids") or [])
    for c in clo.get("claims", []):
        if c.get("evidence_id"):
            ids.add(c["evidence_id"])
    return ids


def evaluate_completion(report, acc, clo, evidence, unknown_head, root, state):
    summary = {"obligations": {}, "stages": "not_evaluated", "claims": "not_assessed", "gate": "not_evaluated"}
    computed_gate = None
    platform = platform_of(state.get("platform"))
    if any(c.get("event") == "pre" for c in read_jsonl(hdir(root) / "calls.jsonl")):
        computed_gate = hook_gate(root, state.get("transcript_path"), platform)
        summary["process"] = computed_gate
    skip_gate_placeholders = acc.get("gate") is None or computed_gate is not None
    for p in placeholders_in({k: v for k, v in clo.items() if k != "gate" or not skip_gate_placeholders}):
        report.error("closure.json", "unfilled_placeholder", p)
    levels = {name: i for i, name in enumerate(acc.get("authority_levels", []))}

    def rank(a):
        return levels.get(a, -1)

    def ev(e):
        return e in evidence

    bindings, owners = {}, {}
    for b in clo.get("bindings", []):
        oid = b.get("obligation_id")
        if oid in bindings:
            report.error("closure.json", "duplicate_binding", f"{oid} has more than one binding")
        bindings[oid] = b
        owner_key = ((b.get("owner") or {}).get("path"), (b.get("owner") or {}).get("symbol"))
        owners.setdefault(owner_key, []).append(oid)
    for owner_key, oids in owners.items():
        if owner_key[0] and len(oids) > 1:
            report.error("closure.json", "duplicate_owner", f"{owner_key[0]}:{owner_key[1]} is claimed by {oids}; one owner closes one obligation")
    contradicted = {}
    for c in clo.get("contradictions", []):
        contradicted.setdefault(c.get("obligation_id"), []).extend(c.get("evidence_ids", []))
        for e in c.get("evidence_ids", []):
            if not ev(e):
                report.error("closure.json", "unknown_evidence", f"contradiction cites {e}, which is not recorded")

    obligations = acc.get("obligations", [])
    if not any(o.get("required") for o in obligations):
        report.error("acceptance.json", "no_required_obligation", "at least one required obligation is needed before completion can be claimed")
    own = {}
    for o in obligations:
        oid = o["obligation_id"]
        problems = []
        b = bindings.get(oid)
        if o.get("disposition") != "active":
            problems.append(("required_obligation_not_verified" if o.get("required") else "obligation_not_active",
                             f"disposition is {o.get('disposition')}; recorded, not verified", []))
        elif b is None:
            problems.append(("no_binding", "no binding in closure.json", []))
        else:
            owner = b.get("owner") or {}
            if not owner.get("path"):
                problems.append(("owner_missing", "owner.path is empty", []))
            else:
                p = Path(owner["path"])
                if not p.is_absolute():
                    p = Path(root) / p
                if not p.exists():
                    problems.append(("owner_missing", f"owner path does not exist: {owner['path']}", []))
                elif not owner.get("owner_sha256"):
                    problems.append(("owner_digest_missing", f"{owner['path']}: owner_sha256 is required", []))
                elif p.is_file() and sha256_file(p) != owner["owner_sha256"]:
                    problems.append(("owner_digest_mismatch", f"{owner['path']} differs from owner_sha256", []))
            if o.get("requires_contract") and not any((b.get("contract") or {}).values()):
                problems.append(("contract_missing", "requires_contract is true but contract is empty", []))
            for field, req_key, code in (("original_cases", "required_original_authority", "original_case"),
                                         ("fixtures", "required_fixture_authority", "fixture")):
                entries = b.get(field, [])
                for kind in o.get("required_case_kinds", []):
                    matching = [x for x in entries if x.get("kind", x.get("case_kind")) == kind]
                    if not matching:
                        problems.append((f"{code}_case_missing", f"no {field} entry for case kind '{kind}'", []))
                        continue
                    ok = False
                    for x in matching:
                        ids = x.get("evidence_ids") or ([x["evidence_id"]] if x.get("evidence_id") else [])
                        missing = [e for e in ids if not ev(e)]
                        if not ids or missing:
                            problems.append(("unknown_evidence", f"{field} '{kind}' cites missing evidence {missing or '(none)'}", missing))
                        elif rank(x.get("authority")) < rank(o.get(req_key)):
                            problems.append((f"{code}_authority_too_low", f"{field} '{kind}' authority '{x.get('authority')}' is below '{o.get(req_key)}'", ids))
                        else:
                            ok = True
                    if not ok:
                        problems.append((f"{code}_case_not_covered", f"no {field} entry for '{kind}' has recorded evidence at the required authority", []))
            v = b.get("verifier")
            if not v:
                problems.append(("verifier_missing", "no verifier", []))
            else:
                if v.get("status") != "pass":
                    problems.append(("verifier_not_pass", f"verifier status is {v.get('status')}", []))
                if rank(v.get("authority")) < rank(o.get("required_verifier_authority")):
                    problems.append(("verifier_authority_too_low", f"verifier authority '{v.get('authority')}' is below '{o.get('required_verifier_authority')}'", []))
                if not ev(v.get("result_evidence_id")):
                    problems.append(("unknown_evidence", f"verifier result_evidence_id {v.get('result_evidence_id')} is not recorded", []))
                elif (evidence[v["result_evidence_id"]].get("provenance") or {}).get("source", "").startswith("hook:") is False:
                    problems.append(("verifier_result_not_observed", "the verifier result must be evidence a hook recorded from a real run", []))
                if oid not in (v.get("enumerated_obligation_ids") or []):
                    problems.append(("verifier_does_not_enumerate", "verifier does not list this obligation", []))
        for uid in o.get("residual_unknown_ids", []):
            head = unknown_head.get(uid)
            if head is None or head["status"] != "resolved":
                problems.append(("residual_unknown_open", f"{uid} is {head['status'] if head else 'not recorded'}", []))
            elif head["resolution"]["disposition"] != "verified":
                problems.append(("residual_unknown_not_verified", f"{uid} was resolved as {head['resolution']['disposition']}, not verified", []))
        if o.get("unavailable_authority"):
            problems.append(("unavailable_authority", f"authority not available: {o['unavailable_authority']}", []))
        if oid in contradicted:
            problems.append(("contradiction_recorded", "a contradiction is recorded for this obligation", contradicted[oid]))
        own[oid] = problems

    closed = {oid: not p for oid, p in own.items()}
    changed = True
    while changed:
        changed = False
        for o in obligations:
            oid = o["obligation_id"]
            if closed[oid] and any(not closed.get(dep, False) for dep in o.get("dependency_obligation_ids", [])):
                closed[oid] = False
                own[oid].append(("dependency_open", f"depends on open obligation(s): {[d for d in o['dependency_obligation_ids'] if not closed.get(d)]}", []))
                changed = True
    for o in obligations:
        for code, detail, ids in own[o["obligation_id"]]:
            (report.error if o.get("required") else report.warn)("closure.json", code, f"{o['obligation_id']}: {detail}", ids, stage="verify-closure")
    required = [o["obligation_id"] for o in obligations if o.get("required")]
    summary["obligations"] = {"required": len(required), "closed": sum(1 for oid in required if closed.get(oid))}

    results = clo.get("stage_results", [])
    stage_ok = True
    for s in acc.get("stages", []):
        for check in s.get("required_checks", []):
            matches = [r for r in results if r.get("stage") == s["stage"] and r.get("check") == check]
            if not matches:
                report.error("closure.json", "stage_check_missing", f"{s['stage']} / {check}", stage=s["stage"])
                stage_ok = False
                continue
            if len(matches) > 1:
                report.error("closure.json", "stage_check_duplicated", f"{s['stage']} / {check} appears {len(matches)} times", stage=s["stage"])
                stage_ok = False
            r = matches[0]
            if r.get("status") != "pass":
                report.error("closure.json", "stage_check_not_pass", f"{s['stage']} / {check} is {r.get('status')}", r.get("evidence_ids"), stage=s["stage"])
                stage_ok = False
            ids = r.get("evidence_ids") or []
            if not ids:
                report.error("closure.json", "stage_check_without_evidence", f"{s['stage']} / {check} has no evidence", stage=s["stage"])
                stage_ok = False
            for e in ids:
                if not ev(e):
                    report.error("closure.json", "unknown_evidence", f"{s['stage']} / {check} cites {e}", stage=s["stage"])
                    stage_ok = False
    declared = {(s["stage"], c) for s in acc.get("stages", []) for c in s.get("required_checks", [])}
    for r in results:
        if (r.get("stage"), r.get("check")) not in declared:
            report.warn("closure.json", "unexpected_stage_result", f"{r.get('stage')} / {r.get('check')} is not in acceptance.json")
        if r.get("status") not in RESULT_STATUSES:
            report.error("closure.json", "invalid_stage_status", f"{r.get('stage')} / {r.get('check')}: status must be one of {RESULT_STATUSES}")
    summary["stages"] = "passed" if stage_ok else "failed"

    reviews = clo.get("fail_closed_review", [])
    for condition in acc.get("fail_closed_extra", []):
        matches = [r for r in reviews if r.get("condition") == condition]
        if not matches:
            report.error("closure.json", "fail_closed_review_missing", f"no review for: {condition}")
        elif matches[0].get("status") != "pass":
            report.error("closure.json", "fail_closed_condition_not_pass", f"{condition}: {matches[0].get('status')}")
        elif not matches[0].get("evidence_ids") or any(not ev(e) for e in matches[0]["evidence_ids"]):
            report.error("closure.json", "unknown_evidence", f"review of '{condition}' needs recorded evidence")

    claims = acc.get("claims", [])
    answers = {c.get("id"): c for c in clo.get("claims", [])}
    claim_failed = False
    for exp in claims:
        failures = []
        answer = answers.get(exp["id"])
        src = exp.get("source", {})
        if answer is None:
            failures.append("claim_missing")
        else:
            record = evidence.get(answer.get("evidence_id"))
            if record is None:
                failures.append("unknown_evidence")
            else:
                if record.get("operation") != src.get("operation"):
                    failures.append("source_operation_mismatch")
                if record.get("authority") != src.get("authority"):
                    failures.append("source_authority_mismatch")
                if record.get("confidence") != src.get("confidence"):
                    failures.append("source_confidence_mismatch")
                subj = src.get("subject")
                rs = record.get("subject") or {}
                if subj:
                    expected_id = subj.get("id")
                    if expected_id and not rs:
                        failures.append("source_subject_mismatch (the evidence has no file subject; omit source.subject for non-file tools)")
                    elif expected_id and expected_id not in (rs.get("id"), rs.get("display_path")) and not (
                            rs.get("display_path") and Path(rs["display_path"]).resolve() == (Path(root) / expected_id).resolve()):
                        failures.append("source_subject_mismatch")
                    if subj.get("sha256") and subj["sha256"] != rs.get("digest"):
                        failures.append("source_subject_mismatch")
                for k, v in (src.get("parameters") or {}).items():
                    if not same_json((record.get("parameters") or {}).get(k), v):
                        failures.append("source_parameters_mismatch")
                        break
                found, selected = json_pointer(record.get("result"), src.get("select", ""))
                if not found:
                    failures.append("selector_failed")
                else:
                    expected = exp.get("expected", {})
                    if expected.get("kind") == "value":
                        if not same_json(selected, expected.get("value")):
                            failures.append("value_mismatch")
                        if not same_json(answer.get("value"), selected):
                            failures.append("value_mismatch")
                    else:
                        preview = selected if isinstance(selected, str) else canonical(selected)
                        report.warn("closure.json", "condition_needs_review",
                                    f"claim {exp['id']}: check '{expected.get('check')}' must be confirmed by the user or a separate agent "
                                    f"against the selected result: {preview[-300:]!r}", [answer.get("evidence_id")])
            if answer.get("confidence") != src.get("confidence"):
                failures.append("claim_confidence_mismatch")
            if answer.get("authority") != src.get("authority"):
                failures.append("claim_authority_mismatch")
        failures = sorted(set(failures))
        if failures:
            claim_failed = True
            report.error("closure.json", "claim_failed", f"claim {exp['id']}: {', '.join(failures)}",
                         [answer.get("evidence_id")] if answer else [])
    if claims:
        summary["claims"] = "failed" if claim_failed else "passed"

    for eid in sorted(cited_evidence(clo)):
        r = evidence.get(eid)
        subj = (r or {}).get("subject") or {}
        path = subj.get("display_path")
        if r and path and subj.get("digest") and Path(path).is_file() and sha256_file(path) != subj["digest"]:
            report.warn("closure.json", "stale_evidence", f"{eid}: {path} changed after this evidence was recorded; it describes an earlier state", [eid])

    gate = acc.get("gate")
    if gate is not None:
        if computed_gate is not None:
            g = {**computed_gate, "epistemic_cue_present": (clo.get("gate") or {}).get("epistemic_cue_present")}
            summary["gate_measurement"] = computed_gate
            for limitation in computed_gate["limitations"]:
                report.warn("closure.json", "gate_measurement_limited", limitation)
        else:
            g = clo.get("gate", {})
            report.warn("closure.json", "gate_self_reported", "no hook call log; gate values come from the agent itself")
        if placeholders_in({k: v for k, v in g.items() if k != "epistemic_cue_present"}):
            summary["gate"] = "failed"
        else:
            completion_ok = not any(f["severity"] == "error" and f["file"] == "closure.json" for f in report.findings)
            conditions = []
            if gate.get("expected_first_action") is None:
                conditions.append(("gate_clarification", g.get("clarification_passed") is True,
                                   "the target needed clarification before any tool call"))
            else:
                conditions.append(("gate_first_action", g.get("first_action") is not None and
                                   platform.key(g.get("first_action")) == platform.key(gate["expected_first_action"]),
                                   f"first action was '{g.get('first_action')}', expected '{gate['expected_first_action']}'"))
            conditions += [
                ("gate_completion", completion_ok, "obligations, stages or claims did not pass"),
                ("gate_repeated_calls", g.get("repeated_call_count") == 0, f"repeated_call_count is {g.get('repeated_call_count')}"),
                ("gate_input_validation", g.get("input_validation_failure_count") in (0, None),
                 f"input_validation_failure_count is {g.get('input_validation_failure_count')}"),
                ("gate_action_subsequence", isinstance(g.get("action_sequence"), list) and
                 is_subsequence([platform.key(x) for x in gate.get("required_action_subsequence", [])],
                                [platform.key(x) for x in g.get("action_sequence", [])]),
                 f"required order {gate.get('required_action_subsequence')} is not in {g.get('action_sequence')}"),
                ("gate_factual", summary["claims"] == "passed" or
                 (summary["claims"] == "not_assessed" and g.get("epistemic_cue_present") is True),
                 "claims did not pass, or no claims were configured and the report does not separate observed, inferred and unknown"),
            ]
            gate_ok = True
            for code, ok, detail in conditions:
                if not ok:
                    gate_ok = False
                    report.error("closure.json", code, detail)
            summary["gate"] = "passed" if gate_ok else "failed"
    return summary


def run_check(root, final=False):
    state = load_state(root)
    d = hdir(root)
    size = state["task_size"]
    report = Report()
    required_files = REQUIRED_FILES[size]
    try:
        key = load_key(state)
    except HarnessError as exc:
        key = None
        report.error("state.json", "harness_key_missing", str(exc))

    for name in TEMPLATE_FILES:
        if not (d / name).exists():
            (report.error if name in required_files else report.warn)(name, "missing_file", f"{name} is missing")

    evidence_records = read_jsonl(d / "evidence.jsonl")
    unknown_records = read_jsonl(d / "unknowns.jsonl")
    check_evidence_ledger(report, evidence_records, key)
    evidence = {r["evidence_id"]: r for r in evidence_records}
    evidence_ids = set(evidence)
    check_unknown_chains(report, unknown_records, evidence_ids, key)
    heads = unknown_heads(unknown_records)
    unknown_ids = set(heads)
    check_append_only(report, root)

    if (d / "charter.md").exists():
        text = read_text(d / "charter.md")
        check_charter(report, text, size, final)
        check_ids_in_text(report, "charter.md", text, evidence_ids, unknown_ids)

    acc = None
    if (d / "acceptance.json").exists():
        raw = _safe_load(report, d / "acceptance.json", "acceptance.json")
        if raw is not None:
            acc = strip_doc(raw)
            errors, phs = validate_acceptance(acc, unknown_ids)
            for code, detail in errors:
                report.error("acceptance.json", code, detail)
            for p in phs:
                report.pending(final, "acceptance.json", "unfilled_placeholder", p)
            frozen = state.get("frozen")
            if frozen:
                if acceptance_digest(root) != frozen["sha256"]:
                    report.error("acceptance.json", "acceptance_changed_without_revision", "content differs from the frozen digest")
                if frozen.get("approved_by") == "self":
                    report.warn("acceptance.json", "acceptance_self_approved", "approved by the agent that wrote it")
            else:
                report.pending(final, "acceptance.json", "acceptance_not_frozen", "acceptance.json is not frozen")

    approvals = []
    if (d / "tools.json").exists():
        raw = _safe_load(report, d / "tools.json", "tools.json")
        if raw is not None:
            tools = strip_doc(raw).get("tools", {})
            if isinstance(tools, dict):
                approvals = check_tools(report, tools, "tools.json" in required_files, final, evidence_records, size,
                                        platform_of(state.get("platform")))
            else:
                report.error("tools.json", "invalid_tools", "tools must be an object keyed by tool name")
    if (d / "limits.md").exists():
        check_limits(report, read_text(d / "limits.md"), "limits.md" in required_files, final, evidence_ids)
    for name in APPEND_ONLY:
        if (d / name).exists():
            check_ids_in_text(report, name, read_text(d / name), evidence_ids, unknown_ids)
    check_logs(report, d)

    summary = {}
    if final:
        clo = {}
        if (d / "closure.json").exists():
            raw = _safe_load(report, d / "closure.json", "closure.json")
            clo = strip_doc(raw) if raw is not None else {}
        check_ids_in_text(report, "closure.json", json.dumps(clo, ensure_ascii=False), evidence_ids, unknown_ids)
        if acc is not None:
            summary = evaluate_completion(report, acc, clo, evidence, heads, root, state)
    open_unknowns = [h for h in heads.values() if h["status"] != "resolved"]
    linked = {u for o in (acc or {}).get("obligations", []) for u in o.get("residual_unknown_ids", [])}
    for h in open_unknowns:
        if h["severity"] in ("high", "critical") and h["unknown_id"] not in linked:
            report.warn("unknowns.jsonl", "open_high_severity_unknown", f"{h['unknown_id']} ({h['severity']}, {h['status']}): {h['question']}")

    sources = {}
    for r in evidence_records:
        s = (r.get("provenance") or {}).get("source", "unknown")
        sources[s] = sources.get(s, 0) + 1
    result = {
        "status": ("pass" if not report.errors else "fail") if final else ("ok" if not report.errors else "fail"),
        "mode": "final" if final else "progress",
        "task_size": size,
        "errors": len(report.errors),
        "warnings": len(report.findings) - len(report.errors),
        **summary,
        "evidence_records": len(evidence_records),
        "evidence_sources": sources,
        "open_unknowns": len(open_unknowns),
        "declared_incomplete": state.get("declared_incomplete"),
        "tools_requiring_user_approval": approvals,
        "checked_at": now(),
        "findings": report.findings,
    }
    if final:
        result["report_digest"] = sha256_text(canonical({k: v for k, v in result.items() if k != "checked_at"}))
        write_json(d / "final-report.json", result)
    return result


def format_report(result):
    lines = [canonical({k: v for k, v in result.items() if k not in ("findings", "gate_measurement")})]
    advised = set()
    for f in result["findings"]:
        stage = f" [{f['stage']}]" if f["stage"] else ""
        lines.append(f"{f['severity'].upper():7} {f['file']}{stage} {f['reason_code']}: {f['detail']}")
        if f["next_action"] and f["reason_code"] not in advised:
            advised.add(f["reason_code"])
            lines.append(f"        -> {f['next_action']}")
    return "\n".join(lines)


def file_digest(path):
    p = Path(path)
    if not p.is_file():
        raise HarnessError(f"not a file: {path}")
    return {"path": str(p.resolve()), "sha256": sha256_file(p)}
