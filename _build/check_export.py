"""Check an exported logic_data.lua against the apworld itself.

    python _build/check_export.py <Archipelago checkout> [-i DATA] [--worlds N] [--compare OTHER]

Builds worlds with random options, hands each one random subsets of its items and compares
every location the apworld considers reachable with what the exported rules say. This checks
the data only: bundle, raccoon and trash bear rules are rebuilt by logic_engine.lua at runtime,
so their results are taken from the apworld here.
"""
import argparse
import math
import os
import random
import re
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

import ap_world

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN = re.compile(r'\s*(?:--[^\n]*\n\s*)*(?:("(?:[^"\\]|\\.)*")|(-?\d+(?:\.\d+)?)|([A-Za-z_]\w*)|(.))', re.S)


def load(path):
    """Parse the plain-table subset of Lua the exporter writes (nothing is executed)."""
    tokens = [m.groups() for m in TOKEN.finditer(open(path, encoding="utf-8").read())]
    pos = 0

    def value():
        nonlocal pos
        string, number, word, char = tokens[pos]
        pos += 1
        if string is not None:
            return re.sub(r"\\(.)", r"\1", string[1:-1])
        if number is not None:
            return float(number) if "." in number else int(number)
        if word is not None:
            return {"true": True, "false": False, "nil": None}[word]
        assert char == "{", char
        array, mapping = [], {}
        while tokens[pos][3] != "}":
            if tokens[pos][3] == "[" or (tokens[pos][2] and tokens[pos + 1][3] == "="):
                bracket = tokens[pos][3] == "["
                if bracket:
                    pos += 1
                    key = value()
                    pos += 1  # ]
                else:
                    key = tokens[pos][2]
                    pos += 1
                pos += 1  # =
                mapping[key] = value()
            else:
                array.append(value())
            if tokens[pos][3] == ",":
                pos += 1
        pos += 1
        return mapping if mapping else array

    out = {}
    while pos < len(tokens) and tokens[pos][2]:
        name = tokens[pos][2]
        pos += 2
        out[name] = value()
    return out


