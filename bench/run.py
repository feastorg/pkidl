"""The agent benchmark, all of it: ``just bench``.

Builds the containers, tries them, runs each task by each arm one after another, scores
every board, renders the boards of a task without saying whose they are, and keeps a row
for each attempt in ``bench/results.jsonl``. Stopped, or out of usage, it carries on where
it was when run again. ``bench/README.md`` says what it is for.

    just bench                            every task by every arm
    just bench revisions --arms free      some of the tasks, some of the arms
    just bench --runs 3                   three attempts at each
    just bench revisions --arms words     an arm that runs only where it is named
    just bench retarget --arms source,needs,free --batch retarget     boards for other targets

What is on disk says what is done. An attempt that came to an end has ``attempt.json``, and
one that was scored ``check/score.json``: one that ended is never run again, whatever became
of its scoring. Attempts are of one batch, a directory of ``build/bench/``, and all of a
batch are made from the same things: where those have changed, it stops, and
``just bench --batch <name>`` starts another. Where only what scores has changed, all that
ended is scored again.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from bench import (
    ARMS,
    BEFORE,
    BENCH,
    BOARDS,
    BUILT,
    CHANGES,
    COMPILED,
    INPUTS,
    LAYOUTS,
    NAMED,
    NEEDS,
    RETARGETS,
    REVISIONS,
    ROOT,
    SOURCE,
    TASKS,
    WORDS,
    prepare,
    source,
)

BATCHES = ROOT / "build" / "bench"
RUNS = BATCHES / "1"  # the batch: ``--batch`` names another
RESULTS = ROOT / "bench" / "results.jsonl"
MODEL, EFFORT, LIMIT = "claude-opus-5-6", "high", "3h"
FULL = 0.98  # the share of a window of the plan's usage at which no attempt is started
BILLED = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
# The first two are all there is where nothing is named. A pilot is run by its own name.
GROUPS = {"boards": BOARDS, "revisions": REVISIONS,
          "retarget": [t for t in RETARGETS if not TASKS[t].get("pilot")]}  # fmt: skip
# The arms with a container of their own; the rest have free's.
OWN = ("pkidl", WORDS, SOURCE, NEEDS)
SOLVER = [ROOT / "experiments" / "floorplan" / f"{name}.py"
          for name in ("clash", "floor", "floorplan", "kinds", "search", "strength",
                       "wishes")]  # fmt: skip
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
            *options, f"board-bench-{arm if arm in OWN else 'free'}"]  # fmt: skip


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
    """Try each thing an attempt needs, before one is spent on finding it missing. A command that
    has to fail is followed by ``|| exit 1``: ``bash -e`` does not stop at one under ``!``."""
    has = 'python -c "import pkidl"'
    if arm not in ("pkidl", SOURCE):
        has = f"! {has} || exit 1"
    options = []
    if arm == WORDS:  # with a small board of its own, which is in no image
        options = ["-v", f"{BENCH / 'small'}:/small:ro"]
        has += f"""
        mkdir /tmp/small && cd /tmp/small && cp /small/before.* .
        words show before.kicad_pcb
        words put before.kicad_pcb /small/{CHANGES} --footprints /small/footprints -o new.kicad_pcb
        kicad-cli pcb drc --refill-zones --save-board --exit-code-violations --severity-error \\
            --format json -o new-drc.json new.kicad_pcb
        kicad-cli pcb render --side top -o top.png new.kicad_pcb"""
    if arm in COMPILED:  # with another, which is the one in the arm's guide, and not by the other's
        options = ["-v", f"{BENCH / 'small-source'}:/small:ro"]
        mine, (other,) = COMPILED[arm], [f for a, f in COMPILED.items() if a != arm]
        has += f"""
        mkdir /tmp/small && cd /tmp/small && cp -r /small/. .
        ! compile {other} --places || exit 1
        compile {mine} --places
        compile {mine} -o finished.kicad_pcb
        compile {mine} -o again.kicad_pcb --again finished.compiled.json
        kicad-cli pcb render --side top -o top.png finished.kicad_pcb"""
    say(f"trying the {arm} container")
    podman(
        *agent(arm, *options),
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
        ! curl -sS -m 20 -o /dev/null https://github.com/ || exit 1
        ! curl -sS -m 20 --noproxy '*' -o /dev/null https://github.com/ || exit 1""",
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


