"""Draw the checklist maps (Craftsanity, Friendsanity, ...) in the game's own style.

    python _build/draw_maps.py <Stardew Valley folder> [-o FOLDER] [MAP ...]

Needs Pillow. Font, parchment and sprites are read from the installed game (1.6). The names come from locations/.
It lays each map out itself: it writes the image and moves the map's pins in locations/ to match. A new location
only needs a rough x and y, which decide its place in the order.

The layout below is in units of SCALE pixels. At 2, the game's small font has the size it has in the game.
"""
import argparse
import glob
import os
import re
import struct
from functools import lru_cache

from PIL import Image, ImageChops

import xnb
from simulate_tracker import read_json

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MAPS = ["Friendsanity", "Eatsanity", "Craftsanity", "Hatsanity", "Monstersanity", "Walnutsanity", "Walnut_Purchase",
        "Chefsanity", "Moviesanity", "Endgame", "Secretsanity", "Buildings", "Mine_Elevators",
        "Tool_Upgrades", "Story_Checks", "Cooksanity", "Booksanity", "Fishes",
        "Crops and Foraged Items", "Museum_Donations"]
INK, FADED, CREAM = (86, 22, 12), (150, 90, 50), (255, 236, 190)
ICON = 24
SCALE = 2
CONTENT = ""


# game data ---------------------------------------------------------------
@lru_cache(None)
def sheet(name):
    if name.startswith("images/"):
        return Image.open(os.path.join(ROOT, name)).convert("RGBA")
    return xnb.texture(os.path.join(CONTENT, name.replace("\\", "/") + ".xnb"))


def text_at(b, p):
    if b[p] == 0:
        return None, p + 1
    n, q = xnb._varint(b, p + 1)
    return b[q:q + n].decode(), q + n


ITEM_TYPES = {}  # by lower case name or id: "Arch" for artifacts


@lru_cache(None)
def data(name):
    """Data/Objects or Data/BigCraftables as {lower case name: (texture, sprite index)}"""
    b = xnb.load(os.path.join(CONTENT, "Data", name + ".xnb"))[1]
    out, seen, p, total = {}, 0, 4, struct.unpack("<I", b[:4])[0]
    while p < len(b) and seen < total:
        try:  # entries are found by their start; the many fields after the sprite are skipped
            if b[p] != 2:
                raise ValueError
            key, q = text_at(b, p)
            if b[q] != 3 or not re.fullmatch(r"[\w .'-]{1,60}", key):
                raise ValueError
            label, q = text_at(b, q + 1)
            display, q = text_at(b, q)
            if not label or not display or display[0] != "[":
                raise ValueError
            _, q = text_at(b, q)
            if name == "Objects":
                kind, q = text_at(b, q)
                ITEM_TYPES.setdefault(label.lower(), kind)
                ITEM_TYPES.setdefault(key.lower(), kind)
                q += 8
            else:
                q += 11
            tex, q = text_at(b, q)
            sprite = tex, struct.unpack("<i", b[q:q + 4])[0]
            out.setdefault(label.lower(), sprite)
            out.setdefault(key.lower(), sprite)
            seen, p = seen + 1, q + 4
        except (ValueError, UnicodeDecodeError, IndexError, struct.error):
            p += 1
    return out


@lru_cache(None)
def strings(name):
    """A plain string table, split at the slashes, by lower case name"""
    b = xnb.load(os.path.join(CONTENT, "Data", name + ".xnb"))[1]
    out, p = {}, 4
    for _ in range(struct.unpack("<I", b[:4])[0]):
        key, p = text_at(b, p)
        value, p = text_at(b, p)
        fields = value.split("/")
        out.setdefault(fields[0].lower(), (key, fields))
    return out


def tile(name, index, w, h):
    im = sheet(name)
    per_row = im.width // w
    x, y = index % per_row * w, index // per_row * h
    return im.crop((x, y, x + w, y + h))


# icons -------------------------------------------------------------------
def item(name):
    name = name.lower()
    if name in data("Objects"):
        tex, i = data("Objects")[name]
        return tile(tex or "Maps/springobjects", i, 16, 16)
    if name in data("BigCraftables"):
        tex, i = data("BigCraftables")[name]
        return tile(tex or "TileSheets/Craftables", i, 16, 32)


