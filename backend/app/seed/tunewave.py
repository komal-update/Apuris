"""Deterministic generator for Tunewave's fictional ticket history (`make seed`).

Every name, email, artist and ticket is invented. The file is realistic enough to
exercise the import pipeline: mixed department spellings, a few empty tickets,
unparseable dates, exact duplicates and priority values the importer doesn't know.
"""

import csv
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

HEADER = [
    "Ticket ID",
    "Subject",
    "Description",
    "Team",
    "Priority",
    "Created",
    "Resolved",
    "Channel",
]

# Department -> raw spellings found in the export (the alias table maps them back).
DEPARTMENTS: dict[str, list[str]] = {
    "Billing": ["Billing", "billing", "Billing & Payments", "Payments"],
    "Accounts & Security": ["Accounts & Security", "Account Security", "accounts"],
    "Playback Engineering": ["Playback Engineering", "Playback", "playback eng"],
    "Mobile & Devices": ["Mobile & Devices", "Mobile", "Devices"],
    "Content & Licensing": ["Content & Licensing", "Licensing", "Content"],
    "Trust & Safety": ["Trust & Safety", "T&S", "trust and safety"],
}
WEIGHTS = [0.24, 0.18, 0.2, 0.17, 0.12, 0.09]

ARTISTS = [
    "Velvet Harbour",
    "Mira Solano",
    "The Paper Kites Club",
    "Juno Ardent",
    "Static Bloom",
    "Kavi & The Lanterns",
    "Orla Finch",
    "Neon Monsoon",
    "Desert Choir",
    "Lumen Avenue",
]
DEVICES = [
    "iPhone 15",
    "Pixel 8",
    "Galaxy S24",
    "iPad",
    "Android TV",
    "car dashboard",
    "smart speaker",
    "Windows laptop",
    "MacBook",
    "Chromecast",
]
PLANS = ["Premium Individual", "Duo", "Family", "Student", "Premium annual"]
CITIES = ["Pune", "Bengaluru", "Lisbon", "Austin", "Nairobi", "Manila", "Toronto", "Kraków"]

SUBJECTS: dict[str, list[str]] = {
    "Billing": [
        "Charged twice for {plan}",
        "Refund for {plan} renewal",
        "Payment failed but money deducted",
        "Can't update my card",
        "Student discount not applied",
        "Invoice needed for {plan}",
        "Cancelled but still billed",
        "Price went up without notice",
    ],
    "Accounts & Security": [
        "Can't log in after password reset",
        "Someone changed my account email",
        "Suspicious login from {city}",
        "Two-step code never arrives",
        "Delete my account and data",
        "Locked out of my account",
        "Merge my two accounts",
    ],
    "Playback Engineering": [
        "Songs skip after 30 seconds",
        "{artist} album won't play",
        "Audio crackles on {device}",
        "Playback stops when screen locks",
        "Podcast episodes buffer forever",
        "Crossfade not working",
        "Volume drops randomly",
    ],
    "Mobile & Devices": [
        "App crashes on {device}",
        "Offline downloads disappeared",
        "Can't connect to {device}",
        "Widget not updating",
        "App drains battery on {device}",
        "Login loop on {device}",
        "Car mode won't start",
    ],
    "Content & Licensing": [
        "{artist} tracks greyed out",
        "Lyrics missing for {artist}",
        "Album not available in my country",
        "Wrong artwork on {artist} single",
        "Claim my artist profile",
        "Podcast removed without notice",
    ],
    "Trust & Safety": [
        "Playlist with offensive title",
        "Account impersonating {artist}",
        "Report abusive comments",
        "Copyright complaint about an upload",
        "Spam playlists in search results",
    ],
}

