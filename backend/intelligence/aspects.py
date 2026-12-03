"""Complaint-topic taxonomy for consumer electronics and small appliances.

Each topic is a *complaint* category: a passage is tagged only when it reports a
problem with that aspect (a review that praises the battery is not a battery
complaint). A topic has:

- ``complaint_seeds``: short phrases written the way customers complain. Their
  embeddings are the topic's prototypes.
- ``contrast_seeds``: praise or neutral phrases about the same aspect. A passage
  closer to these than to the complaint seeds is not tagged, which keeps
  "battery lasts all day" out of the battery topic.

The seeds are a starting point, not ground truth: thresholds are calibrated
and accuracy is measured against labelled passages (scripts/evaluate_topics.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field

TAXONOMY_VERSION = "topics-v1"


@dataclass(frozen=True)
class Topic:
    key: str
    label: str
    description: str
    complaint_seeds: tuple[str, ...]
    contrast_seeds: tuple[str, ...] = field(default_factory=tuple)


TOPICS: tuple[Topic, ...] = (
    Topic(
        "stopped_working",
        "Stopped working / early failure",
        "The product worked at first, then failed, died or broke during normal use.",
        (
            "stopped working after a few months",
            "it died after two weeks",
            "quit working completely",
            "broke after a month of use",
            "no longer turns on",
            "worked fine then suddenly stopped",
        ),
        ("still working great after a year", "has held up well over time", "works perfectly every day"),
    ),
    Topic(
        "dead_on_arrival",
        "Defective or damaged on arrival",
        "The product did not work out of the box, arrived damaged, broken, used or with missing parts.",
        (
            "did not work out of the box",
            "arrived broken",
            "dead on arrival",
            "came damaged in the package",
            "missing parts in the box",
            "received a used item",
        ),
        ("arrived quickly and in perfect condition", "well packaged and everything was included"),
    ),
    Topic(
        "battery",
        "Battery life",
        "The battery drains fast, does not hold a charge, or degrades.",
        (
            "battery drains very fast",
            "battery does not hold a charge",
            "battery life is terrible",
            "only lasts a couple of hours on a charge",
            "battery died quickly",
        ),
        ("battery lasts all day", "great battery life", "battery lasts for days"),
    ),
    Topic(
        "charging",
        "Charging problems",
        "The device will not charge, charges slowly, or the port, cable or charger is faulty.",
        (
            "will not charge",
            "charges very slowly",
            "charging port is loose",
            "stopped charging my phone",
            "the cable does not charge",
            "charger gets hot and stops charging",
        ),
        ("charges quickly", "fast charging works great"),
    ),
    Topic(
        "connectivity",
        "Connectivity / pairing",
        "Bluetooth, WiFi or other connections drop, fail to pair, or are unstable.",
        (
            "bluetooth keeps disconnecting",
            "will not pair with my phone",
            "connection keeps dropping",
            "wifi connection is unstable",
            "loses connection constantly",
        ),
        ("pairs easily", "connects instantly and stays connected"),
    ),
    Topic(
        "noise",
        "Noise",
        "The product is loud or makes grinding, buzzing, rattling or high-pitched noise.",
        (
            "makes a loud grinding noise",
            "very loud when running",
            "high-pitched buzzing sound",
            "the fan is extremely loud",
            "rattling noise",
        ),
        ("very quiet", "runs silently"),
    ),
    Topic(
        "sound_quality",
        "Sound / microphone quality",
        "Audio sounds bad (tinny, distorted, static, low volume) or the microphone performs poorly.",
        (
            "sound quality is poor",
            "the sound is tinny with no bass",
            "static and crackling in the audio",
            "volume is too low",
            "people cannot hear me on calls",
        ),
        ("sound quality is amazing", "great bass and clear sound"),
    ),
    Topic(
        "display",
        "Screen / display",
        "The screen is dim, cracked, has dead pixels, flickers or the touchscreen is unresponsive.",
        (
            "screen is too dim",
            "screen cracked",
            "touch screen is unresponsive",
            "the display flickers",
            "dead pixels on the screen",
        ),
        ("beautiful bright screen", "the display is crisp"),
    ),
    Topic(
        "performance",
        "Slow / freezing / crashes",
        "The device is slow, lags, freezes, crashes or restarts on its own.",
        (
            "very slow and laggy",
            "keeps freezing",
            "apps crash constantly",
            "restarts randomly",
            "takes forever to load",
        ),
        ("runs fast and smooth", "no lag at all"),
    ),
    Topic(
        "software",
        "App / software / updates",
        "The companion app, firmware or software updates are buggy, missing features or broke things.",
        (
            "the app does not work",
            "after the update it stopped working properly",
            "the app keeps crashing",
            "software is buggy",
            "will not sync with the app",
        ),
        ("the app is easy to use", "updates added great features"),
    ),
    Topic(
        "comfort_fit",
        "Comfort / fit",
        "Uncomfortable to wear or hold, hurts, falls out, or does not fit.",
        (
            "hurts my ears after an hour",
            "keeps falling out of my ears",
            "the band is uncomfortable",
            "too small to fit",
            "uncomfortable to wear",
        ),
        ("very comfortable to wear", "fits perfectly"),
    ),
    Topic(
        "build_quality",
        "Build quality",
        "Feels cheap or flimsy; parts crack, peel, snap or fall off.",
        (
            "feels cheap and flimsy",
            "the plastic cracked",
            "the hinge broke",
            "buttons fell off",
            "poorly made",
        ),
        ("solid build quality", "feels sturdy and well made"),
    ),
    Topic(
        "leaks",
        "Leaks / water",
        "The product leaks water or liquid.",
        ("it leaks water everywhere", "water leaking from the bottom", "leaked all over the counter"),
        ("no leaks at all",),
    ),
    Topic(
        "overheating",
        "Overheating / burning",
        "The product gets too hot, overheats, smells burnt, melts or sparks.",
        (
            "gets extremely hot",
            "overheats and shuts off",
            "burning smell",
            "the plastic melted",
            "sparked when plugged in",
        ),
        ("stays cool", "does not get hot"),
    ),
    Topic(
        "core_function",
        "Does not do its main job well",
        "The main function underperforms: ice melts or does not form, does not cool or heat, does not track, does not suction.",
        (
            "the ice melts too fast",
            "does not make ice",
            "does not keep things cold",
            "does not heat up",
            "the ice is soft and not frozen",
        ),
        ("makes ice quickly", "keeps everything cold"),
    ),
    Topic(
        "accuracy",
        "Inaccurate sensors / tracking",
        "Readings such as heart rate, steps, sleep, GPS or temperature are inaccurate.",
        (
            "heart rate readings are inaccurate",
            "step count is wrong",
            "sleep tracking is not accurate",
            "GPS is way off",
        ),
        ("tracking is very accurate",),
    ),
    Topic(
        "support_warranty",
        "Customer support / warranty / returns",
        "Problems with customer service, warranty claims, replacements or returns.",
        (
            "customer service never responded",
            "they refused to honor the warranty",
            "could not get a replacement",
            "the return window had closed",
            "terrible customer support",
        ),
        ("customer service was very helpful", "they sent a replacement quickly"),
    ),
    Topic(
        "setup_usability",
        "Setup / ease of use",
        "Hard to set up, confusing controls or poor instructions.",
        (
            "very hard to set up",
            "instructions are confusing",
            "controls are not intuitive",
            "complicated to use",
        ),
        ("easy to set up", "simple to use"),
    ),
    Topic(
        "not_as_described",
        "Not as described / misleading listing",
        "The product differs from its listing: wrong specs, wrong item, fake or misleading claims.",
        (
            "not as described",
            "the listing is misleading",
            "received the wrong item",
            "it is a fake product",
            "specifications are false",
        ),
        ("exactly as described",),
    ),
    Topic(
        "value",
        "Price / value",
        "Overpriced or not worth the money.",
        ("not worth the money", "overpriced for what you get", "waste of money"),
        ("great value for the price", "worth every penny"),
    ),
)

TOPIC_KEYS: tuple[str, ...] = tuple(t.key for t in TOPICS)
TOPIC_BY_KEY: dict[str, Topic] = {t.key: t for t in TOPICS}