def furniture(name):
    key, f = strings("Furniture")[name.lower()]
    index = int(f[8]) if len(f) > 8 and f[8] else int(key)
    size = f[2].split(" ") if " " in f[2] else (1, 2)
    im = sheet(f[9] if len(f) > 9 and f[9] else "TileSheets/furniture")
    x, y = index % (im.width // 16) * 16, index // (im.width // 16) * 16
    return im.crop((x, y, x + int(size[0]) * 16, y + int(size[1]) * 16))


def hat(name):
    if name not in strings("hats"):
        return None
    key, f = strings("hats")[name]
    index = int(f[6]) if len(f) > 6 and f[6] else int(key)
    im = sheet(f[7] if len(f) > 7 and f[7] else "Characters/Farmer/hats")
    return hat_at(im, index)


def hat_at(im, index):
    x, y = index * 20 % im.width, index * 20 // im.width * 80
    return im.crop((x, y, x + 20, y + 20))


def head(name):
    im = sheet("Characters/" + {"Leo": "ParrotBoy"}.get(name, name)).crop((0, 0, 16, 32))
    top = im.getbbox()[1]
    return im.crop((0, top, 16, top + 16))


MONSTERS = {"Slimes": "Green Slime", "Void Spirits": "Shadow Brute", "Bats": "Bat", "Skeletons": "Skeleton",
            "Cave Insects": "Bug", "Duggies": "Duggy", "Dust Sprites": "Dust Spirit", "Dust Sprite": "Dust Spirit",
            "Rock Crabs": "Rock Crab", "Mummies": "Mummy", "Serpents": "Serpent", "Magma Sprites": "Magma Sprite"}
TINTS = {"Green Slime": (90, 220, 40), "Frost Jelly": (60, 160, 230), "Sludge": (220, 40, 40)}

FRAMES = {"Duggy": (0, 24), "Magma Duggy": (0, 24), "Royal Serpent": (64, 0)}  # where the first frame shows little


def monster(name):
    name = MONSTERS.get(name, name)
    size = (32, 32) if name in ("Serpent", "Royal Serpent", "Pepper Rex", "Shadow Sniper") else \
        (16, 32) if name in ("Skeleton", "Skeleton Mage", "Mummy", "Shadow Brute") else (16, 24)
    x, y = FRAMES.get(name, (0, 0))
    if name in ("Bug", "Magma Sprite", "Magma Sparker"):
        size = 16, 16
    im = sheet("Characters/Monsters/" + ("Green Slime" if name in TINTS else name)).crop((x, y, x + size[0], y + size[1]))
    return ImageChops.multiply(im, Image.new("RGBA", im.size, TINTS[name] + (255,))) if name in TINTS else im


SNACKS = ["Cotton Candy", "Jasmine Tea", "Joja Cola", "Sour Slimes", "Personal Pizza", "Nachos", "Salmon Burger",
          "Ice Cream Sandwich", "Popcorn", "Fries", "Chocolate Popcorn", "Black Licorice", "Star Cookie", "Jawbreaker",
          "Salted Peanuts", "Hummus Snack Pack", "Kale Smoothie", "Apple Slices", "Panzanella Salad", "Truffle Popcorn",
          "Cappuccino Mousse Cake", "JojaCorn", "Stardrop Sorbet", "Rock Candy"]
MOVIES = ["Brave Little", "Mysterium", "Prairie King", "Wumbus", "Zuzu City", "Coldstar", "Natural Wonders", "Howls"]
PARTS = {"Fish Pond": (0, 0, 80, 80), "Junimo Hut": (0, 0, 48, 64), "Mill": (0, 0, 64, 128), "Pet Bowl": (44, 0, 64, 16),
         "Barn": (0, 0, 112, 112), "Big Barn": (0, 0, 112, 112), "Deluxe Barn": (0, 0, 112, 112),
         "Coop": (0, 0, 96, 112), "Big Coop": (0, 0, 96, 112), "Deluxe Coop": (0, 0, 96, 112)}
WALNUTS = [("Golden Coconut", "Golden Coconut"), ("Banana", "Banana"), ("Melon", "Melon"), ("Wheat", "Wheat"),
           ("Garlic", "Garlic"), ("Purple Starfish", "Sea Urchin"), ("Purple Flowers", "Crocus"),
           ("Journal Scrap", "Journal Scrap"), ("Harvesting", "Taro Root"), ("Mussel", "Mussel"),
           ("Volcano Rocks", "Cinder Shard"), ("Crystals", "Prismatic Shard"), ("Snake Collection", "Snake Skull"),
           ("Large Animal", "Fossilized Skull"), ("Mummified Frog", "Mummified Frog"),
           ("Mummified Bat", "Mummified Bat")]
ITEM_NAMES = {"iridium snake milk": "Iridium Milk", "large goat milk": "L. Goat Milk", "smoked fish": "SmokedFish",
              "dried mushrooms": "DriedMushrooms", "dried fruit": "DriedFruit",
              "pina colada": "Piña Colada",
              "cookies": "Cookie", "transmute (fe)": "Iron Bar", "transmute (au)": "Gold Bar"}
BOOKS = {"Horse: The Book": "Book_Horse", "Ol' Slitherlegs": "Book_Grass", "Raccoon Journal": "Book_WildSeeds",
         "Treasure Appraisal Guide": "Book_Artifact", "Price Catalogue": "Book_PriceCatalogue",
         "Animal Catalogue": "Book_AnimalCatalogue"}
# what the Fishsanity table says, as on https://stardewvalleywiki.com/Fish; the first line of a section holds its title and the headings that differ
FISH = """
Ocean | Season | Time
Albacore | Fall, Winter | Any | 6am - 11am, 6pm - 2am | 60
Anchovy | Spring, Fall | Any | Any | 30
Eel | Spring, Fall | Rainy | 4pm - 2am | 70
Flounder | Spring, Summer | Any | 6am - 8pm | 50
Halibut | Spring, Summer, Winter | Any | 6am - 11am, 7pm - 2am | 50
Herring | Spring, Winter | Any | Any | 25
Octopus | Summer, (Night Market) | Any | 6am - 1pm | 95
Pufferfish | Summer | Sunny | 12pm - 4pm | 80
Red Mullet | Summer, Winter | Any | 6am - 7pm | 55
Red Snapper | Summer, Fall, Winter (Totem) | Rainy | 6am - 7pm | 40
Sardine | Spring, Fall, Winter | Any | 6am - 7pm | 30
Sea Cucumber | Fall, Winter | Any | 6am - 7pm | 40
Squid | Winter | Any | 6pm - 2am | 75
Super Cucumber | Summer, Fall, (Night Market) | Any | 6pm - 2am | 80
Tilapia | Summer, Fall | Any | 6am - 2pm | 50
Tuna | Summer, Winter | Any | 6am - 7pm | 70

The Desert | Location | Time
Sandfish | Desert Pond | Any | 6am - 8pm | 65
Scorpion Carp | Desert Pond, (Fishing Lv. 4) | Any | 6am - 8pm | 90
====
River | Season | Time
Bream | Any | Any | 6pm - 2am | 35
Catfish | Spring, Fall, Winter (Totem) | Rainy | 6am - 12am | 75
Dorado | Summer | Any | 6am - 7pm | 78
Goby | Any | Any | Any | 55
Pike | Summer, Winter | Any | Any | 60
Salmon | Fall | Any | 6am - 7pm | 50
Shad | Spring, Summer, Fall | Rainy | 9am - 2am | 45
Smallmouth Bass | Spring, Fall | Any | Any | 28
Sunfish | Spring, Summer | Sunny, Windy | 6am - 7pm | 30
Tiger Trout | Fall, Winter | Any | 6am - 7pm | 60

Mountain / River | Season | Time
Chub | Any | Any | Any | 35
Lingcod | Winter | Any | Any | 85
Perch | Winter | Any | Any | 35
Rainbow Trout | Summer | Sunny | 6am - 7pm | 45
Walleye | Fall, Winter (Totem) | Rainy | 12pm - 2am | 45

Special Locations | Location | Time
Slimejack | Mutant, Bug Lair | Any | Any | 55
Void Salmon | Witch's, Swamp | Any | Any | 80
Woodskip | Secret, Woods | Any | Any | 50
====
Mountain | Season | Time
Bullhead | Any | Any | Any | 46
Carp | Any | Any | Any | 15
Largemouth Bass | Any | Any | 6am - 7pm | 50
Midnight Carp | Fall, Winter | Any | 10pm - 2am | 55
Sturgeon | Summer, Winter | Any | 6am - 7pm | 78

The Mines | Location | Time
Ghostfish | 20th &, 60th floor | Any | Any | 50
Stonefish | 20th floor | Any | Any | 65
Ice Pip | 60th floor | Any | Any | 85
Lava Eel | 100th floor | Any | Any | 90

Ginger Island | Location | Time
Blue Discus | North, West, (Freshwater) | Any | Any | 60
Lionfish | South(east), West, (Saltwater) | Any | Any | 50
Stingray | Pirate, Cove | Any | Any | 80

Legendaries | Season | Req. Level
Angler | Fall | Any | 3 | 85
Crimsonfish | Summer | Any | 5 | 95
Glacierfish | Winter | Any | 6 | 100
Legend | Spring | Rainy | 10 | 110
Mutant Carp | Any | Any | - | 80
====
Night Market | Season | Time
Blobfish | Winter | Any | Any | 75
Midnight Squid | Winter | Any | Any | 55
Spook Fish | Winter | Any | Any | 60

Crab Pot | Location | Time
Crayfish | Freshwater | Any | Any | -
Periwinkle | Freshwater | Any | Any | -
Snail | Freshwater | Any | Any | -
Clam | Saltwater | Any | Any | -
Cockle | Saltwater | Any | Any | -
Crab | Saltwater | Any | Any | -
Lobster | Saltwater | Any | Any | -
Mussel | Saltwater | Any | Any | -
Oyster | Saltwater | Any | Any | -
Shrimp | Saltwater | Any | Any | -

Qi-Legendaries | Season | Req. Level
Ms. Angler | Any | Any | 3 | 85
Son of Crimsonfish | Any | Any | 5 | 95
Glacierfish Jr. | Any | Any | 6 | 100
Legend II | Any | Any | 10 | 110
Radioactive Carp | Any | Any | - | 80
"""
# bands of (season, how many blocks wide, names)
CROPS = [
    [("Spring", 2, "Green Bean, Cauliflower, Coffee Bean, Garlic, Blue Jazz, Kale, Parsnip, Potato, Rhubarb, Unmilled Rice, "
                   "Strawberry, Tulip, Apricot, Cherry, Carrot, Daffodil, Dandelion, Leek, Morel, Salmonberry, Spring Onion, "
                   "Wild Horseradish"),
     ("Summer", 2, "Blueberry, Corn, Hops, Melon, Hot Pepper, Poppy, Radish, Red Cabbage, Summer Spangle, Starfruit, Tomato, "
                   "Wheat, Orange, Peach, Summer Squash, Fiddlehead Fern, Spice Berry, Sweet Pea"),
     ("Fall", 2, "Amaranth, Artichoke, Beet, Bok Choy, Cranberries, Eggplant, Fairy Rose, Grape, Pumpkin, Sweet Gem Berry, "
                 "Sunflower, Yam, Apple, Pomegranate, Broccoli, Blackberry, Chanterelle, Common Mushroom, Hazelnut, "
                 "Purple Mushroom, Red Mushroom, Wild Plum")],
    [("Winter", 2, "Powdermelon, Crocus, Crystal Fruit, Holly, Snow Yam, Winter Root"),
     ("Any Season", 1, "Ancient Fruit, Cactus Fruit, Cave Carrot, Coconut, Tea Leaves"),
     ("Beach", 1, "Coral, Nautilus Shell, Rainbow Shell, Sea Urchin"),
     ("Ginger Island", 2, "Pineapple, Qi Fruit, Taro Root, Banana, Mango, Ginger, Magma Cap")]]
MUSEUM = {"Strange Doll Green": "126", "Strange Doll": "127"}
PLACES = {  # everything whose name is not that of an item
    "Kitchen Blueprint": "images/Mini-Fridge.png", "Kids Room Blueprint": "images/Crib.png",
    "Cellar Blueprint": "images/Cask.png", "Leo's Parrot": "images/Parrot_Express.png",
    "Island West Turtle": "images/turtlew.png", "Island Farmhouse": "images/ifarm.png",
    "Island Mailbox": "images/imail.png", "Farm Obelisk": "images/Farm_Obelisk.png",
    "Dig Site Bridge": "images/digsite.png", "Island Trader": "images/Island_Trader.png",
    "Volcano Bridge": "images/vbridge.png", "Volcano Exit Shortcut": "images/vexit.png",
    "Island Resort": "images/resort.png", "Parrot Express": "images/Parrot_Express.png",
    "Purchase Return Scepter": "images/Return_Scepter.png", "Purchase Horse Flute": "images/Horse_Flute.png",
    "Purchase Key To The Town": "images/Key_To_The_Town.png", "Krobus Stardrop": "images/Stardrop.png",
    "Purchase Training Rod": "images/Training_Rod.png", "Bamboo Pole Cutscene": "images/Bamboo_Pole.png",
    "Purchase Fiberglass Rod": "images/Fiberglass_Rod.png", "Purchase Iridium Rod": "images/Iridium_Rod.png",
    "The Mines Entrance Cutscene": "images/Pickaxe.png", "Watch A Movie": "images/Theater.png"}


def find_icon(map_name, section, name):
    if name in PLACES:
        return sheet(PLACES[name])
    if map_name == "Booksanity":
        return item(BOOKS.get(name, name))
    if map_name == "Museum":
        return item(MUSEUM.get(name, name))
    if map_name == "Milestones":
        sets = {"Dwarf Scrolls": "Dwarf Scroll I", "Skeleton Front": "Prehistoric Skull", "Skeleton Middle": "Prehistoric Rib",
                "Skeleton Back": "Skeletal Tail"}
        return item(sets[name]) if name in sets else None
    if map_name == "Friendsanity" and "Baby" in name:
        return sheet("Characters/Baby").crop((0, 0, 22, 16))
    if map_name == "Friendsanity":
        if name == "Friend":
            return sheet("LooseSprites/Cursors").crop((211, 428, 218, 434))
        if name in ("Suitor", "Spouse"):
            return item("Bouquet" if name == "Suitor" else "Mermaid's Pendant")
        return sheet("Animals/cat").crop((0, 0, 32, 32)) if name == "Pet" else head(name)
    if map_name == "Hatsanity":
        m = re.fullmatch(r"(Copper|Steel|Gold|Iridium) Pan", name)
        if m:
            return sheet(f"images/{m[1]}_Pan.png")
        if name.startswith("Party Hat"):
            return hat_at(sheet("Characters/Farmer/hats"), {"Red": 57, "Blue": 58, "Green": 59}[name[11:-1]])
        return hat(name.lower())
    if map_name == "Monstersanity":
        return monster(re.sub(r"^\d+ ", "", name))
    if map_name == "Mine_Elevators":
        return sheet("images/Elevator/%s.png" % name.split()[1])
    if map_name == "Tool_Upgrades":
        metal, tool = name.replace(" Upgrade", "").replace(" Cutscene", "").split(" ", 1)
        metal = {"Iron": "Steel"}.get(metal, metal)
        tool = tool.replace(" ", "_")
        return sheet(f"images/Trash_Can_{metal}.png" if tool == "Trash_Can" else f"images/{metal}_{tool}.png")
    if map_name == "Story_Checks":
        if "Treasure" in name:
            return sheet("images/ChestClosed.png")
        return head("Demetrius") if "Demetrius" in name else sheet("Characters/Junimo").crop((0, 0, 16, 16))
    if map_name == "Walnutsanity":
        for word, thing in WALNUTS:
            if word in name and "Bush" not in name:
                return item(thing)
        if "Tiger Slime" in name or "Volcano Monsters" in name:
            return monster("Tiger Slime" if "Tiger" in name else "Magma Sprite")
        if "Chest" in name or "Crates" in name:
            return sheet("images/ChestClosed.png")
        return item("Artifact Spot") if section == "Dig Spots" else item("Golden Walnut")
    if map_name == "Secretsanity":
        return item("Secret Note") if section == "Secret Notes" else None
    if map_name == "Moviesanity":
        if name[6:] in SNACKS:
            return tile("LooseSprites/Concessions", SNACKS.index(name[6:]), 16, 16)
        row = next(i for i, m in enumerate(MOVIES) if m in name)
        return sheet("LooseSprites/Movies").crop((0, row * 128, 13, row * 128 + 19))
    if name.endswith(" Blueprint"):
        name = name[:-10]
        if "Shortcut" in name:
            return item("Wood Path")
        im = sheet("images/House.png" if name == "Pam House" else "Buildings/" + name)
        return im.crop(PARTS.get(name, (0, 0) + im.size))
    if name.endswith(" Portrait"):
        who = name.split()[1]
        return item("Mermaid's Pendant") if who == "Spouse" else head(who)
    if name.endswith("Catalogue") or name.endswith("Double Bed"):
        name = re.sub("^(Purchase|Find) ", "", name)
        m = re.fullmatch("(Joja|Wizard|Junimo|Retro|Trash)( Furniture)? Catalogue", name)
        return furniture(m[1] + "Catalogue" if m else name)
    name = re.sub(r"^(Craft|Purchase) | Recipe$", "", name).lower()
    if name.endswith("egg (brown)"):  # shares its name with the white one
        return tile("Maps/springobjects", 182 if "large" in name else 180, 16, 16)
    return item(ITEM_NAMES.get(name, name))


def icon(map_name, section, name, missing):
    try:
        im = find_icon(map_name, section, name)
    except (OSError, KeyError, StopIteration, ValueError):
        im = None
    if im is None or not im.getbbox():
        if map_name not in ("Milestones", "Secretsanity"):  # those do without
            missing.append(name)
        return None
    return fit(im)


def fit(im, room=ICON):
    im = im.crop(im.getbbox())
    k = min(room * SCALE / im.width, room * SCALE / im.height, 1.5 * SCALE)
    size = max(1, round(im.width * k)), max(1, round(im.height * k))
    if k > 1:  # enlarge the pixels first, so that they stay sharp
        im = im.resize((im.width * 6, im.height * 6), Image.NEAREST)
    return im.convert("RGBa").resize(size, Image.BOX).convert("RGBA")


# text --------------------------------------------------------------------
@lru_cache(None)
def small_font():
    return xnb.font(os.path.join(CONTENT, "Fonts", "SmallFont.xnb"))


def layout(text):
    """[(character, x)] and the width, in pixels"""
    font, out, x = small_font(), [], 0
    for c in text:
        left, middle, right = font["glyphs"][c][2]
        x += left + font["spacing"] if out else max(left, 0)
        out.append((c, round(x)))
        x += middle + right
    return out, x


def width(text):
    return layout(text)[1] / SCALE


def tinted(shape, color):
    out = Image.new("RGBA", shape.size, color + (0,))
    out.putalpha(shape.getchannel("A"))
    return out


def write(im, x, y, text, color=INK, size=1.0, centred=False):
    """One line in the font of the game's menus and tooltips, its capitals centred on y"""
    font = small_font()
    placed, w = layout(text)
    box, crop, _ = font["glyphs"]["H"]
    line = Image.new("RGBA", (int(w) + 6, font["line"] + 14), color + (0,))
    for c, dx in placed:
        (bx, by, bw, bh), (cx, cy, _, _), _ = font["glyphs"][c]
        if bw and bh:
            line.alpha_composite(tinted(font["image"].crop((bx, by, bx + bw, by + bh)), color), (max(0, dx + cx), cy + 4))
    middle = crop[1] + 4 + box[3] / 2
    if size != 1:
        line = line.convert("RGBa").resize((round(line.width * size), round(line.height * size)), Image.LANCZOS).convert("RGBA")
        # thin strokes fade when they shrink
        line.putalpha(line.getchannel("A").point(lambda a: min(255, round(a * 1.35))))
    left = x * SCALE - (w * size / 2 if centred else 0)
    im.alpha_composite(line, (round(left), round(y * SCALE - middle * size)))


def split(text, room):
    lines = [""]
    for word in re.split(r" (?!\d$)", text):  # "pt. 1" stays together
        if lines[-1] and width(lines[-1] + " " + word) > room:
            lines.append("")
        lines[-1] = (lines[-1] + " " + word).strip()
    return lines


def write_in(im, x, y, text, room, centred=False, most=2):
    """Fits a text into its cell: whole if it can be, else a little smaller, else smaller and on more lines"""
    if isinstance(text, str) and width(text) * 0.85 <= room:
        return write(im, x, y, text, size=min(1, room / width(text)), centred=centred)
    lines, size = text, 0.75
    if isinstance(text, str):
        lines = split(text, room / size)
        if len(lines) > most:
            size = 0.68
            lines = split(text, room / size)
    size = min([size] + [room / width(line) for line in lines])
    if len(lines) > most and isinstance(text, str) or size < 0.6:
        raise SystemExit(f"{text} does not fit")
    for i, line in enumerate(lines):
        write(im, x, y + (i - (len(lines) - 1) / 2) * 14 * size, line, size=size, centred=centred)


def write_sign(im, x, y, text, color):
    """The font of the dialogue boxes"""
    x *= SCALE
    for c in text:
        i = ord(c) - 32
        g = sheet("LooseSprites/font_colored").crop((i % 16 * 8, i // 16 * 16, i % 16 * 8 + 8, i // 16 * 16 + 16))
        box = g.getbbox()
        if box:
            g = g.crop((box[0], 0, box[2], 16))
            g = g.resize((g.width * SCALE, g.height * SCALE), Image.NEAREST)
            im.alpha_composite(tinted(g, color), (x, y * SCALE))
        x += g.width if box else 4 * SCALE


# drawing -----------------------------------------------------------------
SIDE, TOP, BOTTOM = 34, 32, 36  # margins that clear the torn edge of the parchment
SIGN, UNDER, BETWEEN = 20, 8, 18  # height of a wooden sign, the space below it, the space between sections


def parchment(w, h):
    """The letter background, its torn edges kept and its middle repeated"""
    src = sheet("LooseSprites/letterBG").crop((0, 0, 320, 180))
    src = src.resize((640, 360), Image.NEAREST)
    edge, out = 40, Image.new("RGBA", (w, h))
    middle = src.crop((edge, edge, 640 - edge, 360 - edge))
    for i, y in enumerate(range(edge, h - edge, middle.height)):
        for j, x in enumerate(range(edge, w - edge, middle.width)):
            part = middle.transpose(Image.FLIP_LEFT_RIGHT) if j % 2 else middle
            part = part.transpose(Image.FLIP_TOP_BOTTOM) if i % 2 else part
            out.paste(part, (x, y))
    sides = [(src.crop((edge, 0, 640 - edge, edge)), 0), (src.crop((edge, 360 - edge, 640 - edge, 360)), h - edge)]
    for part, y in sides:
        for j, x in enumerate(range(edge, w - edge, part.width)):
            out.paste(part.transpose(Image.FLIP_LEFT_RIGHT) if j % 2 else part, (x, y))
    sides = [(src.crop((0, edge, edge, 360 - edge)), 0), (src.crop((640 - edge, edge, 640, 360 - edge)), w - edge)]
    for part, x in sides:
        for i, y in enumerate(range(edge, h - edge, part.height)):
            out.paste(part.transpose(Image.FLIP_TOP_BOTTOM) if i % 2 else part, (x, y))
    for x, sx in ((0, 0), (w - edge, 640 - edge)):
        for y, sy in ((0, 0), (h - edge, 360 - edge)):
            out.paste(src.crop((sx, sy, sx + edge, sy + edge)), (x, y))
    return out.resize((w * SCALE, h * SCALE), Image.NEAREST)


def shade(im, box, color, alpha):
    x0, y0, x1, y1 = (v * SCALE for v in box)
    im.alpha_composite(Image.new("RGBA", (x1 - x0, y1 - y0), color + (alpha,)), (x0, y0))


def stripe(im, x0, y, x1, h):
    shade(im, (x0, y, x1, y + h), (190, 110, 40), 28)


def stamp(im, x, y, pic):
    if pic:
        im.alpha_composite(pic, (round(x * SCALE) - pic.width // 2, round(y * SCALE) - pic.height // 2))


def plank(im, x0, y0, x1, text):
    """A wooden sign with a title"""
    y1 = y0 + SIGN
    wood = sheet("LooseSprites/Cursors").crop((527, 0, 627, 96))
    for x in range(x0, x1, 100):
        part = wood.crop((0, 1, min(100, x1 - x), 1 + y1 - y0))
        im.paste(part.resize((part.width * SCALE, part.height * SCALE), Image.NEAREST), (x * SCALE, y0 * SCALE))
    shade(im, (x0, y0, x1, y1), (90, 35, 5), 120)
    for line in ((x0, y0, x1, y0 + 2), (x0, y1 - 2, x1, y1), (x0, y0, x0 + 2, y1), (x1 - 2, y0, x1, y1)):
        shade(im, line, (70, 25, 5), 255)
    shade(im, (x0 + 2, y0 + 2, x1 - 2, y0 + 3), (230, 150, 70), 200)
    y = y0 + (y1 - y0 - 16) // 2
    write_sign(im, x0 + 9, y + 1, text, (50, 15, 0))
    write_sign(im, x0 + 8, y, text, CREAM)


def slot(im, x, y, pins):
    """The box a pin sits in; the pins are moved there"""
    shade(im, (x - 8, y - 8, x + 8, y + 8), (133, 54, 5), 255)
    shade(im, (x - 7, y - 7, x + 7, y + 7), (247, 186, 110), 255)
    shade(im, (x - 7, y - 7, x + 7, y - 6), (200, 120, 60), 255)
    for pin in pins:
        pin.new = x, y


class Pin:
    def __init__(self, x, y, path):
        self.x, self.y, self.path, self.new = x, y, path, None


def heads():
    pics = {"Shipped": sheet("images/Shipping_Bin.png"), "Recipe": item("Queen Of Sauce Cookbook"),
            "Cooked": item("Cookout Kit"), "Eaten": item("Salad"), "Read": item("Book Of Stars"),
            "Donate": head("Gunther"), "Caught": sheet("images/Fiberglass_Rod.png"),
            "Harvested": tile("TileSheets/weapons", 47, 16, 16)}
    return {what: fit(pic, 15) for what, pic in pics.items()}


def split_evenly(rows, n):
    size, rest = divmod(len(rows), n)
    out, i = [], 0
    for k in range(n):
        out.append(rows[i:i + size + (k < rest)])
        i += size + (k < rest)
    return out


def table(im, map_name, x, y, w, row, title, columns, rows, missing):
    """A sign and rows of an icon, a name and a slot per column; rows: [(name, {column: pins})]"""
    plank(im, x, y, x + w, title)
    at = {what: x + w - 16 - 25 * i for i, what in enumerate(reversed(columns))}
    pics = heads()
    for what, cx in at.items():
        stamp(im, cx, y + SIGN / 2, pics[what])
    y += SIGN + UNDER
    for i, (name, pins) in enumerate(rows):
        if i % 2:
            stripe(im, x, y, x + w, row)
        middle = y + row // 2
        stamp(im, x + 18, middle, icon(map_name, title, name, missing))
        write_in(im, x + 35, middle, name, min(at.values()) - 12 - (x + 35))
        for what, cx in at.items():
            if what in pins:
                slot(im, cx, middle, pins[what])
        y += row
    return y


def cells(im, map_name, x, y, w, row, title, across, entries, missing):
    """A sign and a grid of a slot, an icon and a name; entries: [(name shown, icon name, pins)]"""
    plank(im, x, y, x + w, title)
    y += SIGN + UNDER
    pics = [icon(map_name, title, name, missing) for _, name, _ in entries]
    indent, step = 50 if any(pics) else 24, w // across
    for i, ((text, _, pins), pic) in enumerate(zip(entries, pics)):
        cx, cy = x + i % across * step, y + i // across * row
        if i % across == 0 and i // across % 2:
            stripe(im, x, cy, x + w, row)
        slot(im, cx + 11, cy + row // 2, pins)
        stamp(im, cx + 35, cy + row // 2, pic)
        write_in(im, cx + indent, cy + row // 2, text, step - indent - 6)
    return y + -(-len(entries) // across) * row


def height(rows, row):
    return SIGN + UNDER + rows * row


# maps --------------------------------------------------------------------
def short_name(map_name, title, name):
    """Without the words that the sign above already says"""
    for where, words in (("Craft", "^Craft "), ("Recipe", " Recipe$"), ("Movies", "^Watch "), ("Movie Snacks", "^Share "),
                         ("Buildings", " Blueprint$")):
        if title == where:
            name = re.sub(words, "", name)
    return re.sub(" Recipe$", "", name) if map_name == "Chefsanity" else name


def draw_list(map_name, pins, missing):
    sections, places = {}, {}
    for p in pins:
        places.setdefault((p.x, p.y, p.path), []).append(p)
    for (x, y, path), group in sorted(places.items(), key=lambda e: (e[0][1], e[0][0])):
        title = path[1] if len(path) > 2 else map_name.replace("_", " ")
        sections.setdefault(title, []).append((path[-1], group))
    across, row = 4, 30
    w = 4 * 206
    rows = [-(-len(s) // across) for s in sections.values()]
    im = parchment(w + 2 * SIDE, TOP + sum(height(n, row) for n in rows) + BETWEEN * (len(rows) - 1) + BOTTOM)
    y = TOP
    for title, entries in sections.items():
        shown = [(short_name(map_name, title, name), name, group) for name, group in entries]
        y = cells(im, map_name, SIDE, y, w, row, title, across, shown, missing) + BETWEEN
    return im


def draw_friends(pins, missing):
    people, babies = {}, []
    for p in pins:
        if p.path[0] == "Babies":
            babies.append((p.path[-1], p.path[-1], [p]))
        else:
            people.setdefault(p.path[-2], {})[int(re.search(r"(\d+) <3", p.path[-1])[1])] = p
    anyone = [n for n in ("Friend", "Pet", "Suitor", "Spouse") if n in people]
    villagers = [n for n in sorted(people) if n not in anyone]
    row, step, names = 28, 21, 114
    w = names + 14 * step + 6
    x2 = SIDE + w + 20
    parts = split_evenly(villagers, 2)
    im = parchment(x2 + w + SIDE, TOP + height(len(parts[0]), row) + BETWEEN + height(len(anyone), row) + BOTTOM)
    heart = fit(sheet("LooseSprites/Cursors").crop((211, 428, 218, 434)), 13)

    def block(x, y, title, who):
        plank(im, x, y, x + w, title)
        stamp(im, x + names - 12, y + SIGN / 2, heart)
        for n in range(1, 15):
            write(im, x + names + 10 + (n - 1) * step, y + SIGN / 2, str(n), CREAM, 0.8, True)
        y += SIGN + UNDER
        for i, name in enumerate(who):
            if i % 2:
                stripe(im, x, y, x + w, row)
            stamp(im, x + 16, y + row // 2, icon("Friendsanity", None, name, missing))
            write_in(im, x + 33, y + row // 2, "Anyone" if name == "Friend" else name, names - 36)
            for n, p in people[name].items():
                slot(im, x + names + 10 + (n - 1) * step, y + row // 2, [p])
            y += row
        return y
    y = max(block(SIDE, TOP, "Villagers", parts[0]), block(x2, TOP, "Villagers", parts[1])) + BETWEEN
    block(SIDE, y, "Others", anyone)
    cells(im, "Friendsanity", x2, y, w, row, "Children", 2, babies, missing)
    return im


def draw_dishes(pins, missing):
    dishes = {}
    for p in pins:
        name = p.path[1][:-7] if len(p.path) == 2 else p.path[1]
        dishes.setdefault(name, {}).setdefault(p.path[-1] if len(p.path) > 2 else "Recipe", []).append(p)
    w, gap, row = 234, 12, 36
    blocks = split_evenly(sorted(dishes.items()), 7)
    im = parchment(2 * SIDE + 7 * w + 6 * gap, TOP + height(len(blocks[0]), row) + BOTTOM)
    for i, rows in enumerate(blocks):
        table(im, "Cooksanity", SIDE + i * (w + gap), TOP, w, row, "Dish", ["Recipe", "Cooked", "Shipped", "Eaten"], rows, missing)
    return im


def draw_books(pins, missing):
    """Two lists, and the library with the lost books, which stays as it is"""
    path = os.path.join(ROOT, "images", "Booksanity.png")
    with Image.open(path) as old:
        library = old.convert("RGBA")
    old_left = library.width // SCALE - 640
    library = library.crop((old_left * SCALE, 0) + library.size)
    books, order = {}, {}
    for p in pins:
        if p.path[1] != "Lost Book":
            books.setdefault(p.path[1], {}).setdefault(p.path[2], []).append(p)
            order[p.path[1]] = min(order.get(p.path[1], (9999, 0)), (p.x, p.y))
    w, gap, row = 216, 12, 42
    left, h = 2 * SIDE + 2 * w + gap, library.height // SCALE
    im = Image.new("RGBA", ((left + 640) * SCALE, h * SCALE))
    im.alpha_composite(parchment(left, h))
    im.alpha_composite(library, (left * SCALE, 0))
    blocks = split_evenly(sorted(books.items(), key=lambda b: order[b[0]]), 2)
    for i, rows in enumerate(blocks):
        table(im, "Booksanity", SIDE + i * (w + gap), TOP, w, row, "Book", ["Read", "Shipped"], rows, missing)
    for p in pins:
        if p.path[1] == "Lost Book":
            p.new = p.x - old_left + left, p.y
    return im


def draw_fish(pins, missing):
    at = {}
    for p in pins:
        at.setdefault(p.path[1], {}).setdefault(p.path[2], []).append(p)
    pics = heads()
    w, gap, row, head_row = 472, 14, 38, 20
    columns = [[[[c.strip() for c in line.split("|")] for line in section.split("\n")]
                for section in column.strip().split("\n\n")] for column in FISH.split("\n====\n")]
    im = parchment(2 * SIDE + 4 * w + 3 * gap, TOP + BOTTOM + max(
        sum(SIGN + head_row + (len(s) - 1) * row for s in column) + BETWEEN * (len(column) - 1) for column in columns))
    for n, column in enumerate(columns):
        x, y = SIDE + n * (w + gap), TOP
        middles = [x + m for m in (80, 163, 242, 319, 389)]
        for (title, second, fourth), *rows in column:
            plank(im, x, y, x + w, title)
            y += SIGN
            for cx, text in zip(middles, ("Fish", second, "Weather", fourth, "Difficulty")):
                write(im, cx, y + 11, text, FADED, 0.85, True)
            for what, cx in (("Caught", x + 430), ("Shipped", x + 456)):
                stamp(im, cx, y + 10, pics[what])
            y += head_row
            for i, (name, *words) in enumerate(rows):
                if i % 2 == 0:
                    stripe(im, x, y, x + w, row)
                middle = y + row // 2
                stamp(im, x + 18, middle, icon("Fishes", None, name, missing))
                write_in(im, middles[0], middle, name, 88, True)
                for cx, text in zip(middles[1:], words):
                    lines = text.split(", ")
                    write_in(im, cx, middle, lines if len(lines) > 1 else text, 78, True)
                spots = at.pop(name)
                slot(im, x + 430, middle, spots["Caught"])
                slot(im, x + 456, middle, spots["Shipped"])
                y += row
            y += BETWEEN
    if at:
        raise SystemExit("not in the FISH table: " + ", ".join(at))
    return im


def draw_crops(pins, missing):
    crops = {}
    for p in pins:
        crops.setdefault(p.path[1], {}).setdefault(p.path[2], []).append(p)
    w, gap, row = 206, 12, 32
    bands = [[(title, wide, [n.strip() for n in names.split(",")]) for title, wide, names in band] for band in CROPS]
    tall = [max(-(-len(names) // wide) for _, wide, names in band) for band in bands]
    im = parchment(2 * SIDE + 6 * w + 5 * gap, TOP + sum(height(n, row) for n in tall) + BETWEEN * (len(tall) - 1) + BOTTOM)
    y = TOP
    for band, rows in zip(bands, tall):
        x = SIDE
        for title, wide, names in band:
            grown = [n for n in names if "Harvested" in crops[n]]
            names = grown + [n for n in names if n not in grown]
            for part in split_evenly(names, wide):
                table(im, "Crops", x, y, w, row, title, ["Harvested", "Shipped"], [(n, crops.pop(n)) for n in part], missing)
                x += w + gap
        y += height(rows, row) + BETWEEN
    if crops:
        raise SystemExit("not in the CROPS table: " + ", ".join(crops))
    return im


def draw_museum(pins, missing):
    minerals, artifacts, goals = {}, {}, {"Donations": [], "Minerals": [], "Artifacts": [], "Collections": []}
    for p in pins:
        if p.path[0] == "Museum_Milestones":
            kind = p.path[1].split(" ")[-1]
            goals[kind if kind in goals else "Collections"].append(p)
        else:
            group = artifacts if ITEM_TYPES[MUSEUM.get(p.path[1], p.path[1]).lower()] == "Arch" else minerals
            group.setdefault(p.path[1], {}).setdefault(p.path[2], []).append(p)
    w, gap, row = 212, 12, 32
    blocks = [("Minerals", part) for part in split_evenly(sorted(minerals.items()), 4)] + \
        [("Artifacts", part) for part in split_evenly(sorted(artifacts.items()), 3)]
    most = max(len(part) for _, part in blocks)
    im = parchment(2 * SIDE + 7 * w + 6 * gap, TOP + height(most, row) + BETWEEN + height(3, row) + BOTTOM)
    for i, (title, part) in enumerate(blocks):
        table(im, "Museum", SIDE + i * (w + gap), TOP, w, row, title, ["Donate", "Shipped"], part, missing)
    x, y = SIDE, TOP + height(most, row) + BETWEEN
    for kind, title, wide, across in (("Donations", "Total Donations", 2, 5), ("Minerals", "Minerals Donated", 2, 3),
                                      ("Artifacts", "Artifacts Donated", 2, 3), ("Collections", "Sets", 1, 1)):
        group = sorted(goals[kind], key=lambda p: (int(p.path[1].split(" ")[0]) if p.path[1][0].isdigit() else 0, p.path[1]))
        size = wide * w + (wide - 1) * gap
        shown = [(p.path[1].split(" ")[0] if p.path[1][0].isdigit() else p.path[1], p.path[1], [p]) for p in group]
        cells(im, "Milestones", x, y, size, row if kind != "Collections" else 24, title, across, shown, missing)
        x += size + gap
    return im


DRAW = {"Friendsanity": draw_friends, "Cooksanity": draw_dishes, "Booksanity": draw_books, "Fishes": draw_fish,
        "Crops and Foraged Items": draw_crops, "Museum_Donations": draw_museum}


# files -------------------------------------------------------------------
PLACE = re.compile(r'\{[^{}]*"map"\s*:\s*"[^"]+"[^{}]*\}')


def read_pins(path):
    """[(map, Pin)] in the order in which they stand in the file"""
    out = []

    def walk(node, names):
        names = names + (node["name"],)
        for key, value in node.items():
            if key == "map_locations":
                out.extend((m["map"], Pin(m["x"] // SCALE, m["y"] // SCALE, names)) for m in value)
            elif key == "children":
                for child in value:
                    walk(child, names)
    for node in read_json(path):
        walk(node, ())
    return out


def move_pins(path, pins):
    """Writes the new positions and leaves the rest of the file as it is"""
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    if len(PLACE.findall(text)) != len(pins):
        raise SystemExit(f"{path}: cannot tell its pins apart")
    todo = iter(pins)

    def move(match):
        _, pin = next(todo)
        if not pin.new:
            return match[0]
        new = dict(zip("xy", pin.new))
        return re.sub(r'("([xy])"\s*:\s*)\d+', lambda m: m[1] + str(new[m[2]] * SCALE), match[0])
    changed = PLACE.sub(move, text)
    if changed != text:
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(changed)


def main():
    global CONTENT
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("game")
    p.add_argument("maps", nargs="*", metavar="MAP")
    p.add_argument("-o", "--output", help="write the images here and move no pins")
    a = p.parse_args()
    CONTENT = os.path.join(a.game, "Content")
    data("Objects")
    maps = {m["name"]: m["img"] for f in glob.glob(os.path.join(ROOT, "maps", "*.json")) for m in read_json(f)}
    files = {f: read_pins(f) for f in sorted(glob.glob(os.path.join(ROOT, "locations", "*.json")))}
    done = []
    for name in a.maps or MAPS:
        missing = []
        pins = [pin for found in files.values() for map_name, pin in found if map_name == name]
        im = DRAW[name](pins, missing) if name in DRAW else draw_list(name, pins, missing)
        lost = [pin.path for pin in pins if not pin.new]
        if lost:
            raise SystemExit(f"{name}: no place for {lost}")
        done.append((os.path.join(ROOT, maps[name]), im))
        print(f"{name}: {im.width}x{im.height}, {len(pins)} pins" + (f", no sprite for: {', '.join(missing)}" if missing else ""))
    for path, im in done:  # only once every map has worked out
        im.save(os.path.join(a.output, os.path.basename(path)) if a.output else path, optimize=True)
    if not a.output:
        for path, pins in files.items():
            move_pins(path, pins)


if __name__ == "__main__":
    main()
