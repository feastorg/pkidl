"""The agent benchmark, all of it: ``just bench``.

Builds the containers, tries them, runs each task by each arm one after another, scores
every board, renders the boards of a task without saying whose they are, and keeps a row
for each attempt in ``bench/results.jsonl``. Stopped, or out of usage, it carries on where
it was when run again. ``bench/README.md`` says what it is for.

    just bench                            every task by every arm
    just bench revisions --arms free      some of the tasks, some of the arms
    just bench --runs 3                   three attempts at each

What is on disk says what is done. An attempt that came to an end has ``attempt.json``, and
one that was scored ``check/score.json``: one that ended is never run again, whatever became
of its scoring.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from bench import ARMS, LAYOUTS, REVISIONS, ROOT, TASKS

RUNS = ROOT / "build" / "bench"
RESULTS = ROOT / "bench" / "results.jsonl"
MODEL, EFFORT, LIMIT = "claude-opus-5-6", "high", "3h"
FULL = 0.90  # the share of a window of the plan's usage at which no attempt is started
BILLED = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
GROUPS = {"boards": [t for t in TASKS if t not in REVISIONS], "revisions": REVISIONS}
ME = ["--userns", "keep-id:uid=1000,gid=1000"]
KINDS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
         "output_tokens")  # fmt: skip


def say(text: str) -> None:
    line = f"[{datetime.now():%F %T}] {text}"
    print(line, flush=True)
    with (RUNS / "log.txt").open("a") as log:
        log.write(line + "\n")


def stop(why: str) -> SystemExit:
    say(why)
    return SystemExit(1)


def podman(*args: str | Path, check: bool = True, **how) -> subprocess.CompletedProcess:
    """Run podman and keep what it says. *check* stops the benchmark where it fails."""
    done = subprocess.run(["podman", *map(str, args)], stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, **how)  # fmt: skip
    if done.returncode and check:
        raise stop(f"podman {' '.join(map(str, args))} gave {done.returncode}:\n{done.stdout}")
    return done


def checker(*args: str, options: tuple[str, ...] = (), check: bool = True) -> bool:
    """Whether ``bench.py`` did it, in the container with KiCad and pkidl and no network."""
    done = podman("run", "--rm", "--network", "none", *ME, "-v", f"{ROOT}:/repo:ro",
                  "-v", f"{RUNS}:/runs", *options, "board-bench-pkidl",
                  "python", "/repo/bench/bench.py", *args, check=check)  # fmt: skip
    if done.returncode:
        say(done.stdout)
    return not done.returncode


def agent(arm: str, *options: str) -> list[str]:
    """The podman command an agent runs in: no network but the proxy's. The command to run
    in it goes after."""
    return ["run", "--rm", "--init", "--name", "board-bench-agent", "--network", "board-bench",
            *ME, "-e", "HTTPS_PROXY=http://board-bench-proxy:8888",
            "-e", "CLAUDE_CONFIG_DIR=/home/agent/.claude",
            "-e", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1",
            "-e", "CLAUDE_CODE_DISABLE_AUTO_MEMORY=1",
            *options, "board-bench-pkidl" if arm == "pkidl" else "board-bench-free"]  # fmt: skip


def login() -> None:
    token = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "")
    if not token:
        if podman("secret", "inspect", "board-bench-token", check=False).returncode == 0:
            return
        say("logging in, this once: approve it in the browser")
        with tempfile.NamedTemporaryFile() as seen:
            # Wide, so that the token is on one line. It is shown and not logged.
            subprocess.run(["script", "-qec", "stty cols 500; claude setup-token", seen.name],
                           check=True)  # fmt: skip
            found = re.findall(rb"sk-ant-oat[A-Za-z0-9_-]{20,}", Path(seen.name).read_bytes())
        if not found:
            raise stop("claude setup-token gave no token")
        token = found[-1].decode()
    podman("secret", "create", "--replace", "board-bench-token", "-", input=token)


def try_out(arm: str) -> None:
    """Try each thing an attempt needs, before one is spent on finding it missing."""
    has = 'python -c "import pkidl"' if arm == "pkidl" else '! python -c "import pkidl"'
    say(f"trying the {arm} container")
    podman(
        *agent(arm),
        "bash",
        "-ec",
        f"""
        kicad-cli version
        python3 -c 'import pcbnew'
        python -c 'import numpy, shapely'
        test -x /usr/local/bin/freerouting && /opt/java/bin/java -version
        claude --version
        {has}
        curl -sS -m 20 -o /dev/null https://api.anthropic.com/
        ! curl -sS -m 20 -o /dev/null https://github.com/
        ! curl -sS -m 20 --noproxy '*' -o /dev/null https://github.com/""",
    )