# Of an attempt that did not end well: what came of the account's limit, and what of the
# service or the way to it. Whatever else ends one is the agent's own doing.
USAGE = re.compile(r"usage limit|hit your .{0,20}limit|limit reached|out of .{0,20}usage", re.I)
SERVICE = re.compile(
    r"overloaded|rate.?limit|internal server error|connection|network|socket|fetch failed"
    r"|timed? ?out|ECONN|ENOTFOUND|OAuth|authenticat",
    re.I,
)


def ending(events: Path, code: int) -> tuple[str, str]:
    """How an attempt ended, by its events and its exit *code*, and what it said: ``ended``
    or ``out of time``, which are its own ends; ``error``, its agent's own failure; or why
    it does not count: ``usage``, ``service`` or ``container``."""
    if code == 124:
        return "out of time", ""
    seen = []
    for line in events.read_text().splitlines():
        try:
            seen.append(json.loads(line))
        except ValueError:  # cut off as it was written
            continue
    result = next((e for e in reversed(seen) if e.get("type") == "result"), None)
    if result is not None and not result.get("is_error"):
        return "ended", ""
    if result is None:
        if code in (125, 126, 127) or not any(e.get("type") == "assistant" for e in seen):
            return "container", f"it gave {code} and never began"
        if seen[-1].get("subtype") == "api_retry":
            return "service", "it ended as it was trying the API again"
        return "error", f"it gave {code} and no result"
    said = f"{result.get('subtype', '')}: {result.get('result') or result.get('errors') or ''}"
    status = result.get("api_error_status")
    if status == 429 or USAGE.search(said):
        return "usage", said
    if status is not None:  # the API refuses what an agent made too long, and that is its own
        return ("service" if status in (401, 403, 408) or status >= 500 else "error"), said
    return ("service" if SERVICE.search(said) else "error"), said


def _sha(*things: tuple[str, bytes]) -> str:
    sha = hashlib.sha256()
    for name, held in sorted(things):
        sha.update(f"{name} {len(held)}\n".encode() + held)
    return sha.hexdigest()[:16]


def _files(top: Path) -> list[tuple[str, bytes]]:
    paths = [top] if top.is_file() else [p for p in top.rglob("*") if p.is_file()]
    return [(p.relative_to(top.parent).as_posix(), p.read_bytes()) for p in paths]


def _image(name: str) -> tuple[str, bytes]:
    return name, podman("image", "inspect", "-f", "{{.Id}}", name).stdout.strip().encode()


def handed(task: str, arm: str, out: Path) -> str:
    """Write what an attempt starts from into *out*, and give the fingerprint of that and of
    what it runs in and by."""
    prepare(task, arm, out, RUNS / f"{task}-start" if task in BUILT else None)
    by = f"{MODEL} {EFFORT} {LIMIT}".encode()
    return _sha(*_files(out), ("by", by), _image(agent(arm)[-1]))


def laid_out(task: str) -> str:
    """The fingerprint of what the board a revision starts from is built of and by, and the
    board of another target."""
    if task in RETARGETS:
        given = [f for name in INPUTS for f in _files(source(f"{task}-before") / name)]
        by = [SOLVER[0].parent / "sources" / f"{TASKS[task]['source']}.py", *SOLVER,
              BENCH / "compiler.py"]  # fmt: skip
        return _sha(*given, *(f for one in by for f in _files(one)), _image("board-bench-pkidl"))
    was = source(TASKS[task]["revises"])
    given = [f for name in INPUTS for f in _files(was / name)]
    return _sha(*given, *_files(LAYOUTS / task), _image("board-bench-pkidl"))


def scorer(task: str) -> str:
    """The fingerprint of what scores *task*: the scripts, what is said of the task, and the
    container they run in."""
    names = ["bench.py", "points.py"]
    names += ["wanted.py", "targets.py", "compiler.py"] if task in RETARGETS else []
    scripts = [(name, (ROOT / "bench" / name).read_bytes()) for name in names]
    said = json.dumps(TASKS[task], sort_keys=True).encode()
    return _sha(*scripts, ("task", said), _image("board-bench-pkidl"))


