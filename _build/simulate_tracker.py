"""Run the pack's own Lua against a stand-in PopTracker and compare it with the apworld.

    python _build/simulate_tracker.py <Archipelago checkout> [--pack DIR] [--worlds N] [--lua lua]

Unlike check_export.py this executes scripts/ and the location files as they are, including the
bundle, raccoon and trash bear rules. It needs a Lua 5.4 executable. Each world is evaluated twice:
"estimate" is what players see. "exact" removes what a tracker cannot know: it uses the seed's real
number of progression items, and leaves out the copies of items that the apworld made filler.
"""
import argparse
import json
import os
import random
import re
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

import ap_world
from check_export import random_options

HERE = os.path.dirname(os.path.abspath(__file__))
FRACTIONS = (0, .15, .35, .55, .75, .95)


def lua(v):
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "") + '"'
    if isinstance(v, dict):
        return "{" + ",".join(f"[{lua(k)}]={lua(x)}" for k, x in v.items()) + "}"
    if isinstance(v, (set, frozenset)):
        v = sorted(v)
    return "{" + ",".join(map(lua, v)) + "}"


def read_json(path):
    """PopTracker accepts comments and trailing commas."""
    text = open(path, encoding="utf-8-sig").read()
    string = r'"(?:[^"\\]|\\.)*"'
    text = re.sub(string + r"|//[^\n]*|/\*.*?\*/", lambda m: m[0] if m[0][0] == '"' else " ", text, flags=re.S)
    text = re.sub(string + r"|,(?=\s*[\]}])", lambda m: m[0] if m[0][0] == '"' else "", text)
    return json.loads(text, strict=False)


def pack_data(pack):
    out = {}
    for folder in ("items", "locations"):
        for name in sorted(os.listdir(os.path.join(pack, folder))):
            if name.endswith(".json"):
                out[f"{folder}/{name}"] = read_json(os.path.join(pack, folder, name))
    return "return " + lua(out)


def start_worker(ap_path):
    ap_world.setup(ap_path)


