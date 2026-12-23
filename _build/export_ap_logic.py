"""Export the Archipelago Stardew Valley logic to scripts/ap/logic_data.lua.

    python _build/export_ap_logic.py <Archipelago checkout> [-o OUTPUT]

Needs a Python with Archipelago's requirements installed.

How it works
  * One world is built with (nearly) all content enabled, plus one more world for
    every other value of every option that can affect logic.
  * Every rule-returning method of the apworld's logic classes is replaced by a
    *named rule*: callers get a reference such as "Skill.has_level('Fishing',5)"
    and the definition is recorded once. An option is therefore only visible in
    the definition of the method that reads it, which is why single-option
    variants combine correctly without generating every combination.
  * Each named rule is merged over all worlds. Differences become "S" (switch)
    nodes keyed on the option, which logic_engine.lua resolves from slot_data.

Node kinds: T F true/false | A O and/or | C count | R received | TR total received
            P progression percent | RE reach | H named rule | S option switch
"""
import argparse
import dataclasses
import functools
import hashlib
import importlib
import inspect
import math
import os
import pkgutil
import re
import subprocess
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

import ap_world

T, F = ("T",), ("F",)
HERE = os.path.dirname(os.path.abspath(__file__))

# Custom logic flags that exclude each other, strongest first (the apworld uses if/elif).
CUSTOM_LOGIC_FAMILIES = [["Nightmare Money", "Extreme Money", "Hard Money", "Easy Money"],
                         ["Extreme Mining", "Hard Mining", "Easy Mining"],
                         ["Extreme Combat", "Hard Combat", "Easy Combat"],
                         ["Extreme Fishing", "Hard Fishing", "Easy Fishing"],
                         ["Very Deep Mining", "Deep Mining"]]
# mine_logic.py drops the level requirements these flags change when skills are vanilla
SKILL_FAMILIES = CUSTOM_LOGIC_FAMILIES[1:3]


def family_axis(family):
    axis = "*".join(f"custom_logic:{flag}" for flag in family)
    if "Easy Mining" in family:
        axis += "*tool_progression"
    return axis + "*skill_progression" if family in SKILL_FAMILIES else axis


MONEY_AXES = {family_axis(CUSTOM_LOGIC_FAMILIES[0])}
SKILL_AXES = {family_axis(family) for family in SKILL_FAMILIES}
CHAIR_SKIP_AXIS = "custom_logic:Chair Skips*custom_logic:Critical Free Samples*farm_type"
CHOICES = ["farm_type", "season_randomization", "tool_progression", "skill_progression", "building_progression",
           "elevator_progression", "backpack_progression", "backpack_size", "festival_locations",
           "exclude_ginger_island", "quest_locations", "special_order_locations", "cropsanity",
           "arcade_machine_locations", "fishsanity", "museumsanity", "monstersanity", "shipsanity",
           "cooksanity", "craftsanity", "friendsanity", "booksanity", "moviesanity",
           "include_endgame_locations", "multiple_day_sleep_enabled", "starting_money"]
SETS = ["start_without", "eatsanity", "secretsanity", "hatsanity"]
RANGES = {"quest_locations": [-1, 0, 56], "starting_money": [-1, 5000]}


def option_types():
    from worlds.stardew_valley.options import StardewValleyOptions
    return StardewValleyOptions.type_hints


def choice_values(name):
    return RANGES.get(name) or sorted(set(option_types()[name].name_lookup))


def base_options():
    """As much content as possible, so most locations exist in the base world."""
    types = option_types()
    o = dict(goal=0, farm_type=0, entrance_randomization=0, season_randomization=1, cropsanity=1,
             backpack_progression=1, backpack_size=12, tool_progression=1, skill_progression=2,
             building_progression=1, festival_locations=2, elevator_progression=1, arcade_machine_locations=3,
             special_order_locations=3, quest_locations=56, fishsanity=4, museumsanity=3, monstersanity=2,
             shipsanity=9, cooksanity=2, craftsanity=1, friendsanity=5, friendsanity_heart_size=1, booksanity=3,
             moviesanity=6, include_endgame_locations=1, exclude_ginger_island=0, starting_money=5000,
             multiple_day_sleep_enabled=1, bundle_randomization=0)
    for name in ("chefsanity", "eatsanity", "walnutsanity", "secretsanity", "hatsanity"):
        o[name] = set(types[name].valid_keys)
    o["start_without"] = set()
    o["custom_logic"] = set()
    return o


