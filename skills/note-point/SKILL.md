---
name: note-point
description: Note a point from the current session to revisit later, and list, reopen, close or review saved notes. Use when the user types /note-point, says "bookmark that", "save this point for later", "note that down, I'll come back to it", "记一下", "标记一下" or "回头再看", or asks what they noted or bookmarked. Not for browser bookmarks, opening VS Code's own /bookmarks panel, code comments, agent memory or preferences ("remember that I prefer X"), or handing a session to another agent.
argument-hint: "[full] [which point, your comment] | list [words] | open <id> | done <id> | review | config <folder>"
---

# note-point

The user noticed something worth keeping while busy with something else. Save it quickly and accurately, then return to what they were doing.

`scripts/note_point.py` in this skill's folder handles files, ids, dates and session details. Below, `note_point.py` means `python3 <this skill's folder>/scripts/note_point.py`. If `python3` is missing, use `uv run --no-project` in its place. Run it from the user's current directory, because it records the project from there. `--help` lists every option.

| The user wants to | Do |
|---|---|
| Save a point (also the default for bare `/note-point`) | [Save](#save) |
| Find notes (`list`) | `note_point.py list [words]`, with `--project`, `--tag`, `--since`, `--until`, `--done` or `--all` as needed. It covers all projects. |
| Discuss one again (`open`) | [Reopen](#reopen) |
| Close one (`done`) | `note_point.py done <id>`. The file is kept. |
| Go through this session's notes (`review`) | [Review](#review) |
| See or change the folder (`config`) | `note_point.py config [folder]` |

An id can be shortened to any part that matches only one note.

## Save

1. **Pick the point.** Use the one the user names. With no hint, use the main point of your last reply. Ask only if several points are equally likely.
2. **Write it** and pipe it to the script. The quoted `'EOF'` keeps backticks and `$` intact:

   ```sh
   note_point.py save --tag concurrency <<'EOF'
   # Lock order differs between init and shutdown

   > The exact words from the conversation, copied and not paraphrased.

   **Why it matters:** One or two sentences that make sense weeks from now, to someone who has forgotten this session.

   **My note:** The user's own comment.

   **References:** `src/foo.cc:120`, https://example.com/spec
   EOF
   ```

3. **Confirm in one line** with the title and id, plus the script's message about the default folder if it prints one. Then carry on with the earlier task. Looking into the noted point is for later, unless the user asks now.

What makes a note trustworthy later:

- **The quote is exact.** Copy enough of it to stand alone, usually one to three paragraphs, including any code it depends on. Where you skip text between two passages, put `[…]` on its own line. Put your own summary only under "Why it matters". If the original text is no longer in your context, leave out the quote and say so in the note.
- **"My note" is only what the user said.** Leave the line out if they gave no comment. Leave out "References" too if there are none.
- **Secrets are replaced** with `[redacted]`: keys, tokens, passwords. The folder may sync to other devices.
- **Language follows the conversation**, including the title and the labels.
- **One or two tags** on the topic. Reuse tags the user already has if you know them.

### Full snapshot

When the user says `full`, or asks to save where the work stands, add `--level full` and append these sections. Keep each to a few lines, and leave out any that would be empty:

```markdown
## State of the work

**Goal:** what this session is trying to achieve
**Decisions:** what the user has agreed to, and why
**Open questions:** what is unresolved, including your proposals the user has not answered yet
**Next step:** the first thing to do on return
```

The script adds the git branch and commit.

## Reopen

1. Run `note_point.py show <id>`. If the user describes it instead of giving an id, find it with `list` first.
2. **Check that it still holds.** The note was true when it was saved. Open its references under the saved `cwd` and compare them with the quote. If that folder isn't on this machine, say you could not check.
3. Tell the user what the point was, what has changed since, and where you would take it next. Then discuss.
4. For the whole original conversation, offer `cd <cwd> && claude --resume <session>`. This works only for notes with `agent: claude-code`, on the machine that saved them, while the session history still exists (30 days by default).
5. When the point is settled, offer to close it.

## Review

Run `note_point.py list --session`. Show the list, then take notes one at a time, oldest first: give the point in a sentence or two and let the user choose **discuss**, **keep** or **done**. Finish when each one has an answer, and say how many are still open.