def one_batch(tasks: list[str]) -> None:
    """Lay out what the revisions start from, once for a batch, and stop where what the
    batch has was made from anything else than what is here now."""

    def mixed(what: str) -> SystemExit:
        return stop(f"{what} in {RUNS} was made from other inputs, prompts, layout or images "
                    "than there are now, and is not mixed with new attempts. Start another "
                    "batch: just bench --batch <name>")  # fmt: skip

    unfit = []
    for task in tasks:
        if task not in BUILT:
            continue
        mark = RUNS / f"{task}-start" / "made_from"
        if not mark.exists():
            shutil.rmtree(mark.parent, ignore_errors=True)  # one that was stopped half way
            say(f"laying out the board {task} starts from")
            if checker("build", task, f"/runs/{task}-start", check=False):
                mark.write_text(laid_out(task))
            else:  # what it said is in the log above
                unfit.append(task)
        elif mark.read_text() != laid_out(task):
            raise mixed(f"{task}-start")
    if unfit:
        raise stop(f"No agent was started: the board {' and that '.join(unfit)} starts from could "
                   "not be built, or does not pass. Why is said above, under each.")  # fmt: skip
    now: dict[tuple[str, str], str] = {}
    for path in sorted(RUNS.glob("*/attempt.json")):
        ran = json.loads(path.read_text())
        key = ran["task"], ran["arm"]
        if key not in now:
            with tempfile.TemporaryDirectory() as tmp:
                now[key] = handed(*key, Path(tmp) / "work")
        if ran["made_from"] != now[key]:
            raise mixed(path.parent.name)


def void(at: Path, kind: str, why: str) -> None:
    """Keep an attempt that does not count out of the way, and its row in the results."""
    began = json.loads((at / "began.json").read_text())
    record({**began, "void": kind})
    at.rename(f"{at}.void-{time.time_ns()}")
    say(f"{at.name} does not count ({kind}): {why}")


