"""Zip the pack and put it where PopTracker and Brigantine look for packs.

    python _build/build_pack.py [-o FOLDER]

The default folder is PopTracker/packs in your home folder. The zip holds the files git knows about as
they are on disk, uncommitted edits included, without _build. Its name shows the commit it was built from,
so it can be told apart from a released copy.
"""
import argparse
import json
import os
import subprocess
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ZIP_NAME = "stardew_valley_randomizer-dev.zip"


def git(*args):
    return subprocess.run(["git", "-C", ROOT, *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-o", "--output", default=os.path.join(os.path.expanduser("~"), "PopTracker", "packs"))
    folder = p.parse_args().output
    os.makedirs(folder, exist_ok=True)

    with open(os.path.join(ROOT, "manifest.json"), encoding="utf-8-sig") as f:
        manifest = json.load(f)
    edited = "+edits" if git("status", "--porcelain", "--", ".", ":(exclude)_build").strip() else ""
    manifest["name"] += f" (dev {git('rev-parse', '--short', 'HEAD').strip()}{edited})"

    files = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", ".", ":(exclude)_build").split("\0")
    target = os.path.join(folder, ZIP_NAME)
    with zipfile.ZipFile(target + ".tmp", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, indent=4))
        for name in files:
            if name and name != "manifest.json" and os.path.isfile(os.path.join(ROOT, name)):
                z.write(os.path.join(ROOT, name), name)
    os.replace(target + ".tmp", target)  # never leaves a half-written pack behind
    print(f"Built {target}\n  {manifest['name']}")


if __name__ == "__main__":
    main()
