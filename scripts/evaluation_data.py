"""Synthetic observatory manuals. Each fact is both evidence and an extractive answer."""

from dataclasses import dataclass

# A section key is globally unique. Its prefix identifies its source document.
FACTS = {
    "dome.open": "The north telescope dome opens at dusk.",
    "dome.close": "The dome shutter closes at wind speeds of 36 knots.",
    "dome.entry": "Visitors enter the north dome through the violet door.",
    "radio.band": "Field radios use channel seven for routine calls.",
    "radio.alert": "Emergency radio traffic moves to channel twelve.",
    "radio.cell": "Spare radio batteries live in locker Oak.",
    "bus.start": "The ridge shuttle departs from Pine Square.",
    "bus.end": "The final shuttle leaves the summit at 21:40.",
    "bus.seats": "Each ridge shuttle carries fourteen passengers.",
    "lab.temp": "The optics laboratory maintains a temperature of 18 degrees Celsius.",
    "lab.clean": "Mirror cleaning requires a dry silk cloth.",
    "lab.store": "Store spare lenses in cabinet Iris.",
    "archive.old": "The retired archive policy kept sky images for thirty days.",
    "archive.format": "Legacy images were stored as TIFF files.",
    "policy.new": "The current retention policy keeps sky images for ninety days.",
    "policy.format": "New images must use the FITS format.",
    "trail.length": "The basalt hiking trail spans six kilometres.",
    "trail.marker": "Blue triangles mark the basalt path.",
    "trail.water": "The only drinking fountain stands beside Cedar Bridge.",
    "guest.bed": "The guest lodge has twenty bunks.",
    "guest.meal": "Breakfast in the lodge begins at 06:15.",
    "guest.key": "Return lodge keys to the amber box.",
    "power.main": "Solar panels supply the primary electrical power.",
    "power.reserve": "Backup generators provide eleven hours of electricity.",
    "power.test": "Generator tests take place every Thursday.",
    "garden.crop": "The greenhouse grows saffron.",
    "garden.water": "Roof runoff fills the greenhouse irrigation tank.",
    "garden.time": "Greenhouse sprinklers run at sunrise.",
    "south.open": "The south telescope dome opens at noon.",
    "south.close": "The south dome shutter closes at 22 knots.",
    "south.entry": "Visitors enter the south dome through the silver door.",
    "boat.start": "The island ferry departs from Reed Pier.",
    "boat.end": "The last ferry leaves at 16:25.",
    "boat.seats": "Each ferry carries nine passengers.",
    "beacon.band": "Island field radios use channel three for routine calls.",
    "beacon.alert": "Island emergency calls use channel five.",
    "beacon.cell": "Spare radio batteries are in locker Ash.",
    "reef.marker": "Gold circles mark the reef walk.",
    "reef.length": "The reef walk spans two kilometres.",
    "reef.water": "Drinking water is available at the coral gate.",
}
ISLAND = {"south", "boat", "beacon", "reef"}


def owner(doc):
    return "island" if doc in ISLAND else "ridge"


def documents():
    sections = {}
    for key, sentence in FACTS.items():
        doc, section = key.split(".")
        sections.setdefault(doc, []).append(
            f"{doc} / {section}\n{sentence} "
            "Record each inspection in the station notebook before handing over to the next shift. "
            "Check the printed instructions against the notice board and report changes to the duty desk."
        )
    return {doc: "\n\n".join(parts) for doc, parts in sections.items()}


@dataclass(frozen=True)
class Case:
    id: str
    tenant: str
    category: str
    question: str
    evidence: tuple[str, ...]

    @property
    def answerable(self):
        return bool(self.evidence)

    @property
    def answer(self):
        return " ".join(FACTS[key] for key in self.evidence) or None


