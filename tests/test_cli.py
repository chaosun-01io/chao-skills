import json
from pathlib import Path

import pytest

from skm import cli


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".local/state"))
    monkeypatch.setattr(Path, "home", lambda: home)
    repo = tmp_path / "repo"
    (repo / "skills").mkdir(parents=True)
    (repo / "skills.toml").write_text(
        '[agents]\nclaude-code = "~/.claude/skills"\ncodex = "~/.agents/skills"\n[sets.mine]\npath = "skills"\n'
    )
    return home, repo


def skill(root: Path, name: str) -> Path:
    d = root / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: test\n---\n")
    return d


class FakeCli:
    """Stands in for `npx skills`: records calls and writes the global lock."""

    def __init__(self, available: list[str]):
        self.available = available
        self.calls: list[list[str]] = []

    def lock(self) -> dict:
        p = cli.cli_lock_path()
        return json.loads(p.read_text()) if p.exists() else {"version": 3, "skills": {}}

    def __call__(self, args: list[str]) -> None:
        self.calls.append(args)
        lock = self.lock()
        if args[0] == "add":
            source, commit = args[1].split("@")
            pats = args[args.index("--skill") + 1 :]
            pats = pats[: pats.index("--exclude")] if "--exclude" in pats else pats
            for n in self.available:
                if any(cli.fnmatch.fnmatch(n, p) for p in pats):
                    lock["skills"][n] = {"source": source, "commit": commit}
        elif args[0] == "remove":
            for n in args[1:]:
                lock["skills"].pop(n, None)
        p = cli.cli_lock_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(lock))


def test_links_local_skills_into_installed_agents(env):
    home, repo = env
    src = skill(repo / "skills", "alpha")
    cli.sync(cli.load_config(repo))
    for d in (home / ".claude/skills", home / ".agents/skills"):
        assert (d / "alpha").is_symlink() and (d / "alpha").resolve() == src


def test_skips_agent_that_is_not_installed(env):
    home, repo = env
    (home / ".claude").rmdir()
    skill(repo / "skills", "alpha")
    cli.sync(cli.load_config(repo))
    assert not (home / ".claude").exists()
    assert (home / ".agents/skills/alpha").is_symlink()


def test_prunes_only_its_own_links(env):
    home, repo = env
    skill(repo / "skills", "alpha")
    cli.sync(cli.load_config(repo))
    hand_made = skill(home / ".claude/skills", "handmade")
    foreign = home / ".claude/skills/foreign"
    foreign.symlink_to(hand_made)
    cli.shutil.rmtree(repo / "skills/alpha")
    cli.sync(cli.load_config(repo))
    assert not (home / ".claude/skills/alpha").is_symlink()
    assert hand_made.is_dir() and foreign.is_symlink()


def test_never_overwrites_unmanaged_dir(env):
    home, repo = env
    skill(repo / "skills", "alpha")
    mine = skill(home / ".claude/skills", "alpha")
    warn = cli.sync(cli.load_config(repo))
    assert mine.is_dir() and not mine.is_symlink()
    assert any("not managed by skm" in w for w in warn)


def test_override_adds_private_set_and_skips_missing_path(env, tmp_path):
    home, repo = env
    private = tmp_path / "private"
    skill(private, "p1")
    skill(private, "p2")
    ov = cli.override_path()
    ov.parent.mkdir(parents=True)
    ov.write_text(
        f'[sets.private]\npath = "{private}"\nskills = ["p1"]\n[sets.gone]\npath = "{tmp_path / "nowhere"}"\n'
    )
    warn = cli.sync(cli.load_config(repo))
    assert (home / ".claude/skills/p1").is_symlink()
    assert not (home / ".claude/skills/p2").exists()
    assert any("'gone'" in w for w in warn)


