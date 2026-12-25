"""skm: keep agent skill sets in sync for Claude Code and Codex.

A *set* is either
  - local:  a folder of skills you edit (``path = ...``). Each skill is symlinked
            into every agent's skills dir, so edits show up immediately.
  - remote: a git repo (``source = "owner/repo"``) pinned at ``commit``. It is
            installed globally through the ``skills`` CLI (vercel-labs/skills).

The repo's ``skills.toml`` is the shared default. ``~/.config/skm/local.toml``
overrides it per machine (enable/disable sets, add private local sets).
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import tomlkit

SKILLS_CLI = "skills@1.12.2"
MANIFEST = "skills.toml"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")

Runner = Callable[[list[str]], None]


class SkmError(Exception):
    pass


# --- paths -------------------------------------------------------------------


def _xdg(var: str, default: str) -> Path:
    return Path(os.environ.get(var) or Path.home() / default)


def default_repo() -> Path:
    """$SKM_REPO, else this checkout (works with `uv tool install --editable .`)."""
    if env := os.environ.get("SKM_REPO"):
        return Path(env).expanduser()
    return Path(__file__).resolve().parents[2]


def override_path() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "skm" / "local.toml"


def state_path() -> Path:
    return _xdg("XDG_STATE_HOME", ".local/state") / "skm" / "state.json"


def cli_lock_path() -> Path:
    """Global lock of the skills CLI (mirrors its getSkillLockPath)."""
    xdg = os.environ.get("XDG_STATE_HOME")
    return Path(xdg) / "skills" / ".skill-lock.json" if xdg else Path.home() / ".agents" / ".skill-lock.json"


# --- config ------------------------------------------------------------------


@dataclass
class SkillSet:
    name: str
    enabled: bool = True
    path: Path | None = None
    source: str | None = None
    commit: str | None = None
    ref: str | None = None
    skills: list[str] | None = None  # None = every skill in the set
    exclude: tuple[str, ...] = ()
    defined_in: Path | None = None  # file that defines path/source

    @property
    def remote(self) -> bool:
        return self.source is not None

    def selects(self, name: str) -> bool:
        if any(fnmatch.fnmatch(name, p) for p in self.exclude):
            return False
        return self.skills is None or any(fnmatch.fnmatch(name, p) for p in self.skills)


@dataclass
class Config:
    repo: Path
    agents: dict[str, Path]
    sets: dict[str, SkillSet]


def _read_toml(path: Path) -> dict:
    return tomlkit.parse(path.read_text()).unwrap() if path.exists() else {}


def load_config(repo: Path) -> Config:
    manifest = repo / MANIFEST
    if not manifest.exists():
        raise SkmError(f"{manifest} not found; set SKM_REPO to your skills repo")
    layers = [(manifest, _read_toml(manifest)), (override_path(), _read_toml(override_path()))]

    agents: dict[str, object] = {}
    raw: dict[str, dict] = {}
    for file, doc in layers:
        agents.update(doc.get("agents", {}))
        for name, s in doc.get("sets", {}).items():
            s = dict(s)
            if "path" in s or "source" in s:
                s["defined_in"] = file
            if "path" in s:
                s["path"] = Path(os.path.normpath(file.parent / Path(s["path"]).expanduser()))
            raw[name] = {**raw.get(name, {}), **s}

    sets = {}
    for name, s in raw.items():
        if ("path" in s) == ("source" in s):
            raise SkmError(f"set {name!r} needs exactly one of 'path' or 'source'")
        if "source" in s and not s.get("commit"):
            raise SkmError(f"remote set {name!r} has no 'commit'; run `skm update {name}`")
        unknown = set(s) - {"enabled", "path", "source", "commit", "ref", "skills", "exclude", "defined_in"}
        if unknown:
            raise SkmError(f"set {name!r}: unknown keys {sorted(unknown)}")
        sets[name] = SkillSet(name=name, **{**s, "exclude": tuple(s.get("exclude", ()))})
    return Config(
        repo=repo,
        agents={k: Path(str(v)).expanduser() for k, v in agents.items() if v},
        sets=sets,
    )


def active_agents(cfg: Config) -> dict[str, Path]:
    """Agents whose config dir exists (``~/.agents`` is always created)."""
    out = {}
    for agent, d in cfg.agents.items():
        if d.parent == Path.home() / ".agents":
            d.parent.mkdir(exist_ok=True)
        if d.parent.is_dir():
            out[agent] = d
    return out


# --- skills on disk ------------------------------------------------------------


def frontmatter(skill_md: Path) -> dict[str, str]:
    text = skill_md.read_text(errors="replace")
    m = re.match(r"---\r?\n(.*?)\r?\n---", text, re.DOTALL)
    if not m:
        return {}
    return {k: v.strip() for k, v in re.findall(r"^([A-Za-z_-]+):[ \t]*(.*)$", m.group(1), re.MULTILINE)}


def discover(s: SkillSet) -> dict[str, Path]:
    if s.path is None or not s.path.is_dir():
        return {}
    return {
        d.name: d for d in sorted(s.path.iterdir()) if d.is_dir() and (d / "SKILL.md").is_file() and s.selects(d.name)
    }


# --- state ---------------------------------------------------------------------


def load_state() -> dict:
    p = state_path()
    st = json.loads(p.read_text()) if p.exists() else {}
    return {"links": st.get("links", []), "remote": st.get("remote", {})}


def save_state(st: dict) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st, indent=2, sort_keys=True) + "\n")


def read_cli_lock() -> dict[str, dict]:
    p = cli_lock_path()
    return json.loads(p.read_text()).get("skills", {}) if p.exists() else {}


def norm_source(src: str) -> str:
    src = re.sub(r"^(https://|git@)github\.com[/:]", "", src.strip())
    return re.sub(r"\.git$", "", src).rstrip("/")


# --- the skills CLI ------------------------------------------------------------


def _node_ok() -> bool:
    node = shutil.which("node")
    if not node:
        return False
    out = subprocess.run([node, "--version"], capture_output=True, text=True, check=False).stdout
    m = re.match(r"v(\d+)\.(\d+)", out)
    return bool(m) and (int(m[1]), int(m[2])) >= (22, 20)


def skills_cli_runner(args: list[str]) -> None:
    if _node_ok():
        cmd = ["npx", "-y", SKILLS_CLI]
    elif shutil.which("mise"):
        cmd = ["mise", "exec", "node@22", "--", "npx", "-y", SKILLS_CLI]
    else:
        raise SkmError("remote sets need Node >= 22.20 (or mise to provide it)")
    env = {**os.environ, "DISABLE_TELEMETRY": "1", "DO_NOT_TRACK": "1", "CI": "1"}
    r = subprocess.run(cmd + args, cwd=Path.home(), env=env, capture_output=True, text=True, check=False)
    if r.returncode != 0:
        tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-15:])
        raise SkmError(f"`skills {' '.join(args)}` failed:\n{tail}")


# --- sync ----------------------------------------------------------------------


def sync(cfg: Config, run: Runner = skills_cli_runner, dry: bool = False) -> list[str]:
    """Make agent dirs match the active sets. Returns warnings."""
    st = load_state()
    warn: list[str] = []
    agents = active_agents(cfg)
    act = (lambda msg, fn: print(f"  {msg}")) if dry else (lambda msg, fn: (print(f"  {msg}"), fn()))

    # Local sets -> symlinks.
    want: dict[str, tuple[Path, str]] = {}
    for s in cfg.sets.values():
        if not s.enabled or s.remote:
            continue
        if not s.path or not s.path.is_dir():
            warn.append(f"set {s.name!r}: {s.path} not found on this machine; skipped")
            continue
        for name, d in discover(s).items():
            if name in want:
                raise SkmError(f"skill {name!r} is in both sets {want[name][1]!r} and {s.name!r}")
            want[name] = (d, s.name)

    managed = set(st["links"])
    links: list[str] = []
    for target in sorted(set(agents.values())):
        for name, (src, _) in want.items():
            link = target / name
            if link.is_symlink() and os.readlink(link) == str(src):
                links.append(str(link))
                continue
            if link.is_symlink() and str(link) in managed:
                act(f"relink {link} -> {src}", link.unlink)
            elif link.exists() or link.is_symlink():
                warn.append(f"{link} exists and is not managed by skm; skipped")
                continue
            target.mkdir(parents=True, exist_ok=True)
            act(f"link {link} -> {src}", lambda link=link, src=src: link.symlink_to(src, target_is_directory=True))
            links.append(str(link))
    for old in sorted(managed - set(links)):
        if Path(old).is_symlink():
            act(f"unlink {old}", Path(old).unlink)

    # Remote sets -> skills CLI.
    agent_flags = [f for a in agents for f in ("-a", a)]
    remote_state: dict[str, dict] = {}
    claimed: set[str] = set()
    for s in cfg.sets.values():
        if not s.enabled or not s.remote:
            continue
        prev = st["remote"].get(s.name)
        lock = read_cli_lock()
        key = {
            "source": s.source,
            "commit": s.commit,
            "skills": s.skills,
            "exclude": list(s.exclude),
            "agents": sorted(agents),
        }
        fresh = (
            prev
            and {k: prev.get(k) for k in key} == key
            and all(lock.get(n, {}).get("commit") == s.commit for n in prev["names"])
        )
        if fresh:
            names = prev["names"]
        else:
            args = ["add", f"{s.source}@{s.commit}", "-g", "-y", "-q", *agent_flags, "--skill", *(s.skills or ["*"])]
            if s.exclude:
                args += ["--exclude", *s.exclude]
            act(f"install {s.name}: {s.source}@{s.commit[:12]}", lambda args=args: run(args))
            lock = read_cli_lock()
            names = sorted(
                n
                for n, e in lock.items()
                if norm_source(e.get("source", "")) == norm_source(s.source)
                and e.get("commit") == s.commit
                and s.selects(n)
            )
            stale = sorted(set(prev["names"]) - set(names)) if prev else []
            if stale:
                act(f"remove {', '.join(stale)}", lambda stale=stale: run(["remove", *stale, "-g", "-y"]))
        remote_state[s.name] = {**key, "names": names}
        claimed.update(names)
        if dup := sorted(set(names) & set(want)):
            warn.append(f"set {s.name!r} and a local set both provide {dup}")

    for name, prev in st["remote"].items():
        if name in remote_state:
            continue
        lock = read_cli_lock()
        gone = [n for n in prev["names"] if n in lock and n not in claimed]
        if gone:
            act(f"remove {name}: {', '.join(gone)}", lambda gone=gone: run(["remove", *gone, "-g", "-y"]))

    if not dry:
        save_state({"links": sorted(links), "remote": remote_state})
    return warn


# --- editing manifests -----------------------------------------------------------


def edit_toml(path: Path, fn: Callable[[tomlkit.TOMLDocument], None]) -> None:
    doc = tomlkit.parse(path.read_text()) if path.exists() else tomlkit.document()
    fn(doc)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(tomlkit.dumps(doc))


def set_table(doc: tomlkit.TOMLDocument, name: str):
    sets = doc.setdefault("sets", tomlkit.table(is_super_table=True))
    if name not in sets:
        sets[name] = tomlkit.table()
    return sets[name]


def git_url(source: str) -> str:
    return f"https://github.com/{source}" if re.fullmatch(r"[\w.-]+/[\w.-]+", source) else source


def resolve_commit(source: str, ref: str | None) -> str:
    r = subprocess.run(
        ["git", "ls-remote", git_url(source), ref or "HEAD"], capture_output=True, text=True, check=False
    )
    line = r.stdout.split("\n", 1)[0]
    if r.returncode != 0 or not line:
        raise SkmError(f"cannot resolve {ref or 'HEAD'} of {source}: {r.stderr.strip() or 'no such ref'}")
    return line.split()[0]


# --- commands ----------------------------------------------------------------------


def cmd_list(cfg: Config, _args) -> None:
    st = load_state()
    for s in cfg.sets.values():
        mark = "on " if s.enabled else "off"
        where = f"{s.source}@{s.commit[:7]}" if s.remote else str(s.path)
        sel = "all" if s.skills is None else ", ".join(s.skills)
        print(f"[{mark}] {s.name:<14} {where}  (skills: {sel})")
        names = st["remote"].get(s.name, {}).get("names") if s.remote else list(discover(s))
        if s.enabled and names:
            print(f"        {', '.join(names)}")


def cmd_toggle(cfg: Config, args) -> None:
    name, _, skill = args.set.partition("/")
    if name not in cfg.sets:
        raise SkmError(f"unknown set {name!r}; see `skm list`")
    target = cfg.repo / MANIFEST if args.repo else override_path()

    def change(doc):
        t = set_table(doc, name)
        if not skill:
            t["enabled"] = args.cmd == "enable"
            return
        excl = [e for e in cfg.sets[name].exclude if e != skill]
        if args.cmd == "disable":
            excl.append(skill)
        else:
            t["enabled"] = True
            cur = cfg.sets[name].skills
            if cur is not None and not cfg.sets[name].selects(skill):
                t["skills"] = sorted({*cur, skill})
        t["exclude"] = excl

    edit_toml(target, change)
    print(f"updated {target}")
    finish_sync(cfg.repo, args)


def cmd_add(cfg: Config, args) -> None:
    source = norm_source(args.source)
    name = args.name or source.rsplit("/", 1)[-1].removesuffix("-skills") or source
    if name in cfg.sets:
        raise SkmError(f"set {name!r} already exists; pick another with --name")
    commit = resolve_commit(source, args.ref)
    target = override_path() if args.local else cfg.repo / MANIFEST

    def change(doc):
        t = set_table(doc, name)
        t["source"] = source
        if args.ref:
            t["ref"] = args.ref
        t["commit"] = commit
        if args.skill:
            t["skills"] = args.skill
        t["enabled"] = args.enable

    edit_toml(target, change)
    print(f"added set {name!r} ({source}@{commit[:12]}) to {target}")
    print(f"  preview its skills: npx {SKILLS_CLI} add {source}@{commit} --list")
    if args.enable:
        finish_sync(cfg.repo, args)
    else:
        print(f"  turn it on with: skm enable {name}")


def cmd_update(cfg: Config, args) -> None:
    names = args.sets or [n for n, s in cfg.sets.items() if s.remote]
    for name in names:
        s = cfg.sets.get(name)
        if not s or not s.remote:
            raise SkmError(f"{name!r} is not a remote set")
        commit = resolve_commit(s.source, s.ref)
        if commit == s.commit:
            print(f"{name}: up to date ({commit[:12]})")
            continue
        edit_toml(s.defined_in, lambda doc, n=name, c=commit: set_table(doc, n).__setitem__("commit", c))
        print(f"{name}: {s.commit[:12]} -> {commit[:12]}  ({git_url(s.source)}/compare/{s.commit}...{commit})")
    finish_sync(cfg.repo, args)


def cmd_new(cfg: Config, args) -> None:
    if not NAME_RE.match(args.name):
        raise SkmError("skill names use lowercase letters, digits, '.', '_' and '-'")
    d = cfg.repo / "skills" / args.name
    if d.exists():
        raise SkmError(f"{d} already exists")
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {args.name}\ndescription: {args.description or 'TODO: what it does and when to use it.'}\n---\n\n"
        f"# {args.name}\n\nTODO: step-by-step instructions for the agent.\n"
    )
    print(f"created {d / 'SKILL.md'}; run `skm sync` to link it")


def cmd_doctor(cfg: Config, _args) -> None:
    issues = 0

    def bad(msg):
        nonlocal issues
        issues += 1
        print(f"  ! {msg}")

    print("agents:")
    for a, d in cfg.agents.items():
        print(f"  {a:<12} {d}  {'ok' if d.parent.is_dir() else 'not installed (skipped)'}")
    if any(s.enabled and s.remote for s in cfg.sets.values()):
        print(f"node >= 22.20: {'ok' if _node_ok() else 'missing, using mise' if shutil.which('mise') else 'MISSING'}")
    print("skills:")
    for s in cfg.sets.values():
        for name, d in discover(s).items():
            fm = frontmatter(d / "SKILL.md")
            if not fm.get("description"):
                bad(f"{s.name}/{name}: SKILL.md has no description")
            if fm.get("name") != name:
                bad(f"{s.name}/{name}: frontmatter name {fm.get('name')!r} != folder name")
    for link in load_state()["links"]:
        if Path(link).is_symlink() and not Path(link).exists():
            bad(f"broken link {link}")
    print("ok" if not issues else f"{issues} issue(s)")


def finish_sync(repo: Path, args) -> None:
    if getattr(args, "no_sync", False):
        return
    print("sync:")
    for w in sync(load_config(repo), dry=getattr(args, "dry_run", False)):
        print(f"  warning: {w}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="skm", description=__doc__.split("\n\n")[0])
    p.add_argument("--repo-dir", type=Path, default=None, help="skills repo (default: $SKM_REPO or this checkout)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("sync", help="make agent skill dirs match the active sets")
    sp.add_argument("-n", "--dry-run", action="store_true")
    sub.add_parser("list", aliases=["ls"], help="show sets and their skills")
    for c in ("enable", "disable"):
        sp = sub.add_parser(c, help=f"{c} a set (or set/skill) on this machine, then sync")
        sp.add_argument("set")
        sp.add_argument("--repo", action="store_true", help="change the shared skills.toml instead")
        sp.add_argument("--no-sync", action="store_true")
    sp = sub.add_parser("add", help="add a remote set pinned at its current commit")
    sp.add_argument("source", help="owner/repo or git URL")
    sp.add_argument("--name")
    sp.add_argument("--ref", help="branch or tag to track (default: HEAD)")
    sp.add_argument("--skill", nargs="+", help="only these skills (globs ok)")
    sp.add_argument("--local", action="store_true", help="write to local.toml instead of skills.toml")
    sp.add_argument("--enable", action="store_true", help="turn it on and sync now")
    sp = sub.add_parser("update", help="bump remote sets to their latest commit, then sync")
    sp.add_argument("sets", nargs="*")
    sp.add_argument("--no-sync", action="store_true")
    sp = sub.add_parser("new", help="scaffold skills/<name>/SKILL.md")
    sp.add_argument("name")
    sp.add_argument("-d", "--description")
    sub.add_parser("doctor", help="check agents, skills and links")

    args = p.parse_args(argv)
    try:
        cfg = load_config(args.repo_dir or default_repo())
        if args.cmd == "sync":
            finish_sync(cfg.repo, args)
        else:
            handler = {
                "list": cmd_list,
                "ls": cmd_list,
                "enable": cmd_toggle,
                "disable": cmd_toggle,
                "add": cmd_add,
                "update": cmd_update,
                "new": cmd_new,
                "doctor": cmd_doctor,
            }[args.cmd]
            handler(cfg, args)
    except SkmError as e:
        print(f"skm: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
