#!/usr/bin/env python3
"""DUNE board: agents, art-to-Phlex runs and other projects on one page, in a herdr pane.

  board.py              live page (keys: 1-9 go to agent, j/k scroll, e edit, r refresh, q quit)
  board.py --once       print the page once, without colour if the output is not a terminal
  board.py --open       open the page in a new herdr tab (what the plugin action runs)
  --config FILE         use FILE instead of the plugin's projects.ini

The board only reads: herdr's agent list, `ps`, Claude's session files, `git` (without
taking locks), the report files that art-to-phlex-agents writes, and a GitHub project
(`gh project item-list`) if projects.ini names one. It never changes a repository or a
report. The only file it makes is its own projects.ini, the first time. Standard library
only, Python 3.8+.
"""

import argparse
import configparser
import glob
import json
import math
import os
import re
import select
import shlex
import shutil
import subprocess
import sys
import textwrap
import threading
import time
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
HERDR = os.environ.get("HERDR_BIN_PATH") or "herdr"
GIT_EVERY = 30  # seconds between git calls for one directory
TRACKER_EVERY = 600  # seconds between reads of the GitHub project
HANDED_OFF = {"validation and review", "pr open", "merged", "parked"}  # project Stage values

OK, NOTES, BAD, STALE, TODO, SKIP, ODD = "ok", "notes", "bad", "stale", "todo", "skip", "odd"


def rgb(colour, bold=False):
    r, g, b = (int(colour[i:i + 2], 16) for i in (0, 2, 4))
    return f"{'1;' if bold else ''}38;2;{r};{g};{b}"


def pill(colour):
    """Dark text on a coloured background."""
    r, g, b = (int(colour[i:i + 2], 16) for i in (0, 2, 4))
    return f"1;38;2;17;17;27;48;2;{r};{g};{b}"


# Catppuccin Mocha, herdr's default theme. Every state also has its own mark, for readers
# who cannot tell the colours apart.
RED, PEACH, YELLOW, GREEN = "f38ba8", "fab387", "f9e2af", "a6e3a1"
BLUE, MAUVE, TEXT, SOFT, FAINT, LINE = "89b4fa", "cba6f7", "cdd6f4", "a6adc8", "7f849c", "45475a"
MARK = {OK: ("✓", rgb(GREEN)), NOTES: ("!", rgb(YELLOW)), BAD: ("✗", rgb(RED, True)),
        STALE: ("~", rgb(PEACH)), TODO: ("·", rgb(FAINT)), SKIP: ("-", rgb(FAINT)),
        ODD: ("?", rgb(MAUVE))}
AGENT_COLOUR = {"blocked": rgb(RED, True), "working": rgb(YELLOW), "done": rgb(GREEN, True),
                "idle": rgb(BLUE), "needs you": rgb(RED, True), "review": rgb(GREEN, True),
                "job running": rgb(BLUE), "queued": rgb(MAUVE)}
AGENT_PILL = {"blocked": ("◆", RED), "working": ("▶", YELLOW), "done": ("✓", GREEN),
              "idle": ("○", BLUE), "needs you": ("◆", RED), "review": ("✓", GREEN),
              "job running": ("▷", BLUE), "queued": ("…", MAUVE)}
STATE_ORDER = ("needs you", "review", "done", "working", "job running", "queued", "idle")
ACTIVE = {"working", "job running", "queued"}

# Icons sit beside words and never replace them. Use only emoji that are one character and
# always two cells wide: those that need U+FE0F (such as the desert) break the card edges.
EMOJI = {
    "agents": "🤖", "runs": "🚀", "handed": "🏁", "projects": "🔭", "board": "🐫",
    "empty": "🌵", "waiting": "🔔", "clear": "🌴", "day": "🌞", "night": "🌙", "memory": "🧠",
    "blocked": "✋", "working": "🔨", "done": "✅", "idle": "💤", "unknown": "❔",
    "needs you": "✋", "review": "👀", "job running": "🏃", "queued": "⏳",
    "you": "👉", "agent": "🤖",
    "in review": "👀", "pr open": "📬", "merged": "🎉", "parked": "🧊",
    "art compare identical": "🎯", "unit tests pass": "🧪",
    # packages and projects; "icon =" in projects.ini overrides these
    "larsim": "🎲", "larreco": "🧩", "larana": "📊", "larevt": "📚", "dunereco": "🧩",
    "dunesim": "🎲", "art-to-phlex-agents": "🧰", "package": "📦"}
# From Nerd Fonts, which WezTerm has built in. One cell each.
LOGOS = {"branch": "\ue0a0", "github": "\uf09b"}
MOONS = "🌑🌒🌓🌔🌕"
# Agent marks: ordinary characters in the maker's colour.
AGENT_LOGO = {"claude": ("✻", "d97757"), "codex": ("⬢", "94e2d5"), "gemini": ("✦", "89b4fa")}
WORDMARK = ("█▀▄ █ █ █▄ █ █▀▀", "█▄▀ █▄█ █ ▀█ ██▄")
SAND = ("f2682b", "f3a054", YELLOW, "f3a054", "7caed5")   # the DUNE logo's colours, and yellow

# column, report file, verdict words (longest first), patch that makes the report out of date
STAGES = [
    ("extr", "MIGRATION_NOTES.md", None, None),
    ("verif", "VERIFICATION.md",
     [("pass with notes", NOTES), ("pass", OK), ("fail", BAD)], "extraction.patch"),
    ("revw", "REVIEW.md",
     [("needs discussion", BAD), ("fix first", BAD), ("ship", OK)], "extraction.patch"),
    ("units", "UNITS.md", None, None),
    ("tests", "TESTS.md", None, None),
    ("t-rev", "REVIEW-tests.md",
     [("needs discussion", BAD), ("fix first", BAD), ("ship", OK)], None),
    ("build", "VALIDATION.md",
     [("could not validate", BAD), ("different", BAD), ("identical", OK),
      ("pass with notes", NOTES), ("pass", OK), ("fail", BAD)], "extraction.patch"),
    ("analy", "ANALYSIS.md",
     [("reproduces on reached paths", NOTES), ("could not analyse", BAD), ("reproduces", OK),
      ("differs", BAD)], "extraction.patch"),
    ("summ", "SUMMARY.md", None, None),
    ("s-rev", "REVIEW-summary.md",
     [("needs discussion", BAD), ("fix first", BAD), ("ship", OK)], None),
]
OPTIONAL = {"build", "analy"}
KEY = ((OK, "passed"), (NOTES, "passed, with notes"), (BAD, "problem"), (STALE, "out of date"),
       (ODD, "unclear"), (TODO, "not yet"), (SKIP, "optional, not run"))