class Evaluator:
    def __init__(self, data, options, swaps, overrides, total=None):
        self.d, self.o, self.over = data, options, overrides
        self.nodes = [None] + data["AP_NODES"]
        self.locs = data["AP_LOCATIONS"]
        self.exits = {}
        for name, (src, dst, node) in data["AP_ENTRANCES"].items():
            target = data["AP_ENTRANCES"].get(swaps.get(name, name))
            self.exits.setdefault(src, []).append((name, target[1] if target else dst, node))
        self.events = [n for n, l in self.locs.items() if len(l) > 3 and l[3]]
        self.always = set(data["AP_ALWAYS_REGIONS"].get(options["entrance_randomization"]) or ())
        self.axes = {}
        est, self.prog = data["AP_PROGRESSION_MIN_TOTAL"], Counter(data["AP_PROGRESSION_ITEMS"])
        for axis, value, delta, items in data["AP_PROGRESSION_VARIANTS"]:
            if self.axis(axis) == value and type(self.axis(axis)) is type(value):
                est += delta
                self.prog.update(items or {})
        self.estimate = est
        self.total = total or est

    def axis(self, axis):
        if axis not in self.axes:
            if "*" in axis:
                v = "|".join(str(x).lower() if isinstance(x, bool) else str(x) for x in map(self.axis, axis.split("*")))
            elif ":" in axis:
                name, flag = axis.split(":", 1)
                v = flag in self.o[name]
            else:
                v = self.o[axis]
            self.axes[axis] = v
        return self.axes[axis]

    def run(self, received, progress=None):
        self.items, self.reg = Counter(received), {"Menu"}
        got, events = set(), Counter()
        while True:
            self.count = self.items + events
            prog = progress if progress is not None else \
                sum(min(n, self.prog[i]) for i, n in self.items.items()) + sum(events.values())
            self.count["Received Progression Item"] = prog
            self.percent = prog * 100 // max(1, self.total)
            for special, table in (("Received Walnuts", "AP_WALNUT_ITEMS"), ("Received Qi Gems", "AP_QI_GEM_ITEMS")):
                self.count[special] = sum(n * self.items[i] for i, n in self.d[table].items())
            self.count["Received Progressive Weapon"] = max(
                self.items[f"Progressive {w}"] for w in ("Weapon", "Sword", "Club", "Dagger"))
            self.memo, changed = {}, False
            for src in list(self.reg):
                for name, dst, node in self.exits.get(src, ()):
                    if dst not in self.reg and (self.over[name] if name in self.over else self.ev(node)):
                        self.reg.add(dst)
                        changed = True
            if changed:
                continue
            for name in self.events:
                if name not in got and self.location(name):
                    got.add(name)
                    events[self.locs[name][3]] += 1
                    changed = True
            if not changed:
                return self

    def region(self, name):
        return name in self.reg or name in self.always

    def location(self, name):
        loc = self.locs.get(name)
        # AP_ALWAYS_REGIONS only short-circuits Reach rules, not a location's own region
        if not loc or loc[0] not in self.reg:
            return False
        return self.over[name] if name in self.over else self.ev(loc[1])

    def helper(self, name):
        return name in self.d["AP_HELPERS"] and self.ev(self.d["AP_HELPERS"][name])

    def villager(self, npc):
        v = self.d["AP_VILLAGERS"].get(npc)
        return None if v and v["island"] and self.o["exclude_ginger_island"] else v

    def hearts(self, npc, n):
        v = self.villager(npc)
        if not v or n <= 0:
            return bool(v)
        fs = self.o["friendsanity"]
        top = {2: 8 if v["bachelor"] else None, 3: (8 if v["bachelor"] else 10) if v["available"] else None,
               4: 8 if v["bachelor"] else 10, 5: 14 if v["bachelor"] else 10}.get(fs)
        if top is None or n > top:
            return self.earn(npc, n, top)
        return self.count[f"{npc} <3"] >= math.ceil(n / self.o["friendsanity_heart_size"]) and self.helper(f"meet:{npc}")

    def earn(self, npc, n, top=0):
        v = self.villager(npc)
        if not v or n <= 0:
            return bool(v)
        if top == 0:
            fs, b = self.o["friendsanity"], v["bachelor"]
            top = {2: 8 if b else None, 3: (8 if b else 10) if v["available"] else None, 4: 8 if b else 10,
                   5: 14 if b else 10}.get(fs)
        if not self.helper(f"meet:{npc}") or not self.helper(f"bday:{v['birthday']}"):
            return False
        if top and not self.hearts(npc, n - 1 if n > top else max(n - self.o["friendsanity_heart_size"], 0)):
            return False
        if v["bachelor"] and n > 8:
            need, item = (10, "Mermaid's Pendant") if n > 10 else (8, "Bouquet")
            return self.hearts(npc, need) and self.ev(self.d["AP_ITEM_RULES"][f"item_rules|{item}"])
        return True

    def ev(self, i):
        if i not in self.memo:
            self.memo[i] = False
            self.memo[i] = self.node(self.nodes[i])
        return self.memo[i]

    def node(self, n):
        kind = n[0]
        if kind == "A":
            return all(self.ev(c) for c in n[1:])
        if kind == "O":
            return any(self.ev(c) for c in n[1:])
        if kind == "R":
            m = re.fullmatch(r"__(hearts|earn):(.+):(\d+)", n[1])
            return getattr(self, m[1])(m[2], int(m[3])) if m else self.count[n[1]] >= n[2]
        if kind == "H":
            rule = self.d["AP_ITEM_RULES"].get(n[1])
            return rule is not None and self.ev(rule)
        if kind == "RE":
            return self.region(n[2]) if n[1] == "Region" else self.location(n[2])
        if kind == "P":
            return self.percent >= n[1]
        if kind == "S":
            v, cases = self.axis(n[1]), n[2]
            for case, child in zip(cases[::2], cases[1::2]):
                if case == v and type(case) is type(v):
                    return self.ev(child)
                if isinstance(case, str) and "*" in case and isinstance(v, str) and \
                        all(a in ("*", b) for a, b in zip(case.split("|"), v.split("|"))):
                    return self.ev(child)
            return self.ev(n[3])
        if kind == "C":
            return sum(m for c, m in zip(n[2][::2], n[2][1::2]) if self.ev(c)) >= n[1]
        if kind == "TR":
            return sum(self.count[i] for i in n[2]) >= n[1]
        return kind == "T"


def random_options(rng, custom):
    from export_ap_logic import CHOICES, SETS, choice_values, option_types
    types = option_types()
    o = {c: rng.choice(choice_values(c)) for c in CHOICES}
    o["quest_locations"] = rng.choice([-1, 0, 7, 28, 56])
    o["starting_money"] = rng.choice([-1, 5000, 5000])
    o["entrance_randomization"] = rng.choice([0, 0, 1, 2, 3, 4])
    o["friendsanity_heart_size"] = rng.randint(1, 8)
    o["goal"] = rng.choice([0, 1, 2, 4, 12])
    o["bundle_randomization"] = rng.choice([0, 1, 3])
    for name in SETS + ["chefsanity", "walnutsanity"]:
        keys = sorted(types[name].valid_keys)
        o[name] = set(rng.sample(keys, rng.randint(0, len(keys))))
    o["custom_logic"] = {f for f in sorted(types["custom_logic"].valid_keys) if custom and rng.random() < .25}
    return o