def test_disable_set_from_override_removes_links(env):
    home, repo = env
    skill(repo / "skills", "alpha")
    cli.sync(cli.load_config(repo))
    cli.main(["--repo-dir", str(repo), "disable", "mine"])
    assert not (home / ".claude/skills/alpha").exists()
    assert "enabled = false" in cli.override_path().read_text()
    assert "enabled" not in (repo / "skills.toml").read_text()


def test_disable_single_skill(env):
    home, repo = env
    skill(repo / "skills", "alpha")
    skill(repo / "skills", "beta")
    cli.main(["--repo-dir", str(repo), "disable", "mine/beta"])
    assert (home / ".claude/skills/alpha").is_symlink()
    assert not (home / ".claude/skills/beta").exists()


def test_collision_between_local_sets_fails(env, tmp_path):
    _, repo = env
    skill(repo / "skills", "alpha")
    skill(tmp_path / "other", "alpha")
    cli.override_path().parent.mkdir(parents=True)
    cli.override_path().write_text(f'[sets.other]\npath = "{tmp_path / "other"}"\n')
    with pytest.raises(cli.SkmError, match="both sets"):
        cli.sync(cli.load_config(repo))


REMOTE = '[sets.vendor]\nsource = "acme/skills"\ncommit = "{c}"\nskills = ["a*"]\nenabled = {on}\n'


def test_remote_set_install_cache_and_remove(env):
    _, repo = env
    fake = FakeCli(["a1", "a2", "b1"])
    with open(repo / "skills.toml", "a") as f:
        f.write(REMOTE.format(c="1" * 40, on="true"))

    cli.sync(cli.load_config(repo), run=fake)
    add = fake.calls[0]
    assert add[:2] == ["add", "acme/skills@" + "1" * 40]
    assert {"-g", "-y", "claude-code", "codex"} <= set(add)
    assert cli.load_state()["remote"]["vendor"]["names"] == ["a1", "a2"]

    fake.calls.clear()
    cli.sync(cli.load_config(repo), run=fake)
    assert fake.calls == []  # unchanged set is not reinstalled

    cli.main(["--repo-dir", str(repo), "disable", "vendor", "--no-sync"])
    cli.sync(cli.load_config(repo), run=fake)
    assert fake.calls == [["remove", "a1", "a2", "-g", "-y"]]
    assert set(fake.lock()["skills"]) == set()


def test_remote_bump_removes_skills_dropped_upstream(env):
    _, repo = env
    fake = FakeCli(["a1", "a2"])
    toml = (repo / "skills.toml").read_text()
    (repo / "skills.toml").write_text(toml + REMOTE.format(c="1" * 40, on="true"))
    cli.sync(cli.load_config(repo), run=fake)

    fake.available = ["a1"]
    (repo / "skills.toml").write_text(toml + REMOTE.format(c="2" * 40, on="true"))
    cli.sync(cli.load_config(repo), run=fake)
    assert fake.calls[-1] == ["remove", "a2", "-g", "-y"]
    assert cli.load_state()["remote"]["vendor"]["names"] == ["a1"]


def test_remote_set_needs_commit(env):
    _, repo = env
    with open(repo / "skills.toml", "a") as f:
        f.write('[sets.v]\nsource = "acme/skills"\n')
    with pytest.raises(cli.SkmError, match="no 'commit'"):
        cli.load_config(repo)


def test_new_scaffolds_valid_skill(env):
    _, repo = env
    assert cli.main(["--repo-dir", str(repo), "new", "my-skill", "-d", "Does things."]) == 0
    fm = cli.frontmatter(repo / "skills/my-skill/SKILL.md")
    assert fm == {"name": "my-skill", "description": "Does things."}
    assert cli.main(["--repo-dir", str(repo), "new", "Bad Name"]) == 1


def test_lock_path_follows_xdg_state(env, monkeypatch):
    home, _ = env
    assert cli.cli_lock_path() == home / ".local/state/skills/.skill-lock.json"
    monkeypatch.delenv("XDG_STATE_HOME")
    assert cli.cli_lock_path() == home / ".agents/.skill-lock.json"