def axis_variants(base):
    """[(axis name, value as seen by the engine, changed options)] in switch order."""
    types, out = option_types(), []
    flags = set(types["custom_logic"].valid_keys)
    for family in CUSTOM_LOGIC_FAMILIES:
        if not flags.issuperset(family):
            sys.exit(f"custom_logic flags {set(family) - flags} no longer exist; update CUSTOM_LOGIC_FAMILIES")
        for i, flag in enumerate(family):
            pattern = ["false"] * i + ["true"] + ["*"] * (len(family) - i - 1)
            tools = [""]
            if "Easy Mining" in family:
                # Easy Mining is ignored unless tools are progressive
                tools = ["|*"] if flag != "Easy Mining" else [f"|{t}" for t in choice_values("tool_progression") if t & 1]
            # Cases of one axis must not overlap: switch() drops those equal to the default, which
            # would let a wider pattern match instead. So every skill setting is listed.
            skills = choice_values("skill_progression") if family in SKILL_FAMILIES else [None]
            for t in tools:
                for skill in skills:
                    change = {"custom_logic": {flag}}
                    if skill is not None:
                        change["skill_progression"] = skill
                    out.append((family_axis(family), "|".join(pattern) + t + ("" if skill is None else f"|{skill}"), change))
        flags -= set(family)
    # the two excluded flags are combined with other options below
    out += [(f"custom_logic:{flag}", True, {"custom_logic": {flag}}) for flag in sorted(flags - {"Critical Free Samples", "Chair Skips"})]
    for name in CHOICES:
        if name in ("friendsanity", "backpack_size", "cropsanity"):
            continue  # combined axes below
        out += [(name, v, {name: v}) for v in choice_values(name) if v != base[name]]
    for name in SETS:
        for flag in sorted(types[name].valid_keys):
            if (name, flag) == ("start_without", "Backpack"):
                continue
            on = flag in base[name]
            out.append((f"{name}:{flag}", not on, {name: base[name] ^ {flag}}))
    # options that are read together by the same piece of logic
    for f in choice_values("friendsanity"):
        for size in range(1, 9):
            if (f, size) != (base["friendsanity"], base["friendsanity_heart_size"]):
                out.append(("friendsanity*friendsanity_heart_size", f"{f}|{size}",
                            {"friendsanity": f, "friendsanity_heart_size": size}))
    for size in choice_values("backpack_size"):
        for without in (False, True):
            if (size, without) != (base["backpack_size"], False):
                out.append(("backpack_size*start_without:Backpack", f"{size}|{lua(without)}",
                            {"backpack_size": size, "start_without": {"Backpack"} if without else set()}))
    for crops in choice_values("cropsanity"):
        for free in (False, True):
            if (crops, free) != (base["cropsanity"], False):
                out.append(("cropsanity*custom_logic:Critical Free Samples", f"{crops}|{lua(free)}",
                            {"cropsanity": crops, "custom_logic": {"Critical Free Samples"} if free else set()}))
    # quest_logic.has_club_card and can_drink_snake_milk
    out.append(("quest_locations*secretsanity:Secret Notes", "-1|false", {
        "quest_locations": -1, "secretsanity": base["secretsanity"] - {"Secret Notes"}}))
    # ability_logic.can_chair_skip
    for free in (False, True):
        for farm in choice_values("farm_type"):
            out.append((CHAIR_SKIP_AXIS, f"true|{lua(free)}|{farm}", {"farm_type": farm, "custom_logic": {
                "Chair Skips", *(["Critical Free Samples"] if free else [])}}))
    # walnut_logic splits its requirement over all flags at once, and "no chefsanity at all"
    # is a special case in cooking_logic
    for name in ("walnutsanity", "chefsanity"):
        keys = sorted(types[name].valid_keys)
        axis = "*".join(f"{name}:{k}" for k in keys)
        for bits in range(2 ** len(keys) - 1):
            have = {k for i, k in enumerate(keys) if bits >> i & 1}
            out.append((axis, "|".join(lua(k in have) for k in keys), {name: have}))
    return out


# --------------------------------------------------------------------------
# recording named rules
# --------------------------------------------------------------------------
DEFS = {}        # named rule -> StardewRule, for the world being built


def arg_key(value):
    if isinstance(value, (str, int, float, bool, type(None))):
        return repr(value)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(arg_key(v) for v in value) + "]"
    if isinstance(value, (set, frozenset)):
        return "{" + ",".join(sorted(arg_key(v) for v in value)) + "}"
    if dataclasses.is_dataclass(value):
        text = repr(value)
        if " at 0x" in text or " object at" in text:
            raise ValueError
        name = getattr(value, "name", None) or getattr(value, "meal", None) or getattr(value, "item", None) or ""
        return f"{type(value).__name__}:{name if isinstance(name, str) else ''}#{hashlib.md5(text.encode()).hexdigest()[:8]}"
    if isinstance(value, dict):
        return "{" + ",".join(f"{arg_key(k)}:{arg_key(v)}" for k, v in value.items()) + "}"
    if ".stardew_valley.data." in type(value).__module__:  # recipes and their sources
        text = arg_key(vars(value))
        name = getattr(value, "item", None) or getattr(value, "meal", None) or ""
        return f"{type(value).__name__}:{name if isinstance(name, str) else ''}#{hashlib.md5(text.encode()).hexdigest()[:8]}"
    raise ValueError