# What the plan has left. Every word Claude Code gives of it is kept in ``limits.jsonl``.


def limits() -> list[dict]:
    path = RUNS / "limits.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def windows() -> dict[str, dict]:
    """Each window of the plan's usage as last heard of, but for one that has reset since."""
    found = {}
    for info in limits():
        found.update(info.get("unifiedWindows", {}))
    return {name: w for name, w in found.items() if w["resetsAt"] > time.time()}


def used() -> dict[str, float]:
    return {name: w["utilization"] for name, w in windows().items()}


def room() -> None:
    """Stop where a window of the plan is all but used."""
    for name, w in windows().items():
        if w["utilization"] >= FULL:
            resets = f"{datetime.fromtimestamp(w['resetsAt']):%F at %R}"
            raise stop(
                f"{w['utilization']:.0%} of the plan's {name} window is used, and nothing starts "
                f"from {FULL:.0%}. It resets on {resets}: run this again then."
            )


def claude(arm: str, events: Path, options: list[str], *command: str) -> tuple[int, str]:
    """Run Claude Code in *arm*'s container on the plan and keep its events, read as they
    come: its exit code, and why it was stopped, where it began to be billed or refused."""
    why = ""
    secret = "board-bench-token,type=env,target=CLAUDE_CODE_OAUTH_TOKEN"
    with events.open("w") as out, events.with_name("stderr.txt").open("w") as err:
        run = subprocess.Popen(["podman", *agent(arm, "--secret", secret, *options), *command,
                                "--model", MODEL, "--effort", EFFORT, "--strict-mcp-config",
                                "--output-format", "stream-json", "--verbose"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
                               text=True)  # fmt: skip
        assert run.stdout is not None
        for line in run.stdout:
            out.write(line)
            out.flush()
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") != "rate_limit_event" or why:
                continue
            info = event["rate_limit_info"]
            with (RUNS / "limits.jsonl").open("a") as kept:
                kept.write(json.dumps(info) + "\n")
            if info.get("isUsingOverage"):
                why = "it went over the plan, on to extra usage that is billed"
            elif not str(info.get("status", "")).startswith("allowed"):
                why = f"the plan has no usage left for it ({info.get('status')})"
            if why:
                podman("rm", "-f", "-i", "-t", "0", "board-bench-agent", check=False)
    return run.wait(), why


def probe() -> dict:
    """Ask Claude for one word, for what it says of the plan, and give that back."""
    before = len(limits())
    _, why = claude("free", RUNS / "probe.jsonl", [], "claude", "-p", "Say ok.")
    if why:
        raise stop(f"stopped: {why}")
    if len(limits()) == before:
        raise stop("Claude Code did not say how much of the plan is used: nothing is started. "
                   f"What it said is in {RUNS / 'probe.jsonl'}")  # fmt: skip
    return limits()[-1]


def usage(claude: Path) -> dict[str, int]:
    """The tokens of each kind an attempt used, from the transcripts Claude Code left in
    *claude*. A reply is written there in several lines, each with the usage of the whole
    reply so far, so the last line of each is the one counted."""
    replies: dict[str, dict] = {}
    for path in sorted(claude.rglob("*.jsonl")):
        for line in path.read_text().splitlines():
            message = json.loads(line).get("message")
            if isinstance(message, dict) and message.get("usage") and message.get("id"):
                replies[message["id"]] = message["usage"]
    total = {kind: sum(u.get(kind) or 0 for u in replies.values()) for kind in KINDS}
    return {"replies": len(replies), **total}


def ended(events: Path) -> bool:
    """Whether an attempt came to an end of its own, by the events ``claude -p`` wrote:
    not where it was stopped, or ran out of usage."""
    for line in reversed(events.read_text().splitlines()):
        try:
            event = json.loads(line)
        except ValueError:  # cut off as it was written
            continue
        if event.get("type") == "result":
            return not event.get("is_error")
    return False


def commit() -> str:
    """The commit a run is made from, with a + where the tree is not it."""
    git = ["git", "-C", str(ROOT)]
    head = subprocess.run([*git, "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    clean = subprocess.run([*git, "diff", "--quiet", "HEAD", "--", ".", ":!bench/results.jsonl"],
                           capture_output=True)  # fmt: skip
    return head.stdout.strip() + ("+" if clean.returncode else "")


def attempt(task: str, arm: str, trial: int, order: int) -> None:
    """Run an agent, and keep what it did. One that is cut short stops the benchmark: it
    is kept too, and is not counted."""
    room()
    name = f"{task}-{arm}-{trial}"
    at = RUNS / name
    if at.exists():
        at.rename(f"{at}.void-{time.time_ns()}")
    (at / "claude").mkdir(parents=True)
    layout = ["--start", f"/runs/{task}-start"] if task in REVISIONS else []
    checker("prepare", task, arm, f"/runs/{name}/work", *layout)
    say(f"{name}: started, for {LIMIT} at the most")
    before, began, clock = used(), datetime.now().astimezone(), time.monotonic()
    code, why = claude(arm, at / "events.jsonl",
                       ["-v", f"{at}/work:/work", "-v", f"{at}/claude:/home/agent/.claude"],
                       "timeout", LIMIT, "claude", "-p", "Read TASK.md and do what it says.",
                       "--dangerously-skip-permissions",
                       "--disallowedTools", "WebFetch,WebSearch")  # fmt: skip
    # 124 is the time limit, which is the attempt's own end.
    if why or (code != 124 and not ended(at / "events.jsonl")):
        raise stop(f"{name} was cut short and does not count: "
                   f"{why or (at / 'stderr.txt').read_text()[-2000:]}\nRun this again to "
                   "carry on.")  # fmt: skip
    ran = {"date": began.isoformat(timespec="seconds"), "commit": commit(), "model": MODEL,
           "effort": EFFORT, "task": task, "arm": arm, "trial": trial, "order": order,
           "seconds": round(time.monotonic() - clock), "out_of_time": code == 124,
           "tokens": usage(at / "claude"), "plan": {"before": before, "after": None}}  # fmt: skip
    (at / "attempt.json").write_text(json.dumps(ran, indent=2) + "\n")
    say(f"{name}: ended")
    probe()
    ran["plan"]["after"] = used()
    (at / "attempt.json").write_text(json.dumps(ran, indent=2) + "\n")
    say("of the plan, used: " + ", ".join(f"{u:.0%} of {w}" for w, u in used().items()))


def score(task: str, arm: str, trial: int) -> bool:
    """Score an attempt that ended, and put its row in the results: whether it was scored,
    which a board that fails its gates is."""
    name = f"{task}-{arm}-{trial}"
    at = RUNS / name
    if not (at / "check" / "score.json").exists():
        more = ["--start", f"/runs/{task}-start"] if task in REVISIONS else []
        if arm == "pkidl":  # /work is where it was written, and here it is the container's own
            more += ["--file", f"/runs/{name}/work/board.py", "--run", "/work"]
        if not checker("check", task, f"/runs/{name}/work/finished.kicad_pcb",
                       f"/runs/{name}/check", *more, check=False):  # fmt: skip
            say(f"{name} ended and could not be scored. It is kept: run this again to score it.")
            return False
    found = row(json.loads((at / "attempt.json").read_text()),
                json.loads((at / "check" / "score.json").read_text()))  # fmt: skip
    if record(found):
        say(f"{name}: " + ("passes" if found["passes"] else "fails: " + "; ".join(found["fails"])))
    return True


def row(ran: dict, found: dict) -> dict:
    """An attempt and its score as the results have them: less what can be read again off
    the board, a sentence for each figure and the copper of each net, and less what the
    account's plan had left, which is nobody else's: that stays in ``attempt.json``."""
    ran = {k: v for k, v in ran.items() if k != "plan"}
    found = {k: v for k, v in found.items() if k != "task"}
    if "power" in found:
        found["power"] = {r["stretch"]: [r["neck_mm"], r["needs_mm"]] for r in found["power"]}
    if "disturbed" in found:
        found["disturbed"] = {k: v for k, v in found["disturbed"].items() if k != "nets"}
    return {**ran, **found}


def record(found: dict) -> bool:
    """Put *found* in the results, for the row of the same attempt where there is one:
    whether that changed them."""
    was = RESULTS.read_text().splitlines() if RESULTS.exists() else []
    key = ("date", "task", "arm", "trial")
    rows = [line for line in was if [json.loads(line)[k] for k in key] != [found[k] for k in key]]
    line = json.dumps(found, ensure_ascii=False)
    if line in was:
        return False
    RESULTS.write_text("\n".join([*rows, line]) + "\n")
    return True


def trials(tasks: list[str], arms: list[str], runs: int, understood: bool) -> bool:
    """Run and score what has not been: whether everything was scored. The arms of a trial
    go in an order drawn at random, after any that ran before."""
    well, asked = True, False
    for trial in range(1, runs + 1):
        for task in tasks:
            ran = {a for a in ARMS if (RUNS / f"{task}-{a}-{trial}" / "attempt.json").exists()}
            for arm in sorted(ran & set(arms)):  # scored now, where that failed before
                well &= score(task, arm, trial)
            left = [arm for arm in arms if arm not in ran]
            for i, arm in enumerate(random.sample(left, len(left)), len(ran) + 1):
                if not asked:
                    asked = True
                    room()
                    if probe().get("overageStatus") == "allowed" and not understood:
                        raise stop(
                            "Extra usage is on for this account, and is billed: past the plan's "
                            "limit an attempt could go on to it before it is seen and stopped. "
                            "Switch it off with /usage-credits in Claude Code, or run this with "
                            "--extra-usage-understood"
                        )
                attempt(task, arm, trial, i)
                well &= score(task, arm, trial)
            boards = [f"{task}-{arm}-{trial}/check/finished.kicad_pcb" for arm in arms]
            boards = [f"/runs/{board}" for board in boards if (RUNS / board).exists()]
            out = f"{task}-{trial}-views-of-{len(boards)}"
            if len(boards) > 1 and not (RUNS / f"{out}.key.json").exists():
                checker("views", f"/runs/{out}", *boards)
    return well


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    names = ", ".join([*GROUPS, *TASKS])
    parser.add_argument("tasks", nargs="*", metavar="task", help=f"{names}: all, if none")
    parser.add_argument("--arms", default=",".join(ARMS), help="%(default)s, or some of them")
    parser.add_argument("--runs", type=int, default=1, help="attempts at each")
    parser.add_argument("--extra-usage-understood", action="store_true",
                        help="run though the account may go on to billed usage")  # fmt: skip
    a = parser.parse_args(argv)
    if billed := [name for name in BILLED if os.environ.get(name)]:
        parser.error(f"{' and '.join(billed)} is set, and is billed by use: the benchmark runs on "
                     "a Claude subscription alone. Unset it.")  # fmt: skip
    asked = [t for name in a.tasks or GROUPS for t in GROUPS.get(name, [name])]
    arms = a.arms.split(",")
    if wrong := sorted({*asked, *arms} - {*TASKS, *ARMS}):
        parser.error(f"not a task or an arm: {', '.join(wrong)}")
    tasks = [t for t in TASKS if t in asked]
    for task in tasks:
        if task in REVISIONS and not (LAYOUTS / task / "board.py").is_file():
            parser.error(f"{task} has no board to start from: bench/revisions/{task}/board.py")
    RUNS.mkdir(parents=True, exist_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        say("building the containers")
        for target in ("proxy", "free", "pkidl"):
            podman("build", "-q", "--target", target, "-t", f"board-bench-{target}",
                   "-f", ROOT / "bench" / "Containerfile", ROOT)  # fmt: skip
        login()
        for network, inside in (("board-bench", ["--internal"]), ("board-bench-out", [])):
            if podman("network", "exists", network, check=False).returncode:
                podman("network", "create", *inside, network)
        podman("run", "-d", "--rm", "--replace", "--name", "board-bench-proxy",
               "--network", "board-bench-out,board-bench", "board-bench-proxy")  # fmt: skip
        time.sleep(2)
        for container in ("free", *["pkidl"][: "pkidl" in arms]):
            try_out(container)
        for task in tasks:
            # Laid out once and kept: every attempt starts from the same one.
            if task in REVISIONS and not (RUNS / f"{task}-start" / "board.py").exists():
                say(f"laying out the board {task} starts from")
                checker("build", task, f"/runs/{task}-start")
        well = trials(tasks, arms, a.runs, a.extra_usage_understood)
        say("all done" if well else "done, but for what could not be scored")
        return 0 if well else 1
    finally:
        podman("rm", "-f", "-i", "-t", "2", "board-bench-proxy", "board-bench-agent", check=False)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
