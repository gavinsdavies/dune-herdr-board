# DUNE board

A personal tool that I share as it is. It is not an official DUNE product and has no support.

A read-only page for [herdr](https://herdr.dev) that shows, together:

- **Agents**: each agent's state, what it is working on, and its memory now and at its peak,
  with the program that used most of it at the peak. The figures count everything started from
  the agent's pane, so compilers and `lar` are included.
- **Art-to-Phlex runs**: one row per module, read from the report files that
  [art-to-phlex-agents](https://github.com/DUNE/art-to-phlex-agents) writes, with the next
  step and whether it is yours or an agent's.
- **Projects**: anything listed in `projects.ini`, including ones still to be decided.

If `projects.ini` names a GitHub project, such as `tracker = my-org/7`, the board also reads that GitHub project every
10 minutes with `gh`. Issues titled `<package>: <Module>` are matched to runs. Runs that have
reached "Validation and review" or later move to a short **Handed off** list, and no longer
count as waiting for you. If the read fails, the board says so and lists every run as open.
`hide` takes run names to leave out. The board never writes to the project.

It needs Python 3.8 or later and git. It runs on macOS and Linux, was tested on Linux with
herdr 0.9.5, and also works without herdr (`python3 board.py --once`), minus the agents.

## Install

Clone it somewhere permanent, then link it to herdr:

```bash
git clone https://github.com/gavinsdavies/dune-herdr-board ~/github/dune-herdr-board
herdr plugin link ~/github/dune-herdr-board
herdr plugin action invoke dune.board.open
```

Press `e` in the board to edit `projects.ini`. The paths in it are guesses, so correct them
first. For a shortcut key, add this to herdr's `config.toml`:

```toml
[[keys.command]]
key = "prefix+b"
type = "plugin_action"
command = "dune.board.open"
description = "DUNE board"
```

After a reboot or a herdr server restart, open the board again.

## Start a run so that the board can follow it

Give each module its own worktree and start the agent **in the worktree**. The board links an
agent to its run by the branch name, `phlex-extract/<Module>`. An agent started in a clone of
the kit still appears, but not next to its run.

```bash
cd ~/github/dune
git -C dunereco fetch
herdr worktree create --cwd dunereco --branch phlex-extract/MyModule \
  --base origin/develop --path "$PWD/wt-MyModule" --label MyModule
mkdir -p phlex-notes
```

Then, in the new herdr workspace:

```bash
claude --add-dir /cvmfs --add-dir ../phlex-notes
```

The subagents run inside that one Claude session, so herdr shows one agent per module. The
run's columns show which of them have reported.

## Agent states

herdr calls an agent idle when its prompt is empty, even if it is waiting for its own build. The
board also reads Claude Code's session files and the running processes, so it can say more:

| State | Meaning |
|---|---|
| needs you | a prompt is open, or the agent stopped before the hand-off and nothing is running |
| review | the hand-off is written (`HANDOFF.md`, or a summary that passed review) and nothing is running |
| working | the agent or one of its subagents is active |
| job running | only a background command is running, such as a build; the row names it and its age |
| queued | that command is waiting for memory (needs `queue`, below) |
| done / idle | herdr's own words, for agents that are not on a module run and have nothing running |

A run counts as waiting for you only when its agent has stopped, or has gone.

Other agents than Claude Code have no session file. For them the board uses herdr's state and the
build or `lar` processes it can see.

`queue` in the `[board]` section names a directory for machines that make builds take turns. Each
waiting step keeps a file there called `wait.<class>.<rank>.<unix time>.<Module>.<number>` and
deletes it when it starts. Without `queue`, a waiting step shows as "job running".

## Icons

`icons` in the `[board]` section of `projects.ini` sets how much decoration the board uses:

- `all` (default): emoji, the DUNE logo at the top, and small branch and GitHub symbols. The
  symbols need a [Nerd Font](https://www.nerdfonts.com), and the large logo needs a terminal that
  draws Unicode sextant blocks. WezTerm does both without extra fonts.
- `emoji`: no logos. Use this if they show as empty boxes, for example in a phone's SSH app.
- `plain`: neither.

Each package has its own emoji. Add `icon = 🐟` to a `[project ...]` section to choose another,
as a single character. The moon beside each run fills as its stages finish. The words and marks
carry the same facts, so nothing depends on seeing an icon.

The large DUNE logo is block characters in `logos.json`, made by `tools/make_logos.py`. It needs
a window at least 80 columns wide; narrower ones get a text banner. Delete `logos.json` to use
the text banner everywhere.

## Memory gauge

The gauge at the top shows the memory used by all panes together, against their shared limit. It
appears only if there is a `tmux-mem` command on your `PATH` that prints the used and allowed
gigabytes in this form, anywhere in its output:

```
tmux panes: 2.1/20G (10%)
```

`tmux-mem` is not part of herdr, tmux or this repository. It is a small script that you write for
your own setup, for example one that reads the limit of the systemd slice your panes run in.
Without it, the gauge is left out and everything else works. The memory shown for each agent
comes from `ps` and does not need it.

## Reading the runs

| Mark | Meaning |
|---|---|
| ✓ | report written; if it has a verdict, a good one |
| ! | passed with notes, or reproduced only on the paths that were reached |
| ✗ | failed, fix first, different, or inconclusive |
| ~ | `extraction.patch` is newer than the report, so it describes older code |
| ? | the report has no verdict the board recognises; read it |
| · / - | not written yet / optional and not run |

A short key to the marks and column names is under the runs on the board itself.

`r2` after a mark means the second verification round. After two failed rounds the board says
the decision is yours, as the kit does.

The marks repeat what the agents wrote. They are not validation. A run without `VALIDATION.md`
ends as **NOT BUILT**, however good its other marks are.

## On a phone

Below 70 columns the board switches to one narrow column. Connect with an SSH app, run
`herdr`, and open the board tab. The herdr phone app does not work here: it connects only to
herdr-core, and herdr plugins like this one run in the terminal app.

## Limits

- The peak is the highest value seen since the board opened, sampled at each update, so a very
  short spike can be missed. Shared memory is counted once per process, so totals run high.
- The board shows memory but does not limit it.
- A manager that works in another notes directory is not found until you add it to `notes`.

## Tests

```bash
python3 -m unittest discover tests
uvx ruff check .
```

GitHub runs both on every push, with the oldest and newest Python that the board supports.

## Copyright and licensing

Copyright 2026 Gavin S. Davies. Licensed under the Apache License, Version 2.0: see
[LICENSE](LICENSE).

The licence does not cover logos. The DUNE logo in `logos.json` belongs to the DUNE
Collaboration. The GitHub mark is a trademark of GitHub, Inc., shown only to say that the board
reads a GitHub project. Neither endorses this software.