def simulate(job):
    seed, custom, packs, executable = job
    rng = random.Random(seed)
    try:
        options = random_options(rng, custom)
        bundles = random.Random(seed)
        options["bundle_randomization"] = bundles.choice([0, 1, 3, 5, 6, 10, 10])
        options["bundle_price"] = bundles.choice([-8, -2, -1, 0, 1, 2, 8])
        world = ap_world.build(options, seed, connect=True)
    except Exception as e:
        return seed, None, f"{type(e).__name__}: {e}"
    mw = world.multiworld
    locations = list(mw.get_locations(1))
    real = {l.address: l.name for l in locations if l.address is not None}
    pre = [i for i in mw.precollected_items[1] if i.code]
    pool = [i for i in mw.itempool if i.code]
    states, truth, progress = [], [], []
    for fraction in FRACTIONS:
        state = mw.state.copy()
        items = [i for i in pool if rng.random() < fraction]
        for i in items:
            state.collect(i, True)
        state.sweep_for_advancements(locations=[l for l in locations if l.address is None])
        states.append([[i.code, i.name, i.advancement] for i in pre + items])
        truth.append({l.address: l.can_reach(state) for l in locations if l.address is not None})
        progress.append(state.prog_items[1]["Received Progression Item"])
    case = {"slot_data": world.fill_slot_data(), "locations": sorted(real), "states": states,
            "total": world.total_progression_items,
            "progression": {i.name: 10 ** 6 for i in pre + pool if i.advancement}}
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "case.lua")
        with open(path, "w", encoding="utf-8") as f:
            f.write("return " + lua(case))
        for pack, data in packs:
            run = subprocess.run([executable, os.path.join(HERE, "poptracker_sim.lua"), pack, data, path],
                                 capture_output=True, text=True, encoding="utf-8")
            if run.returncode:
                return seed, None, "LUA " + run.stderr
            rows, counts = [], []
            for line in run.stdout.splitlines():
                p = line.split()
                if p[0] == "P":
                    counts.append((p[2], int(p[1]) - 1, int(p[3]), int(p[4]), progress[int(p[1]) - 1], world.total_progression_items))
                elif p[0] == "L":
                    want = truth[int(p[1]) - 1][int(p[3])]
                    rows.append((p[2], int(p[1]) - 1, real[int(p[3])], want, p[4] == "1", p[5], p[6]))
            results.append((rows, counts))
    return seed, dict(states=len(states)), results


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("archipelago")
    p.add_argument("--pack", action="append", help="pack folder, may be repeated (default: this one)")
    p.add_argument("--worlds", type=int, default=24)
    p.add_argument("--first-seed", type=int, default=1)
    p.add_argument("--no-custom-logic", action="store_true")
    p.add_argument("--lua", default="lua")
    p.add_argument("-j", "--jobs", type=int, default=max(1, min(6, (os.cpu_count() or 2) // 2)))
    a = p.parse_args()
    packs = [os.path.abspath(x) for x in a.pack or [os.path.join(HERE, "..")]]
    failed = False
    with tempfile.TemporaryDirectory() as tmp:
        inputs = []
        for i, pack in enumerate(packs):
            path = os.path.join(tmp, f"pack{i}.lua")
            with open(path, "w", encoding="utf-8") as f:
                f.write(pack_data(pack))
            inputs.append((pack, path))
        stats = [Counter() for _ in packs]
        names = [Counter() for _ in packs]
        seeds = [Counter() for _ in packs]
        other = [Counter() for _ in packs]
        jobs = [(s, not a.no_custom_logic, inputs, a.lua) for s in range(a.first_seed, a.first_seed + a.worlds)]
        with ProcessPoolExecutor(a.jobs, initializer=start_worker, initargs=(a.archipelago,)) as pool:
            for seed, ok, results in pool.map(simulate, jobs):
                if ok is None:
                    print(f"seed {seed}: {results[:600]}")
                    failed |= results.startswith("LUA")
                    continue
                for i, (rows, counts) in enumerate(results):
                    stats[i]["worlds"] += 1
                    for mode, _, name, want, engine, section, visible in rows:
                        stats[i][mode] += 1
                        if engine != want:
                            stats[i][mode, "wrong"] += 1
                            stats[i][mode, "wrong", want] += 1
                            if mode == "exact":
                                names[i][name, want] += 1
                                seeds[i][seed] += 1
                        if mode == "exact" and section != "-" and section != str(int(engine)):
                            other[i]["section rule disagrees with engine", name] += 1
                        if mode == "exact" and section == "-" and visible == "-":
                            other[i]["no section on the map", name] += 1
                        elif mode == "exact" and visible == "0":
                            other[i]["in the seed but hidden", name] += 1
                        if section != "-":
                            stats[i][mode, "sections"] += 1
        for i, pack in enumerate(packs):
            s = stats[i]
            print(f"\n{pack}\n  {s['worlds']} worlds")
            for mode in ("estimate", "exact"):
                print(f"  {mode:8}: {s[mode]} checks, {s[mode, 'wrong']} wrong ({100 * s[mode, 'wrong'] / max(1, s[mode]):.3f}%): "
                      f"{s[mode, 'wrong', True]} shown out of logic too long, {s[mode, 'wrong', False]} shown in logic too early")
            for (name, want), n in names[i].most_common(20):
                print(f"    {n:4} x {name}: apworld says {'reachable' if want else 'unreachable'}")
            if seeds[i]:
                print("    seeds:", dict(seeds[i]))
            for kind in dict.fromkeys(k for k, _ in other[i]):
                found = Counter({n: c for (k, n), c in other[i].items() if k == kind})
                print(f"  {kind}: {len(found)} locations, e.g. {', '.join(n for n, _ in found.most_common(12))}")
    sys.exit(failed or stats[0]["exact", "wrong"] > 0)


if __name__ == "__main__":
    main()
