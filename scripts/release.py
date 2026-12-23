"""Resolve public main, mark the exact checkout, and fence stale Pages runs."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SOURCE = "carocean/cj.studio.self-manifestation"
SITE = "carocean/carocean.github.io"
MARKER = "build-version.json"
REF = "refs/heads/main"
POLL = "7,17,27,37,47,57 * * * *"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(value):
    require(re.fullmatch("[0-9a-f]{40}", value) and value != "0"*40, "Invalid commit SHA")
    return value


def tip(repo):
    result = subprocess.run(
        ["git", "ls-remote", "--exit-code", "--refs",
         f"https://github.com/{repo}.git", REF],
        capture_output=True, text=True, check=True, timeout=25,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    commit, ref = result.stdout.strip().split()
    require(ref == REF, "Unexpected branch")
    return sha(commit)


def live():
    request = Request(f"https://carocean.github.io/{MARKER}?check={os.environ['GITHUB_RUN_ID']}",
                      headers={"Cache-Control": "no-cache", "Accept": "application/json"})
    try:
        with urlopen(request, timeout=15) as response:
            require(response.status == 200 and response.geturl() == request.full_url,
                    "Unexpected version response")
            data = json.loads(response.read(8193))
            require(isinstance(data, dict) and data.get("schema") == 1
                    and data.get("source_repo") == SOURCE and data.get("site_repo") == SITE,
                    "Unknown version format")
            return sha(data["source_sha"]), sha(data["site_sha"])
    except HTTPError as exc:
        if exc.code == 404:
            return None  # first release
        raise


def plan(site):
    event = os.environ["GITHUB_EVENT_NAME"]
    hint = os.getenv("REQUESTED_SHA", "")
    require(event in ("schedule", "workflow_dispatch", "push"), "Unexpected event")
    if hint:
        require(event == "workflow_dispatch", "Unexpected input")
        sha(hint)
    source = tip(SOURCE)
    poll = event == "schedule" and os.getenv("CRON") == POLL
    if site != tip(SITE) or (hint and hint != source):
        reason = "superseded"
    elif (poll or hint) and live() == (source, site):
        reason = "already live"
    else:
        reason = "build"
    print(f"{reason}: source={source} site={site}")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"source={source}", file=output)
        print("build=" + str(reason == "build").lower(), file=output)


def head(path):
    return sha(subprocess.check_output(
        ["git", "-C", path, "rev-parse", "--verify", "HEAD"], text=True).strip())


def check(site, source):
    require(head("deployment") == site, "Unexpected deployment checkout")
    require(head("source") == source, "Unexpected source checkout")


def stamp(site, source):
    check(site, source)
    run = int(os.environ["GITHUB_RUN_ID"])
    attempt = int(os.environ["GITHUB_RUN_ATTEMPT"])
    trigger = os.environ["GITHUB_EVENT_NAME"]
    if trigger == "workflow_dispatch" and os.getenv("REQUESTED_SHA"):
        trigger = "workflow_dispatch:source_sha"
    if trigger == "schedule" and os.getenv("CRON") == POLL:
        trigger = "schedule:poll"
    info = dict(schema=1, source_repo=SOURCE, source_sha=source,
                site_repo=SITE, site_sha=site, ref=REF, trigger=trigger,
                built_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                run_id=run, run_attempt=attempt,
                run_url=f"https://github.com/{SITE}/actions/runs/{run}/attempts/{attempt}")
    root = Path("_site")
    require(root.is_dir() and not root.is_symlink(), "Invalid output directory")
    with (root / MARKER).open("x", encoding="utf-8") as output:
        print(json.dumps(info, indent=2), file=output)
    print(json.dumps(info))
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        print(f"Built [{source}](https://github.com/{SOURCE}/commit/{source}) "
              f"with [{site}](https://github.com/{SITE}/commit/{site}).", file=summary)


def main(command):
    require(os.environ["GITHUB_REPOSITORY"] == SITE and os.environ["GITHUB_REF"] == REF,
            "Only the official main branch may publish")
    site = sha(os.environ["GITHUB_SHA"])
    if command == "plan":
        return plan(site)
    source = sha(os.environ["SOURCE_SHA"])
    if command == "check":
        check(site, source)
    elif command == "stamp":
        stamp(site, source)
    elif command == "guard":
        require(head("deployment") == site and tip(SITE) == site and tip(SOURCE) == source,
                "Superseded build: do not deploy. Retry from current main.")
    else:
        raise ValueError("Unknown command")


if __name__ == "__main__":
    main(sys.argv[1])