def install_hooks():
    from worlds.stardew_valley import logic as logic_package
    from worlds.stardew_valley.logic.base_logic import BaseLogic
    from worlds.stardew_valley.logic.has_logic import HasLogicMixin
    from worlds.stardew_valley.logic.logic import StardewLogic
    from worlds.stardew_valley.logic.received_logic import ReceivedLogicMixin
    from worlds.stardew_valley.logic.region_logic import RegionLogic
    from worlds.stardew_valley.logic.relationship_logic import RelationshipLogic
    from worlds.stardew_valley.mods import logic as mod_logic_package
    from worlds.stardew_valley.stardew_rule import Reach, StardewRule, false_, true_
    from worlds.stardew_valley.stardew_rule.base import BaseStardewRule

    @dataclasses.dataclass(frozen=True)
    class NamedRule(BaseStardewRule):
        key: str
        target: StardewRule = dataclasses.field(compare=False, repr=False)

        def __call__(self, state):
            return self.target(state)

        def evaluate_while_simplifying(self, state):
            return self, self.target(state)

    @dataclasses.dataclass(frozen=True)
    class HeartRule(BaseStardewRule):
        """Hearts are ported by hand in logic_engine.lua (hearts / earn)."""
        key: str

        def __call__(self, state):
            raise RuntimeError("heart rules only exist in the export")

        evaluate_while_simplifying = __call__

    def named(cls_name, name, function):
        @functools.wraps(function)
        def wrapper(self, *args, **kwargs):
            try:
                bound = signature.bind(self, *args, **kwargs)
                bound.apply_defaults()
                key = f"{cls_name}.{name}(" + ",".join(
                    arg_key(v) for k, v in list(bound.arguments.items())[1:]) + ")"
            except ValueError:
                return function(self, *args, **kwargs)
            if key in DEFS:
                return NamedRule(key, DEFS[key])
            result = function(self, *args, **kwargs)
            # StardewLogic.setup_events splits the ore events on plain Reach rules, so keep those visible
            if not isinstance(result, StardewRule) or cls_name == "Mine" and isinstance(result, Reach):
                return result
            DEFS[key] = result
            return NamedRule(key, result)
        signature = inspect.signature(function)
        return wrapper

    for package in (logic_package, mod_logic_package):
        for module in pkgutil.iter_modules(package.__path__):
            importlib.import_module(f"{package.__name__}.{module.name}")
    classes, todo = set(), [BaseLogic]
    while todo:
        cls = todo.pop()
        for sub in cls.__subclasses__():
            if sub not in classes:
                classes.add(sub)
                todo.append(sub)
    for cls in classes - {HasLogicMixin, ReceivedLogicMixin, StardewLogic, RegionLogic}:
        for name, attribute in list(vars(cls).items()):
            if name.startswith("__"):
                continue
            short = cls.__name__.removesuffix("Logic")
            if isinstance(attribute, functools.cached_property):
                setattr(cls, name, property(named(short, name, attribute.func)))
            elif inspect.isfunction(attribute):
                setattr(cls, name, named(short, name, attribute))

    # The engine knows which regions are always reachable for the slot's entrance
    # randomization, and unreachable regions are never entered: always emit Reach.
    def can_reach(self, region_name):
        if region_name not in ALL_REGIONS:
            return false_  # mod regions, and calls that pass something other than one name
        return Reach(region_name, "Region", self.player)

    def can_reach_any(self, *region_names):
        return self.logic.or_(*(can_reach(self, name) for name in region_names))

    RegionLogic.can_reach, RegionLogic.can_reach_any = can_reach, can_reach_any

    from worlds.stardew_valley.regions.vanilla_data import regions_with_ginger_island_by_name as ALL_REGIONS

    def heart_marker(kind):
        def method(self, npc, hearts=1 if kind == "hearts" else 0):
            if hearts == 0:
                return true_ if kind == "earn" or npc in self.content.villagers else false_
            return HeartRule(f"__{kind}:{npc}:{hearts}")
        return method

    RelationshipLogic.has_hearts = heart_marker("hearts")
    RelationshipLogic.can_earn_relationship = heart_marker("earn")
    return NamedRule, HeartRule


