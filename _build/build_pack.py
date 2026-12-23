"""Zip the pack and put it where PopTracker and Brigantine look for packs.

    python _build/build_pack.py [-o FOLDER] [--release]

The default folder is PopTracker/packs in your home folder. The zip holds the files git knows about as
they are on disk, uncommitted edits included, without _build. Its name shows the commit it was built from,
so it can be told apart from a released copy.

--release makes the zip to publish, in dist/ unless told otherwise: it keeps the pack's name, refuses uncommitted
changes to the pack, and writes the zip's sha256 into versions.json, which is therefore not in the zip itself.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ZIP_NAME = "stardew_valley_randomizer"


def git(*args):
    return subprocess.run(["git", "-C", ROOT, *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-o", "--output")
    p.add_argument("--release", action="store_true")
    a = p.parse_args()
    folder = a.output or (os.path.join(ROOT, "dist") if a.release else
                          os.path.join(os.path.expanduser("~"), "PopTracker", "packs"))
    os.makedirs(folder, exist_ok=True)

    skip = [":(exclude)_build", ":(exclude).gitignore", ":(exclude)versions.json"]
    with open(os.path.join(ROOT, "manifest.json"), encoding="utf-8-sig") as f:
        manifest = json.load(f)
    edited = git("status", "--porcelain", "--", ".", *skip).strip()
    if a.release and edited:
        raise SystemExit("commit these first:\n" + edited)
    if not a.release:
        manifest["name"] += f" (dev {git('rev-parse', '--short', 'HEAD').strip()}{'+edits' if edited else ''})"

    files = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", ".", *skip).split("\0")
    target = os.path.join(folder, ZIP_NAME + ("" if a.release else "-dev") + ".zip")
    with zipfile.ZipFile(target + ".tmp", "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(set(files)):
            path = os.path.join(ROOT, name)
            if not name or not os.path.isfile(path):
                continue
            with open(path, "rb") as f:
                content = json.dumps(manifest, indent=4).encode() if name == "manifest.json" else f.read()
            # a fixed date, so that the same files always make the same zip
            z.writestr(zipfile.ZipInfo(name, (2000, 1, 1, 0, 0, 0)), content, zipfile.ZIP_DEFLATED)
    os.replace(target + ".tmp", target)  # never leaves a half-written pack behind
    print(f"Built {target}\n  {manifest['name']} {manifest['package_version']}")
    if a.release:
        write_hash(manifest["package_version"], target)


def write_hash(version, target):
    with open(target, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    path = os.path.join(ROOT, "versions.json")
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    pattern = r'("package_version": "%s",[^{}]*?"sha256": ")[^"]*' % re.escape(version)
    text, found = re.subn(pattern, lambda m: m[1] + digest, text, count=1)
    if not found:
        raise SystemExit(f"versions.json has no entry for {version}")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    print(f"  sha256 {digest}, written to versions.json")


if __name__ == "__main__":
    main()
