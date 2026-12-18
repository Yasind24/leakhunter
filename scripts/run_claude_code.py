"""Replay a year with Claude Code (headless `claude -p`) as the agent, on a Claude subscription instead of API billing.

Same replay as leakhunter.agent.run_year: the same daily reactive trigger, the same weekly sweep and the same
system prompt. The difference is that each review is one `claude -p` call, and that call reaches the tools through
the LeakHunter MCP server. A state file carries work orders, the acknowledged baseline and the tool log from one
review to the next.

  python scripts/run_claude_code.py --year 2018 --model opus --start 2018-03-01 --end 2018-03-31   # smoke test
  python scripts/run_claude_code.py --year 2019 --model opus                                       # the exam
  python scripts/evaluate.py --year 2019 --who agent --run-file reports/run_2019_claude-code_opus.json

The run can be stopped and resumed: it skips days already in the run file (use --resume).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd

from leakhunter.agent import MAX_TURNS, SYSTEM, alarm_today
from leakhunter.data import ROOT
from leakhunter.toolbox import Toolbox

TOOLS = ["system_overview", "night_flow_check", "pressure_residuals", "find_changepoints", "localise_leak",
         "network_context", "list_work_orders", "acknowledge_shift", "draft_work_order", "query_scada"]
BUILTINS = ["Bash", "Edit", "Write", "Read", "Glob", "Grep", "WebFetch", "WebSearch", "Task", "NotebookEdit",
            "TodoWrite"]


def review(day: pd.Timestamp, trigger: str, year: str, state: Path, model: str, workdir: Path,
           extra: list[str], timeout: int) -> dict:
    cfg = {"mcpServers": {"leakhunter": {
        "command": sys.executable, "args": ["-m", "leakhunter.mcp_server"],
        "env": {"LEAKHUNTER_YEAR": year, "LEAKHUNTER_AS_OF": str(day.date()), "LEAKHUNTER_STATE": str(state),
                "LEAKHUNTER_SCADA_DIR": str(ROOT / "data/scada"), "PYTHONPATH": str(ROOT)}}}}
    cfg_path = workdir / "mcp.json"
    cfg_path.write_text(json.dumps(cfg))
    prompt = f"Today is {day.date()}. Trigger: {trigger}. Review the network and act."
    cmd = ["claude", "-p", prompt, "--output-format", "json", "--model", model,
           "--system-prompt", SYSTEM, "--mcp-config", str(cfg_path), "--strict-mcp-config",
           "--allowedTools", *[f"mcp__leakhunter__{t}" for t in TOOLS],
           "--disallowedTools", *BUILTINS, "--max-turns", str(MAX_TURNS), *extra]
    t0 = time.time()
    # Subscription only: never let an API key or token in the shell switch claude to API billing.
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    p = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True, timeout=timeout, env=env)
    try:
        out = json.loads(p.stdout)
    except json.JSONDecodeError:
        out = {"is_error": True, "result": (p.stdout + p.stderr)[-2000:]}
    return {"date": str(day.date()), "trigger": trigger, "verdict": str(out.get("result", ""))[:2000],
            "is_error": bool(out.get("is_error")) or p.returncode != 0, "subtype": out.get("subtype"),
            "num_turns": out.get("num_turns"), "usage": out.get("usage", {}),
            "notional_cost_usd": out.get("total_cost_usd"), "seconds": round(time.time() - t0, 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", required=True, choices=["2018", "2019"])
    ap.add_argument("--model", default="opus", help="any value `claude --model` accepts, e.g. opus, sonnet, haiku")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--timeout", type=int, default=900, help="seconds per review")
    ap.add_argument("--claude-arg", action="append", default=[], help="extra flag passed to claude, repeatable")
    a = ap.parse_args()
    if not shutil.which("claude"):
        sys.exit("claude (Claude Code) is not on PATH")

    tag = f"{a.year}_claude-code_{a.model}"
    run_path = ROOT / "reports" / f"run_{tag}.json"
    state = ROOT / "reports" / f"state_{tag}.json"
    if not a.resume:
        state.unlink(missing_ok=True)
    prev = json.loads(run_path.read_text()) if a.resume and run_path.exists() else {}
    done = prev.get("reviews", [])
    a.prior_minutes = prev.get("minutes", 0.0)
    done_days = {r["date"] for r in done}

    box = Toolbox(year=a.year)
    days = box.D.index
    days = days[(days >= pd.Timestamp(a.start or days[7])) & (days <= pd.Timestamp(a.end or days[-1]))]
    streak: dict = {}
    reviews = list(done)
    t0 = time.time()
    with tempfile.TemporaryDirectory() as wd:
        last_done = pd.Timestamp(max(done_days)) if done_days else None
        for day in days:
            box.load_state(state)
            box.as_of = day
            if last_done is not None and day <= last_done:
                # Resume: these days were reviewed already. Never replay them against the later state
                # (that would raise alarms on past days and show the agent future work orders); only
                # warm the 3-day alarm streak on the last few days.
                if day > last_done - pd.Timedelta(days=3):
                    alarm_today(box, streak)
                continue
            trigger = None
            if alarm_today(box, streak):
                trigger = "reactive alarm: a pressure sensor has been more than 6 sigma off baseline for 3 days"
            elif day.weekday() == 6:
                trigger = "proactive weekly sweep"
            if not trigger or str(day.date()) in done_days:
                continue
            n_before = len(box.work_orders)
            r = review(day, trigger, a.year, state, a.model, Path(wd), a.claude_arg, a.timeout)
            box.load_state(state)
            r["work_orders"] = [w["id"] for w in box.work_orders[n_before:]]
            reviews.append(r)
            print(f"{day.date()} {trigger.split(':')[0]:<22} -> {len(r['work_orders'])} WO "
                  f"{'ERROR ' if r['is_error'] else ''}| {r['verdict'][:100]!r}", flush=True)
            if r["is_error"] and "limit" in r["verdict"].lower():
                print("Usage limit reached: stopping. Re-run later with --resume.", flush=True)
                _save(run_path, a, box, reviews, t0)
                sys.exit(2)
            _save(run_path, a, box, reviews, t0)
    _save(run_path, a, box, reviews, t0)
    print("saved", run_path)


def _save(path: Path, a, box: Toolbox, reviews: list, t0: float):
    usage = {k: sum((r.get("usage") or {}).get(k, 0) or 0 for r in reviews)
             for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")}
    path.write_text(json.dumps({
        "year": a.year, "runner": "claude-code", "model": a.model, "effort": "claude-code default",
        "work_orders": box.work_orders, "acknowledgements": box.acknowledgements, "reviews": reviews,
        "tool_log": box.log, "usage": usage,
        "notional_cost_usd": round(sum(r.get("notional_cost_usd") or 0 for r in reviews), 2),
        "cost_usd": 0.0, "minutes": round(a.prior_minutes + (time.time() - t0) / 60, 1), "budget_usd": None,
        "skipped_reviews": [r["date"] for r in reviews if r["is_error"]],
        "errors": sum(r["is_error"] for r in reviews)}, default=str))


if __name__ == "__main__":
    main()
