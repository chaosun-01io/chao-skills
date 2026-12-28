#!/usr/bin/env python3
"""Save, find and close session notes. One Markdown file per note.

Standard library only. Must keep working on Python 3.9, which is what macOS developer tools ship.
"""

# Not called "bookmark": the Claude VS Code extension already has a Bookmarks feature, opened with /bookmarks.

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import unicodedata
from datetime import date, datetime
from pathlib import Path


def die(msg: str) -> None:
    sys.exit(f"note-point: {msg}")


# --- where notes live ---


def xdg(var: str, fallback: str) -> Path:
    return Path(os.environ.get(var) or Path.home() / fallback)


def config_file() -> Path:
    return xdg("XDG_CONFIG_HOME", ".config") / "note-point" / "config.json"


def notes_dir() -> tuple[Path, str]:
    """Return the folder and where that choice came from: env, config or default."""
    if os.environ.get("NOTE_POINT_DIR"):
        return Path(os.environ["NOTE_POINT_DIR"]).expanduser(), "env"
    cfg = config_file()
    if cfg.exists():
        try:
            folder = json.loads(cfg.read_text(encoding="utf-8"))["dir"]
            return Path(folder).expanduser(), "config"
        except (ValueError, KeyError, TypeError):
            die(f'{cfg} is not valid. Expected {{"dir": "/some/folder"}}')
    return xdg("XDG_DATA_HOME", ".local/share") / "note-points", "default"


# --- file format ---


def read(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as f:  # newline="" keeps line endings as they are
        return f.read()


def split(text: str) -> tuple[list[str], str]:
    """Split a note into its frontmatter lines and the rest. No frontmatter gives an empty list."""
    lines = text.splitlines(keepends=True)
    if lines and lines[0].strip() == "---":
        for i, line in enumerate(lines[1:], 1):
            if line.strip() == "---":
                return lines[1:i], "".join(lines[i:])
    return [], text


def parse(text: str) -> dict:
    """Read the flat frontmatter we write, including lists that Obsidian rewrote one item per line."""
    meta: dict = {}
    key = None
    for line in split(text)[0]:
        item = re.match(r"\s*-\s+(.*)", line)
        if item and key:
            if not isinstance(meta[key], list):
                meta[key] = []
            meta[key].append(unquote(item[1]))
            continue
        pair = re.match(r"(\w+):\s*(.*)", line)
        if pair:
            key, value = pair[1], pair[2].strip()
            if value.startswith("[") and value.endswith("]"):
                meta[key] = [unquote(v) for v in value[1:-1].split(",") if v.strip()]
            else:
                meta[key] = unquote(value)
    return meta


def unquote(value: str) -> str:
    value = value.strip()
    if value.startswith('"'):
        try:
            return str(json.loads(value))
        except ValueError:
            pass
    return value.strip("'\"")


def heading(body: str) -> str:
    match = re.search(r"^# +(.+?)\s*$", body, re.MULTILINE)
    return match[1] if match else ""


def words(text: str) -> str:
    """Lowercase, hyphenated, letters and digits of any script. Safe as a file name and as a tag."""
    return re.sub(r"[\W_]+", "-", unicodedata.normalize("NFC", text).lower()).strip("-")


def slug(title: str, limit: int = 50) -> str:
    """Shorten at a hyphen when there is one, so names do not end in half a word."""
    name = words(title)
    if len(name) > limit:
        cut = name[: limit + 1]
        name = cut.rpartition("-")[0] or cut[:limit]
    return name or "note"


class Note:
    def __init__(self, path: Path):
        self.path = path
        self.id = path.stem
        self.text = read(path)
        self.meta = parse(self.text)
        self.title = heading(split(self.text)[1]) or self.id

    def get(self, key: str) -> str:
        value = self.meta.get(key, "")
        return value if isinstance(value, str) else ""

    @property
    def tags(self) -> list[str]:
        value = self.meta.get("tags", [])
        return value if isinstance(value, list) else [value]


def load() -> list[Note]:
    """All notes, newest first. The folder may also hold the user's other notes; skip those."""
    found = []
    for path in sorted(notes_dir()[0].glob("*.md"), reverse=True):
        try:
            note = Note(path)
        except (OSError, UnicodeDecodeError):
            continue
        if "note-point" in note.tags and note.get("status") and note.get("created"):
            found.append(note)
    return found


def find(ref: str) -> Note:
    """Look up by full id or by any part of it that matches exactly one note."""
    ref = unicodedata.normalize("NFC", ref).lower()
    ref = ref.removesuffix(".md")
    ids = {unicodedata.normalize("NFC", note.id).lower(): note for note in load()}
    if ref in ids:
        return ids[ref]
    hits = [note for name, note in ids.items() if ref and ref in name]
    if len(hits) == 1:
        return hits[0]
    if hits:
        die(f"'{ref}' matches several notes:\n" + "\n".join(f"  {note.id}" for note in hits))
    die(f"no note matches '{ref}'")


# --- context of the current session ---


def git(*args: str) -> str:
    try:
        r = subprocess.run(["git", *args], check=False, capture_output=True, text=True, encoding="utf-8")
    except OSError:
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def project() -> str:
    """Repo name, or folder name outside git. Every worktree of a repo gives the same name."""
    common = git("rev-parse", "--git-common-dir")
    if common:
        path = Path(common).resolve()
        if path.name == ".git":
            return path.parent.name
    return Path(git("rev-parse", "--show-toplevel") or Path.cwd()).name


def session() -> str:
    return os.environ.get("CLAUDE_CODE_SESSION_ID", "")


# --- commands ---


def cmd_save(args: argparse.Namespace) -> None:
    try:
        body = sys.stdin.buffer.read().decode("utf-8").strip()
    except UnicodeDecodeError:
        die("the text on stdin is not valid UTF-8")
    title = heading(body.split("\n", 1)[0])
    if not title:
        die("the first line on stdin must be '# Title'")
    if "\n" not in body:
        die("the note has a title but no content")

    now = datetime.now().astimezone()
    tags = list(dict.fromkeys(["note-point", *filter(None, map(words, args.tag))]))
    fields = {
        "tags": f"[{', '.join(tags)}]",
        "created": now.isoformat(timespec="seconds"),
        "status": "open",
        "level": args.level,
        "project": json.dumps(project(), ensure_ascii=False),
        "cwd": json.dumps(os.getcwd(), ensure_ascii=False),
    }
    if args.level == "full":
        fields["branch"] = json.dumps(git("branch", "--show-current"), ensure_ascii=False)
        fields["commit"] = json.dumps(git("rev-parse", "--short", "HEAD"))
    if os.environ.get("CLAUDECODE"):
        fields["agent"] = "claude-code"
    fields["session"] = session()
    front = [f"{k}: {v}" for k, v in fields.items() if v not in ("", '""')]
    text = "\n".join(["---", *front, "---", body, ""])

    folder, source = notes_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{now:%Y%m%d-%H%M%S}-{slug(title)}"
    name, n = stem, 1
    while True:
        try:  # "x" fails if the file exists, so saving can never overwrite another file
            with open(folder / f"{name}.md", "x", encoding="utf-8", newline="\n") as f:
                f.write(text)
            break
        except FileExistsError:
            n += 1
            name = f"{stem}-{n}"
    print(f"saved {name}\n{folder / name}.md")
    if source == "default":
        print("using the default folder. Change it with: /note-point config <folder>")


def cmd_list(args: argparse.Namespace) -> None:
    if args.session and not session():
        die("this agent does not expose a session id; filter with --project or --since instead")
    hits = []
    for note in load():
        text, day = note.text.lower(), note.get("created")[:10]
        if (
            (args.all or (note.get("status") == "done") == args.done)
            and (not args.session or note.get("session") == session())
            and (not args.project or args.project.lower() in note.get("project").lower())
            and all(words(t) in note.tags for t in args.tag)
            and (not args.since or day >= args.since)
            and (not args.until or day <= args.until)
            and all(w.lower() in text for w in args.words)
        ):
            hits.append(note)
    for note in hits:
        done = " (done)" if note.get("status") == "done" else ""
        print(f"{note.id}\n    {note.title}{done} [{note.get('project')}, {note.get('created')[:10]}]")
    if not hits:
        print("no matching notes")


def cmd_show(args: argparse.Namespace) -> None:
    note = find(args.id)
    print(f"file: {note.path}\n\n{note.text}")


def cmd_done(args: argparse.Namespace) -> None:
    for note in [find(ref) for ref in args.id]:  # look all of them up first, so a typo closes nothing
        if note.get("status") == "done":
            print(f"already done: {note.id}")
            continue
        front, rest = split(note.text)
        front = [re.sub(r"^status:[^\r\n]*", "status: done", line) for line in front]
        start = note.text.splitlines(keepends=True)[0]
        with open(note.path, "w", encoding="utf-8", newline="") as f:
            f.write(start + "".join(front) + rest)
        print(f"done: {note.id}")


def cmd_config(args: argparse.Namespace) -> None:
    if args.dir:
        folder = Path(args.dir).expanduser().resolve()
        if folder.exists() and not folder.is_dir():
            die(f"{folder} is not a folder")
        cfg = config_file()
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"dir": str(folder)}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {cfg} (existing notes are not moved)")
    folder, source = notes_dir()
    print(f"notes folder: {folder} (from {source})")
    if args.dir and source == "env":
        print("NOTE_POINT_DIR is set and overrides the config file")