COLUMNS = (("extr", "extract"), ("verif", "verify"), ("revw", "code review"),
           ("t-rev", "test review"), ("build", "build, compare"), ("analy", "analyse"),
           ("s-rev", "summary review"))


# ---------- small helpers ----------

def clean(text):
    """Report and repository text goes to a terminal, so drop control characters."""
    return "".join(c for c in str(text) if c.isprintable())


def cells(text):
    """Terminal cells the text takes: an emoji takes two.

    The logo's blocks (U+1FB00 on) take one, but Python 3.8's tables are too old to know them.
    """
    return sum(0 if unicodedata.combining(c) or c in "\u200d\ufe0f" else
               1 if "\U0001fb00" <= c <= "\U0001fbff" else
               2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def clip(text, room):
    """The text cut to at most this many cells, ending in … if it was cut."""
    if cells(text) <= room:
        return text
    out = ""
    for c in text:
        if cells(out + c) > room - 1:
            break
        out += c
    return out + "…" if room > 0 else ""


def shade(stops, at):
    """The colour at 0..1 along a gradient."""
    at = min(max(at, 0), 1) * (len(stops) - 1)
    i = min(int(at), len(stops) - 2)
    a, b = ([int(c[k:k + 2], 16) for k in (0, 2, 4)] for c in stops[i:i + 2])
    return "".join(f"{round(x + (y - x) * (at - i)):02x}" for x, y in zip(a, b))


def run(argv, timeout=8):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout if p.returncode == 0 else None


def herdr(*args):
    out = run([HERDR, *args])
    try:
        return json.loads(out)["result"] if out else None
    except (ValueError, KeyError, TypeError):
        return None


def expand(path):
    return os.path.realpath(os.path.expanduser(os.path.expandvars(path.strip())))


def inside(path, root):
    return path == root or path.startswith(root.rstrip("/") + "/")


def age(seconds):
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            return f"{int(seconds // size)}{unit}"
    return "now"


# ---------- settings ----------

def config_path(given):
    if given:
        return os.path.expanduser(given)
    base = os.environ.get("HERDR_PLUGIN_CONFIG_DIR")
    if not base:
        base = (run([HERDR, "plugin", "config-dir", "dune.board"]) or "").strip()
    if not base or not os.path.isabs(base):
        base = os.path.expanduser("~/.config/dune-board")
    path = os.path.join(base, "projects.ini")
    if not os.path.exists(path):
        os.makedirs(base, exist_ok=True)
        shutil.copyfile(os.path.join(HERE, "projects.example.ini"), path)
    return path


def load_config(path):
    ini = configparser.ConfigParser(interpolation=None)
    error = None
    try:
        with open(path, encoding="utf-8") as f:
            ini.read_file(f)
    except (OSError, configparser.Error, UnicodeDecodeError) as e:
        error = f"cannot read {path}: {str(e).splitlines()[0]}"

    def number(key, default):
        try:
            return max(1.0, ini.getfloat("board", key, fallback=default))
        except ValueError:
            return default

    notes = [expand(p) for p in ini.get("board", "notes", fallback="").split(",") if p.strip()]
    projects = []
    for section in ini.sections():
        if section.lower().startswith("project"):
            s = ini[section]
            projects.append({
                "name": clean(section[7:].strip(" :") or "unnamed"),
                "path": expand(s["path"]) if s.get("path", "").strip() else None,
                "status": clean(s.get("status", "")), "next": clean(s.get("next", "")),
                "icon": clean(s.get("icon", "")).strip()[:1]})
    tracker = re.fullmatch(r"\s*([\w-]+)/(\d+)\s*", ini.get("board", "tracker", fallback=""))
    hide = {h.strip() for h in ini.get("board", "hide", fallback="").split(",") if h.strip()}
    icons = ini.get("board", "icons", fallback="all").strip().lower()
    return {"icons": icons if icons in ("all", "emoji", "plain") else "all",
            "tracker": tracker.groups() if tracker else None, "hide": hide,
            "queue": expand(ini.get("board", "queue", fallback="")) if
            ini.get("board", "queue", fallback="").strip() else None,
            "notes": notes, "projects": projects, "refresh": number("refresh", 5.0),
            "warn": number("mem_warn_gb", 8.0), "error": error}


# ---------- git ----------

class Git:
    def __init__(self):
        self.cache = {}

    def _git(self, path, *args):
        return run(["git", "--no-optional-locks", "-C", path, *args])

    def _cached(self, key, make):
        hit = self.cache.get(key)
        if not hit or time.time() - hit[0] > GIT_EVERY:
            hit = self.cache[key] = (time.time(), make())
        return hit[1]

    def info(self, path):
        """Branch and main clone of the directory, or None outside git."""
        def make():
            out = self._git(path, "rev-parse", "--git-common-dir")
            if not out:
                return None
            common = os.path.realpath(os.path.join(path, out.strip()))
            main = os.path.dirname(common) if os.path.basename(common) == ".git" else common
            branch = (self._git(path, "branch", "--show-current") or "").strip()
            return {"main": main, "branch": clean(branch) or "detached"}
        return self._cached(("info", path), make)

    def status(self, path):
        def make():
            out = self._git(path, "status", "--porcelain=v2", "--branch")
            if out is None:
                return None
            ahead = re.search(r"^# branch\.ab \+(\d+) -(\d+)", out, re.M)
            return {"changed": sum(not line.startswith("#") for line in out.splitlines()),
                    "ahead": int(ahead[1]) if ahead else 0,
                    "behind": int(ahead[2]) if ahead else 0}
        return self._cached(("status", path), make)

    def extractions(self, path):
        """Module and worktree for each phlex-extract/<Module> branch checked out."""
        def make():
            found, tree = [], None
            for line in (self._git(path, "worktree", "list", "--porcelain") or "").splitlines():
                if line.startswith("worktree "):
                    tree = line[9:]
                elif line.startswith("branch refs/heads/phlex-extract/"):
                    found.append((clean(line.split("phlex-extract/", 1)[1]), tree))
            return found
        return self._cached(("trees", path), make)


# ---------- GitHub project ----------

class Tracker:
    """Stage, Validation and Review of each module, from issues titled "<package>: <Module>"."""

    def __init__(self):
        self.source, self.items, self.error, self.read_at, self.thread = None, {}, None, 0, None

    def _read(self, source):
        out = run(["gh", "project", "item-list", source[1], "--owner", source[0],
                   "--limit", "1000", "--format", "json"], timeout=40)
        try:
            items = {}
            for i in json.loads(out)["items"] if out else []:
                found = re.fullmatch(r"([\w-]+): ([\w-]+)", i.get("title") or "")
                if found and i.get("stage"):
                    items["-".join(found.groups())] = {
                        k: clean(i.get(k) or "") for k in ("stage", "validation", "review")}
        except (ValueError, KeyError, TypeError, AttributeError):
            out = None
        if out:
            self.items, self.error = items, None
        else:   # keep the last good answer
            self.error = f"cannot read GitHub project {source[0]}/{source[1]}"

    def get(self, source, wait=False):
        """What is known now. The read runs in the background unless wait is set."""
        if source != self.source:
            self.source, self.items, self.error, self.read_at = source, {}, None, 0
        if source and time.time() - self.read_at > TRACKER_EVERY and not (
                self.thread and self.thread.is_alive()):
            self.read_at = time.time()
            self.thread = threading.Thread(target=self._read, args=(source,), daemon=True)
            self.thread.start()
        if wait and self.thread:
            self.thread.join()
        return self.items


# ---------- agents and memory ----------

def processes():
    table, children = {}, {}
    for line in (run(["ps", "-axo", "pid=,ppid=,rss=,comm="]) or "").splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4 and all(p.isdigit() for p in parts[:3]):
            pid, ppid, rss = map(int, parts[:3])
            table[pid] = (rss * 1024, clean(os.path.basename(parts[3])))
            children.setdefault(ppid, []).append(pid)
    return table, children


def tree_memory(root, table, children):
    """Resident memory of a process and its descendants, and the program using most of it."""
    total, by_name, todo, seen = 0, {}, [root], set()
    while todo:
        pid = todo.pop()
        if pid in seen or pid not in table:
            continue
        seen.add(pid)
        rss, name = table[pid]
        total += rss
        by_name[name] = by_name.get(name, 0) + rss
        todo += children.get(pid, [])
    return total, max(by_name, key=by_name.get) if by_name else ""


def descendants(root, children):
    """A process and everything under it, nearest first."""
    todo, seen = [root], []
    while todo:
        pid = todo.pop(0)
        if pid not in seen:
            seen.append(pid)
            todo += children.get(pid, [])
    return seen


def claude_session(pids):
    """What Claude Code says about the first of these processes that is one of its sessions.

    status is busy (Claude or a subagent is working), shell (only a background command is
    running), waiting (a prompt is open) or idle. herdr calls both shell and idle "idle"."""
    roots = {os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"),
             *glob.glob(os.path.expanduser("~/.claude*"))}
    for pid in pids:
        for root in roots:
            try:
                with open(os.path.join(root, "sessions", f"{pid}.json"), encoding="utf-8") as f:
                    found = json.load(f)
            except (OSError, ValueError):
                continue
            if isinstance(found, dict):
                return found
    return {}


def seconds(etime):
    """ps elapsed time, [[dd-]hh:]mm:ss, in seconds."""
    days, _, clock = etime.rpartition("-")
    total = 0
    for part in clock.split(":"):
        total = total * 60 + int(part)
    return total + 86400 * int(days or 0)


KIT_JOB = re.compile(r"/build_and_compare\.sh((?:\s+\S+)+)$")
BUILDERS = {"cc1plus": "compiling", "ninja": "building", "make": "building", "lar": "lar job"}


def read_jobs(pids, started):
    """The kit's build and compare steps among these processes, as (seconds, text), newest
    first. Outside the kit, a compiler or lar is named instead."""
    steps, other = {}, []
    for pid in pids:
        elapsed, args = started.get(pid, (0, ""))
        found = KIT_JOB.search(args)
        if found and re.match(r"\S*(ba|z)?sh\s+/", args) and " -c " not in args:
            words = found[1].split()
            step = "in" if "--in-container" in words else "out"
            words = [w for i, w in enumerate(words)
                     if w not in ("--in-container", "-C") and (not i or words[i - 1] != "-C")]
            steps.setdefault(step, []).append((elapsed, clean(" ".join(words[:3]))))
        name = os.path.basename(args.split(None, 1)[0]) if args else ""
        if name in BUILDERS:
            other.append((elapsed, BUILDERS[name]))
    return sorted(steps.get("in") or steps.get("out") or other)


def read_queue(path):
    """Steps waiting for memory, {module: [time it started to wait]}, from files named
    wait.<class>.<rank>.<unix time>.<Module>.<number>, which exist only while a step waits."""
    found = {}
    for f in glob.glob(os.path.join(glob.escape(path), "wait.*")) if path else []:
        parts = os.path.basename(f).split(".")
        if len(parts) == 6 and parts[3].isdigit():
            found.setdefault(parts[4], []).append(int(parts[3]))
    return found


def read_started():
    """{pid: (seconds running, command line)} of every process."""
    started = {}
    for line in (run(["ps", "-axww", "-o", "pid=,etime=,args="]) or "").splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit():
            try:
                started[int(parts[0])] = (seconds(parts[1]), parts[2])
            except ValueError:
                continue
    return started


def agent_state(known, session, jobs, waits, run):
    """What an agent is doing, as (state, detail). herdr sees only whether the prompt is
    empty, so an agent that waits for its own build looks idle to it.

    run is the agent's open or handed-off module run, or None."""
    now = time.time()
    status = session.get("status")
    if known == "blocked" or status == "waiting" or session.get("waitingFor"):
        return "needs you", "a prompt is open"
    job = f"{age(jobs[0][0])} {jobs[0][1]}" if jobs else ""
    if known == "working" or status == "busy":
        return "working", job
    if status == "shell" or (jobs and not status):
        # A step waits inside its container, so it is also in jobs.
        if waits and len(waits) >= len(jobs):
            return "queued", f"{age(now - min(waits))} {jobs[0][1] if jobs else 'a step'}"
        return "job running", job or "background command"
    if run is None:
        return known, ""
    since = session.get("statusUpdatedAt")
    stopped = f"stopped {age(now - since / 1000)} ago".replace("now ago", "just now") \
        if isinstance(since, (int, float)) else "stopped"
    return ("review" if run["ready"] else "needs you"), stopped


def settle(agents, runs, waits):
    """Give each agent its state, and let a run wait for you only if its agent has stopped."""
    by_name = {r["name"]: r for r in runs}
    for a in agents:
        r = by_name.get(a["run"])
        a["state"], a["detail"] = agent_state(
            a["herdr"], a["session"], a["jobs"],
            waits.get(a["run"].split("-", 1)[-1], []) if a["run"] else [], r)
    for r in runs:
        states = {a["state"] for a in agents if a["run"] == r["name"]}
        if "needs you" in states:
            if r["who"] != "you":
                r["who"], r["step"] = "you", "answer the agent, which has stopped"
        elif states & ACTIVE:
            if r["who"] == "you":
                r["who"], r["step"] = "agent", "still going; latest report: " + r["step"]
        elif "review" in states and r["who"] != "you":
            r["who"], r["step"] = "you", "read the hand-off"
    agents.sort(key=lambda a: (STATE_ORDER.index(a["state"]) if a["state"] in STATE_ORDER
                               else len(STATE_ORDER), a["pane"]))
    runs.sort(key=lambda r: (r["who"] != "you", -r["changed"], r["name"]))


def read_agents(git, peaks):
    found = herdr("agent", "list")
    if found is None:
        return None
    table, children = processes()
    started = read_started()
    agents = []
    for a in found.get("agents", []):
        pane = a.get("pane_id", "")
        cwd = a.get("foreground_cwd") or a.get("cwd") or ""
        cwd = os.path.realpath(cwd) if cwd else ""
        info = herdr("pane", "process-info", "--pane", pane) or {}
        shell = (info.get("process_info") or {}).get("shell_pid")
        mem, top = tree_memory(shell, table, children) if shell else (0, "")
        key = a.get("terminal_id") or pane
        if mem >= peaks.get(key, (0, ""))[0]:
            peaks[key] = (mem, top)
        pids = descendants(shell, children) if shell else []
        known = clean(a.get("agent_status") or "unknown")
        agents.append({
            "pane": pane, "cwd": cwd, "state": known, "herdr": known, "detail": "",
            "session": claude_session(pids), "jobs": read_jobs(pids, started),
            "name": clean(a.get("name") or a.get("agent") or "agent"),
            "git": git.info(cwd) if os.path.isdir(cwd) else None,
            "mem": mem, "top": top, "peak": peaks[key]})
    return agents


# ---------- runs ----------

def other_layouts(lines, words, match):
    """Verdict layouts seen in real reports, tried when the usual places have no clear one."""
    # "Round 2 verdict: ship." or "Current verdict (round 3): fix first" near the top.
    for line in lines[:15]:
        found = re.match(r"(?:current |round \d+ )verdict\b\s*(?:\([^)]*\))?\s*:\s*(.+)", line, re.I)
        if found:
            return match(found[1])
    # A table with a Verdict column, one file per row: the worst verdict counts.
    for i, line in enumerate(lines[:15]):
        head = [c.strip().lower() for c in line.strip("|").split("|")]
        if line.startswith("|") and "verdict" in head[1:]:
            column, found = head.index("verdict"), []
            for row in lines[i + 2:]:
                if not row.startswith("|"):
                    break
                cells = [c.strip() for c in row[1:].split("|")]
                if len(cells) > column and cells[column]:
                    found.append(match(cells[column]))
            return worst(found)
    # "SUMMARY.md: ship. explainer.html: ship." or only the verdict, as the last line.
    if lines:
        named = re.findall(r"[\w.-]+\.(?:md|html):\s*([^.]+)", lines[-1])
        return worst([match(n) for n in named]) if named else match(lines[-1])
    return None


def worst(found):
    if not found or None in found:
        return None
    return min(found, key=lambda f: (BAD, NOTES, OK).index(f[0]))


def read_verdict(path, words):
    """The state for the report's verdict, or ODD if there is no clear one."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = [re.sub(r"[*`_]", "", line).strip() for line in f if line.strip()]
    except OSError:
        return ODD, "cannot read the report"

    def match(text):
        text = text.strip(" .:").lower()
        for word, state in words:
            if re.match(re.escape(word) + r"(?!\w)", text):
                rest = text[len(word):].lstrip()
                return None if rest.startswith("/") else (state, word)  # "PASS / FAIL" template
        return None

    # A "| Verdict | X |" row heads VERIFICATION.md; its later tables also have that word.
    for line in lines[:15]:
        row = re.match(r"\|\s*verdict\s*\|\s*([^|]*)\|", line, re.I)
        if row:
            return match(row[1]) or other_layouts(lines, words, match) or (
                ODD, "no clear verdict")
    # Other reports end with the verdict, on a "Verdict: X" line or under a heading.
    for i in range(len(lines) - 1, -1, -1):
        found = re.match(r"#*\s*verdict\b\s*:?\s*(.*)", lines[i], re.I)
        if found:
            text = found[1] or (lines[i + 1] if i + 1 < len(lines) else "")
            return match(re.sub(r"^verdict\s*:?\s*", "", text, flags=re.I)) or \
                other_layouts(lines, words, match) or (ODD, "no clear verdict")
    return other_layouts(lines, words, match) or (ODD, "no clear verdict")


def mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0


def read_run(name, notes, tree):
    cells, words = {}, {}
    for col, file, verdicts, patch in STAGES:
        path = os.path.join(notes, file) if notes else ""
        if not path or not os.path.isfile(path):
            cells[col] = SKIP if col in OPTIONAL else TODO
            continue
        cells[col], words[col] = read_verdict(path, verdicts) if verdicts else (OK, "")
        # After a fix the extractor writes a new patch: older reports describe the old code.
        if patch and mtime(os.path.join(notes, patch)) > mtime(path) + 1:
            cells[col] = STALE
    rounds = 1 + len(glob.glob(os.path.join(glob.escape(notes), "VERIFICATION-round*.md"))) \
        if notes else 1
    files = glob.glob(os.path.join(glob.escape(notes), "*")) if notes else []
    who, step = next_step(cells, words, rounds)
    return {"name": clean(name), "tree": tree, "cells": cells, "rounds": rounds, "who": who,
            "ready": bool(notes) and (os.path.isfile(os.path.join(notes, "HANDOFF.md"))
                                      or cells["s-rev"] in (OK, NOTES)),
            "step": step, "changed": max([mtime(f) for f in files] or [0])}


def next_step(c, words, rounds):
    """Who acts next and what they do, in the order of the art-phlex-orchestrate steps."""
    def odd(col, label):
        return ("you", f"read the {label}: the board finds no clear verdict") \
            if c[col] == ODD else None

    if c["extr"] == TODO:
        return "agent", "separate and extract"
    if c["verif"] == TODO:
        return "agent", "verify"
    if c["verif"] == STALE:
        return "agent", "verify again: the patch is newer than the report"
    if c["verif"] == BAD:
        if rounds >= 2:
            return "you", f"decide: verification failed after {rounds} rounds"
        return "agent", "extractor fixes the verifier's findings"
    if c["verif"] == ODD:
        return odd("verif", "verification")
    if c["revw"] == TODO:
        return "agent", "review the code"
    if c["revw"] == STALE:
        return "agent", "review again: the patch is newer than the report"
    if c["revw"] == BAD:
        return ("you", "the reviewer asks for a discussion") \
            if words["revw"] == "needs discussion" else ("agent", "extractor fixes the review")
    if c["revw"] == ODD:
        return odd("revw", "code review")
    if c["units"] == TODO:
        return "agent", "list the units"
    if c["tests"] == TODO:
        return "agent", "write unit tests"
    if c["t-rev"] == TODO:
        return "agent", "review the tests"
    if c["t-rev"] == BAD:
        return ("you", "the test reviewer asks for a discussion") \
            if words["t-rev"] == "needs discussion" else ("agent", "tester fixes the tests")
    if c["t-rev"] == ODD:
        return odd("t-rev", "test review")
    for col, label in (("build", "before-and-after comparison"), ("analy", "analysis")):
        if c[col] == STALE:
            return "agent", f"repeat the {label}: the patch is newer"
        if c[col] == BAD:
            return ("you", f"the {label} is inconclusive") \
                if words[col].startswith("could not") else \
                ("agent", f"extractor: the {label} found a difference")
        if c[col] == ODD:
            return odd(col, label)
    if c["summ"] == TODO:
        return "agent", "write the summary"
    if c["s-rev"] == TODO:
        return "agent", "review the summary"
    if c["s-rev"] == BAD:
        return "agent", "manager fixes the summary"
    if c["s-rev"] == ODD:
        return odd("s-rev", "summary review")
    if c["build"] == SKIP:
        return "you", "NOT BUILT: build it and compare with art before you use it"
    return "you", "read the report, then commit to your fork"


def read_runs(cfg, git, tracked):
    notes, trees = {}, {}
    for root in cfg["notes"]:
        for path in sorted(glob.glob(os.path.join(glob.escape(root), "*", ""))):
            if any(os.path.isfile(os.path.join(path, s[1])) for s in STAGES):
                notes.setdefault(os.path.basename(path.rstrip("/")), path.rstrip("/"))
    for p in cfg["projects"]:
        if p["path"] and os.path.isdir(p["path"]):
            main = (git.info(p["path"]) or {}).get("main", p["path"])
            for module, tree in git.extractions(p["path"]):
                trees[f"{os.path.basename(main)}-{module}"] = tree
    runs = [read_run(n, notes.get(n), trees.get(n)) for n in {**notes, **trees}
            if n not in cfg["hide"]]
    for r in runs:
        r["track"] = tracked.get(r["name"])
        r["handed"] = bool(r["track"]) and r["track"]["stage"].lower() in HANDED_OFF
    return sorted(runs, key=lambda r: (r["who"] != "you", -r["changed"], r["name"]))


# ---------- page ----------

class Page:
    def __init__(self, width, colour, icons="all"):
        self.width, self.colour, self.lines, self.icons = width, colour, [], icons

    def icon(self, *names):
        """The emoji for the first name that has one, with a space after it."""
        if self.icons == "plain":
            return ""
        return next((EMOJI[n] + " " for n in names if n in EMOJI), "")

    def logo(self, name):
        return LOGOS[name] + " " if self.icons == "all" else ""

    def gradient(self, text, start=0, span=None):
        """The text as parts that change colour along the sand gradient."""
        span = max(span or len(text), 2)
        return [(c, rgb(shade(SAND, (start + i) / (span - 1)))) for i, c in enumerate(text)]

    def cut(self, parts, room):
        """Each part is text or (text, colour code). Returns the line and the room left."""
        out = ""
        for part in parts:
            text, code = part if isinstance(part, tuple) else (part, "")
            text = clip(text, room)
            room -= cells(text)
            out += f"\033[{code}m{text}\033[0m" if code and self.colour and text else text
        return out, room

    def add(self, *parts):
        self.lines.append(self.cut(parts, self.width)[0])

    def card(self, title, rows, colour=MAUVE, note=""):
        """A titled box. Each row is a list of parts."""
        edge, inner = rgb(LINE), self.width - 4
        note = f" {note} " if note and cells(title + note) + 10 < self.width else ""
        fill = max(self.width - cells(title + note) - 6, 0)
        self.add(("╭─ ", edge), (title, rgb(colour, True)), (" " + "─" * fill, edge),
                 (note, rgb(FAINT)), ("─╮", edge))
        for row in rows:
            text, room = self.cut(row, inner)
            side = f"\033[{edge}m│\033[0m" if self.colour else "│"
            self.lines.append(f"{side} {text}{' ' * room} {side}")
        self.add(("╰" + "─" * (self.width - 2) + "╯", edge))

    def head(self, text):
        self.add("")
        self.add((text, rgb(MAUVE, True)))


def fit(text, width):
    text = clip(text, width)
    return text + " " * (width - cells(text))


def wrap(items, width):
    """Lines of whole items, two spaces apart, none wider than width."""
    lines = []
    for item in items:
        if lines and cells(lines[-1]) + 2 + cells(item) <= width:
            lines[-1] += "  " + item
        else:
            lines.append(item)
    return lines


def key_rows(width):
    """What the marks and the short column names mean, as rows of parts."""
    pairs = [(*MARK[state], label) for state, label in KEY]
    names = [(short, rgb(SOFT), label) for short, label in COLUMNS]
    rows = []
    for group in (pairs, names):
        used = width
        for mark, code, label in group:
            size = cells(f"{mark} {label}")
            if used + 3 + size > width:
                rows.append([])
                used = -3
            rows[-1] += ["   " if used >= 0 else "", (mark, code), (" " + label, rgb(FAINT))]
            used += 3 + size
    return rows


def ridge(width):
    """Two rows of dunes, top row first."""
    high = [round(7.5 + 4.5 * math.sin(x / 11) + 3 * math.sin(x / 5.3 + 1)) for x in range(width)]
    return ["".join(" ▁▂▃▄▅▆▇█"[min(max(h - base, 0), 8)] for h in high) for base in (8, 0)]


def load_logos():
    """The DUNE logo as rows of parts, or nothing if the file is missing or broken."""
    try:
        with open(os.path.join(HERE, "logos.json"), encoding="utf-8") as f:
            found = json.load(f)
        return {k: [[(c, (rgb(fg) + (f";48;2;{int(bg[:2], 16)};{int(bg[2:4], 16)};{int(bg[4:], 16)}"
                                     if bg else "")) if fg else "") for c, fg, bg in row]
                    for row in found[k]] for k in ("dune",)}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def progress(r):
    """Stages finished and stages that count; an optional stage counts once it has run."""
    states = [r["cells"][s[0]] for s in STAGES]
    return sum(s in (OK, NOTES) for s in states), sum(s != SKIP for s in states)


def bar(value, full, width, colour):
    """A small gauge, as two parts."""
    n = min(width, max(0, round(width * value / full))) if full else 0
    return ("━" * n, rgb(colour)), ("━" * (width - n), rgb(LINE))


def pane_memory():
    """GB used and allowed for all panes, from tmux-mem if this machine has it."""
    found = re.search(r"([\d.]+)/(\d+)G", run(["tmux-mem"]) or "")
    return (float(found[1]), float(found[2])) if found else None


def gb(size):
    return f"{size / 2**30:.1f}"


def phone(page, cfg, git, agents, runs, handed):
    """The same facts in a column, for a phone. What waits for you comes first."""
    known = agents or []
    yours = [r for r in runs if r["who"] == "you"]
    names = {r["name"] for r in yours}
    stuck = [a for a in known if a["state"] == "needs you" and a["run"] not in names]
    page.add(page.icon("board"), ("DUNE board", "1"), f" {time.strftime('%H:%M')} ",
             (f"{len(yours) + len(stuck)} for you", rgb(RED, True)) if yours or stuck
             else ("nothing waiting", rgb(GREEN)))
    if cfg["error"]:
        page.add((cfg["error"], rgb(RED)))

    def long(text, code=""):
        for line in textwrap.wrap(text, max(page.width - 2, 10)):
            page.add("  ", (line, code))

    page.head(page.icon("agents") + "AGENTS")
    if not known:
        page.add(("herdr is not answering" if agents is None else "none running", rgb(FAINT)))
    for i, a in enumerate(known, 1):
        page.add(f"{i} " if i < 10 else "  ", page.icon(a["state"], "unknown"),
                 (fit(a["state"], 11), AGENT_COLOUR.get(a["state"], rgb(MAUVE))),
                 (f"{gb(a['mem']):>5}", rgb(RED, True) if a["mem"] > cfg["warn"] * 2**30 else ""),
                 f" GB, peak {gb(a['peak'][0])}")
        where = a["run"] or a["project"] or os.path.basename(a["cwd"])
        page.add("  ", where.split("-", 1)[-1] if a["run"] else where)
        if a["detail"]:
            long(a["detail"], rgb(SOFT))

    page.head(page.icon("runs") + "RUNS")
    if not runs:
        page.add(("none found", rgb(FAINT)))
    for r in runs:
        page.add((r["name"].split("-", 1)[-1], "1"))
        page.add("  ", *[MARK[r["cells"][s[0]]] for s in STAGES],
                 f"  round {r['rounds']}" if r["rounds"] > 1 else "",
                 f"  {age(time.time() - r['changed'])}" if r["changed"] else "")
        long(f"{page.icon(r['who'])}{r['who']}: {r['step']}", rgb(RED) if r["who"] == "you" else "")
    if handed:
        page.add(page.icon("handed"), (f"{len(handed)} handed off, see the tracker", rgb(FAINT)))

    page.head(page.icon("projects") + "PROJECTS")
    for p in cfg["projects"]:
        page.add((p["name"], "1"), f"  {p['status']}")
        if p["next"]:
            long(p["next"])
    page.add("")
    long("Marks, left to right: " + ", ".join(s[0] for s in STAGES), rgb(FAINT))
    for row in key_rows(page.width - 2):
        page.add("  ", *row)
    return page.lines


def track_text(track):
    return ", ".join(v for v in (track["stage"], track["validation"],
                                 f"review: {track['review'].lower()}" if track["review"] else "") if v)


def build(cfg, git, peaks, width, colour, tracker=None, wait=False):
    tracked = tracker.get(cfg["tracker"], wait) if tracker else {}
    if tracker and tracker.error and not cfg["error"]:
        cfg["error"] = tracker.error
    agents = read_agents(git, peaks)
    found = read_runs(cfg, git, tracked)
    page = Page(width, colour, cfg["icons"])
    known = agents or []
    name_w = max(14, min(35, width - 69))   # narrow windows: shorter names, all the columns
    where_w = max(14, min(34, width - 69))

    def short(name, room):
        return name if len(name) <= room else name.split("-", 1)[-1]

    own = {p["name"]: p["icon"] + " " for p in cfg["projects"] if p["icon"]}

    def kind(name):
        """The icon of a package or project."""
        return own.get(name) or page.icon(name, "package")

    for a in known:
        info = a["git"] or {}
        branch = info.get("branch", "")
        a["run"] = None
        if branch.startswith("phlex-extract/"):
            a["run"] = f"{os.path.basename(info['main'])}-{branch.split('/', 1)[1]}"
        paths = [p for p in (a["cwd"], info.get("main")) if p]
        owners = [p for p in cfg["projects"]
                  if p["path"] and any(inside(x, p["path"]) for x in paths)]
        a["project"] = max(owners, key=lambda p: len(p["path"]))["name"] if owners else None

    settle(known, found, read_queue(cfg["queue"]))
    runs = [r for r in found if not r["handed"]]
    handed = [r for r in found if r["handed"]]
    yours = {r["name"] for r in runs if r["who"] == "you"}
    if width < 70:
        return phone(page, cfg, git, agents, runs, handed), known
    waiting = len(yours) + sum(a["state"] == "needs you" and a["run"] not in yours for a in known)
    memory = pane_memory()
    clock = time.strftime("%H:%M:%S")
    sky = page.icon("day" if 7 <= time.localtime().tm_hour < 19 else "night")
    top = ["  ", (f" {waiting} waiting for you ", pill(RED)) if waiting
           else (" nothing waiting ", pill(GREEN)), " ",
           page.icon("waiting" if waiting else "clear"),
           (f"  {len(known)} agents   {len(runs)} open runs", rgb(SOFT))]
    low = ["  "]
    if memory:
        used, limit = memory
        tone = RED if used > .7 * limit else PEACH if used > .5 * limit else BLUE
        low += [page.icon("memory"), ("memory ", rgb(SOFT)), *bar(used, limit, 24, tone),
                (f" {used:.1f} of {limit:.0f} GB", rgb(tone))]
    logos = load_logos() if page.icons == "all" and width >= 80 else None
    if logos:
        left = [[], top, low, [], []]
        right = [[] for _ in left]
        if tracker and cfg["tracker"] and width >= 110:
            owner, number = cfg["tracker"]
            read = "not read" if tracker.error else f"{len(handed)} handed off" if tracked \
                else "reading" if tracker.thread and tracker.thread.is_alive() else "no modules"
            left[3] = ["  ", sky, (clock, rgb(FAINT))]
            # GitHub allows its mark in plain white, unaltered, to show an integration.
            right[1] = [(page.logo("github"), rgb("ffffff")),
                        (f"{owner} project #{number}", rgb(TEXT, True)), " "]
            right[2] = [(read, rgb(RED if tracker.error else GREEN)), " "]
        else:
            right[1] = [sky, (clock, rgb(FAINT)), " "]
        rows = [([" ", *mark, " ", *parts], end)
                for mark, parts, end in zip(logos["dune"], left, right)]
    else:
        page.add("")
        rows = [([" ", *page.gradient(WORDMARK[0]), *top], [sky, (clock, rgb(FAINT)), " "]),
                ([" ", *page.gradient(WORDMARK[1]), *low], [])]
    for parts, end in rows:
        size = sum(cells(e[0] if isinstance(e, tuple) else e) for e in end)
        text, room = page.cut(parts, width - size)
        page.lines.append(text + " " * room + page.cut(end, size)[0])
    for row in ridge(width):
        page.add(*page.gradient(row))
    if cfg["error"]:
        page.add((cfg["error"], rgb(RED, True)))

    rows = []
    if agents is None:
        rows.append([("herdr is not answering, so only files and git are shown", rgb(YELLOW))])
    elif not agents:
        rows.append([page.icon("empty"),
                     ("No agents yet. Start Claude in a module's worktree and it appears here.",
                      rgb(FAINT))])
    for i, a in enumerate(known, 1):
        where = a["run"] or a["project"] or a["cwd"].replace(os.path.expanduser("~"), "~", 1)
        mark, tone = AGENT_PILL.get(a["state"], ("?", MAUVE))
        logo, brand = next((v for k, v in AGENT_LOGO.items() if k in a["name"].lower()),
                           ("•", SOFT))
        package = a["run"].split("-", 1)[0] if a["run"] else a["project"]
        over = a["peak"][0] > cfg["warn"] * 2**30
        # A narrow window cuts the end of the row, so there the job comes before the peak.
        ends = [(fit(f"  peak {gb(a['peak'][0])} {a['peak'][1]}", 22), rgb(RED if over else FAINT)),
                (f"  {a['detail']}" if a["detail"] else "", rgb(SOFT))]
        rows.append([(f"{i if i < 10 else ' '} ", rgb(FAINT)),
                     page.icon(a["state"], "unknown"),
                     (f" {mark} {fit(a['state'], 11)}", pill(tone)), "  ",
                     kind(package),
                     (fit(short(where, where_w) if a["run"] else where, where_w), rgb(TEXT, True)),
                     (f" {logo} ", rgb(brand, True)), (fit(a["name"], 8), rgb(SOFT)),
                     *bar(a["mem"], cfg["warn"] * 2**30, 8, RED if over else BLUE),
                     (f" {gb(a['mem'])} GB", rgb(RED, True) if a["mem"] > cfg["warn"] * 2**30
                      else rgb(TEXT)),
                     *(ends if width >= 125 else ends[::-1])])
    page.card(page.icon("agents") + "AGENTS", rows, BLUE, "press 1-9 to jump to one" if known else "")
    page.add("")

    rows = []
    if not runs:
        rows.append([("no open runs", rgb(FAINT))])
    else:
        rows.append([(" " * (name_w - 2) + " ".join(f"{s[0]:5}" for s in STAGES), rgb(FAINT))])
    for n, r in enumerate(runs):
        if n:
            rows.append([])
        label = kind(r["name"].split("-", 1)[0])
        room = name_w - 3 - cells(label)
        row = [label, (fit(short(r["name"], room), room) + " ", rgb(TEXT, True))]
        for s in STAGES:
            mark, code = MARK[r["cells"][s[0]]]
            if s[0] == "verif" and r["rounds"] > 1:
                mark += f"r{r['rounds']}"
            passed = r["cells"][s[0]] in (OK, NOTES)   # the line fills in as stages finish
            row += [(mark, code), (" " + ("━" if passed else "─") * (4 - len(mark)) + " ",
                                   rgb(GREEN if passed else LINE))]
        row.append((age(time.time() - r["changed"]) if r["changed"] else "", rgb(FAINT)))
        rows.append(row)
        live = [a["state"] for a in known if a["run"] == r["name"]]
        mine = r["who"] == "you"
        done, total = progress(r)
        moon = "" if page.icons == "plain" else MOONS[done * 4 // total] + " "
        rows.append(["  ", moon, (f"{done}/{total}", rgb(TEXT)), ("  next ", rgb(FAINT)),
                     page.icon(r["who"]), (f" {r['who']} ", pill(RED if mine else BLUE)),
                     (f" {r['step']}", rgb(TEXT if mine else SOFT)),
                     (f"   agent {', '.join(live)}" if live else "", rgb(YELLOW))])
        if r["track"]:
            rows.append([("  tracker: " + track_text(r["track"]), rgb(FAINT))])
    if runs:
        rows += [[], *key_rows(width - 4)]
    page.card(page.icon("runs") + "ART-TO-PHLEX RUNS", rows, MAUVE,
              "verdicts are the agents' own" if runs else "")
    page.add("")

    if handed:
        groups, rows = {}, []
        for r in sorted(handed, key=lambda r: r["name"]):
            groups.setdefault(track_text(r["track"]), []).append(r)
        for text, group in sorted(groups.items(), key=lambda g: len(g[1])):
            track = group[0]["track"]
            rows.append([(f"{len(group):>2} ", rgb(GREEN, True)),
                         page.icon(track["stage"].lower(), track["review"].lower(),
                                   track["validation"].lower()), (text, rgb(SOFT))])
            names = []
            for r in group:
                live = [a["state"] for a in known if a["run"] == r["name"]]
                package, module = (r["name"].split("-", 1) + [r["name"]])[:2]
                names.append(kind(package) + module + (f" [agent {', '.join(live)}]" if live else ""))
            rows += [[("   " + line, rgb(TEXT))]
                     for line in wrap(names, width - 8)]
        page.card(page.icon("handed") + "HANDED OFF", rows, GREEN,
                  "state from the GitHub project")
        page.add("")

    rows = [] if cfg["projects"] else [[("none listed: press e to add one", rgb(FAINT))]]
    for p in cfg["projects"]:
        state, clone = "", False
        if p["path"] and not os.path.isdir(p["path"]):
            state = "path not found"
        elif p["path"]:
            info, st = git.info(p["path"]), git.status(p["path"])
            if info and st:
                clone = True
                state = info["branch"] + (f", {st['changed']} changed" if st["changed"] else "")
                state += f", {st['ahead']} to push" if st["ahead"] else ""
                state += f", {st['behind']} behind" if st["behind"] else ""
            else:
                state = "not a git clone"
        busy = [a["state"] for a in known if a["project"] == p["name"]]
        count = ", ".join(f"{busy.count(s)} {s}" for s in dict.fromkeys(busy))
        rows.append([kind(p["name"]), (fit(p["name"], 22) + " ", rgb(TEXT, True)),
                     (fit(p["status"], 9) if p["status"] else "", rgb(MAUVE)),
                     (page.logo("branch") if clone else "", rgb(MAUVE)),
                     (fit(state, 28) + " ", rgb(RED if state == "path not found" else SOFT)),
                     (count + "  " if count else "", rgb(YELLOW)), (p["next"], rgb(SOFT))])
    stray = [a for a in known if not a["project"]]
    if stray:
        rows.append([(f"{len(stray)} agent(s) outside every listed project", rgb(YELLOW))])
    page.card(page.icon("projects") + "PROJECTS", rows, PEACH)
    return page.lines, known


# ---------- live page ----------

def live(path):
    import termios
    import tty
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    git, peaks, top, lines, agents, due, note = Git(), {}, 0, [], [], 0, ""
    tracker = Tracker()
    enter, leave = "\033[?1049h\033[?25l", "\033[?25h\033[?1049l"

    def raw():
        tty.setcbreak(fd)
        sys.stdout.write(enter)

    def cooked():
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        sys.stdout.write(leave)
        sys.stdout.flush()

    size = None
    try:
        raw()
        while True:
            now = shutil.get_terminal_size()
            if time.time() >= due or now != size:
                size = now
                cfg = load_config(path)
                lines, agents = build(cfg, git, peaks, size.columns, True, tracker)
                due = time.time() + cfg["refresh"]
            room = max(size.lines - 1, 1)
            top = max(0, min(top, len(lines) - room))
            below = len(lines) - top - room
            foot = note or ("1-9 go to agent  e edit projects  r refresh  q quit"
                            if size.columns >= 70 else "1-9 agent  e edit  q quit") + (
                f"  j/k scroll ({below} below)" if below > 0 or top else "")
            # Clear first: after a full-width line the cursor is still on the last cell.
            body = ["\033[K" + line for line in lines[top:top + room]]
            body += ["\033[K"] * (room - len(body))
            sys.stdout.write("\033[H" + "\r\n".join(body) +
                             f"\r\n\033[{rgb(FAINT)}m {foot[:size.columns - 2]}\033[0m\033[K")
            sys.stdout.flush()
            ready = select.select([fd], [], [], min(1, max(0, due - time.time())))[0]
            if not ready:
                continue
            key, note = os.read(fd, 1).decode("latin-1"), ""
            if key in "q\x03\x04":
                return
            if key == "r":
                git.cache.clear()
                tracker.read_at = 0
                due = 0
            elif key == "j":
                top += 3
            elif key == "k":
                top -= 3
            elif key == "e":
                cooked()
                editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
                try:
                    subprocess.call([*shlex.split(editor), path])
                except (OSError, ValueError):
                    note = f"cannot start {editor}: set EDITOR"
                raw()
                git.cache.clear()
                due = 0
            elif key.isdigit() and 0 < int(key) <= len(agents):
                if herdr("agent", "focus", agents[int(key) - 1]["pane"]) is None:
                    note = "that agent has gone"
                    due = 0
    except KeyboardInterrupt:
        pass
    finally:
        cooked()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    if args.open:
        return subprocess.call([HERDR, "plugin", "pane", "open", "--plugin", "dune.board",
                                "--entrypoint", "board", "--focus"])
    path = config_path(args.config)
    if args.once or not (sys.stdin.isatty() and sys.stdout.isatty()):
        width = shutil.get_terminal_size((130, 40)).columns
        print("\n".join(build(load_config(path), Git(), {}, width, sys.stdout.isatty(),
                              Tracker(), wait=True)[0]))
        return 0
    live(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