def start_worker(ap_path, paths):
    global DATA
    ap_world.setup(ap_path)
    DATA = [load(p) for p in paths]


def check(job):
    seed, custom = job
    rng = random.Random(seed)
    options = random_options(rng, custom)
    try:
        world = ap_world.build(options, seed, connect=True)
    except Exception as e:
        return seed, None, f"{type(e).__name__}: {e}"
    mw = world.multiworld
    # as sent in slot_data, i.e. after the apworld corrected incompatible options
    opts = {k: getattr(world.options, k).value for k in options}
    locations = list(mw.get_locations(1))
    runtime = {b.name for room in world.modified_bundles for b in room.bundles}
    runtime |= {f"Complete {room.name}" for room in world.modified_bundles}
    runtime |= {f"Trash Bear {k}" for k in world.trash_bear_requests}
    raccoon = [e for e in mw.get_entrances(1) if e.name.startswith("Can Complete ")]
    pre = [i for i in mw.precollected_items[1] if i.code]
    pool = [i for i in mw.itempool if i.code]
    results = []
    for fraction in (0, .1, .25, .4, .55, .7, .85, .95):
        state = mw.state.copy()
        items = [i for i in pool if rng.random() < fraction]
        for i in items:
            state.collect(i, True)
        state.sweep_for_advancements(locations=[l for l in locations if l.address is None])
        truth = {l.name: l.can_reach(state) for l in locations if l.item is None or l.item.name != "Victory"}
        over = {l.name: bool(l.access_rule(state)) for l in locations if l.name in runtime}
        over.update({e.name: bool(e.access_rule(state)) for e in raccoon})
        for which, data in enumerate(DATA):
            e = Evaluator(data, opts, world.randomized_entrances, over, world.total_progression_items)
            # the apworld counts its hidden victory event too, so use its own progress number here
            # Items this world did not classify as progression never count in the apworld. The tracker
            # is not told the classification, so that difference is not the export's to fix.
            e.run([i.name for i in pre + items if i.advancement], state.prog_items[1]["Received Progression Item"])
            wrong = [(n, t) for n, t in truth.items() if n not in runtime and e.location(n) != t]
            results.append((which, fraction, len(truth), wrong, e.estimate - world.total_progression_items))
    return seed, opts, results


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("archipelago")
    p.add_argument("-i", "--input", default=os.path.join(HERE, "..", "scripts", "ap", "logic_data.lua"))
    p.add_argument("--compare", help="second logic_data.lua to run through the same checks")
    p.add_argument("--worlds", type=int, default=40)
    p.add_argument("--first-seed", type=int, default=1)
    p.add_argument("--no-custom-logic", action="store_true")
    p.add_argument("-j", "--jobs", type=int, default=max(1, min(6, (os.cpu_count() or 2) // 2)))
    a = p.parse_args()
    paths = [a.input] + ([a.compare] if a.compare else [])
    jobs = [(s, not a.no_custom_logic) for s in range(a.first_seed, a.first_seed + a.worlds)]
    checked, wrong, names, off, skipped, bad = Counter(), Counter(), [Counter() for _ in paths], [[] for _ in paths], 0, {}
    with ProcessPoolExecutor(a.jobs, initializer=start_worker, initargs=(a.archipelago, paths)) as pool:
        for seed, opts, results in pool.map(check, jobs):
            if opts is None:
                skipped += 1
                print(f"seed {seed}: the apworld could not build this world ({results[:100]})")
                continue
            for which, _, n, w, diff in results:
                checked[which] += n
                wrong[which] += len(w)
                off[which].append(abs(diff))
                for name, truth in w:
                    names[which][name, truth] += 1
                    if which == 0:
                        bad.setdefault(seed, Counter())[name] += 1
    for i, path in enumerate(paths):
        print(f"\n{path}\n  {a.worlds - skipped} worlds, {checked[i]} location checks, {wrong[i]} wrong "
              f"({100 * wrong[i] / max(1, checked[i]):.3f}%); progression total off by "
              f"{sum(off[i]) / max(1, len(off[i])):.1f} on average, {max(off[i], default=0)} at most")
        for (name, truth), n in names[i].most_common(25):
            print(f"    {n:4} x {name}: apworld says {'reachable' if truth else 'unreachable'}")
    if bad:
        print("\nSeeds with mismatches:", {s: sum(c.values()) for s, c in bad.items()})
    sys.exit(1 if wrong[0] else 0)


if __name__ == "__main__":
    main()
