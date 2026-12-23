"""Shared helper: build Stardew Valley worlds from an Archipelago source checkout."""
import copy
import os
import random
import sys
import warnings
from argparse import Namespace


def setup(ap_path):
    ap_path = os.path.abspath(ap_path)
    if not os.path.isdir(os.path.join(ap_path, "worlds", "stardew_valley")):
        sys.exit(f"{ap_path} is not an Archipelago checkout containing worlds/stardew_valley")
    warnings.filterwarnings("ignore")
    sys.path.insert(0, ap_path)
    import ModuleUpdate
    ModuleUpdate.update_ran = True  # never let AP pip-install things on import
    import logging
    logging.disable(logging.WARNING)
    import worlds.stardew_valley  # noqa: F401


def build(options, seed=1, connect=False):
    """Create one solo world. Unlisted options use the apworld's default value."""
    from BaseClasses import CollectionState, MultiWorld
    from worlds.AutoWorld import call_all
    from worlds.stardew_valley import StardewValleyWorld as World
    random.seed(seed)
    mw = MultiWorld(1)
    mw.game[1] = World.game
    mw.player_name = {1: "Exporter"}
    mw.set_seed(seed)
    mw.set_options(Namespace(**{
        name: {1: cls.from_any(copy.copy(options.get(name, cls.default)))}
        for name, cls in World.options_dataclass.type_hints.items()}))
    mw.state = CollectionState(mw)
    steps = ["generate_early", "create_regions", "create_items", "set_rules"]
    if connect:
        steps += ["connect_entrances", "generate_basic", "pre_fill"]
    for step in steps:
        call_all(mw, step)
    return mw.worlds[1]