def commit() -> str:
    """The commit a run is made from, with a + where the tree is not it."""
    git = ["git", "-C", str(ROOT)]
    head = subprocess.run([*git, "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    clean = subprocess.run([*git, "diff", "--quiet", "HEAD", "--", ".", ":!bench/results.jsonl"],
                           capture_output=True)  # fmt: skip
    return head.stdout.strip() + ("+" if clean.returncode else "")


def attempt(task: str, arm: str, trial: int, order: int, where: str) -> None:
    """Run an agent, and keep what it did. One that something else than its agent cut short
    stops the benchmark: it is kept too, and does not count. *where* is how far the batch is."""
    room()
    name = f"{task}-{arm}-{trial}"
    at = RUNS / name
    if (at / "began.json").exists():
        void(at, "stopped", "the benchmark was stopped as it ran")
    (at / "claude").mkdir(parents=True, exist_ok=True)
    if (at / "work").exists():
        shutil.rmtree(at / "work")  # stopped before its agent began
    date = datetime.now().astimezone().isoformat(timespec="milliseconds")
    ran = {"date": date, "commit": commit(),
           "batch": RUNS.name, "made_from": handed(task, arm, at / "work"),
           "model": MODEL, "effort": EFFORT, "task": task, "arm": arm, "trial": trial,
           "order": order}  # fmt: skip
    (at / "began.json").write_text(json.dumps(ran, indent=2) + "\n")
    say(f"{where} {name}: started, for {LIMIT} at the most")
    before, clock = used(), time.monotonic()
    code, why = claude(arm, at / "events.jsonl",
                       ["-v", f"{at}/work:/work", "-v", f"{at}/claude:/home/agent/.claude"],
                       "timeout", LIMIT, "claude", "-p", "Read TASK.md and do what it says.",
                       "--dangerously-skip-permissions",
                       "--disallowedTools", "WebFetch,WebSearch")  # fmt: skip
    kind, said = ("usage", why) if why else ending(at / "events.jsonl", code)
    if kind not in ("ended", "out of time", "error"):
        void(at, kind, said or (at / "stderr.txt").read_text()[-2000:])
        raise stop("Run this again to carry on.")
    ran |= {"seconds": round(time.monotonic() - clock), "ending": kind,
            "tokens": usage(at / "claude"), "plan": {"before": before, "after": None}}  # fmt: skip
    (at / "attempt.json").write_text(json.dumps(ran, indent=2) + "\n")
    say(f"{where} {name}: {kind}{said and ': ' + said[:500]}")
    probe()
    ran["plan"]["after"] = used()
    (at / "attempt.json").write_text(json.dumps(ran, indent=2) + "\n")
    say("of the plan, used: " + ", ".join(f"{u:.0%} of {w}" for w, u in used().items()))


def score(task: str, arm: str, trial: int) -> bool:
    """Score an attempt that ended, where what would score it now has not, and put its row in
    the results: whether it was scored, which a board that fails its gates is."""
    name = f"{task}-{arm}-{trial}"
    at, by = RUNS / name, scorer(task)
    kept = at / "check" / "score.json"
    if not kept.exists() or json.loads(kept.read_text()).get("scorer") != by:
        more = ["--start", f"/runs/{task}-start"] if task in REVISIONS else []
        if arm == "pkidl":  # /work is where it was written, and here it is the container's own
            more += ["--file", f"/runs/{name}/work/board.py", "--run", "/work"]
        if arm == WORDS:
            more += ["--words", f"/runs/{name}/work/{CHANGES}"]
        if arm in COMPILED:
            more += ["--by", f"/runs/{name}/work/{COMPILED[arm]}"]
        if not checker("check", task, f"/runs/{name}/work/finished.kicad_pcb",
                       f"/runs/{name}/check", "--scorer", by, *more, check=False):  # fmt: skip
            say(f"{name} ended and could not be scored. It is kept: run this again to score it.")
            return False
    found = row(json.loads((at / "attempt.json").read_text()),
                json.loads(kept.read_text()))  # fmt: skip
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
    if "list" in found:  # each point: whether it holds, or null for one that is for an eye
        found["list"] = {point: said["so"] for point, said in found["list"].items()}
        found["missed"] = [point for point, so in found["list"].items() if so is False]
    if ran["ending"] == "error":  # whatever board it left
        found.update(passes=False, fails=["its agent ended in an error", *found["fails"]])
    return {**ran, **found}


def record(found: dict) -> bool:
    """Put *found* in the results, for the row of the same attempt where there is one:
    whether that changed them."""
    was = RESULTS.read_text().splitlines() if RESULTS.exists() else []
    key = ("date", "task", "arm", "trial")
    line = json.dumps(found, ensure_ascii=False)
    if line in was:
        return False
    same = [[json.loads(row)[k] for k in key] == [found[k] for k in key] for row in was]
    rows = [line if s else row for s, row in zip(same, was, strict=True)]
    RESULTS.write_text("\n".join(rows if any(same) else [*rows, line]) + "\n")
    return True


def trials(tasks: list[str], arms: list[str], runs: int, understood: bool) -> bool:
    """Run and score what has not been: whether everything was scored. The arms of a trial
    go in an order drawn at random, after any that ran before. All of the batch that ended
    is looked at first, so that one scorer scores it."""
    well, asked = True, False
    for path in sorted(RUNS.glob("*/attempt.json")):
        ended = json.loads(path.read_text())
        well &= score(ended["task"], ended["arm"], ended["trial"])
    every = [f"{t}-{a}-{n}" for n in range(1, runs + 1) for t in tasks for a in arms]
    done = sum((RUNS / name / "attempt.json").exists() for name in every)
    for trial in range(1, runs + 1):
        for task in tasks:
            ran = {a for a in NAMED if (RUNS / f"{task}-{a}-{trial}" / "attempt.json").exists()}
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
                done += 1
                attempt(task, arm, trial, i, f"[{done}/{len(every)}]")
                well &= score(task, arm, trial)
            boards = [f"{task}-{arm}-{trial}/check/finished.kicad_pcb" for arm in arms]
            before = ["--start", f"/runs/{task}-start"] if task in REVISIONS else []
            boards = [f"/runs/{board}" for board in boards if (RUNS / board).exists()]
            out = f"{task}-{trial}-views-of-{len(boards)}"
            if len(boards) > 1 and not (RUNS / f"{out}.key.json").exists():
                checker("views", task, f"/runs/{out}", *boards, *before)
    return well


def voids() -> None:
    """Say what did not count, by arm, so that an arm whose attempts are voided is seen."""
    rows = (
        [json.loads(line) for line in RESULTS.read_text().splitlines()] if RESULTS.exists() else []
    )
    mine = [r for r in rows if r.get("batch") == RUNS.name]
    for arm in NAMED:
        why = Counter(r["void"] for r in mine if r["arm"] == arm and "void" in r)
        ran = sum(r["arm"] == arm and "void" not in r for r in mine)
        if ran or why:
            say(
                f"{arm}: {ran} counted, {why.total()} not"
                + "".join(f", {n} for {kind}" for kind, n in sorted(why.items()))
            )


def main(argv: list[str]) -> int:
    global RUNS
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    known = [t for t in TASKS if t not in BEFORE]
    parser.add_argument(
        "tasks",
        nargs="*",
        metavar="task",
        help=f"{', '.join([*GROUPS, *known])}: the first two, if none",
    )
    parser.add_argument("--arms", default=",".join(ARMS),
                        help=f"%(default)s, or some of them, or {WORDS}, on revisions; "
                        f"{SOURCE}, {NEEDS} and free, on retarget")  # fmt: skip
    parser.add_argument("--runs", type=int, default=1, help="attempts at each")
    parser.add_argument("--extra-usage-understood", action="store_true",
                        help="run though the account may go on to billed usage")  # fmt: skip
    parser.add_argument("--batch", default="1", help="%(default)s, or the name of another")
    a = parser.parse_args(argv)
    if billed := [name for name in BILLED if os.environ.get(name)]:
        parser.error(f"{' and '.join(billed)} is set, and is billed by use: the benchmark runs on "
                     "a Claude subscription alone. Unset it.")  # fmt: skip
    asked = [t for name in a.tasks or ("boards", "revisions") for t in GROUPS.get(name, [name])]
    arms = a.arms.split(",")
    if wrong := sorted({*asked, *arms} - {*known, *NAMED}):
        parser.error(f"not a task or an arm: {', '.join(wrong)}")
    tasks = [t for t in TASKS if t in asked]
    if WORDS in arms and (new := [t for t in tasks if t not in REVISIONS]):
        parser.error(f"{WORDS} changes a finished board, and these are none: {', '.join(new)}")
    targeted = [t for t in tasks if t in RETARGETS]
    if ({*arms} & {*COMPILED} and not targeted) or (
            targeted and (targeted != tasks or {*arms} - {*COMPILED, "free"})):  # fmt: skip
        parser.error(
            f"a board for another target is made by {SOURCE}, {NEEDS} and free alone, and "
            "the first two make no other: name such boards by themselves, with "
            f"--arms {SOURCE},{NEEDS},free"
        )
    if missing := [t for t in REVISIONS if not (LAYOUTS / t / "board.py").is_file()]:
        # All of them, whatever is asked for: none is written once an arm has been seen.
        parser.error("these have no board to start from, bench/revisions/<task>/board.py, and "
                     f"nothing runs until all have: {', '.join(missing)}")  # fmt: skip
    if not re.fullmatch(r"[\w-]+", a.batch):
        parser.error(f"--batch {a.batch!r}: a name of letters, digits, - and _")
    RUNS = BATCHES / a.batch
    RUNS.mkdir(parents=True, exist_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        say("building the containers")
        named = [arm for arm in (WORDS, *COMPILED)
                 if arm in arms or any(RUNS.glob(f"*-{arm}-*/attempt.json"))]  # fmt: skip
        for target in ("proxy", "free", "pkidl", *named):
            podman("build", "-q", "--target", target, "-t", f"board-bench-{target}",
                   "-f", ROOT / "bench" / "Containerfile", ROOT)  # fmt: skip
        login()
        for network, inside in (("board-bench", ["--internal"]), ("board-bench-out", [])):
            if podman("network", "exists", network, check=False).returncode:
                podman("network", "create", *inside, network)
        podman("run", "-d", "--rm", "--replace", "--name", "board-bench-proxy",
               "--network", "board-bench-out,board-bench", "board-bench-proxy")  # fmt: skip
        time.sleep(2)
        for container in ("free", *(arm for arm in OWN if arm in arms)):
            try_out(container)
        one_batch(tasks)
        try:
            well = trials(tasks, arms, a.runs, a.extra_usage_understood)
        finally:
            voids()
        say("all done" if well else "done, but for what could not be scored")
        return 0 if well else 1
    finally:
        podman("rm", "-f", "-i", "-t", "2", "board-bench-proxy", "board-bench-agent", check=False)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
