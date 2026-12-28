# chao-skills

The agent skills I use every day, in one place. It has two kinds:

- **Mine.** Skills I wrote, kept in this repo under `skills/`.
- **Vendored (third-party).** Skills from other people's repos that I rely on. They are not
  copied here. Each one is listed in `skills.toml` and pinned to an exact commit, so what I
  run is reproducible and I choose when to upgrade.

Everything is managed from one list, `skills.toml`. Each entry is a **set**, and each set can be
turned on or off. The result is kept in sync for **Claude Code** and **Codex** on Linux and macOS.

- `skills/` holds my own skills, as plain [Agent Skills](https://agentskills.io) folders
  (`<name>/SKILL.md`).
- `skills.toml` lists the **sets**: my local skills, plus remote repos pinned to a commit.
  Turn each one on or off.
- `skm` is a small CLI that makes `~/.claude/skills` and `~/.agents/skills` match the sets
  that are on. It handles remote sets through the [`skills` CLI](https://github.com/vercel-labs/skills)
  and links local skills itself, so edits show up immediately.

## Just want my skills?

You don't need `skm`:

```sh
npx skills add <owner>/chao-skills -g -a claude-code -a codex     # all
npx skills add <owner>/chao-skills --skill py-env -g -a claude-code
```

## Use it as your own skills repo

Fork it, then:

```sh
git clone <your-fork> ~/workspace/chao-skills && cd ~/workspace/chao-skills
uv tool install --editable .
skm sync               # link skills/ into every installed agent
skm list               # sets, on/off, and their skills
```

Requirements: `git`, [`uv`](https://docs.astral.sh/uv/), and Python 3.11 or newer.
Remote sets also need Node 22.20 or newer. If your `node` is older, `skm` falls back to
[`mise`](https://mise.jdx.dev) (`mise exec node@22`).

## Commands

| Command | What it does |
|---|---|
| `skm sync [-n]` | Make the agent dirs match the active sets (`-n` prints the plan only) |
| `skm list` | Show sets and their skills |
| `skm enable <set>[/<skill>]` | Turn a set or one skill on for **this machine**, then sync |
| `skm disable <set>[/<skill>]` | Turn it off for this machine, then sync |
| `skm add owner/repo [--skill a b] [--enable]` | Add a remote set pinned to the repo's current commit |
| `skm update [set...]` | Move remote sets to their latest commit (prints a compare link), then sync |
| `skm new <name> [-d "..."]` | Create `skills/<name>/SKILL.md` |
| `skm doctor` | Check agents, Node, skill frontmatter and links |

`enable` and `disable` write to `~/.config/skm/local.toml`. Add `--repo` to change the
shared `skills.toml` instead. `add` writes to `skills.toml` by default, or to
`local.toml` with `--local`.

## The `note-point` skill

Saves a point from the current session so you can come back to it later, from any project.
Type `/note-point`, or say "bookmark that" or "记一下". Add `full` to also save the state of the work.
`/note-point list`, `open <id>`, `done <id>` and `review` bring notes back.

Each note is one Markdown file. The folder is the first of these that is set:

1. the `NOTE_POINT_DIR` environment variable
2. `dir` in `~/.config/note-point/config.json`, written by `/note-point config <folder>`
3. `~/.local/share/note-points`

An Obsidian vault folder works well. It needs Python 3.9 or newer, on Linux or macOS.

It is not called `bookmark` because the Claude VS Code extension already has a Bookmarks feature,
opened with `/bookmarks`. That one marks whole responses inside one session. This one saves a single
point, with your comment, to a file you can find from any project or agent.

## Sets

```toml
[sets.mine]                       # local: symlinked, editable in place
path = "skills"

[sets.anthropic]                  # remote: installed by `npx skills add ... -g`
source = "anthropics/skills"
commit = "c82f95b..."             # pinned; `skm update anthropic` bumps it
skills = ["pdf", "docx"]          # optional filter, globs ok
exclude = ["legacy-*"]            # optional
enabled = false
```

`~/.config/skm/local.toml` is a **per-machine override** in the same format.
It is never committed here. Use it to turn sets on or off on one machine, or to add
private sets that must not go into a public repo, such as a folder of work skills:

```toml
[sets.anthropic]
enabled = true

[sets.work]
path = "/path/to/private/skills"    # skipped on machines where it doesn't exist
skills = ["review-*"]
```

## `skills.toml` vs `local.toml`

Both files use the same format. `skm` reads `skills.toml` first, then `local.toml` on top.

| | `skills.toml` | `~/.config/skm/local.toml` |
|---|---|---|
| Location | in this repo | `$XDG_CONFIG_HOME/skm/` (default `~/.config/skm/`) |
| Committed | yes, shared with everyone who uses the repo | no, per machine |
| Role | the catalog and the defaults | turn sets on or off here, or add private sets |
| Written by | `skm enable/disable --repo`, `skm add` | `skm enable/disable`, `skm add --local` |

How the merge works:

- Sets are matched by name, and keys are merged one by one. `[sets.anthropic] enabled = true`
  in `local.toml` flips that one flag and keeps the `source`, `commit` and `skills` from
  `skills.toml`.
- A set that appears only in `local.toml` is a private set, for example `[sets.work]` above.
- `[agents]` entries are merged the same way.
- A relative `path` is resolved against the folder of the file that defines it.
- The remote sets in `skills.toml` ship with `enabled = false`, so a fresh clone gets only
  `mine`. Turn the rest on in `local.toml` (`skm enable <set>`). Run `skm list` to see the
  merged result.

## How it works

| | Local set | Remote set |
|---|---|---|
| Installed by | `skm` (symlink per agent) | `npx skills add <src>@<commit> -g -a claude-code -a codex` |
| Lives in | its own folder | `~/.agents/skills/<name>`, with a symlink from `~/.claude/skills` |
| Updates | edit the files | `skm update` |

- **Agents:** Codex reads `~/.agents/skills` and Claude Code reads `~/.claude/skills`.
  An agent is skipped when its config folder (`~/.claude`) is missing.
- **Safety:** `skm` only removes links and skills it installed (tracked in
  `~/.local/state/skm/state.json`). Hand-made skills and unmanaged folders are never touched.
- **Collisions:** two local sets with the same skill name make `sync` fail. A remote set that
  clashes with a local one produces a warning.
- **Privacy:** every `skills` CLI call runs with `DISABLE_TELEMETRY=1`.

## Development

```sh
uv run pytest
```

MIT licensed.
