-- Minimal stand-in for PopTracker, started by simulate_tracker.py:
--   lua poptracker_sim.lua <pack dir> <pack.lua> <case.lua>
-- Loads the pack's real scripts, replays an Archipelago connection and prints one line per
-- location: L <state> <mode> <location id> <engine result> <section result> <visible>
local root, pack_file, case_file = arg[1], arg[2], arg[3]
local PACK, CASE = dofile(pack_file), dofile(case_file)
local real_print = print
print = function() end
PopVersion = "0.31.0"

local objects, providers = {}, {}
local by_path, locations = {}, {}

local function split(s, sep)
    local out = {}
    for part in (s .. sep):gmatch("(.-)" .. sep) do out[#out + 1] = part:match("^%s*(.-)%s*$") end
    return out
end

local function provided(o, code)
    if o.Type == "consumable" then return o.codes[code] and o.AcquiredCount or 0 end
    if o.Type == "toggle" then return (o.Active and o.codes[code]) and 1 or 0 end
    if not (o.Active or not o.allow_disabled) then return 0 end
    local n = 0
    for i, stage in ipairs(o.stages) do
        if stage.codes[code] and (i == o.CurrentStage + 1 or (stage.inherit and i <= o.CurrentStage)) then n = 1 end
    end
    return n
end

local function codeset(s)
    local set = {}
    for _, c in ipairs(split(s or "", ",")) do if c ~= "" then set[c] = true end end
    return set
end

local function add_provider(code, o)
    providers[code] = providers[code] or {}
    table.insert(providers[code], o)
    objects[code] = objects[code] or o
end

Tracker, ScriptHost, Archipelago, AutoTracker = {}, {}, {}, {}

function Tracker:AddItems(file)
    for _, item in ipairs(assert(PACK[file], "missing or unreadable " .. file)) do
        local o = {Type = item.type, Name = item.name, Active = false, CurrentStage = item.initial_stage_idx or 0,
                   AcquiredCount = item.initial_quantity or 0, Increment = item.increment or 1,
                   allow_disabled = item.allow_disabled ~= false, codes = codeset(item.codes), stages = {}}
        if o.Type == "toggle" and item.initial_active_state then o.Active = true end
        for i, stage in ipairs(item.stages or {}) do
            o.stages[i] = {codes = codeset(stage.codes), inherit = stage.inherit_codes ~= false}
        end
        local seen = {}
        for c in pairs(o.codes) do seen[c] = true end
        for _, stage in ipairs(o.stages) do for c in pairs(stage.codes) do seen[c] = true end end
        for c in pairs(seen) do add_provider(c, o) end
    end
end

local function add_location(node, parent, prefix)
    local loc = {parent = parent, path = prefix .. node.name, access = node.access_rules, visible = node.visibility_rules}
    locations[#locations + 1] = loc
    for _, s in ipairs(node.sections or {}) do
        local section = {loc = loc, access = s.access_rules, visible = s.visibility_rules,
                         ChestCount = s.item_count or 1, AvailableChestCount = s.item_count or 1}
        local path = loc.path .. "/" .. (s.name or "")
        by_path[path] = by_path[path] or section
    end
    for _, child in ipairs(node.children or {}) do add_location(child, loc, loc.path .. "/") end
end

function Tracker:AddLocations(file)
    for _, node in ipairs(assert(PACK[file], "missing or unreadable " .. file)) do add_location(node, nil, "") end
end
function Tracker:AddLayouts() end
function Tracker:AddMaps() end

local path_cache = {}
local function find_section(path)
    if by_path[path] then return by_path[path] end
    if path_cache[path] == nil then
        path_cache[path] = false
        local tail, best = "/" .. path
        for full in pairs(by_path) do
            if full:sub(-#tail) == tail and (not best or full < best) then best = full end
        end
        if best then path_cache[path] = by_path[best] end
    end
    return path_cache[path] or nil
end

function Tracker:FindObjectForCode(code)
    if code:sub(1, 1) == "@" then return find_section(code:sub(2)) end
    return objects[code]
end

function Tracker:ProviderCountForCode(code)
    local n = 0
    for _, o in ipairs(providers[code] or {}) do n = n + provided(o, code) end
    return n
end

function ScriptHost:LoadScript(file) assert(loadfile(root .. "/" .. file))() return true end
function ScriptHost:AddWatchForCode() end
function AutoTracker:GetConnectionState() return 0 end

local clear, item
Archipelago.PlayerNumber, Archipelago.CheckedLocations, Archipelago.MissingLocations = 1, {}, CASE.locations
function Archipelago:AddClearHandler(_, f) clear = f end
function Archipelago:AddItemHandler(_, f) item = f end
function Archipelago:AddLocationHandler() end

ScriptHost:LoadScript("scripts/init.lua")

-- access rules ------------------------------------------------------------
local function code_ok(code)
    if code == "" then return true end
    if code:find("^[%[{@^]") then error("rule syntax not simulated: " .. code) end
    if code:sub(1, 1) == "$" then
        local parts = split(code:sub(2), "|")
        local f = assert(_G[parts[1]], "undefined function in rule: " .. code)
        local r = f(table.unpack(parts, 2))
        return r == true or (type(r) == "number" and r > 0)
    end
    local name, amount = code:match("^(.-):(%d+)$")
    return Tracker:ProviderCountForCode(name or code) >= (tonumber(amount) or 1)
end

local function rules_ok(rules)
    if not rules or #rules == 0 then return true end
    for _, rule in ipairs(rules) do
        local ok = true
        for _, code in ipairs(type(rule) == "table" and rule or split(rule, ",")) do
            if not code_ok(code) then ok = false break end
        end
        if ok then return true end
    end
    return false
end

local function section_ok(section, kind)
    if not rules_ok(section[kind]) then return false end
    local loc = section.loc
    while loc do
        if not rules_ok(loc[kind]) then return false end
        loc = loc.parent
    end
    return true
end

-- the engine estimates AP's progression items; mode "exact" replaces them by the real ones
local function set_upvalue(f, name, value)
    for i = 1, 255 do
        local n = debug.getupvalue(f, i)
        if not n then break end
        if n == name then debug.setupvalue(f, i, value) return end
    end
    error("logic_engine.lua no longer has the local " .. name)
end

local function flag(b) return b and 1 or 0 end

for state, items in ipairs(CASE.states) do
    for _, mode in ipairs({"estimate", "exact"}) do
        clear(CASE.slot_data)
        if mode == "exact" then
            set_upvalue(ap_debug_state, "total_progression", CASE.total)
            set_upvalue(ap_debug_is_progression, "PROGRESSION", CASE.progression)
        end
        for i, it in ipairs(items) do
            if mode == "estimate" or it[3] then item(i - 1, it[1], it[2], 1) end
        end
        local out = {}
        for _, id in ipairs(CASE.locations) do
            local paths, any, visible = LOCATION_MAPPING[id] or {}, "-", "-"
            for _, path in ipairs(paths) do
                if path:sub(1, 1) == "@" then
                    local section = find_section(path:sub(2))
                    if section then
                        local ok = flag(section_ok(section, "access"))
                        -- several ids can share a section ($ap_any): only compare one-to-one sections
                        local shared = false
                        for _, r in ipairs(section.access or {}) do shared = shared or r:find("$ap_any", 1, true) ~= nil end
                        if not shared then any = (any == "-" or any == ok) and ok or 2 end
                        visible = math.max(visible == "-" and 0 or visible, flag(section_ok(section, "visible")))
                    end
                end
            end
            out[#out + 1] = string.format("L %d %s %d %d %s %s", state, mode, id, flag(ap_location_ok(id)), any, visible)
        end
        real_print(table.concat(out, "\n"))
        real_print(string.format("P %d %s %d %d %d", state, mode, ap_debug_state()))
    end
end