# --------------------------------------------------------------------------
# StardewRule -> tuple tree
# --------------------------------------------------------------------------
class Converter:
    def __init__(self, named_rule, heart_rule):
        from worlds.stardew_valley import stardew_rule as sr
        from worlds.stardew_valley.strings.ap_names.event_names import Event
        self.sr, self.named, self.heart = sr, named_rule, heart_rule
        self.percent = Event.received_progression_percent
        self.registries, self.has_used = {}, set()

    def __call__(self, rule):
        sr = self.sr
        if rule is sr.true_:
            return T
        if rule is sr.false_:
            return F
        if isinstance(rule, self.named):
            return "H", rule.key
        if isinstance(rule, self.heart):
            return "R", rule.key, 1
        if isinstance(rule, (sr.And, sr.Or)):
            return combine("A" if isinstance(rule, sr.And) else "O", [self(r) for r in rule.original_rules])
        if isinstance(rule, sr.Count):
            counter = Counter()
            for child, n in rule.counter.items():
                counter[self(child)] += n
            return count_node(rule.count, counter)
        if isinstance(rule, sr.TotalReceived):
            return "TR", rule.count, tuple(sorted(rule.items))
        if isinstance(rule, sr.Received):
            return ("P", math.ceil(rule.count)) if rule.item == self.percent else ("R", rule.item, rule.count)
        if isinstance(rule, sr.Reach):
            return "RE", rule.resolution_hint, rule.spot
        if isinstance(rule, sr.Has):
            registry = self.registries[id(rule.other_rules)]
            self.has_used.add((registry, rule.item))
            return "H", f"{registry}|{rule.item}"
        if not isinstance(rule, sr.StardewRule):
            return T  # the default "lambda state: True" of locations without a rule
        sys.exit(f"Unsupported rule type {type(rule).__name__}: teach export_ap_logic.py and logic_engine.lua about it")


def combine(kind, children):
    identity, absorbing = (T, F) if kind == "A" else (F, T)
    flat = []
    for c in children:
        flat += c[1] if c[0] == kind else [c]
    if absorbing in flat:
        return absorbing
    flat = sorted(set(flat) - {identity}, key=repr)
    if not flat:
        return identity
    return flat[0] if len(flat) == 1 else (kind, tuple(flat))


def count_node(need, counter):
    need -= counter.pop(T, 0)
    counter.pop(F, None)
    if need <= 0:
        return T
    if sum(counter.values()) < need:
        return F
    if need == 1:
        return combine("O", counter)
    if need == sum(counter.values()):
        return combine("A", counter)
    return "C", need, tuple(sorted(counter.items(), key=repr))


# --------------------------------------------------------------------------
# merging the variants of one rule
# --------------------------------------------------------------------------
def switch(axis, cases, default):
    cases = tuple((v, tree) for v, tree in cases if tree != default)
    return ("S", axis, cases, default) if cases else default


def similarity(a, b):
    if a[0] != b[0]:
        return 0
    return 1 + len(os.path.commonprefix([repr(a), repr(b)]))


def merge(base, variants):
    """variants: [(axis, value, tree)]. Exact for any single changed option."""
    variants = [v for v in variants if v[2] != base]
    if not variants:
        return base
    kinds = {t[0] for t in [base] + [v[2] for v in variants]}
    for kind, identity in (("A", T), ("O", F)):
        # a lone child counts as a one-element And/Or if that lines the variants up
        if kind in kinds and kinds.isdisjoint({"A", "O"} - {kind}) and F not in [base] + [v[2] for v in variants] \
                and T not in [base] + [v[2] for v in variants]:
            return merge_children(kind, identity, base, variants)
    axes = list(dict.fromkeys(v[0] for v in variants))
    tree = base
    for axis in reversed(axes):
        tree = switch(axis, [(v, t) for a, v, t in variants if a == axis], tree)
    return tree


def merge_children(kind, identity, base, variants):
    def children(tree):
        return tree[1] if tree[0] == kind else (tree,)
    slots = {c: [] for c in children(base)}
    extras = {}
    for axis, value, tree in variants:
        new = children(tree)
        removed = [c for c in slots if c not in new]
        added = [c for c in new if c not in slots]
        while removed and added:
            score, old, repl = max(((similarity(r, a), r, a) for r in removed for a in added), key=lambda x: x[0])
            if not score:
                break
            slots[old].append((axis, value, repl))
            removed.remove(old)
            added.remove(repl)
        for old in removed:
            slots[old].append((axis, value, identity))
        if added:
            extras.setdefault(axis, []).append((value, combine(kind, added)))
    parts = [merge(c, vs) for c, vs in slots.items()]
    parts += [switch(axis, cases, identity) for axis, cases in extras.items()]
    return combine(kind, parts)