BODIES: dict[str, list[str]] = {
    "Billing": [
        "I was charged twice this month for my {plan} plan. Please refund the extra payment.",
        "My renewal went through yesterday but I cancelled last week. I'd like a refund.",
        "The payment failed in the app but my bank shows the amount was deducted.",
        "I'm trying to change my card details and the page just reloads without saving.",
    ],
    "Accounts & Security": [
        "I reset my password but the app still says my credentials are wrong.",
        "I got an email saying my account email changed. I didn't do that. Please help.",
        "There's a login from {city} I don't recognise. How do I sign out all devices?",
        "The verification code never arrives by SMS or email.",
    ],
    "Playback Engineering": [
        "Every song stops after about 30 seconds and skips to the next one.",
        "The new {artist} album shows up but none of the tracks will play.",
        "Audio crackles and pops on my {device}, other apps sound fine.",
        "Music stops as soon as I lock my phone screen.",
    ],
    "Mobile & Devices": [
        "The app crashes right after the splash screen on my {device}.",
        "All my offline downloads vanished after the last update.",
        "My {device} doesn't show up in the device list any more.",
        "Battery drains really fast while the app is in the background on my {device}.",
    ],
    "Content & Licensing": [
        "All the {artist} tracks are greyed out in my library.",
        "Lyrics used to show for {artist} songs but now they're gone.",
        "This album is available for my friends abroad but not here.",
        "I'm the manager for {artist}; how do we get the verified artist profile?",
    ],
    "Trust & Safety": [
        "There's a public playlist with a really offensive title, please remove it.",
        "This account is pretending to be {artist} and uploading fake tracks.",
        "Someone keeps leaving abusive comments on my podcast.",
        "Search is full of spam playlists linking to scam sites.",
    ],
}

PRIORITIES = ["P1", "P2", "P3", "P4", "High", "Low", "Medium", "Urgent"]
PRIORITY_WEIGHTS = [0.05, 0.18, 0.45, 0.2, 0.04, 0.03, 0.03, 0.02]
CHANNELS = ["email", "chat", "web form", "in-app", "twitter"]
RESOLUTION_HOURS = {"P1": (1, 10), "P2": (3, 30), "P3": (8, 96), "P4": (24, 160)}


def _fill(template: str, rng: random.Random) -> str:
    return template.format(
        artist=rng.choice(ARTISTS),
        device=rng.choice(DEVICES),
        plan=rng.choice(PLANS),
        city=rng.choice(CITIES),
    )


def generate(path: Path, rows: int = 18_000, seed: int = 42) -> Path:
    """Write the CSV and return its path. The same arguments always give the same file."""
    rng = random.Random(seed)  # noqa: S311 - reproducible fake data, not security
    start = datetime(2024, 1, 1, tzinfo=UTC)
    span_minutes = int(timedelta(days=700).total_seconds() // 60)
    names = list(DEPARTMENTS)
    written: list[list[str]] = []
    path.parent.mkdir(parents=True, exist_ok=True)
    for i in range(rows):
        dept = rng.choices(names, WEIGHTS)[0]
        raw_dept = rng.choice(DEPARTMENTS[dept])
        priority = rng.choices(PRIORITIES, PRIORITY_WEIGHTS)[0]
        opened = start + timedelta(minutes=rng.randrange(span_minutes))
        bucket = priority if priority in RESOLUTION_HOURS else "P3"
        low, high = RESOLUTION_HOURS[bucket]
        resolved = opened + timedelta(hours=rng.uniform(low, high)) if rng.random() < 0.93 else None
        subject = _fill(rng.choice(SUBJECTS[dept]), rng)
        body = _fill(rng.choice(BODIES[dept]), rng)
        if rng.random() < 0.3:
            body += f" Order/ref TW-{rng.randrange(10**6):06d}."
        created_text = opened.strftime("%Y-%m-%d %H:%M")
        resolved_text = resolved.strftime("%Y-%m-%d %H:%M") if resolved else ""

        roll = rng.random()
        if roll < 0.008:
            body = ""  # empty ticket text
        elif roll < 0.013:
            created_text = rng.choice(["yesterday", "31/31/2024", "n/a", "2024-13-45 10:00"])
        if priority == "Urgent" and rng.random() < 0.5:
            priority = "ASAP"  # not a priority the importer knows

        row = [
            f"TW-{100000 + i}",
            subject,
            body,
            raw_dept,
            priority,
            created_text,
            resolved_text,
            rng.choice(CHANNELS),
        ]
        if written and rng.random() < 0.01:
            row = list(rng.choice(written[-200:]))  # an exact duplicate export row
        written.append(row)

    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(HEADER)
        writer.writerows(written)
    return path
