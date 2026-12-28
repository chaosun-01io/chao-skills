import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "skills/note-point/scripts/note_point.py"
BODY = '# Lock order differs\n\n> take `a` before "b", it\'s $HOME\n\n**Why it matters:** deadlock\n'


@pytest.fixture
def np(tmp_path):
    """Run the script with a private home. Keyword args become environment variables."""
    home, work = tmp_path / "home", tmp_path / "My Project"
    home.mkdir()
    work.mkdir()

    def run(*args, stdin="", ok=True, cwd=work, **env):
        base = {"PATH": os.environ["PATH"], "HOME": str(home), "CLAUDE_CODE_SESSION_ID": "s1", "CLAUDECODE": "1"}
        r = subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            check=False,
            input=stdin if isinstance(stdin, bytes) else stdin.encode(),
            capture_output=True,
            cwd=cwd,
            env={**base, **env},
        )
        assert (r.returncode == 0) == ok, r.stderr.decode()
        return (r.stdout if ok else r.stderr).decode()

    run.home, run.work = home, work
    run.dir = home / ".local/share/note-points"
    run.save = lambda body=BODY, *a, **k: Path(run("save", *a, stdin=body, **k).splitlines()[1])
    return run


def test_save_keeps_text_exact_and_records_context(np):
    text = np.save(BODY, "--tag", "Lock Free", "--tag", "#note-point").read_text(encoding="utf-8")
    assert text.endswith("---\n" + BODY)
    assert "tags: [note-point, lock-free]\n" in text
    assert 'project: "My Project"\n' in text
    assert f"cwd: {json.dumps(str(np.work.resolve()))}\n" in text
    assert "agent: claude-code\nsession: s1\n" in text
    assert "branch:" not in text


def test_location_priority(np, tmp_path):
    assert "/note-point config" in np("save", stdin=BODY)
    assert len(list(np.dir.glob("*.md"))) == 1
    assert "(from config)" in np("config", str(tmp_path / "vault"))
    assert "/note-point config" not in np("save", stdin=BODY)
    assert len(list((tmp_path / "vault").glob("*.md"))) == 1
    assert np.save(NOTE_POINT_DIR=str(tmp_path / "env")).parent == tmp_path / "env"
    assert "overrides" in np("config", str(tmp_path / "vault"), NOTE_POINT_DIR="/x")


def test_empty_xdg_means_unset(np):
    assert np.save(XDG_CONFIG_HOME="", XDG_DATA_HOME="").parent == np.dir


def test_broken_config_is_reported(np):
    cfg = np.home / ".config/note-point/config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("{")
    assert "config.json is not valid" in np("save", stdin=BODY, ok=False)


def test_rapid_saves_never_overwrite(np):
    assert len({np.save() for _ in range(5)}) == 5
    assert np("list").count("Lock order differs") == 5


def test_chinese_even_in_c_locale(np):
    path = np.save("# 锁的顺序：初始化\n\n> 先锁 a\n", "--tag", "并发", LC_ALL="C", LANG="C")
    assert path.name.endswith("-锁的顺序-初始化.md")
    assert "锁的顺序：初始化" in np("list", "先锁", "--tag", "并发", LC_ALL="C", LANG="C")
    assert "先锁 a" in np("show", "初始化")


@pytest.mark.parametrize("body", ["", "no title\n\ntext", "# only a title"])
def test_incomplete_input_is_rejected(np, body):
    np("save", stdin=body, ok=False)
    assert not np.dir.exists()


def test_bad_input_gives_a_readable_error(np):
    assert np("save", stdin=b"# T\n\n> \xff\n", ok=False) == "note-point: the text on stdin is not valid UTF-8\n"
    assert "'yesterday' is not a date" in np("list", "--since", "yesterday", ok=False)


def test_symbols_only_title(np):
    assert np.save("# ???\n\n> x").name.endswith("-note.md")


def test_long_titles_are_cut_between_words(np):
    name = np.save("# purge deletes from the dict while iterating over items\n\n> x").stem
    assert name.endswith("-purge-deletes-from-the-dict-while-iterating-over")
    assert len(np.save("# " + "锁" * 200 + "\n\n> x").stem) == len("20260101-000000-") + 50


def test_filters(np):
    np.save("# Alpha\n\n> one two\n", "--tag", "x")
    old = np.save("# Beta\n\n> two\n", CLAUDE_CODE_SESSION_ID="s2")
    text = old.read_text(encoding="utf-8").splitlines(keepends=True)
    text[2] = "created: 2020-01-02T03:04:05+00:00\n"
    old.write_text("".join(text), encoding="utf-8")

    def titles(*args):
        out = np("list", *args)
        return [t for t in ("Alpha", "Beta") if t in out]

    assert titles() == titles("TWO") == titles("--project", "my pro") == ["Alpha", "Beta"]
    assert titles("one", "two") == titles("--tag", "x") == titles("--session") == ["Alpha"]
    assert titles("--since", "2020-01-03") == ["Alpha"]
    assert titles("--until", "2020-01-02") == ["Beta"]
    assert "no matching" in np("list", "zzz")
    assert "session id" in np("list", "--session", ok=False, CLAUDE_CODE_SESSION_ID="")


def test_done_changes_only_the_status(np):
    path = np.save("# T\n\n> q\n\nstatus: open\n")
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    before = path.read_bytes()
    np("done", path.stem)
    assert path.read_bytes() == before.replace(b"status: open", b"status: done", 1)
    assert "no matching" in np("list")
    assert "(done)" in np("list", "--all")
    assert "(done)" in np("list", "--done")
    assert "already done" in np("done", path.stem)


def test_unknown_or_ambiguous_id_closes_nothing(np):
    a, b = np.save("# Same one\n\n> q"), np.save("# Same two\n\n> q")
    assert "several" in np("done", "same", ok=False)
    assert "no note" in np("done", "one", "nope", ok=False)
    assert all("status: open" in p.read_text(encoding="utf-8") for p in (a, b))
    assert "Same one" in np("show", "SAME-ONE")


def test_other_notes_are_ignored(np):
    np.save()
    (np.dir / "todo.md").write_text("# Todo\n")
    (np.dir / "tagged.md").write_text("---\ntags: [setup]\nstatus: open\ncreated: 2026-01-01\n---\n# Setup\n")
    (np.dir / "binary.md").write_bytes(b"\xff\xfe\x00")
    out = np("list")
    assert "Lock order" in out and "odo" not in out and "etup" not in out


def test_reads_frontmatter_rewritten_by_obsidian(np):
    path = np.save(BODY, "--tag", "x")
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("tags: [note-point, x]", "tags:\n  - note-point\n  - x"), encoding="utf-8")
    assert "Lock order" in np("list", "--tag", "x")


def test_full_records_git_and_worktree_shares_project_name(np, tmp_path):
    def git(*args):
        ident = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", *ident, *args], cwd=np.work, check=True, capture_output=True)

    git("init", "-b", "main")
    git("commit", "--allow-empty", "-m", "x")
    git("worktree", "add", "-b", "feat", str(tmp_path / "wt"))
    text = np.save(BODY, "--level", "full", cwd=tmp_path / "wt").read_text(encoding="utf-8")
    assert 'branch: "feat"\ncommit: "' in text
    assert 'project: "My Project"\n' in text
