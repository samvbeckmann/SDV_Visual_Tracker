# Logic export

`scripts/ap/logic_data.lua` is generated from the Archipelago Stardew Valley apworld. Don't edit it by hand.

You need an Archipelago source checkout and a Python environment that can run it
(`pip install -r requirements.txt` in the checkout, plus `worlds/stardew_valley/requirements.txt`).

    python _build/export_ap_logic.py <Archipelago checkout>
    python _build/check_export.py <Archipelago checkout> --worlds 48
    python _build/simulate_tracker.py <Archipelago checkout> --worlds 24

To try the pack, `python _build/build_pack.py` zips it into `PopTracker/packs` in your home folder, where both
PopTracker and Brigantine find it. Reload the pack afterwards.

`export_ap_logic.py` builds one world per option value, and merges their rules into one table that switches on
the player's options. If the apworld gains options that change logic, add them to `CHOICES`, `SETS` or
`axis_variants()`. Options the same piece of logic reads together need a combined axis there.

`check_export.py` builds worlds with random options and partial inventories, and compares each location with
the apworld's own answer. It checks the data with a Python version of the rule evaluator: it does not run
`logic_engine.lua`, and takes bundle, raccoon and trash bear results from the apworld.
`--compare OTHER.lua` runs a second data file through the same checks.

`simulate_tracker.py` runs the pack's real Lua and location files in a stand-in PopTracker (`poptracker_sim.lua`),
with bundles, raccoons and entrance swaps from generated slot data. It needs Lua 5.4. `--pack DIR` tests another
copy of the pack. It covers rules and visibility, not layouts, maps or clicking.

Known remaining differences: the hats that need a number of different fish or similar ("Wear Sou'wester").
The apworld's `Count` rule sometimes says no although enough of its parts are true.

Mods are not exported.
