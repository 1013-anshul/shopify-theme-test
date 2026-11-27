#!/usr/bin/env python3
"""Add one Journal post to the Journal list in templates/agents.md.liquid (served as
/agents.md, /llms.txt and /llms-full.txt) and, with --push, publish it.

The daily Journal engine runs this after it publishes a new post (user's yes, 27 Nov 2026).

  python3 -I scripts/llms-add-journal-post.py --handle <handle> --topic "<topic>" \
      --title "<short link text>" --summary "<one line>" [--push] [--no-live-check]

--topic must be one of the "### " headings under "## The Vura Journal" (run with --list-topics).
--title: short link text, at most 70 characters, no [ ] ( ).
--summary: one plain phrase, at most 160 characters, starting lowercase and ending with a full stop,
           like the lines already in the list.

Without --push it only edits the file (a dry run you can inspect with git diff).
With --push it:
  1. refuses to start unless the theme folder is clean and `git pull --ff-only` works
  2. edits the file, then runs check-claims.py, check-shipping-copy.py and check-ai-facts.py
  3. commits "llms.txt: add Journal post <handle>" and pushes to origin main (= live site)
  4. waits up to ~3 minutes for /agents.md to show the post (skip with --no-live-check)
If a check or the push fails, it puts the file and the branch back as they were.

Exit codes: 0 = added (or already listed), 1 = failed and rolled back, 2 = bad input,
            3 = skipped (theme folder not clean / pull failed), nothing changed.
"""
import argparse
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "templates" / "agents.md.liquid"
REL = "templates/agents.md.liquid"
STORE = "https://vuraskincare.in"
UA = "Mozilla/5.0 (compatible; VuraFactCheck/1.0; +https://vuraskincare.in)"
SECTION = "## The Vura Journal"


def run(*cmd, check=True):
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed:\n{r.stdout}{r.stderr}")
    return r


def topics(text):
    start = text.find(SECTION)
    if start < 0:
        return {}
    end = text.find("\n## ", start + len(SECTION))
    block = text[start:end if end > 0 else len(text)]
    return {m.group(1).strip(): start + m.start() for m in re.finditer(r"^### (.+)$", block, re.M)}


def insert(text, handle, topic, title, summary):
    """Return (new_text, already_listed)."""
    if re.search(rf"/blogs/journal/{re.escape(handle)}\)", text):
        return text, True
    heads = topics(text)
    if topic not in heads:
        raise ValueError(f"unknown topic {topic!r}; use one of: {', '.join(heads)}")
    pos = heads[topic]
    lines_start = text.index("\n", pos) + 1
    # the topic's list runs until the next heading; insert after its last "- [" line
    nxt = re.search(r"^#{2,3} ", text[lines_start:], re.M)
    block_end = lines_start + (nxt.start() if nxt else len(text) - lines_start)
    items = list(re.finditer(r"^- \[.*$", text[lines_start:block_end], re.M))
    at = lines_start
    if items:
        at = lines_start + items[-1].end()
        line = "\n" + f"- [{title}]({{{{ agents.store_url }}}}/blogs/journal/{handle}): {summary}"
    else:
        line = f"\n- [{title}]({{{{ agents.store_url }}}}/blogs/journal/{handle}): {summary}\n"
    return text[:at] + line + text[at:], False


def validate(a):
    errs = []
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", a.handle):
        errs.append("handle must be lowercase letters, digits and hyphens")
    if not a.title or len(a.title) > 70 or re.search(r"[\[\]()\n]", a.title):
        errs.append("title: 1-70 characters, no [ ] ( ) or line breaks")
    if not a.summary or len(a.summary) > 160 or "\n" in a.summary or not a.summary.endswith("."):
        errs.append("summary: 1-160 characters, one line, ending with a full stop")
    if re.search(r"\{\{|\{%", a.title + a.summary):
        errs.append("no Liquid in title or summary")
    return errs


def live_has(handle, tries=18):
    for _ in range(tries):
        try:
            req = urllib.request.Request(f"{STORE}/agents.md?cb={int(time.time())}", headers={"User-Agent": UA})
            if f"/blogs/journal/{handle})" in urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore"):
                return True
        except Exception:
            pass
        time.sleep(10)
    return False


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--handle")
    p.add_argument("--topic")
    p.add_argument("--title")
    p.add_argument("--summary")
    p.add_argument("--push", action="store_true")
    p.add_argument("--no-live-check", action="store_true")
    p.add_argument("--list-topics", action="store_true")
    a = p.parse_args()

    if a.list_topics:
        print("\n".join(topics(FILE.read_text(encoding="utf-8"))))
        return 0
    if not all((a.handle, a.topic, a.title, a.summary)):
        print("need --handle, --topic, --title and --summary (or --list-topics)")
        return 2
    errs = validate(a)
    if errs:
        print("bad input: " + "; ".join(errs))
        return 2

    if a.push:
        if run("git", "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() != "main":
            print("SKIPPED: the theme folder is not on the main branch.")
            return 3
        if run("git", "status", "--porcelain").stdout.strip():
            print("SKIPPED: the theme folder has uncommitted changes; not touching it.")
            return 3
        if run("git", "pull", "--ff-only", check=False).returncode != 0:
            print("SKIPPED: git pull --ff-only failed (local and GitHub have diverged).")
            return 3
        head_before = run("git", "rev-parse", "HEAD").stdout.strip()

    text = FILE.read_text(encoding="utf-8")
    try:
        new, listed = insert(text, a.handle, a.topic, a.title, a.summary)
    except ValueError as e:
        print(f"bad input: {e}")
        return 2
    if listed:
        print(f"already listed: {a.handle}")
        return 0
    FILE.write_text(new, encoding="utf-8")
    print(f"added {a.handle} under '{a.topic}'")
    if not a.push:
        print("(dry run: file edited, nothing committed; see git diff)")
        return 0

    try:
        for cmd in (["python3", "-I", "scripts/check-claims.py", REL],
                    ["python3", "-I", "scripts/check-shipping-copy.py"],
                    ["python3", "-I", "scripts/check-ai-facts.py"]):
            run(*cmd)
        run("git", "add", REL)
        run("git", "commit", "-q", "-m", f"llms.txt: add Journal post {a.handle}\n\n"
            "Added by the daily Journal engine (scripts/llms-add-journal-post.py).")
        run("git", "push", "-q", "origin", "HEAD:main")
    except RuntimeError as e:
        # put everything back exactly as it was
        run("git", "reset", "-q", "--hard", head_before, check=False)
        print(f"FAILED, rolled back: {e}")
        return 1

    sha = run("git", "rev-parse", "--short", "HEAD").stdout.strip()
    print(f"pushed {sha} to main")
    if a.no_live_check:
        return 0
    if live_has(a.handle):
        print(f"live: {STORE}/llms.txt lists {a.handle}")
    else:
        print(f"WARNING: pushed, but {STORE}/agents.md did not show {a.handle} within 3 minutes (Shopify sync slow?)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
