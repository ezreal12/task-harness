#!/usr/bin/env python3
"""task-harness command line for people and scripts (the agent uses the MCP server).

  init         create <root>/.harness/
  status       show the harness state
  capabilities recompute which registered tools are usable
  evidence     list | show | view | add-derived     (observed evidence is recorded only by hooks)
  unknown      add | update | list
  freeze       freeze acceptance.json, or record a revision
  accept-edit  record an intentional edit of an append-only log
  check        validate the harness files; --final evaluates completion

Every command takes -C <root> (default: current directory).
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness_core as core  # noqa: E402
import mcp_server  # noqa: E402


def out(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def root_of(args):
    found = core.find_root(args.root)
    if found is None:
        raise core.HarnessError(f"no .harness/ under {Path(args.root).resolve()}; run init first")
    return found


def cmd_init(a):
    out(core.init_harness(a.root, a.size, core.platform_of(a.platform)))


def cmd_status(a):
    out(mcp_server.status(Path(a.root)))


def cmd_capabilities(a):
    out(core.capabilities(root_of(a)))


def cmd_evidence_list(a):
    out(core.list_evidence(root_of(a), a.tool, a.operation, a.offset, a.limit))


def cmd_evidence_show(a):
    for r in core.read_jsonl(core.hdir(root_of(a)) / "evidence.jsonl"):
        if r["evidence_id"] == a.evidence_id:
            out(r)
            return
    raise core.HarnessError(f"{a.evidence_id} is not in the evidence ledger")


def cmd_evidence_view(a):
    out(core.view_evidence(root_of(a), a.evidence_id, a.pointer, a.offset, a.length))


def cmd_evidence_add_derived(a):
    payload, _ = mcp_server.call_tool(root_of(a), "evidence_add_derived", {
        "operation": a.operation, "result": core_json(a.result), "confidence": a.confidence,
        "links": a.link, "limitations": a.limitation or [], **({"subject_id": a.subject_id} if a.subject_id else {})})
    out(payload)


def core_json(text):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def cmd_unknown_add(a):
    probes = [dict(zip(("operation", "rationale"), p.split("::", 1))) for p in a.probe or []]
    out(core.add_unknown(root_of(a), a.question, a.domain, a.required_confidence, scope=a.scope, status=a.status,
                         severity=a.severity, required_authority=a.required_authority, probes=probes,
                         supporting=a.support, contradicting=a.contradict, reason=a.reason))


def cmd_unknown_update(a):
    out(core.update_unknown(root_of(a), a.unknown_id, a.expected_revision, a.reason, status=a.status,
                            severity=a.severity, support=a.support, contradict=a.contradict, resolve=a.resolve,
                            rationale=a.rationale, resolution_evidence=a.resolution_evidence))


def cmd_unknown_list(a):
    out(core.list_unknowns(root_of(a), a.status))


def cmd_freeze(a):
    out(core.freeze_acceptance(root_of(a), a.approved_by, a.revise, a.reason))


def cmd_accept_edit(a):
    root = root_of(a)
    if a.file not in core.APPEND_ONLY:
        raise core.HarnessError(f"accept-edit applies only to {core.APPEND_ONLY}")
    d = core.hdir(root)
    snap = d / ".snapshots" / a.file
    current = core.read_text(d / a.file)
    before = core.sha256_text(core.read_text(snap)) if snap.exists() else None

    def mutate(state):
        state.setdefault("log_edits", []).append({"file": a.file, "previous_sha256": before, "sha256": core.sha256_text(current),
                                                  "reason": a.reason, "at": core.now()})
    core.update_state(root, mutate)
    snap.parent.mkdir(exist_ok=True)
    snap.write_text(current, encoding="utf-8", newline="\n")
    print(f"recorded edit of {a.file}")


def cmd_check(a):
    result = core.run_check(root_of(a), final=a.final)
    if a.report:
        core.write_json(Path(a.report), result)
    print(json.dumps(result, ensure_ascii=False, indent=2) if a.json else core.format_report(result))
    return 1 if result["errors"] else 0


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-C", "--root", default=".", help="project root that contains .harness/ (default: .)")
    parser = argparse.ArgumentParser(prog="harness.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", parents=[common])
    p.add_argument("--size", choices=core.SIZES, required=True)
    p.add_argument("--platform", choices=sorted(core.PLATFORMS), default="claude-code",
                   help="host whose tool names and tool presets the harness uses")
    p.set_defaults(func=cmd_init)
    sub.add_parser("status", parents=[common]).set_defaults(func=cmd_status)
    sub.add_parser("capabilities", parents=[common]).set_defaults(func=cmd_capabilities)

    ev = sub.add_parser("evidence").add_subparsers(dest="action", required=True)
    p = ev.add_parser("list", parents=[common])
    p.add_argument("--tool")
    p.add_argument("--operation")
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--limit", type=int)
    p.set_defaults(func=cmd_evidence_list)
    p = ev.add_parser("show", parents=[common])
    p.add_argument("evidence_id")
    p.set_defaults(func=cmd_evidence_show)
    p = ev.add_parser("view", parents=[common])
    p.add_argument("evidence_id")
    p.add_argument("--pointer", default="")
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--length", type=int, default=4000)
    p.set_defaults(func=cmd_evidence_view)
    p = ev.add_parser("add-derived", parents=[common], help="record a derivation or inference that links recorded evidence")
    p.add_argument("--operation", required=True)
    p.add_argument("--result", required=True, help="JSON or text")
    p.add_argument("--confidence", choices=["derived", "inferred"], required=True)
    p.add_argument("--link", action="append", required=True)
    p.add_argument("--limitation", action="append")
    p.add_argument("--subject-id")
    p.set_defaults(func=cmd_evidence_add_derived)

    un = sub.add_parser("unknown").add_subparsers(dest="action", required=True)
    p = un.add_parser("add", parents=[common])
    p.add_argument("--question", required=True)
    p.add_argument("--domain", required=True)
    p.add_argument("--scope")
    p.add_argument("--status", choices=["open", "investigating", "blocked", "contradicted"], default="open")
    p.add_argument("--severity", choices=core.SEVERITIES, default="medium")
    p.add_argument("--required-confidence", choices=core.CONFIDENCES, required=True)
    p.add_argument("--required-authority", choices=core.AUTHORITIES)
    p.add_argument("--probe", action="append", help="'<operation>::<rationale>'")
    p.add_argument("--support", action="append")
    p.add_argument("--contradict", action="append")
    p.add_argument("--reason", default="initial record")
    p.set_defaults(func=cmd_unknown_add)
    p = un.add_parser("update", parents=[common])
    p.add_argument("unknown_id")
    p.add_argument("--expected-revision", type=int, required=True)
    p.add_argument("--status", choices=core.UNKNOWN_STATUSES)
    p.add_argument("--severity", choices=core.SEVERITIES)
    p.add_argument("--support", action="append")
    p.add_argument("--contradict", action="append")
    p.add_argument("--resolve", choices=core.DISPOSITIONS)
    p.add_argument("--rationale")
    p.add_argument("--resolution-evidence", action="append")
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_unknown_update)
    p = un.add_parser("list", parents=[common])
    p.add_argument("--status", choices=core.UNKNOWN_STATUSES)
    p.set_defaults(func=cmd_unknown_list)

    p = sub.add_parser("freeze", parents=[common])
    p.add_argument("--approved-by", required=True, help="user, agent:<name>, or self")
    p.add_argument("--revise", action="store_true")
    p.add_argument("--reason")
    p.set_defaults(func=cmd_freeze)

    p = sub.add_parser("accept-edit", parents=[common])
    p.add_argument("file", choices=core.APPEND_ONLY)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_accept_edit)

    p = sub.add_parser("check", parents=[common])
    p.add_argument("--final", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument("--report")
    p.set_defaults(func=cmd_check)
    return parser


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        return args.func(args) or 0
    except core.HarnessError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