# --------------------------------------------------------------------------
# collecting one world
# --------------------------------------------------------------------------
def helpers(logic, options):
    """Rules logic_engine.lua needs by name to rebuild bundles, hearts and money."""
    from worlds.stardew_valley.strings.quality_names import CropQuality, FishQuality, ForageQuality
    seasons = ("Spring", "Summer", "Fall", "Winter")
    birthdays = "Ignore Birthdays" not in options.custom_logic
    out = {f"bday:{s}": logic.season.has(s) if birthdays else logic.true_ for s in seasons}
    out["bday_any_extra"] = logic.season.has_all() | logic.time.has_year_three if birthdays else logic.true_
    out["casino"] = logic.region.can_reach("Casino")
    out["cask"] = logic.has("Cask")
    for quality in (CropQuality.silver, CropQuality.gold, CropQuality.iridium):
        out[f"crop_quality:{quality}"] = logic.quality.can_grow_crop_quality(quality)
    for quality in (FishQuality.silver, FishQuality.gold, FishQuality.iridium):
        out[f"fish_quality:{quality}"] = logic.fishing.can_catch_quality_fish(quality)
    for quality in (ForageQuality.silver, ForageQuality.gold, ForageQuality.iridium):
        out[f"forage_quality:{quality}"] = logic.skill.can_forage_quality(quality)
    for amount in (2000, 3000, 5000, 10000, 40000):
        # unwrapped: the named rule underneath switches on the money flags, which the engine applies itself
        rule = logic.money.can_have_earned_total(amount)
        out[f"earned:{amount}"] = getattr(rule, "target", rule)
    from worlds.stardew_valley.strings.region_names import LogicRegion, Region
    out["fair"] = logic.region.can_reach(LogicRegion.fair)
    out["junimo"] = logic.action.can_speak_junimo()
    out["qi_room_and_saloon"] = logic.region.can_reach_all(Region.qi_walnut_room, Region.saloon)
    out["raccoon_access"] = logic.bundle.can_access_raccoon_bundles()
    out["stable"] = logic.building.has_building("Stable")
    out["trash_bear"] = logic.received("Trash Bear Arrival") & logic.region.can_reach(Region.forest)
    # currencies of the meme bundles (money_logic.can_trade)
    for season in seasons:
        out[f"season:{season}"] = logic.season.has(season)
    for number in range(1, 21):
        out[f"many_fish:{number}"] = logic.fishing.can_catch_many_fish(number)
    out["children"] = logic.relationship.has_children(1)
    out["farming_xp"] = logic.skill.can_get_farming_xp
    out["goat"] = logic.animal.has_animal("Goat")
    out["well"] = logic.building.has_building("Well")
    for npc in logic.content.villagers:
        out[f"meet:{npc}"] = logic.relationship.can_meet(npc)
    return out


def collect(options, convert):
    DEFS.clear()
    world = ap_world.build(options)
    logic = world.logic
    # bundle_randomization isn't in slot data, so always include what only meme bundles ask for
    logic.meme.initialize_rules()
    for item, rule in logic.registry.meme_item_rules.items():
        logic.registry.item_rules.setdefault(item, rule)
    named = helpers(logic, world.options)
    # only used under some options, but merge_worlds needs to know these under all of them
    from worlds.stardew_valley.data.craftable_data import all_crafting_recipes
    for recipe in all_crafting_recipes:
        logic.crafting.can_learn_recipe(recipe)
    logic.money.can_spend_at("Carpenter Shop", 350)  # Ability.can_chair_skip
    convert.registries = {id(v): k for k, v in vars(logic.registry).items() if isinstance(v, dict)}
    convert.has_used = set()
    rules, info = {}, {}
    for loc in world.multiworld.get_locations(1):
        if loc.address is None and loc.item.name == "Victory":
            continue
        rules["L", loc.name] = convert(loc.access_rule)
        info["L", loc.name] = (loc.parent_region.name, loc.address, loc.item.name if loc.address is None else None)
    for entrance in world.multiworld.get_entrances(1):
        rules["E", entrance.name] = convert(entrance.access_rule)
        info["E", entrance.name] = (entrance.parent_region.name, entrance.connected_region.name)
    for name, rule in named.items():
        rules["X", name] = convert(rule)
    for key, rule in list(DEFS.items()):
        rules["N", key] = convert(rule)
    # every item rule is needed: bundles can ask for any item
    for item in logic.registry.item_rules:
        convert.has_used.add(("item_rules", item))
    done = set()
    while convert.has_used - done:
        for registry, item in sorted(convert.has_used - done):
            done.add((registry, item))
            rule = getattr(logic.registry, registry).get(item)
            rules["N", f"{registry}|{item}"] = F if rule is None else convert(rule)
    return rules, info, {v.name: (v.bachelor, v.available, v.birthday) for v in logic.content.villagers.values()}


