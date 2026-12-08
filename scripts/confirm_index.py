#!/usr/bin/env python3
"""Compare local distribution digests with the files an index is serving."""

from pathlib import Path
from urllib.request import Request, urlopen
import argparse
import json
import time


def load_sums(path):
    sums = {}
    for line in Path(path).read_text().splitlines():
        if not line.strip():
            continue
        digest, name = line.split(None, 1)
        sums[name.strip()] = digest
    return sums


def fetch_release(index_url):
    request = Request(index_url, headers={"User-Agent": "agent-toolbelt-release-check"})
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def compare(payload, version, sums):
    files = payload.get("releases", {}).get(version, [])
    served = {item["filename"]: item.get("digests", {}).get("sha256") for item in files}
    missing = []
    for name, digest in sums.items():
        if served.get(name) != digest:
            missing.append(f"{name}: index has {served.get(name)}")
    return served, missing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--sums", type=Path, required=True)
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--attempts", type=int, default=12)
    args = parser.parse_args()
    sums = load_sums(args.sums)
    last = "index was not readable"
    for attempt in range(1, args.attempts + 1):
        try:
            payload = fetch_release(args.index)
            served, missing = compare(payload, args.version, sums)
        except Exception as error:
            last = str(error)
            served, missing = {}, [last]
        else:
            print(f"attempt {attempt}: index files {sorted(served)}")
            if not missing:
                print("index digests match the validated artifacts")
                return
            last = "; ".join(missing)
        if args.report_only:
            print(last)
            return
        if attempt < args.attempts:
            time.sleep(10)
    if args.report_only:
        print(last)
        return
    raise SystemExit(last)


if __name__ == "__main__":
    main()