# Relevance is binary per document. Empty labels require abstention or clarification.
DEV = [
    ("ridge", "fact", "When does the north dome open?", "dome.open"),
    ("ridge", "fact", "Which channel handles routine field calls?", "radio.band"),
    ("ridge", "fact", "Where does the shuttle depart from?", "bus.start"),
    ("ridge", "fact", "What temperature is maintained in the optics lab?", "lab.temp"),
    ("ridge", "fact", "How many bunks does the lodge have?", "guest.bed"),
    ("ridge", "fact", "What grows in the greenhouse?", "garden.crop"),
    ("ridge", "paraphrase", "How long can we run on emergency electricity?", "power.reserve"),
    ("ridge", "paraphrase", "Where can hikers refill their bottles?", "trail.water"),
    ("ridge", "paraphrase", "What should I wipe a mirror with?", "lab.clean"),
    ("ridge", "paraphrase", "When is the morning meal served?", "guest.meal"),
    (
        "ridge",
        "sections",
        "Give the length and markings of the basalt trail.",
        "trail.length trail.marker",
    ),
    (
        "ridge",
        "sections",
        "Which radio channels cover routine and emergency calls?",
        "radio.band radio.alert",
    ),
    ("ridge", "boundary", "Where do visitors enter the north telescope enclosure?", "dome.entry"),
    ("ridge", "boundary", "Where do spare lenses go?", "lab.store"),
    ("ridge", "boundary", "Which day are generators tested?", "power.test"),
    (
        "ridge",
        "conflict",
        "Compare old and current image retention periods.",
        "archive.old policy.new",
    ),
    (
        "ridge",
        "conflict",
        "Which image format replaced the legacy one?",
        "policy.format archive.format",
    ),
    (
        "ridge",
        "cross",
        "How many people can the shuttle carry and the lodge sleep?",
        "bus.seats guest.bed",
    ),
    (
        "ridge",
        "cross",
        "List the sources of electricity and greenhouse water.",
        "power.main garden.water",
    ),
    ("ridge", "cross", "Where are spare batteries and lenses stored?", "radio.cell lab.store"),
    ("island", "tenant", "Which channel handles routine field calls?", "beacon.band"),
    ("island", "tenant", "When does the south dome open?", "south.open"),
    (
        "island",
        "sections",
        "Where does the ferry depart and how many can board?",
        "boat.start boat.seats",
    ),
    ("island", "paraphrase", "Where is potable water on the reef?", "reef.water"),
    ("ridge", "ambiguous", "When does it start?", ""),
    ("ridge", "irrelevant", "Who wrote Hamlet?", ""),
    ("ridge", "unknown", "What is the mass of the telescope?", ""),
    ("island", "tenant", "Where is the ridge shuttle stop?", ""),
    ("ridge", "tenant", "When is the last island ferry?", ""),
    ("island", "unknown", "How much does a ferry ticket cost?", ""),
]
HELD = [
    ("ridge", "fact", "When is the final ride down from the summit?", "bus.end"),
    ("ridge", "fact", "What is the main source of power?", "power.main"),
    ("ridge", "boundary", "Where do I drop off lodge keys?", "guest.key"),
    ("ridge", "boundary", "At what time do sprinklers activate?", "garden.time"),
    ("ridge", "paraphrase", "At what wind speed must the north shutter shut?", "dome.close"),
    (
        "ridge",
        "sections",
        "Give the greenhouse crop and irrigation schedule.",
        "garden.crop garden.time",
    ),
    ("ridge", "cross", "When are breakfast and the final shuttle?", "guest.meal bus.end"),
    (
        "ridge",
        "cross",
        "What marks the hiking route and what color is the dome entrance?",
        "trail.marker dome.entry",
    ),
    (
        "ridge",
        "conflict",
        "What were the old file type and the new retention duration for images?",
        "archive.format policy.new",
    ),
    ("island", "tenant", "Where do I find spare radio batteries?", "beacon.cell"),
    ("ridge", "tenant", "Where do I find spare radio batteries?", "radio.cell"),
    (
        "island",
        "sections",
        "Which door admits visitors and what wind closes the shutter?",
        "south.entry south.close",
    ),
    ("island", "cross", "Give reef walk distance and last ferry time.", "reef.length boat.end"),
    ("island", "paraphrase", "Which frequency channel should I use in a crisis?", "beacon.alert"),
    ("island", "ambiguous", "What is the limit?", ""),
    ("ridge", "unknown", "Who built the greenhouse?", ""),
    ("island", "irrelevant", "How do I bake bread?", ""),
    ("ridge", "tenant", "What marks the island reef walk?", ""),
]


def cases(split):
    rows = {"dev": DEV, "held": HELD}[split]
    return [
        Case(f"{split}-{i:02}", tenant, category, q, tuple(keys.split()))
        for i, (tenant, category, q, keys) in enumerate(rows, 1)
    ]