def start_worker(ap_path):
    global WORKER_CONVERT
    ap_world.setup(ap_path)
    WORKER_CONVERT = Converter(*install_hooks())


def collect_in_worker(options):
    return collect(options, WORKER_CONVERT)


def is_registry(key):
    """True for "item_rules|Wood", False for "Skill.has_level('Fishing',5)"."""
    return key.split("|")[0].endswith("_rules")


def merge_worlds(base, variants):
    """base: rules; variants: [(axis, value, rules)]"""
    names = dict.fromkeys(base)
    for _, _, rules in variants:
        names.update(dict.fromkeys(rules))
    worlds = {(axis, value): rules for axis, value, rules in variants}
    base_skill = base_options()["skill_progression"]

    def applies(name, axis, value):
        if axis in MONEY_AXES:  # logic_engine.lua scales the amounts itself
            return not (name[0] == "X" and name[1].startswith("earned:"))
        if axis == CHAIR_SKIP_AXIS:  # these worlds change other options too, covered by their own axes
            return name[1].startswith("Ability.can_chair_skip")
        if axis in SKILL_AXES:  # only where the flag matters at all
            same_skill = f"{value.rsplit('|', 1)[0]}|{base_skill}"
            return worlds[axis, same_skill].get(name) != base.get(name)
        return True

    out = {}
    for name in names:
        kind = name[0]
        relevant = [(a, v, r) for a, v, r in variants if applies(name, a, v)]
        default = base.get(name)
        if default is None:
            default = next(r[name] for _, _, r in relevant + variants if name in r)
        found = []
        for axis, value, rules in relevant:
            if name in rules:
                found.append((axis, value, rules[name]))
            elif name in base and (kind in "EX" or kind == "L" and name[1] in EVENTS or is_registry(name[1])):
                found.append((axis, value, F))  # does not exist under this option
        out[name] = merge(default, found)
    return out


EVENTS = set()


# --------------------------------------------------------------------------
# cleaning up and writing
# --------------------------------------------------------------------------
def rewrite(tree, resolve):
    kind = tree[0]
    if kind == "H":
        return resolve(tree)
    if kind in "AO":
        return combine(kind, [rewrite(c, resolve) for c in tree[1]])
    if kind == "C":
        counter = Counter()
        for c, n in tree[2]:
            counter[rewrite(c, resolve)] += n
        return count_node(tree[1], counter)
    if kind == "S":
        return switch(tree[1], [(v, rewrite(t, resolve)) for v, t in tree[2]], rewrite(tree[3], resolve))
    return tree


def references(tree, out):
    if tree[0] == "H":
        out[tree[1]] += 1
    elif tree[0] in "AO":
        for c in tree[1]:
            references(c, out)
    elif tree[0] == "C":
        for c, _ in tree[2]:
            references(c, out)
    elif tree[0] == "S":
        for _, c in tree[2]:
            references(c, out)
        references(tree[3], out)


def inline(rules):
    """Drop named rules that are trivial or used once, and those nothing uses."""
    named = {n[1]: t for n, t in rules.items() if n[0] == "N"}
    used = Counter()
    for tree in rules.values():
        references(tree, used)
    memo, active = {}, set()

    def resolve(node):
        key = node[1]
        if key not in named:
            return F  # e.g. an item without any source
        if key in active:
            return node
        if key not in memo:
            active.add(key)
            memo[key] = rewrite(named[key], resolve)
            active.discard(key)
        tree = memo[key]
        if tree[0] in ("T", "F", "R", "RE", "P", "H") or (used[key] == 1 and not is_registry(key)):
            return tree
        return node

    out = {n: rewrite(t, resolve) for n, t in rules.items() if n[0] != "N"}
    for key in named:
        if is_registry(key):
            out["N", key] = rewrite(named[key], resolve)
    todo = list(out.values())
    while todo:
        refs = Counter()
        references(todo.pop(), refs)
        for key in refs:
            if ("N", key) not in out:
                resolve(("H", key))
                out["N", key] = memo[key]
                todo.append(memo[key])
    return out


def lua(v):
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(v, dict):
        return "{" + ",".join(f"[{lua(k)}]={lua(x)}" for k, x in sorted(v.items())) + "}"
    if isinstance(v, (set, frozenset)):
        v = sorted(v)
    return "{" + ",".join(lua(x) for x in v) + "}"


class Nodes:
    def __init__(self):
        self.lines, self.index = [], {}
        self.add(T)

    def add(self, tree):
        if tree in self.index:
            return self.index[tree]
        kind = tree[0]
        if kind in "AO":
            line = [kind] + [self.add(c) for c in tree[1]]
        elif kind == "C":
            line = [kind, tree[1], [x for c, n in tree[2] for x in (self.add(c), n)]]
        elif kind == "S":
            line = [kind, tree[1], [x for v, c in tree[2] for x in (v, self.add(c))], self.add(tree[3])]
        else:
            line = list(tree)
        self.lines.append(lua(line))
        self.index[tree] = len(self.lines)
        return len(self.lines)