def iso_day(value: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{value}' is not a date like 2026-01-31") from None


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="note-point", description="Save, find and close session notes.")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("save", help="save a note; Markdown on stdin, first line '# Title'")
    s.add_argument("--level", choices=["quote", "full"], default="quote")
    s.add_argument("--tag", action="append", default=[], help="repeatable")
    s.set_defaults(func=cmd_save)

    s = sub.add_parser("list", help="list open notes, newest first")
    s.add_argument("words", nargs="*", help="keep notes that contain all of these")
    s.add_argument("--project")
    s.add_argument("--tag", action="append", default=[], help="repeatable")
    s.add_argument("--since", type=iso_day, metavar="YYYY-MM-DD")
    s.add_argument("--until", type=iso_day, metavar="YYYY-MM-DD")
    s.add_argument("--session", action="store_true", help="only this session")
    which = s.add_mutually_exclusive_group()
    which.add_argument("--done", action="store_true", help="closed ones only")
    which.add_argument("--all", action="store_true", help="open and closed")
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("show", help="print one note")
    s.add_argument("id", help="id, or any unique part of it")
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("done", help="close notes; the files are kept")
    s.add_argument("id", nargs="+")
    s.set_defaults(func=cmd_done)

    s = sub.add_parser("config", help="show or set the notes folder")
    s.add_argument("dir", nargs="?")
    s.set_defaults(func=cmd_config)

    args = p.parse_args()
    try:
        args.func(args)
    except OSError as e:
        die(str(e))


if __name__ == "__main__":
    main()
