#!/usr/bin/env python3
"""Notify IndexNow only of new, changed or removed public canonical HTML URLs.

Only URL strings are sent to IndexNow. Accepted URL hashes are retained in
the workflow cache so scheduled rebuilds do not repeatedly submit unchanged pages.
The verification key is intentionally public per the IndexNow protocol.
"""
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit, unquote
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from xml.etree import ElementTree
import json
import os
import sys
import time

HOST = "carocean.github.io"
BASE = "https://" + HOST
KEY = "fc9640410899b6428fd679f7aab9d9b9"
KEY_URL = BASE + "/" + KEY + ".txt"
ENDPOINT = "https://api.indexnow.org/indexnow"
NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}

def require(condition, message):
    if not condition:
        raise ValueError(message)

def site_file(site, url):
    parts = urlsplit(url)
    require(parts.scheme == "https" and parts.netloc == HOST and not parts.query and not parts.fragment,
            "Noncanonical or non-site URL: " + url)
    name = unquote(parts.path).lstrip("/")
    if parts.path.endswith("/"):
        name += "index.html"
    path = (site / name).resolve()
    require(path.is_relative_to(site.resolve()) and path.is_file() and path.suffix == ".html",
            "No public HTML file for " + url)
    return path

def read_state(path):
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(data, dict), "Invalid IndexNow state")
    for url, digest in data.items():
        u = urlsplit(url)
        require(u.scheme == "https" and u.netloc == HOST and not u.query and not u.fragment,
                "Invalid cached URL")
        require(isinstance(digest, str) and len(digest)==64, "Invalid cached digest")
    return data

def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")

def prepare(site, state):
    state.mkdir(parents=True, exist_ok=True)
    root = ElementTree.parse(site / "sitemap.xml")
    urls = [e.text for e in root.findall("s:url/s:loc", NS)]
    require(urls and len(urls) == len(set(urls)), "Invalid canonical sitemap")
    manifest = {url: sha256(site_file(site, url).read_bytes()).hexdigest() for url in urls}
    accepted = read_state(state / "accepted.json")
    changed = sorted(url for url, digest in manifest.items() if accepted.get(url) != digest)
    changed += sorted(set(accepted) - set(manifest))
    require(len(changed) <= 10000, "IndexNow request exceeds protocol limit")
    (site / (KEY + ".txt")).write_text(KEY, encoding="utf-8")
    write_json(state / "pending.json", {"manifest": manifest, "urls": changed})
    print(f"IndexNow: {len(manifest)} canonical pages, {len(changed)} new/changed/removed URLs.")

def submit(state):
    data = json.loads((state / "pending.json").read_text(encoding="utf-8"))
    urls = data["urls"]
    accepted_path = state / "accepted.json"
    if not urls:
        print("IndexNow: no changes since last accepted notification.")
        return False
    for attempt in range(4):
        try:
            with urlopen(Request(KEY_URL, headers={"User-Agent": "SelfManifestation-IndexNow/1.0"}), timeout=15) as response:
                require(response.status == 200 and response.read(256).decode("utf-8").strip() == KEY,
                        "Published key file does not match")
            break
        except (HTTPError, URLError, TimeoutError, ValueError) as error:
            if attempt == 3:
                raise RuntimeError("Could not verify the public IndexNow key: " + str(error)) from error
            time.sleep(5)
    body = json.dumps({"host": HOST, "key": KEY, "keyLocation": KEY_URL, "urlList": urls}).encode("utf-8")
    request = Request(ENDPOINT, data=body, headers={"Content-Type": "application/json; charset=utf-8",
                                                   "User-Agent": "SelfManifestation-IndexNow/1.0"}, method="POST")
    try:
        with urlopen(request, timeout=45) as response:
            status = response.status
            response.read(512)
    except HTTPError as error:
        raise RuntimeError(f"IndexNow did not accept the notification (HTTP {error.code}); will retry on a later publish.") from error
    require(status in (200, 202), f"Unexpected IndexNow response HTTP {status}")
    # 200 = received; 202 = received, key validation pending. Neither proves indexing.
    write_json(accepted_path, data["manifest"])
    print(f"IndexNow: HTTP {status}; received {len(urls)} URL notifications; indexing not confirmed.")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as output:
            output.write(f"IndexNow HTTP {status}: {len(urls)} URL notifications received (not a guarantee of indexing).\n")
    return True

if __name__ == "__main__":
    try:
        if sys.argv[1] == "prepare":
            prepare(Path(sys.argv[2]), Path(sys.argv[3]))
        elif sys.argv[1] == "submit":
            saved = submit(Path(sys.argv[2]))
            if os.environ.get("GITHUB_OUTPUT"):
                with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                    output.write("accepted=" + ("true" if saved else "false") + "\n")
        else:
            raise ValueError("Unknown operation")
    except Exception as error:
        print("IndexNow:", error, file=sys.stderr)
        sys.exit(1)