# --------------------------------------------------------------------------
# progression item totals ("months passed" logic)
# --------------------------------------------------------------------------
def progression(options):
    from worlds.stardew_valley.items import item_table
    world = ap_world.build(options)
    items = Counter(i.name for i in world.multiworld.itempool + world.multiworld.precollected_items[1]
                    if i.advancement and item_table[i.name].code is not None)
    return world.total_progression_items, items


def progression_table():
    types = option_types()
    low = dict(goal=0, season_randomization=1, bundle_randomization=0, entrance_randomization=0, cropsanity=0,
               backpack_progression=1, backpack_size=12, tool_progression=1, skill_progression=2,
               building_progression=1, festival_locations=0, elevator_progression=1, arcade_machine_locations=0,
               special_order_locations=0, quest_locations=0, fishsanity=0, museumsanity=0, monstersanity=0,
               shipsanity=0, cooksanity=0, craftsanity=0, friendsanity=0, friendsanity_heart_size=4, booksanity=0,
               moviesanity=0, include_endgame_locations=0, exclude_ginger_island=0, starting_money=5000,
               farm_type=0, multiple_day_sleep_enabled=1)
    for name in SETS + ["chefsanity", "walnutsanity", "custom_logic"]:
        low[name] = set()
    total, items = progression(low)
    variants = []

    def add(axis, value, change, parent=None):
        """parent: options that must already differ; only the *extra* delta is stored."""
        t0, i0 = progression({**low, **parent}) if parent else (total, items)
        t, i = progression({**low, **change})
        delta = {k: i[k] - i0[k] for k in i.keys() | i0.keys() if i[k] != i0[k]}
        if delta or t != t0:
            variants.append((axis, value, t - t0, delta))

    grouped = {"friendsanity", "backpack_progression", "backpack_size", "tool_progression", "building_progression"}
    for name in ["goal"] + [c for c in CHOICES if c not in grouped]:
        for v in choice_values(name):
            if v != low[name]:
                add(name, v, {name: v})
    for name in SETS + ["chefsanity", "walnutsanity"]:
        for flag in sorted(types[name].valid_keys):
            if (name, flag) not in (("start_without", "Tools"), ("start_without", "Buildings"), ("start_without", "Backpack")):
                add(f"{name}:{flag}", True, {name: {flag}})
    for f in choice_values("friendsanity"):
        for size in range(1, 9):
            add("friendsanity*friendsanity_heart_size", f"{f}|{size}", {"friendsanity": f, "friendsanity_heart_size": size})
    for name, flag in (("tool_progression", "Tools"), ("building_progression", "Buildings")):
        if flag not in types["start_without"].valid_keys:
            sys.exit(f"start_without flag {flag!r} no longer exists")
        for v in choice_values(name):
            for without in (False, True):
                add(f"{name}*start_without:{flag}", f"{v}|{lua(without)}",
                    {name: v, "start_without": {flag} if without else set()})
    for p in choice_values("backpack_progression"):
        for size in choice_values("backpack_size"):
            for without in (False, True):
                add("backpack_progression*backpack_size*start_without:Backpack", f"{p}|{size}|{lua(without)}",
                    {"backpack_progression": p, "backpack_size": size, "start_without": {"Backpack"} if without else set()})
    return total, items, variants


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("archipelago")
    parser.add_argument("-j", "--jobs", type=int, default=max(1, min(6, (os.cpu_count() or 2) // 2)))
    parser.add_argument("-o", "--output", default=os.path.join(HERE, "..", "scripts", "ap", "logic_data.lua"))
    args = parser.parse_args()
    ap_world.setup(args.archipelago)

    prog_total, prog_items, prog_variants = progression_table()  # before the hooks: needs nothing but items
    from worlds.stardew_valley import StardewValleyWorld
    from worlds.stardew_valley.content.feature.special_order_locations import get_qi_gem_amount
    from worlds.stardew_valley.content.feature.walnutsanity import get_walnut_amount
    from worlds.stardew_valley.items import item_table
    from worlds.stardew_valley.locations import location_table
    from worlds.stardew_valley.logic.region_logic import always_regions_by_setting

    options = base_options()
    axes = axis_variants(options)
    with ProcessPoolExecutor(args.jobs, initializer=start_worker, initargs=(args.archipelago,)) as pool:
        collected = list(pool.map(collect_in_worker, [options] + [{**options, **change} for _, _, change in axes]))
    base, info, villagers = collected[0]
    EVENTS.update(n for (k, n), v in info.items() if k == "L" and v[2])
    variants, island = [], {}
    for (axis, value, _), (rules, more, npcs) in zip(axes, collected[1:]):
        for key, v in more.items():
            info.setdefault(key, v)
        if axis == "exclude_ginger_island":
            island = {n: n not in npcs for n in villagers}
        variants.append((axis, value, rules))
    rules = inline(merge_worlds(base, variants))

    # The apworld only creates these when it needs more locations (or picks some at random).
    # They have no rule of their own beyond their region, like their always-present siblings.
    for name, data in location_table.items():
        if ("L", name) not in rules and re.fullmatch(r"Traveling Merchant \w+ Item \d+|Desert Chef: .+", name):
            sibling = re.sub(r"\d+$", "1", name) if name.startswith("Traveling") else \
                next(n for k, n in rules if k == "L" and n.startswith("Desert Chef: "))
            if rules["L", sibling] != T:
                sys.exit(f"{sibling} now has a rule: decide what {name} should use")
            rules["L", name], info["L", name] = T, (data.region, data.code, None)

    nodes = Nodes()
    out = {key: nodes.add(tree) for key, tree in rules.items()}
    from worlds.stardew_valley.content.vanilla.ginger_island import ginger_island_content_pack
    from worlds.stardew_valley.content.vanilla.qi_board import qi_board_content_pack
    vanilla_packs = {ginger_island_content_pack.name, qi_board_content_pack.name}
    extra = {n: (d.region, d.code) for n, d in location_table.items()
             if d.code is not None and ("L", n) not in out and set(d.content_packs) <= vanilla_packs}

    lines = ["-- Auto-generated by _build/export_ap_logic.py from the Archipelago Stardew Valley world.",
             "-- Do not edit by hand; re-run the exporter after updating the AP world.",
             f"AP_LOGIC_WORLD_VERSION = {lua(StardewValleyWorld.world_version.as_simple_string())}"]

    def table(name, rows):
        lines.append(f"{name} = {{")
        lines.extend(row + "," for row in rows)
        lines.append("}")

    def pick(kind):
        return sorted((n, i) for (k, n), i in out.items() if k == kind)

    table("AP_NODES", nodes.lines)
    table("AP_LOCATIONS", [f"[{lua(n)}]={{{lua(info['L', n][0])},{i},{lua(info['L', n][1])},{lua(info['L', n][2])}}}"
                           for n, i in pick("L")])
    table("AP_EXTRA_LOCATIONS", [f"[{lua(n)}]={lua(v)}" for n, v in sorted(extra.items())])
    table("AP_ENTRANCES", [f"[{lua(n)}]={{{lua(info['E', n][0])},{lua(info['E', n][1])},{i}}}" for n, i in pick("E")])
    table("AP_ITEM_RULES", [f"[{lua(n)}]={i}" for n, i in pick("N")])
    table("AP_HELPERS", [f"[{lua(n)}]={i}" for n, i in pick("X")])
    table("AP_VILLAGERS", [f"[{lua(n)}]={{bachelor={lua(b)},available={lua(a)},birthday={lua(d)},island={lua(island[n])}}}"
                           for n, (b, a, d) in sorted(villagers.items())])
    table("AP_ALWAYS_REGIONS", [f"[{k}]={lua({r: True for r in v})}" for k, v in sorted(always_regions_by_setting.items())])
    lines.append(f"AP_PROGRESSION_MIN_TOTAL = {prog_total}")
    lines.append(f"AP_PROGRESSION_ITEMS = {lua(dict(prog_items))}")
    table("AP_PROGRESSION_VARIANTS", [lua(v) for v in prog_variants])
    lines.append(f"AP_WALNUT_ITEMS = {lua({n: a for n in item_table if (a := get_walnut_amount(n)) > 0})}")
    lines.append(f"AP_QI_GEM_ITEMS = {lua({n: a for n in item_table if (a := get_qi_gem_amount(n)) > 0})}")
    table("AP_BASE_OPTIONS", [f"[{lua(k)}]={lua(v)}" for k, v in sorted(options.items())])
    with open(args.output, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    print(f"{args.output}: apworld {StardewValleyWorld.world_version.as_simple_string()}, {len(variants) + 1} worlds, "
          f"{len(nodes.lines)} nodes, {len(pick('L'))} locations (+{len(extra)} without rule), {len(pick('N'))} named rules")


if __name__ == "__main__":
    if os.environ.get("PYTHONHASHSEED") != "0":
        # set order would otherwise make every export differ a little
        sys.exit(subprocess.call([sys.executable] + sys.argv, env={**os.environ, "PYTHONHASHSEED": "0"}))
    main()
